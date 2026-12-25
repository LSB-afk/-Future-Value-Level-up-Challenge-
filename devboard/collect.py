#!/usr/bin/env python3
"""개발 기록 수집기. 이 PC의 Claude Code·Codex 대화 기록에서 정해 준 프로젝트 폴더 것만 골라 대시보드 서버로 보낸다.

보내는 것: 내가 쓴 프롬프트(대화가 지워진 예전 것은 입력 이력에서), AI가 고친 파일과 줄, 모델별 토큰 수, 작업한 시각(분 단위), 저장소 주소.
보내지 않는 것: 다른 폴더의 대화, AI의 답변 본문, 명령 실행 결과. 비밀값·메일·전화번호는 보내기 전에 가린다.

처음 한 번:  python3 collect.py --server https://주소 --key 받은키 --root /내/프로젝트1 --root /내/프로젝트2 --watch
다음부터:    python3 collect.py --watch
폴더를 바꾸려면 --root 를 모두 다시 적는다. 표준 라이브러리와 git만 쓴다.
"""
import argparse, copy, difflib, json, os, platform, re, subprocess, sys, time, unicodedata, urllib.error, urllib.request
from pathlib import Path

HOME = Path.home() / ".devboard-collector"
WSL = "microsoft" in platform.release().lower()
BATCH = 400
PATCH_CHARS = 6000
PROMPT_CHARS = 12000

SECRETS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), "[개인키 가림]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|xox[abprs]-[\w-]{10,}|hf_[A-Za-z0-9]{20,}|fh_[\w-]{20,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*)"), "[키 가림]"),
    (re.compile(r"(?i)((?:api[_-]?key|secret|token|passw(?:or)?d|pwd|service[_-]?key|client[_-]?secret|비밀번호)[\"']?\s*[=:]\s*[\"']?)([^\s\"',;&<>(){}]{8,})"), r"\1[가림]"),
    (re.compile(r"(?i)\b(bearer\s+)[\w.~+/=-]{12,}"), r"\1[가림]"),
    (re.compile(r"(://[^\s/:@]+:)[^\s/@]+@"), r"\1[가림]@"),
    (re.compile(r"(?i)((?:passw(?:or)?d|비밀번호|비번|암호)\s*(?:은|는|is)\s+)(?=[!-~]*\d)[!-~]{6,}"), r"\1[가림]"),
    (re.compile(r"\b[\w.+-]{1,64}@[\w-]+\.[\w.-]+\b"), "[메일 가림]"),
    (re.compile(r"\b01[016789][-. ]?\d{3,4}[-. ]?\d{4}\b"), "[전화 가림]"),
    (re.compile(r"\b\d{6}[- ]?[1-8]\d{6}\b"), "[주민번호 가림]"),
]


def redact(text):
    for pattern, repl in SECRETS:
        text = pattern.sub(repl, text)
    return text


def nfc(text):
    text = unicodedata.normalize("NFC", str(text or "")).replace("\\", "/")
    if not re.match(r"[A-Za-z]:/", text):
        return text
    if WSL:  # 같은 폴더를 윈도우에서 연 대화에는 C:\\로 적혀 있다
        return f"/mnt/{text[0].lower()}/{text[3:]}"
    return text[0].upper() + text[1:]  # 윈도우 드라이브 글자는 c:와 C:가 섞여 기록된다


def inside(path, root):
    return path == root or path.startswith(root + "/")


def repo_key(url):
    """https와 ssh 주소를 같은 이름으로 만든다. 예: github.com/owner/repo"""
    url = re.sub(r"^(\w+://)?([^/@]+@)?", "", str(url or "").strip())
    return re.sub(r"(\.git)?/*$", "", url.replace(":", "/", 1)).lower()


def homes(env, default, orca, windows=()):
    """대화 기록이 있는 폴더들. Orca는 계정마다 폴더를 따로 두고, 그 폴더는 Orca 터미널에서만 환경 변수로 알 수 있다."""
    found = [os.environ.get(env), Path.home() / default, *(Path.home() / ".local/share/orca" / orca).glob("*/home"), *(Path(w) / default for w in windows)]
    return {Path(h).resolve() for h in found if h}


def prompt_text(content):
    """사람이 친 글만 남긴다. 도구가 끼워 넣은 안내문은 뺀다."""
    images = 0
    if isinstance(content, list):
        images = sum(1 for b in content if b.get("type") == "image")
        content = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
    text = re.sub(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", "", content or "", flags=re.S)
    # 직접 쓴 말을 앞에, 붙여 넣은 글을 뒤에 둔다. 긴 글을 붙이면 정작 무엇을 시켰는지가 목록에서 안 보이기 때문
    paste = r"<pasted_content[^>]*>(.*?)</pasted_content[^>]*>"
    pasted = [p.strip() for p in re.findall(paste, text, re.S)]
    text = re.sub(r"</?pasted_content[^>]*>", "", re.sub(paste, "", text, flags=re.S)).strip()
    text = "\n\n".join([*([text] if text else []), *("[붙여 넣은 글]\n" + p for p in pasted)])
    text = re.sub(r"\[Image: source: [^\]]*\]|\[Image: original [^\]]*\]", "", text).strip()
    if images:
        text = f"[이미지 {images}장] {text}"
    return redact(text)[:PROMPT_CHARS]


def is_human(r, text):
    kind = (r.get("origin") or {}).get("kind")
    if kind:
        return kind == "human"
    # 예전 기록에는 origin이 없다. 도구가 넣은 글은 꺾쇠나 정해진 문구로 시작한다.
    return not re.match(r"\s*(<|\[Request interrupted|This session is being continued|Caveat:|Base directory for this skill|\[SYSTEM)", text)


class Collector:
    def __init__(self, roots, state_path=None):
        self.roots = []
        for root in roots:
            root = Path(root).resolve()
            if not root.is_dir():
                raise ValueError(f"폴더가 없습니다: {root}")
            repo = self._find_repo(root)
            url = repo and subprocess.run(["git", "-C", str(repo), "config", "--get", "remote.origin.url"], capture_output=True, text=True).stdout
            if not url:
                raise ValueError(f"GitHub에 연결된 저장소가 없는 폴더입니다: {root}")
            self.roots.append({"root": nfc(root), "repo": nfc(repo), "key": repo_key(url)})
        self.windows = {m[0] for r in self.roots if WSL and (m := re.match(r"/mnt/[a-z]/Users/[^/]+", r["root"]))}  # WSL에서 모을 때 윈도우 쪽 Claude Code·Codex의 기록 폴더도 본다
        self.roots.sort(key=lambda r: -len(r["root"]))  # 겹치면 더 안쪽 폴더를 쓴다
        self.real = {}  # 파일의 실제 경로. 윈도우 폴더는 매번 다시 찾으면 한 바퀴에 10초가 넘게 걸린다
        self.state_path = Path(state_path or HOME / "state.json")
        try:
            self.state = json.loads(self.state_path.read_text("utf8"))
        except (OSError, ValueError):
            self.state = {}
        if self.state.get("roots") != self.roots:  # 폴더가 바뀌면 예전 기록까지 다시 읽는다. 같은 기록은 서버가 걸러 낸다
            # 이미 센 세션은 적어 둔다. 그 뒤 대화가 지워졌어도 입력 이력에서 또 세지 않는다
            seen = {*self.state.get("seen", []), *(st["sid"] for st in self.state.values() if isinstance(st, dict) and st.get("sid"))}
            self.state = {"roots": self.roots, "seen": sorted(seen)}

    @staticmethod
    def _find_repo(root):
        folders = [root, *sorted(d for d in root.iterdir() if d.is_dir())]
        return next((p for p in folders if (p / ".git").is_dir()), None)  # worktree 복사본의 .git은 파일이라 걸러진다

    def home(self, path):
        path = nfc(path)
        return next((r for r in self.roots if inside(path, r["root"])), None)

    def place(self, path, cwd=""):
        """(저장소, 파일). 저장소 안은 저장소 기준 경로(커밋과 같은 이름), 밖은 ../로 시작한다. 프로젝트 밖이면 None."""
        path = nfc(path)
        if cwd and not re.match(r"^(/|[A-Za-z]:)", path):
            path = nfc(os.path.normpath(nfc(cwd) + "/" + path))
        r = self.home(path)
        if not r:
            return None
        if inside(path, r["repo"]):
            return r["key"], re.sub(r"^\.claude/worktrees/[^/]+/", "", path[len(r["repo"]) + 1:])  # 병렬 작업용 복사본도 원래 파일로 본다
        path = path[len(r["root"]) + 1:]
        same = re.match(r"[^/]*worktree[^/]*/(.+)", path)
        return r["key"], same.group(1) if same else "../" + path

    # ---- 파일 찾기
    def claude_files(self):
        # 맥은 한글 경로를 자모로 풀어(NFD) 기록할 수 있어 '-' 개수가 달라진다
        codes = tuple(re.sub(r"[^A-Za-z0-9]", "-", unicodedata.normalize(form, root)).lower() for form in ("NFC", "NFD") for r in self.roots for root in (r["root"], re.sub(r"^/mnt/([a-z])/", r"\1:/", r["root"])))
        seen = set()
        for base in {(h / "projects").resolve() for h in homes("CLAUDE_CONFIG_DIR", ".claude", "claude-profiles", self.windows)}:
            if not base.is_dir():
                continue
            for folder in base.iterdir():
                # 폴더 이름은 한글이 모두 '-'로 바뀌어 다른 프로젝트와 겹칠 수 있다. 진짜 구분은 줄마다 cwd로 한다.
                if not folder.name.lower().startswith(codes):
                    continue
                for f in [*folder.glob("*.jsonl"), *folder.glob("*/subagents/**/agent-*.jsonl")]:
                    real = self.real.get(f) or self.real.setdefault(f, f.resolve())
                    if real not in seen:
                        seen.add(real)
                        yield real

    def codex_files(self):
        seen = set()
        for folder in {(h / "sessions").resolve() for h in homes("CODEX_HOME", ".codex", "codex-accounts", self.windows)}:
            if folder.is_dir():
                for f in folder.rglob("*.jsonl"):
                    real = self.real.get(f) or self.real.setdefault(f, f.resolve())
                    if real not in seen:
                        seen.add(real)
                        yield real

    # ---- 읽기
    def _new_lines(self, path, st):
        size = path.stat().st_size
        pos = st.get("pos", 0)
        if size < pos:
            pos = 0
        if size == pos:
            return
        with open(path, "rb") as f:
            f.seek(pos)
            for line in f:
                if not line.endswith(b"\n"):  # 아직 쓰는 중인 줄은 다음 차례에 읽는다
                    break
                start, pos = pos, pos + len(line)
                yield start, line
                st["pos"] = pos

    def claude_events(self, path, st):
        for _, raw in self._new_lines(path, st):
            if b'"cwd"' not in raw or not (b'"type":"user"' in raw or b'"type":"assistant"' in raw):
                continue
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            ts, sid = r.get("timestamp"), r.get("sessionId")
            home = self.home(r.get("cwd"))
            if r.get("type") not in ("user", "assistant") or not ts or not sid or not home:
                continue
            st["sid"] = sid
            base = {"ts": ts, "session": sid, "source": "claude", "repo": home["key"]}
            yield {**base, "t": "act"}
            msg = r.get("message") or {}
            if r["type"] == "assistant":
                for b in msg.get("content") or []:
                    if isinstance(b, dict) and b.get("name") in ("Edit", "Write") and (at := self.place((b.get("input") or {}).get("file_path"), r["cwd"])):
                        st.setdefault("calls", {})[b["id"]] = {**self._call_patch(b), "at": at}
                u = msg.get("usage")
                if u and msg.get("id") and msg.get("model") != "<synthetic>":
                    yield {**base, "t": "usage", "id": msg["id"], "model": msg.get("model") or "?",
                           "in": u.get("input_tokens") or 0, "out": u.get("output_tokens") or 0,
                           "cr": u.get("cache_read_input_tokens") or 0, "cw": u.get("cache_creation_input_tokens") or 0}
                continue
            result = r.get("toolUseResult")
            for b in msg.get("content") or []:
                call = st.get("calls", {}).pop(b.get("tool_use_id"), None) if isinstance(b, dict) else None
                # 하위 에이전트와 일부 대화는 결과에 바뀐 줄이 없다. 그때만 호출할 때 적은 내용으로 센다.
                if call and not b.get("is_error") and not (isinstance(result, dict) and "structuredPatch" in result):
                    new = call["tool"] == "Edit" or "created successfully" in str(b.get("content"))
                    yield {**base, "t": "edit", "id": b["tool_use_id"], "repo": call["at"][0], "file": call["at"][1],
                           "add": call["add"] if new else 0, "del": call["del"],
                           "patch": call["patch"] if new else "@@ 파일 전체를 다시 씀, 바뀐 줄 수는 알 수 없음\n" + call["patch"]}
            if isinstance(result, dict) and result.get("filePath") and "structuredPatch" in result:
                at = self.place(result["filePath"], r["cwd"])
                if at:
                    lines = [l for h in result["structuredPatch"] or [] for l in [f"@@ {h.get('oldStart')} → {h.get('newStart')}", *h.get("lines", [])]]
                    if not lines and result.get("type") == "create":
                        lines = ["+" + l for l in str(result.get("content") or "").splitlines()]
                    tool_id = next((b.get("tool_use_id") for b in msg.get("content") or [] if isinstance(b, dict) and b.get("tool_use_id")), r["uuid"])
                    yield {**base, "t": "edit", "id": tool_id, "repo": at[0], "file": at[1],
                           "add": sum(l.startswith("+") for l in lines), "del": sum(l.startswith("-") for l in lines),
                           "patch": redact("\n".join(lines)[:PATCH_CHARS])}
                continue
            if r.get("isMeta") or r.get("isSidechain") or r.get("isCompactSummary") or result is not None:
                continue
            content = msg.get("content")
            if isinstance(content, list) and any(b.get("type") == "tool_result" for b in content):
                continue
            text = prompt_text(content)
            if text and is_human(r, text):
                yield {**base, "t": "prompt", "id": r["uuid"], "text": text, "branch": r.get("gitBranch") or "",
                       "kind": "agent" if str(r.get("entrypoint", "")).startswith("sdk") else "human"}

    @staticmethod
    def _call_patch(block):
        """Edit·Write 호출에 적힌 내용으로 바뀐 줄을 만든다. 줄 번호는 알 수 없다."""
        i = block["input"]
        old, new = str(i.get("old_string") or "").splitlines(), str(i.get("new_string") or i.get("content") or "").splitlines()
        lines = ["@@" if l.startswith("@@") else l for l in list(difflib.unified_diff(old, new, n=2, lineterm=""))[2:]]
        return {"tool": block["name"], "add": sum(l.startswith("+") for l in lines), "del": sum(l.startswith("-") for l in lines),
                "patch": redact("\n".join(lines)[:PATCH_CHARS])}

    def history_events(self, path, st):
        """Claude Code는 오래된 대화를 지운다. 대화가 지워진 세션은 입력 이력에서 프롬프트와 시각만 되살린다(토큰·수정은 남아 있지 않다)."""
        for _, raw in self._new_lines(path, st):
            try:
                r = json.loads(raw)
                ts, sid = r["timestamp"] / 1000, r["sessionId"]
            except (ValueError, KeyError, TypeError):
                continue
            text = str(r.get("display") or "")
            # 하루가 안 된 것은 대화 파일이 아직 안 생겼을 수 있어 건너뛴다. 그 기록은 대화 파일에서 읽는다.
            home = self.home(r.get("project"))
            if sid in self.live or time.time() - ts < 86400 or text.startswith("/") or not home:
                continue
            for n, p in (r.get("pastedContents") or {}).items():
                if isinstance(p, dict) and p.get("content"):
                    text = re.sub(rf"\[Pasted text #{n}[^\]]*\]", lambda _: str(p["content"]), text)
            base = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)), "session": sid, "source": "claude", "repo": home["key"]}
            if text.strip():
                yield {**base, "t": "act"}
                yield {**base, "t": "prompt", "id": f"history:{sid}:{r['timestamp']}", "text": redact(text.strip())[:PROMPT_CHARS], "branch": "", "kind": "human"}

    def codex_events(self, path, st):
        if st.get("skip"):
            return
        for start, raw in self._new_lines(path, st):
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            p, ts = r.get("payload") or {}, r.get("timestamp")
            if r.get("type") == "session_meta":
                home = self.home(p.get("cwd"))
                if not home:
                    st["skip"] = True
                    return
                st.update(sid=p.get("id"), cwd=p.get("cwd"), repo=home["key"], kind="agent" if p.get("source") == "exec" else "human")
                if "subagent" in (p.get("source") or ""):  # 하위 에이전트 파일에는 부르기 전까지의 대화가 복사되어 있다. 사람이 친 글은 원래 대화에서만 센다
                    st["sub"] = True
                continue
            if r.get("type") == "turn_context":
                st["model"] = p.get("model") or st.get("model")
            if not st.get("sid") or not ts:
                continue
            base = {"ts": ts, "session": st["sid"], "source": "codex", "repo": st["repo"]}
            yield {**base, "t": "act"}
            if r["type"] == "token_usage_record":
                u = p.get("usage") or {}
                cached, wrote = u.get("cached_input_tokens") or 0, u.get("cache_write_input_tokens") or 0
                yield {**base, "t": "usage", "id": p.get("response_id") or f"{st['sid']}:{start}", "model": p.get("model") or st.get("model") or "?",
                       "in": max(0, (u.get("input_tokens") or 0) - cached - wrote), "out": u.get("output_tokens") or 0, "cr": cached, "cw": wrote}
            elif p.get("type") == "message" and p.get("role") == "user" and not st.get("sub"):
                text = redact("\n".join(c.get("text", "") for c in p.get("content") or [] if c.get("type") == "input_text").strip())[:PROMPT_CHARS]
                if text and not re.match(r"(<|# AGENTS\.md)", text):
                    yield {**base, "t": "prompt", "id": f"{st['sid']}:{start}", "text": text, "branch": "", "kind": st["kind"]}
            elif p.get("type") in ("custom_tool_call", "function_call"):
                body = str(p.get("input") or p.get("arguments") or "")
                if "*** Begin Patch" not in body:
                    continue
                if p.get("type") == "function_call" or p.get("name") != "apply_patch":
                    body = body.replace("\\n", "\n").replace('\\"', '"')
                for i, m in enumerate(re.finditer(r"^\*\*\* (?:Update|Add|Delete) File: (.+?)$(.*?)(?=^\*\*\* |\Z)", body, re.M | re.S)):
                    at = self.place(m.group(1).strip(), st.get("cwd", ""))
                    lines = m.group(2).strip("\n").splitlines()
                    if at:
                        yield {**base, "t": "edit", "id": f"{p.get('call_id')}:{i}", "repo": at[0], "file": at[1],
                               "add": sum(l.startswith("+") for l in lines), "del": sum(l.startswith("-") for l in lines),
                               "patch": redact("\n".join(lines)[:PATCH_CHARS])}

    def run_once(self, send):
        """새로 생긴 줄만 읽어 보낸다. 보내기에 실패하면 읽은 위치를 옮기지 않아 다음에 다시 보낸다."""
        total = 0
        claude = list(self.claude_files())
        self.live = {*self.state.get("seen", []), *(f.stem for f in claude)}
        history = [f for f in {(h / "history.jsonl").resolve() for h in homes("CLAUDE_CONFIG_DIR", ".claude", "claude-profiles", self.windows)} if f.is_file()]
        for files, reader in ((claude, self.claude_events), (history, self.history_events), (self.codex_files(), self.codex_events)):
            for path in files:
                old = self.state.get(str(path), {})
                st = copy.deepcopy(old)
                try:
                    events = self._pack(reader(path, st))
                except OSError:
                    continue
                for i in range(0, len(events), BATCH):
                    send(events[i:i + BATCH])
                total += len(events)
                if st != old:
                    self.state[str(path)] = st
                    if events:
                        self.save()
        self.save()
        return total

    @staticmethod
    def _pack(events):
        """작업 시각은 분 단위로 묶어 한 건으로 줄인다."""
        out, minutes = [], {}
        for e in events:
            if e["t"] == "act":
                minutes.setdefault(e["repo"], set()).add(e["ts"][:16])
            else:
                out.append(e)
        out += [{"t": "act", "repo": repo, "minutes": sorted(m)} for repo, m in minutes.items()]
        return out

    def save(self):
        text = json.dumps(self.state)
        if text == getattr(self, "_saved", None):
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(text, "utf8")
        tmp.replace(self.state_path)
        self._saved = text


def http_sender(server, key):
    def send(events):
        req = urllib.request.Request(server.rstrip("/") + "/api/ingest", json.dumps({"events": events}).encode(),
                                     {"Content-Type": "application/json", "Authorization": "Bearer " + key})
        try:
            skipped = json.loads(urllib.request.urlopen(req, timeout=20).read()).get("skipped")
            if skipped:
                print(time.strftime("%H:%M:%S"), f"시각이 이상해 뺀 기록 {skipped}건. PC의 시계를 확인해 주세요", flush=True)
        except urllib.error.HTTPError as e:  # 키가 틀렸거나 권한이 없으면 서버가 이유를 알려 준다
            with e:
                raise OSError(json.loads(e.read()).get("error") if "json" in e.headers.get("Content-Type", "") else e) from None
    return send


def main():
    ap = argparse.ArgumentParser(description="개발 기록 수집기")
    ap.add_argument("--server"); ap.add_argument("--key"); ap.add_argument("--root", action="append", help="프로젝트 폴더. 여러 개면 여러 번 적는다")
    ap.add_argument("--watch", action="store_true", help="3초마다 계속 확인")
    a = ap.parse_args()
    conf_path = HOME / "config.json"
    conf = json.loads(conf_path.read_text("utf8")) if conf_path.exists() else {}
    conf.update({k: v for k, v in vars(a).items() if k != "watch" and v})
    if not all(conf.get(k) for k in ("server", "key", "root")):
        ap.error("처음에는 --server --key --root 가 모두 필요합니다")
    try:
        c, send = Collector(conf["root"]), http_sender(conf["server"], conf["key"])
    except ValueError as e:
        ap.error(str(e))
    HOME.mkdir(parents=True, exist_ok=True)
    conf_path.write_text(json.dumps(conf, ensure_ascii=False), "utf8")
    os.chmod(conf_path, 0o600)
    print("기록 대상:", *(f"{r['root']} ({r['key']})" for r in c.roots), f"보내는 곳: {conf['server']}", sep="\n  ", flush=True)
    while True:
        try:
            n = c.run_once(send)
            if n:
                print(time.strftime("%H:%M:%S"), f"{n}건 보냄", flush=True)
        except OSError as e:
            print(time.strftime("%H:%M:%S"), "서버에 못 보냄, 다시 시도:", e, flush=True)
            if not a.watch:
                return 1
        if not a.watch:
            return 0
        time.sleep(3)


if __name__ == "__main__":
    sys.exit(main())
