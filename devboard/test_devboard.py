"""개발 기록 대시보드 검사. 실행: python3 devboard/test_devboard.py
임시 폴더에 가짜 대화 기록을 만들어 검사한다. 실제 기록과 devboard/data는 건드리지 않는다."""
import json, os, socket, sqlite3, subprocess, sys, tempfile, threading, time, unicodedata, unittest, urllib.error, urllib.parse, urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect, server  # noqa: E402

T = "2026-12-20T01:00:00Z"
FIT, RV = "github.com/lsb-afk/-future-value-level-up-challenge-", "github.com/lsb-afk/realityview-ai"


def make_repo(path, url):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin", url], check=True)


def line(kind, content, cwd, **extra):
    return {"type": kind, "timestamp": T, "sessionId": "s1", "uuid": f"u{time.time_ns()}", "cwd": cwd, "message": {"content": content, **extra.pop("msg", {})}, **extra}


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve() / "home"
        self.root = Path(self.tmp.name).resolve() / "창업"
        make_repo(self.root / "repo", "https://github.com/LSB-afk/-Future-Value-Level-up-Challenge-")
        self.repo = str(self.root / "repo")
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}
        p = mock.patch.dict(os.environ, env); p.start(); self.addCleanup(p.stop)
        for k in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            os.environ.pop(k, None)

    def write(self, rows, name="s1.jsonl", form="NFC"):
        code = collect.re.sub(r"[^A-Za-z0-9]", "-", unicodedata.normalize(form, str(self.root)))
        f = self.home / ".claude/projects" / code / name
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a", encoding="utf8") as h:
            h.writelines(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)  # 실제 기록처럼 띄어쓰기 없이

    def collector(self):
        return collect.Collector([str(self.root)], state_path=self.home / "st.json")

    def run_all(self, c=None):
        out = []
        (c or self.collector()).run_once(out.extend)
        return out

    def test_only_this_project_and_only_human_prompts(self):
        self.write([line("user", "지도 색을 바꿔줘", self.repo), line("user", "다른 프로젝트", "/somewhere/else"),
                    line("user", "<system-reminder>안내</system-reminder>", self.repo), line("user", "하위 지시", self.repo, isSidechain=True)])
        self.assertEqual([e["text"] for e in self.run_all() if e["t"] == "prompt"], ["지도 색을 바꿔줘"])

    def test_own_words_come_before_pasted_text(self):
        self.write([line("user", '<pasted_content id="1">\n긴 글\n</pasted_content id="1">\n\n이거 나눠서 해줘', self.repo)])
        self.assertEqual([e["text"] for e in self.run_all() if e["t"] == "prompt"], ["이거 나눠서 해줘\n\n[붙여 넣은 글]\n긴 글"])

    def test_edit_without_patch_in_result_and_worktree_path(self):
        """하위 에이전트의 수정: 결과에 바뀐 줄이 없고, 병렬 작업용 복사본에서 고친다."""
        path = self.repo + "/.claude/worktrees/lane-1/api/a.py"
        use = {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": path, "old_string": "a\nb", "new_string": "a\nc\nd"}}
        done = {"type": "tool_result", "tool_use_id": "t1", "content": "updated"}
        c = self.collector()
        self.write([line("assistant", [use], self.repo, isSidechain=True)])
        self.assertFalse([e for e in self.run_all(c) if e["t"] == "edit"])  # 아직 결과가 없으면 세지 않는다
        self.write([line("user", [done], self.repo, isSidechain=True)])
        edits = [e for e in self.run_all(c) if e["t"] == "edit"]
        self.assertEqual([(e["file"], e["add"], e["del"]) for e in edits], [("api/a.py", 2, 1)])

    def test_failed_edit_is_not_counted(self):
        use = {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": self.repo + "/a.py", "old_string": "a", "new_string": "b"}}
        self.write([line("assistant", [use], self.repo), line("user", [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "x"}], self.repo)])
        self.assertFalse([e for e in self.run_all() if e["t"] == "edit"])

    def test_send_failure_reads_again(self):
        self.write([line("user", "첫 질문", self.repo)])
        c = self.collector()
        with self.assertRaises(OSError):
            c.run_once(mock.Mock(side_effect=OSError("서버 꺼짐")))
        self.assertEqual([e["text"] for e in self.run_all(c) if e["t"] == "prompt"], ["첫 질문"])

    def test_mac_decomposed_hangul_path(self):
        nfd = unicodedata.normalize("NFD", self.repo)
        self.write([line("user", "맥에서 쓴 질문", nfd)], form="NFD")
        self.assertEqual([e["text"] for e in self.run_all() if e["t"] == "prompt"], ["맥에서 쓴 질문"])
        self.assertEqual(self.collector().place(nfd + "/app/a.js"), (FIT, "app/a.js"))

    def test_windows_talks_are_read_from_wsl(self):
        """같은 폴더를 윈도우 VS Code에서 연 대화: 기록 폴더도, 안에 적힌 경로도 윈도우 형식이다."""
        c = self.collector()
        c.windows, c.roots = {str(self.home / "win")}, [{**c.roots[0], "root": "/mnt/c/Users/me/창업", "repo": "/mnt/c/Users/me/창업/repo"}]
        cwd = "c:\\Users\\me\\창업"
        f = self.home / "win/.claude/projects" / collect.re.sub(r"[^A-Za-z0-9]", "-", cwd) / "w.jsonl"
        f.parent.mkdir(parents=True)
        done = {"type": "tool_result", "tool_use_id": "t9", "content": "ok"}
        rows = [line("user", "윈도우에서 쓴 글", cwd), line("user", [done], cwd, toolUseResult={"filePath": "C:\\Users\\me\\창업\\repo\\app\\a.js", "structuredPatch": [{"oldStart": 1, "newStart": 1, "lines": ["+x"]}]}), line("user", "다른 폴더", "c:\\Users\\me\\딴곳")]
        f.write_text("".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows), "utf8")
        with mock.patch.object(collect, "WSL", True):
            out = self.run_all(c)
        self.assertEqual([e["text"] for e in out if e["t"] == "prompt"], ["윈도우에서 쓴 글"])
        self.assertEqual([e["file"] for e in out if e["t"] == "edit"], ["app/a.js"])

    def test_two_projects_are_told_apart_by_remote(self):
        other = Path(self.tmp.name).resolve() / "리얼리티뷰"
        make_repo(other / "rv", "git@github.com:LSB-afk/realityview-ai.git")
        self.write([line("user", "핏홈 질문", self.repo), line("user", "리얼리티뷰 질문", str(other / "rv"))])
        c = collect.Collector([str(self.root), str(other)], state_path=self.home / "two.json")
        events = self.run_all(c)
        self.assertEqual({e["text"]: e["repo"] for e in events if e["t"] == "prompt"}, {"핏홈 질문": FIT, "리얼리티뷰 질문": RV})
        self.assertEqual({e["repo"] for e in events if e["t"] == "act"}, {FIT, RV})
        self.assertFalse(self.run_all(c))  # 다시 돌려도 같은 것을 또 보내지 않는다

    def test_adding_a_project_reads_old_talks_again(self):
        other = Path(self.tmp.name).resolve() / "리얼리티뷰"
        make_repo(other / "rv", "https://github.com/LSB-afk/realityview-ai")
        self.write([line("user", "리얼리티뷰 질문", str(other / "rv"))])
        self.assertFalse([e for e in self.run_all() if e["t"] == "prompt"])
        self.assertEqual(len([e for e in self.run_all(collect.Collector([str(self.root), str(other)], state_path=self.home / "st.json")) if e["t"] == "prompt"]), 1)

    def test_deleted_talk_is_not_counted_again_when_a_project_is_added(self):
        self.write([line("user", "사흘 전 질문", self.repo)])
        (self.home / ".claude/history.jsonl").write_text(json.dumps({"timestamp": 1792732348160, "project": self.repo, "pastedContents": {}, "display": "사흘 전 질문", "sessionId": "s1"}) + "\n", "utf8")
        prompts = lambda c: [e["text"] for e in self.run_all(c) if e["t"] == "prompt"]
        self.assertEqual(prompts(self.collector()), ["사흘 전 질문"])
        next((self.home / ".claude/projects").rglob("s1.jsonl")).unlink()
        other = Path(self.tmp.name).resolve() / "리얼리티뷰"
        make_repo(other / "rv", "https://github.com/LSB-afk/realityview-ai")
        self.assertEqual(prompts(collect.Collector([str(self.root), str(other)], state_path=self.home / "st.json")), [])

    def test_codex_subagent_does_not_repeat_the_talk_it_was_copied_from(self):
        """하위 에이전트 파일은 자기 정보 다음에 부른 대화를 통째로 복사해 둔다."""
        meta = lambda i, src: {"type": "session_meta", "timestamp": T, "payload": {"id": i, "cwd": self.repo, "source": src}}
        said = {"type": "response_item", "timestamp": T, "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "한 번 친 글"}]}}
        use = lambda i: {"type": "token_usage_record", "timestamp": T, "payload": {"response_id": i, "usage": {"input_tokens": 1, "output_tokens": 2}}}
        folder = self.home / ".codex/sessions"
        folder.mkdir(parents=True)
        for name, rows in (("p", [meta("P", "cli"), said, use("r1")]), ("c", [meta("C", {"subagent": {}}), meta("P", "cli"), said, use("r1"), use("r2")])):
            (folder / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), "utf8")
        out = self.run_all()
        self.assertEqual([e["text"] for e in out if e["t"] == "prompt"], ["한 번 친 글"])
        self.assertEqual({(e["session"], e["id"]) for e in out if e["t"] == "usage"}, {("P", "r1"), ("P", "r2")})  # 토큰은 부른 대화에 붙고, 같은 번호는 서버가 한 번만 센다

    def test_codex_talks_in_orca_account_folder_are_found_without_env(self):
        """더블클릭으로 켜면 CODEX_HOME이 없다."""
        f = self.home / ".local/share/orca/codex-accounts/a1/home/sessions/2026/12/20/r.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text("", "utf8")
        self.assertEqual(list(self.collector().codex_files()), [f])

    def test_folder_without_repo_is_refused(self):
        with self.assertRaises(ValueError):
            collect.Collector([self.tmp.name + "/none"], state_path=self.home / "x.json")

    def test_deleted_session_comes_back_from_history(self):
        self.write([line("user", "남아 있는 대화", self.repo)])
        old = {"timestamp": 1792732348160, "project": str(self.root), "pastedContents": {}}
        rows = [{**old, "display": "지워진 대화의 질문", "sessionId": "gone"}, {**old, "display": "/clear", "sessionId": "gone"},
                {**old, "display": "중복이면 안 됨", "sessionId": "s1"}, {**old, "display": "남의 폴더", "sessionId": "gone", "project": "/else"},
                {**old, "display": "방금 쓴 것", "sessionId": "new", "timestamp": time.time() * 1000}]
        (self.home / ".claude/history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), "utf8")
        self.assertEqual(sorted(e["text"] for e in self.run_all() if e["t"] == "prompt"), ["남아 있는 대화", "지워진 대화의 질문"])


class RedactTest(unittest.TestCase):
    def test_secrets(self):
        for text, secret in [("api_key=abcd1234efgh", "abcd1234efgh"), ("Authorization: Bearer abcdefgh12345678", "abcdefgh12345678"), ("postgres://u:p4ssw0rd@db:5432", "p4ssw0rd"),
                             ("비밀번호는 qwer1234!!", "qwer1234"), ("a.b@c.com", "a.b@c.com"), ("010-1234-5678", "1234-5678"), ("fh_" + "aB3" * 10, "aB3aB3")]:
            self.assertNotIn(secret, collect.redact(text), text)
        began = time.time(); collect.redact("a-" * 6000); self.assertLess(time.time() - began, 0.1)  # 긴 글 하나로 서버를 붙잡지 못하게
        for text in ("비밀번호는 필요합니다", "토큰 12000개", "token: 12000", "https://github.com/a/b"):
            self.assertEqual(collect.redact(text), text)


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.store = server.Store(Path(cls.tmp.name) / "t.db")
        cls.a, cls.b = cls.store.add_user("가", ["ga"]), cls.store.add_user("나", ["na"])
        cls.store.write("UPDATE users SET projects='[\"fithome\",\"realityview\"]'")
        cls.key = cls.store.new_key(cls.b)
        h = type("H", (server.Handler,), {"store": cls.store, "data": cls.tmp.name, "hosts": set(), "limit": server.Limiter()})
        cls.http = server.Server(("127.0.0.1", 0), h)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown(); cls.http.server_close(); cls.store.db.close(); cls.tmp.cleanup()

    def call(self, path, body=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.http.server_port}{path}", None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
        try:
            return urllib.request.urlopen(req, timeout=10).status
        except urllib.error.HTTPError as e:
            return e.code

    def test_login_and_key_are_required(self):
        for path in ("me", "board", "timeline", "turns", "turn?id=1", "commits", "commit?sha=1", "diff?sha=1&file=a", "files", "feed", "pulse", "users", "없음"):
            self.assertEqual(self.call("/api/" + urllib.parse.quote(path, safe="?=&")), 401, path)
        for path, body in (("users", {"name": "침입"}), ("invite", {"id": self.a}), ("logout", {})):
            self.assertEqual(self.call("/api/" + path, body), 401, path)
        self.assertEqual(self.call("/api/ingest", {"events": []}), 401)
        self.assertEqual(self.call("/api/ingest", {"events": []}, Authorization="Bearer " + self.key), 200)

    def send(self, events, key=None):
        return self.call("/api/ingest", {"events": events}, Authorization="Bearer " + (key or self.key))

    def test_two_users_two_projects(self):
        base = {"session": "s", "source": "claude", "ts": T}
        ev = [{**base, "t": "prompt", "id": "p", "repo": FIT, "text": "질문", "kind": "human"},
              {**base, "t": "usage", "id": "m", "repo": FIT, "model": "x", "in": 1, "out": 5, "cr": 0, "cw": 0},
              {**base, "t": "edit", "id": "e", "repo": FIT, "file": "app/app.js", "add": 3, "del": 1, "patch": "+a"},
              {"t": "act", "repo": FIT, "minutes": ["2026-12-20T01:00", "2026-12-20T01:10", "2026-12-20T02:00"]},
              {"t": "act", "repo": RV, "minutes": ["2026-12-20T01:05", "2026-12-20T01:20"]}]
        for _ in range(2):  # 다시 보내도 두 번 세지 않는다
            self.assertEqual(self.send(ev), 200)
        get = lambda fn, **q: fn(self.store.snap(), {"days": "all", **q})
        users = {u["name"]: u for u in get(server.board)["users"]}
        self.assertEqual((users["나"]["prompts"], users["나"]["tout"]), (1, 5))
        self.assertEqual((users["가"]["prompts"], users["가"]["recorded"]), (0, False))
        # 핏홈 11+1분, 리얼리티뷰 16분. 겹친 시간은 한 번만: 01:00~01:20 21분 + 02:00 1분
        self.assertEqual({p["id"]: p["minutes"] for p in get(server.board)["projects"]}, {"fithome": 12, "realityview": 16})
        self.assertEqual((users["나"]["minutes"], users["나"]["time"]["all"]), (22, 22))
        day = get(server.board)["daily"]["2026-12-20"][self.b]
        self.assertEqual({k: v["minutes"] for k, v in day.items()}, {"all": 22, "fithome": 12, "realityview": 16})
        only = {u["name"]: u for u in get(server.board, project="realityview")["users"]}["나"]
        self.assertEqual((only["minutes"], only["prompts"]), (16, 0))
        self.assertEqual(get(server.turn_list, project="realityview")["total"], 0)
        line = server.timeline(self.store.snap(), {"day": "2026-12-20"})["segments"]
        self.assertEqual([(s["project"], s["minutes"], s["fileCount"], s["areas"], len(s["prompts"])) for s in line],
                         [("fithome", 11, 1, ["ui"], 1), ("realityview", 16, 0, [], 0), ("fithome", 1, 0, [], 0)])

    def test_unknown_repo_is_refused_loudly(self):
        self.assertEqual(self.send([{"t": "act", "repo": "github.com/x/y", "minutes": [T[:16]]}]), 403)
        self.assertEqual(self.send([{"t": "act", "minutes": [T[:16]]}]), 403)  # 예전 수집기

    def test_one_user_cannot_overwrite_another(self):
        ev = {"t": "prompt", "id": "same", "session": "z", "source": "claude", "ts": T, "repo": RV, "text": "원래 글", "kind": "human"}
        key_a = self.store.new_key(self.a)
        self.send([ev], key_a); self.send([{**ev, "text": "덮어쓰기"}])
        self.assertEqual({r["text"] for r in self.store.rows("SELECT text FROM prompts WHERE user=? AND session='z'", (self.a,))}, {"원래 글"})
        self.store.write("DELETE FROM prompts WHERE session='z'")


class PermissionTest(unittest.TestCase):
    """핏홈만 하는 사람에게는 리얼리티뷰가, 권한을 받기 전에는 아무것도 보이지 않아야 한다."""
    SECRET = ("realityview", "리얼리티", "RVSECRET", "비밀대표", "rv-main", "a" * 40)  # 핏홈만 하는 사람에게 한 글자도 나오면 안 되는 것
    PW = "correct horse 1"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = st = server.Store(Path(self.tmp.name) / "t.db")
        self.boss = st.add_user("대표", ["boss"], role="admin")
        self.rv = st.add_user("비밀대표", ["rv-dev"])
        self.fit = st.add_user("핏홈팀원", ["fit-dev"])
        st.write("UPDATE users SET projects='[\"realityview\"]' WHERE id=?", (self.rv,))
        st.write("UPDATE users SET projects='[\"fithome\"]' WHERE id=?", (self.fit,))
        base = {"source": "claude", "ts": T, "session": "s"}
        def work(repo, tag, text):
            return [{**base, "t": "prompt", "id": tag, "repo": repo, "text": text, "kind": "human", "branch": tag + "-main"}, {**base, "t": "usage", "id": tag, "repo": repo, "model": tag + "-model", "in": 1, "out": 7},
                    {**base, "t": "edit", "id": tag, "repo": repo, "file": f"app/{tag}.js", "add": 1, "del": 0, "patch": "+" + text}, {"t": "act", "repo": repo, "minutes": [T[:16]]}]
        st.ingest(self.rv, work(RV, "RVSECRET", "RVSECRET 질문"))
        st.ingest(self.fit, work(FIT, "fit", "지도 고쳐줘"))
        st.ingest(self.boss, [{**base, "t": "prompt", "id": "mix", "repo": FIT, "text": "리얼리티뷰랑 같이 봐줘", "kind": "human"}, {**base, "t": "edit", "id": "mix", "repo": FIT, "file": "app/mix.js", "add": 1, "del": 0, "patch": "+Reality View 주소"}])
        for sha, pid, who, subject, file in (("a" * 40, "realityview", "rv-dev", "RVSECRET 커밋", "app/RVSECRET.js"), ("b" * 40, "fithome", "fit-dev", "지도 수정", "app/fit.js"), ("c" * 40, "fithome", "boss", "realityview 언급", "app/mix.js")):
            st.write("INSERT INTO commits VALUES(?,?,?,?,?,?)", (sha, pid, who, server.epoch(T) + 60, subject, "develop"))
            st.write("INSERT INTO commit_files VALUES(?,?,3,1)", (sha, file))
        self.H = type("H", (server.Handler,), {"store": st, "data": self.tmp.name, "hosts": set(), "limit": server.Limiter()})
        self.http = server.Server(("127.0.0.1", 0), self.H)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.http.shutdown(), self.http.server_close(), st.db.close(), self.tmp.cleanup()))

    def call(self, path, body=None, cookie="", **headers):
        """(상태, 본문 글자, 쿠키)"""
        head = {"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {}), **{k.replace("_", "-"): v for k, v in headers.items()}}
        req = urllib.request.Request(f"http://127.0.0.1:{self.http.server_port}{path}", None if body is None else json.dumps(body).encode(), head)
        try:
            with urllib.request.urlopen(req, timeout=20) as f:
                return f.status, f.read().decode(), (f.headers.get("Set-Cookie") or "").split(";")[0]
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode(), ""

    def cookie(self, uid):
        return "devboard=" + self.st.open_login(uid)

    def everything(self, cookie, *extra):
        """읽을 수 있는 모든 주소. 못 보는 프로젝트의 번호를 직접 넣은 것도 포함한다."""
        paths = [f"/api/{p}{q}" for p in ("board", "timeline", "turns", "commits", "files", "feed", "pulse", "me") for q in ("?days=all&day=2026-12-20", "?days=all&day=2026-12-20&project=realityview", f"?days=all&day=2026-12-20&user={self.rv}", "?days=all&q=RVSECRET")]
        paths += [f"/api/turn?id={self.rv}:RVSECRET", "/api/commit?sha=" + "a" * 40, "/api/diff?file=app/RVSECRET.js&sha=" + "a" * 40, *extra]
        return {p: self.call(p, cookie=cookie) for p in paths}

    def test_member_sees_nothing_of_another_project(self):
        got = self.everything(self.cookie(self.fit), f"/api/turn?id={self.boss}:mix", "/api/commit?sha=" + "c" * 40)
        for path, (code, text, _) in got.items():
            for word in self.SECRET:
                self.assertNotIn(word.lower(), text.lower(), path)
        for p in ("/api/turn?id=%d:RVSECRET" % self.rv, "/api/commit?sha=" + "a" * 40, "/api/diff?file=app/RVSECRET.js&sha=" + "a" * 40):
            self.assertEqual(got[p][0], 404, p)
        board = json.loads(got["/api/board?days=all&day=2026-12-20"][1])
        self.assertEqual([p["id"] for p in board["projects"]], ["fithome"])
        self.assertEqual({u["name"] for u in board["users"]}, {"대표", "핏홈팀원"})
        self.assertIn(server.VEIL, got[f"/api/turn?id={self.boss}:mix"][1])
        self.assertIn("지도 고쳐줘", got["/api/turns?days=all&day=2026-12-20"][1])  # 자기 프로젝트는 그대로 보인다
        # 못 보는 프로젝트에 새 기록이 생겨도 화면 번호가 바뀌지 않는다
        before = got["/api/pulse?days=all&day=2026-12-20"][1]
        self.st.ingest(self.rv, [{"t": "act", "repo": RV, "minutes": ["2026-12-20T03:00"]}])
        self.assertEqual(self.call("/api/pulse", cookie=self.cookie(self.fit))[1], before)

    def test_other_direction_and_admin(self):
        text = "".join(v[1] for v in self.everything(self.cookie(self.rv)).values())
        for word in ("fithome", "핏홈", "지도", "fit.js"):
            self.assertNotIn(word, text)
        admin = self.everything(self.cookie(self.boss))
        self.assertEqual(admin["/api/turn?id=%d:RVSECRET" % self.rv][0], 200)
        self.assertEqual(len(json.loads(admin["/api/board?days=all&day=2026-12-20"][1])["projects"]), 2)
        self.assertNotIn(server.VEIL, "".join(v[1] for v in admin.values()))

    def test_new_person_sees_nothing_until_approved(self):
        code, text, cookie = self.call("/api/signup", {"name": "새 사람", "git_name": "boss", "password": self.PW})
        me = json.loads(text)
        self.assertEqual((code, me["role"], me["projects"], me["pending"]), (200, "member", [], True))
        for path, (code, text, _) in self.everything(cookie).items():
            for word in (*self.SECRET, "fithome", "핏홈", "대표", "지도", "github"):
                self.assertNotIn(word.lower(), text.lower(), path)
        self.assertEqual(self.call("/api/users", {"id": me["id"], "action": "key"}, cookie)[0], 403)
        for body in ({"id": me["id"], "name": "새 사람", "role": "admin", "projects": ["fithome"]}, {"name": "또", "role": "admin"}, {"id": self.boss, "action": "key"}):
            self.assertEqual(self.call("/api/users", body, cookie)[0], 403)  # 스스로 권한을 올릴 수 없다
        self.assertEqual((self.call("/api/users", cookie=cookie)[0], self.call("/api/invite", {"id": self.boss}, cookie)[0]), (403, 403))
        boss = self.cookie(self.boss)
        row = next(u for u in json.loads(self.call("/api/users", cookie=boss)[1])["items"] if u["id"] == me["id"])
        self.assertEqual((row["claim"], row["git_names"], row["pending"]), ("boss", [], True))  # 적어 낸 이름은 주장일 뿐이다
        self.assertEqual(self.call("/api/users", {"id": me["id"], "name": "새 사람", "projects": ["fithome"]}, boss)[0], 200)
        self.assertEqual([p["id"] for p in json.loads(self.call("/api/board", cookie=cookie)[1])["projects"]], ["fithome"])
        self.assertEqual(self.call("/api/users", {"id": me["id"], "action": "key"}, cookie)[0], 200)
        self.assertEqual(self.call("/api/users", {"id": me["id"], "name": "새 사람", "projects": []}, boss)[0], 200)  # 거두면 바로 안 보인다
        self.assertEqual(json.loads(self.call("/api/board", cookie=cookie)[1])["projects"], [])

    def test_screen_number_changes_when_permission_is_taken_back(self):
        """프로젝트마다 센 수를 더하면 우연히 같아질 수 있다. 그러면 열려 있던 화면이 그대로 남는다."""
        self.st.write("UPDATE users SET projects='[\"fithome\",\"realityview\"]' WHERE id=?", (self.fit,))
        self.st.revs["realityview"] = 1
        before = self.st.snap(self.st.user(self.fit))["rev"]
        self.st.write("UPDATE users SET projects='[\"fithome\"]' WHERE id=?", (self.fit,))
        self.assertNotEqual(self.st.snap(self.st.user(self.fit))["rev"], before)

    def test_key_records_only_permitted_projects(self):
        send = lambda repo: self.call("/api/ingest", {"events": [{"t": "act", "repo": repo, "minutes": [T[:16]]}]}, Authorization="Bearer " + self.st.new_key(self.fit))
        self.assertEqual(send(FIT)[0], 200)
        denied, unknown = send(RV), send("github.com/x/y")
        self.assertEqual((denied[0], unknown[0]), (403, 403))
        self.assertEqual(denied[1].replace(RV, ""), unknown[1].replace("github.com/x/y", ""))  # 있는데 못 보는 것과 없는 것을 구분해 주지 않는다
        self.assertEqual(self.st.rows("SELECT * FROM acts WHERE user=? AND project='realityview'", (self.fit,)), [])

    def test_login_logout_invite_and_limit(self):
        boss = self.cookie(self.boss)
        path = json.loads(self.call("/api/invite", {"id": self.fit}, boss)[1])["path"]
        token = path.removeprefix("/#/invite/")
        self.assertEqual(self.call("/api/invite/accept", {"token": token, "password": "짧다"})[0], 400)
        old = self.cookie(self.fit)
        code, _, cookie = self.call("/api/invite/accept", {"token": token, "password": self.PW})
        self.assertEqual((code, self.call("/api/me", cookie=cookie)[0], self.call("/api/me", cookie=old)[0]), (200, 200, 401))  # 비밀번호를 바꾸면 예전 로그인은 끊긴다
        self.assertEqual(self.call("/api/invite/accept", {"token": token, "password": self.PW})[0], 400)  # 한 번만
        self.assertEqual(self.call("/api/logout", {}, cookie)[0], 200)
        self.assertEqual(self.call("/api/me", cookie=cookie)[0], 401)
        self.assertEqual(self.call("/api/login", {"name": "핏홈팀원", "password": self.PW})[0], 200)
        self.assertEqual({self.call("/api/login", {"name": n, "password": "틀린 비밀번호"})[0] for n in ("핏홈팀원", "없는 사람", "대표")}, {401})
        for _ in range(server.TRIES):
            code = self.call("/api/login", {"name": "핏홈팀원", "password": "x"})[0]
        self.assertEqual(code, 429)
        self.assertEqual(self.call("/api/login", {"name": "핏홈팀원", "password": self.PW})[0], 429)
        stored = "".join(map(str, self.st.rows("SELECT * FROM users") + self.st.rows("SELECT * FROM logins")))
        for secret in (self.PW, token, cookie.split("=")[1]):
            self.assertNotIn(secret, stored)

    def test_last_admin_stays_and_disabled_user_is_out(self):
        boss, fit = self.cookie(self.boss), self.cookie(self.fit)
        for change in ({"role": "member"}, {"active": False}):
            self.assertEqual(self.call("/api/users", {"id": self.boss, "name": "대표", **change}, boss)[0], 400)
        self.assertEqual(self.call("/api/users", {"id": self.fit, "name": "핏홈팀원", "active": False}, boss)[0], 200)
        self.assertEqual(self.call("/api/me", cookie=fit)[0], 401)

    def together(self, n, fn):
        """n개를 정확히 같은 때에 보낸다."""
        gate, out = threading.Barrier(n), [None] * n
        def run(i):
            gate.wait(); out[i] = fn(i)
        ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        [t.start() for t in ts]; [t.join() for t in ts]
        return out

    def test_login_limit_holds_when_sent_at_once(self):
        self.st.write("UPDATE users SET pw=? WHERE id=?", (server.new_password(self.PW), self.fit))
        codes = [r[0] for r in self.together(40, lambda i: self.call("/api/login", {"name": "핏홈팀원", "password": f"틀림 {i}"}))]
        self.assertEqual((codes.count(401), codes.count(429)), (server.TRIES, 40 - server.TRIES))
        self.assertEqual(self.call("/api/login", {"name": "핏홈팀원", "password": self.PW})[0], 429)

    def test_right_password_is_never_counted(self):
        self.st.write("UPDATE users SET pw=? WHERE id=?", (server.new_password(self.PW), self.fit))
        self.assertEqual({self.call("/api/login", {"name": "핏홈팀원", "password": self.PW})[0] for _ in range(server.TRIES + 2)}, {200})

    def test_made_up_address_and_fake_invites_do_not_help(self):
        with mock.patch.object(server, "scrypt", return_value="00") as slow:
            codes = [self.call("/api/invite/accept", {"token": f"가짜{i}", "password": self.PW}, Cf_Connecting_Ip=f"9.9.9.{i}", X_Forwarded_For=f"1.1.1.{i}, 7.7.7.7")[0] for i in range(server.TRIES + 1)]
            self.assertEqual((codes[0], codes[-1], slow.call_count), (400, 429, 0))  # 없는 초대에는 오래 걸리는 계산을 하지 않는다

    def test_strange_time_is_skipped_and_the_rest_is_kept(self):
        """이상한 시각이 모두의 화면을 멈추지 않고, 그 PC의 정상 기록까지 막지도 않는다."""
        base = {"repo": RV, "source": "claude", "session": "z"}
        events = [{"t": "act", "repo": RV, "minutes": ["9999-12-31T23:59", "0001-01-01T00:00", "엉뚱한 값", "2026-12-20T05:00"]}, {**base, "t": "prompt", "id": "old", "ts": "1970-01-01T00:00:00Z", "text": "옛"}, {**base, "t": "prompt", "id": "ok", "ts": T, "text": "정상"}]
        code, text, _ = self.call("/api/ingest", {"events": events}, Authorization="Bearer " + self.st.new_key(self.rv))
        self.assertEqual((code, json.loads(text)["skipped"]), (200, 4))
        self.assertEqual([r["text"] for r in self.st.rows("SELECT text FROM prompts WHERE session='z'")], ["정상"])
        self.assertEqual(len(self.st.rows("SELECT 1 FROM acts WHERE user=? AND minute=?", (self.rv, server.epoch("2026-12-20T05:00:00Z") // 60))), 1)
        self.assertEqual(self.call("/api/board?days=all", cookie=self.cookie(self.boss))[0], 200)

    def test_one_broken_letter_or_number_does_not_stop_the_rest(self):
        """반쪽만 남은 이모지가 든 줄 때문에 그 PC의 수집이 멈추지 않고, 너무 큰 수에도 이유를 답한다."""
        base, key = {"repo": RV, "source": "claude", "session": "z", "ts": T}, {"Authorization": "Bearer " + self.st.new_key(self.rv)}
        code = self.call("/api/ingest", {"events": [{**base, "t": "prompt", "id": "half", "text": "반쪽 \ud83d"}, {**base, "t": "prompt", "id": "ok", "text": "정상"}]}, **key)[0]
        self.assertEqual((code, [r["text"] for r in self.st.rows("SELECT text FROM prompts WHERE session='z'")]), (200, ["반쪽 ?", "정상"]))
        self.assertEqual(self.call("/api/ingest", {"events": [{**base, "t": "usage", "id": "big", "in": float("inf")}]}, **key)[0], 400)
        self.assertEqual(self.call("/api/invite", {"id": 10**30}, self.cookie(self.boss))[0], 400)

    def test_trickling_connections_are_cut(self):
        line = socket.create_connection(("127.0.0.1", self.http.server_port)); self.addCleanup(line.close)
        line.sendall(b"POST /api/login HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: 500\r\n\r\n{")
        for _ in range(50):
            if self.http.began: break
            time.sleep(0.05)
        self.http.began = {k: v - 61 for k, v in self.http.began.items()}  # 61초가 지난 것으로 친다
        line.settimeout(5)
        self.assertIn(b"400", line.recv(100))  # 더 기다리지 않고 끝낸다

    def test_two_admins_cannot_remove_each_other_at_once(self):
        other = self.st.add_user("둘째 대표", [], role="admin")
        for _ in range(15):
            who = [(self.boss, "대표", self.cookie(self.boss)), (other, "둘째 대표", self.cookie(other))]
            self.together(2, lambda i: self.call("/api/users", {"id": who[i][0], "name": who[i][1], "role": "member"}, who[i][2]))
            self.assertEqual(len(self.st.rows("SELECT 1 FROM users WHERE role='admin' AND active=1")), 1)
            self.st.write("UPDATE users SET role='admin' WHERE id IN (?,?)", (self.boss, other))

    def test_admin_removed_meanwhile_has_no_power(self):
        class Late(self.H):
            def __init__(self): pass
        with self.assertRaises(server.Denied):
            Late()._save_user(self.st.user(999), {"name": "새 관리자", "role": "admin"})

    def test_delete_removes_the_person_and_their_records_only(self):
        boss, fit, key = self.cookie(self.boss), self.cookie(self.fit), self.st.new_key(self.fit)
        delete = lambda uid, cookie=boss: self.call("/api/users", {"id": uid, "action": "delete"}, cookie)
        self.H.owner_id = self.rv
        self.assertEqual([delete(self.boss, fit)[0], delete(self.fit, fit)[0]], [403, 403])  # 팀원은 자기 자신도 지울 수 없다
        self.assertEqual([delete(self.boss)[0], delete(self.rv)[0], delete(999)[0]], [400, 400, 400])
        item = next(u for u in json.loads(self.call("/api/users", cookie=boss)[1])["items"] if u["id"] == self.fit)
        self.assertEqual((item["prompts"], item["minutes"]), (1, 1))
        others = lambda: {t: self.st.rows(f"SELECT * FROM {t} WHERE user<>?", (self.fit,)) for t in ("prompts", "usage", "edits", "acts")}
        before, commits = others(), self.st.rows("SELECT * FROM commits")
        out = json.loads(delete(self.fit)[1])
        self.assertEqual((out["ok"], out["prompts"], out["minutes"]), (True, 1, 1))
        for table in ("prompts", "usage", "edits", "acts", "logins"):
            self.assertEqual(self.st.rows(f"SELECT * FROM {table} WHERE user=?", (self.fit,)), [], table)
        self.assertEqual((others(), self.st.rows("SELECT * FROM commits")), (before, commits))
        self.assertEqual(self.call("/api/me", cookie=fit)[0], 401)
        self.assertEqual(self.call("/api/ingest", {"events": []}, Authorization="Bearer " + key)[0], 401)
        self.assertEqual(json.loads(self.call("/api/board?days=all", cookie=boss)[1])["unmapped"], {"fit-dev": 1})
        self.assertNotIn("지도 고쳐줘".encode(), Path(self.tmp.name, "t.db").read_bytes())
        saved = list(Path(self.tmp.name).glob("before-delete-*.db"))
        db = sqlite3.connect(saved[0]); self.assertEqual(db.execute("SELECT name FROM users WHERE id=?", (self.fit,)).fetchone()[0], "핏홈팀원"); db.close()
        again = json.loads(self.call("/api/users", {"name": "다음 사람", "projects": ["fithome"]}, boss)[1])["id"]
        self.assertGreater(again, self.fit)  # 지운 사람의 번호는 다시 쓰지 않는다
        self.assertEqual(delete(self.fit)[0], 400)  # 낡은 화면에서 한 번 더 지워도 새 사람이 지워지지 않는다
        new = next(u for u in json.loads(self.call("/api/users", cookie=boss)[1])["items"] if u["id"] == again)
        self.assertEqual((new["prompts"], new["minutes"], new["has_key"], new["has_password"], self.call("/api/me", cookie=fit)[0]), (0, 0, False, False, 401))
        os.utime(saved[0], (1, 1)); self.st.drop_old_backups(); self.assertFalse(saved[0].exists())

    def test_records_arriving_while_being_deleted_do_not_stay(self):
        real = server.collect.redact
        def slow(text):  # 가리는 사이에 관리자가 지운 경우
            if self.st.user(self.fit):
                self.st.delete_user(self.fit)
            return real(text)
        with mock.patch.object(server.collect, "redact", slow), self.assertRaises(PermissionError):
            self.st.ingest(self.fit, [{"source": "claude", "ts": T, "session": "s", "t": "prompt", "id": "late", "repo": FIT, "text": "늦은 글", "kind": "human"}])
        self.assertEqual(self.st.rows("SELECT * FROM prompts WHERE user=?", (self.fit,)), [])

    def test_nothing_is_deleted_without_a_backup(self):
        with mock.patch.object(self.st, "path", Path(self.tmp.name) / "없는 폴더" / "t.db"):
            code, text, _ = self.call("/api/users", {"id": self.fit, "action": "delete"}, self.cookie(self.boss))
        self.assertEqual(code, 500); self.assertIn("지우지 않았습니다", text)
        self.assertTrue(self.st.user(self.fit)); self.assertEqual(len(self.st.rows("SELECT * FROM prompts WHERE user=?", (self.fit,))), 1)

    def test_korean_commit_titles(self):
        Path(self.tmp.name, "commit-ko.json").write_text(json.dumps({"a" * 10: "숨길 제목", "b" * 10: "지도를 고침", "c" * 10: "다른 이야기"}), "utf8")
        commits = lambda uid, q="": {c["sha"][0]: (c["subject"], c["original"]) for c in json.loads(self.call("/api/commits?days=all&q=" + urllib.parse.quote(q), cookie=self.cookie(uid))[1])["items"]}
        self.assertEqual(commits(self.boss), {"a": ("숨길 제목", "RVSECRET 커밋"), "b": ("지도를 고침", "지도 수정"), "c": ("다른 이야기", "realityview 언급")})
        self.assertEqual(commits(self.fit), {"b": ("지도를 고침", "지도 수정"), "c": (server.VEIL, "")})  # 원래 제목에만 못 보는 이름이 나와도 가린다
        self.assertEqual([list(commits(self.boss, q)) for q in ("지도를", "지도 수정")], [["b"], ["b"]])  # 번역과 원문 어느 쪽으로도 찾는다

    def test_broken_title_file_does_not_stop_the_screen(self):
        f = Path(self.tmp.name, "commit-ko.json")
        for text, want in (('{"bbbbbbbbbb": "지도를', "지도 수정"), ("", "지도 수정"), ("[]", "지도 수정"), ("\ufeff" + json.dumps({"b" * 10: "지도를 고침"}), "지도를 고침")):
            f.write_text(text, "utf8")
            self.st._snaps.clear()
            code, body, _ = self.call("/api/commits?days=all", cookie=self.cookie(self.boss))
            self.assertEqual((code, next(c["subject"] for c in json.loads(body)["items"] if c["sha"][0] == "b")), (200, want), text)

    def test_author_name_of_another_project_is_covered(self):
        self.st.write("UPDATE commits SET author='realityview bot' WHERE sha LIKE 'b%'")
        self.st.revs[""] += 1
        see = lambda uid: self.call("/api/commits?days=all", cookie=self.cookie(uid))[1] + self.call("/api/board?days=all", cookie=self.cookie(uid))[1]
        self.assertIn("realityview bot", see(self.boss)); self.assertNotIn("realityview bot", see(self.fit))

    def test_hidden_person_is_not_recorded(self):
        self.st.write("UPDATE users SET active=0 WHERE id=?", (self.fit,))
        with self.assertRaises(PermissionError):
            self.st.ingest(self.fit, [{"t": "act", "repo": FIT, "minutes": [T[:16]]}])

    def test_turning_a_person_back_on_does_not_revive_old_access(self):
        boss, old, key = self.cookie(self.boss), self.cookie(self.fit), self.st.new_key(self.fit)
        token = self.st.invite(self.fit)["path"].split("/")[-1]
        for on in (False, True):
            self.assertEqual(self.call("/api/users", {"id": self.fit, "name": "핏홈팀원", "active": on}, boss)[0], 200)
        self.assertEqual((self.call("/api/me", cookie=old)[0], self.call("/api/invite/accept", {"token": token, "password": self.PW})[0], self.st.user_by_key(key)), (401, 400, None))

    def test_look_alike_names_and_words(self):
        for name in ("대표\u200b", "\u202e대표", "대\n표", "\u200b", "대표\u3164", "대표\u2800", "대표\u034f", "대표\ufe0f", "<b>"):
            self.assertEqual(self.call("/api/signup", {"name": name, "password": self.PW})[0], 400, repr(name))
        self.assertEqual(self.call("/api/signup", {"name": unicodedata.normalize("NFD", "대표"), "password": self.PW})[0], 400)
        veil = self.st.snap(self.st.user(self.fit))["veil"]
        for text in ("reality-view", "reality_view", "Reality View", "리얼리티 뷰", unicodedata.normalize("NFD", "리얼리티뷰"), "리얼\u200b리티뷰", "ＲｅａｌｉｔｙＶｉｅｗ"):
            self.assertEqual(veil("앞 " + text + " 뒤"), server.VEIL, repr(text))
        self.assertEqual(veil("지도 색을 바꿔줘"), "지도 색을 바꿔줘")

    def test_public_files_do_not_name_projects(self):
        for path in ("/collect.py", "/", "/app.js", "/style.css"):
            text = self.call(path)[1].lower()
            for p in server.PROJECTS.values():
                self.assertFalse(p.words.search(text) or p.key in text or p.id in text, (path, p.id))

    def test_only_this_pc_opens_without_login(self):
        self.H.local_id, here = self.boss, f"127.0.0.1:{self.http.server_port}"
        self.H.hosts = {here}
        self.assertEqual(json.loads(self.call("/api/me")[1])["local"], True)
        for name in ("Cf_Connecting_Ip", "Cf_Ray", "X_Forwarded_For", "X_Real_Ip", "Forwarded", "Via", "Tailscale_User_Login"):  # 터널과 프록시를 거친 요청
            self.assertEqual(self.call("/api/me", **{name: "127.0.0.1"})[0], 401, name)
        for host in ("abc.trycloudflare.com", "evil.com:8791", ""):
            self.assertEqual(self.call("/api/me", Host=host)[0], 401, host)
        self.assertEqual(json.loads(self.call("/api/me", cookie=self.cookie(self.fit))[1])["id"], self.fit)  # 로그인했으면 그 사람으로 본다


class DayTest(unittest.TestCase):
    def test_work_over_midnight_is_cut_at_korean_midnight(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = server.Store(Path(tmp) / "t.db")
            uid = st.add_user("가", ["ga"], role="admin")
            st.ingest(uid, [{"t": "act", "repo": FIT, "minutes": ["2026-12-20T14:55", "2026-12-20T15:04"]}])  # 한국 23:55, 다음 날 00:04
            parts = server.timeline(st.snap(), {"day": "2026-12-21", "days": "7"})["segments"]
            self.assertEqual([server.day_of(s["start"]) for s in parts], ["2026-12-20", "2026-12-21"])
            self.assertEqual(sum(s["minutes"] for s in parts), server.board(st.snap(), {"days": "all"})["users"][0]["minutes"])
            st.db.close()


class MigrateTest(unittest.TestCase):
    def test_old_db_keeps_users_and_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "devboard.db"
            db = sqlite3.connect(path)
            db.executescript("""CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL, git_names TEXT NOT NULL DEFAULT '[]', key_hash TEXT, active INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL);
                CREATE TABLE prompts(id TEXT PRIMARY KEY, user INTEGER, session TEXT, source TEXT, kind TEXT, ts INTEGER, text TEXT, branch TEXT);
                CREATE TABLE usage(id TEXT); CREATE TABLE edits(id TEXT); CREATE TABLE acts(user INTEGER, minute INTEGER); CREATE TABLE commits(sha TEXT); CREATE TABLE commit_files(sha TEXT);""")
            db.execute("INSERT INTO users VALUES(7,'팀원','#000','[]',?,1,0)", (server.sha256("fh_old"),)); db.execute("INSERT INTO users VALUES(8,'대표','#000','[\"Lee seung bo\"]',NULL,1,0)"); db.execute("INSERT INTO prompts(id) VALUES('x')"); db.commit(); db.close()
            for _ in range(2):  # 두 번 켜도 다시 지우지 않는다
                st = server.Store(path)
                self.assertEqual(st.user_by_key("fh_old")["id"], 7)
                self.assertEqual([(u["role"], u["projects"]) for u in st.rows("SELECT * FROM users ORDER BY id")], [("member", "[]"), ("admin", "[]")])
                st.ingest(8, [{"t": "act", "repo": FIT, "minutes": [T[:16]]}])
                self.assertEqual(len(st.rows("SELECT * FROM acts")), 1)
                st.db.close()
            self.assertTrue((Path(tmp) / "devboard.v1.db").exists())


class CommitTest(unittest.TestCase):
    def test_reads_pushed_commits_and_keeps_them_when_github_is_unreachable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            run = lambda *a: subprocess.run(["git", "-c", "user.name=ga", "-c", "user.email=g@x", *a], check=True, capture_output=True)
            work, hub = tmp / "work", tmp / "hub.git"
            run("init", "-q", "-b", "develop", str(work))
            (work / "app").mkdir(); (work / "app/가.js").write_text("a\nb\n", "utf8")
            run("-C", str(work), "add", "."); run("-C", str(work), "commit", "-qm", "화면 추가")
            run("clone", "-q", "--bare", str(work), str(hub))
            p = server.Project({"id": "fithome", "name": "핏홈", "repo": str(hub), "areas": [["ui", "화면", "^app/"], ["docs", "문서", ".*"]], "generated": "^$", "words": "핏홈"})
            st = server.Store(tmp / "t.db")
            uid = st.add_user("가", ["ga"])
            with mock.patch.dict(server.PROJECTS, {"fithome": p}, clear=True):
                server.sync_github(st, p, tmp)
                (work / "app/나.js").write_text("c\n", "utf8")
                run("-C", str(work), "add", "."); run("-C", str(work), "commit", "-qm", "둘째"); run("-C", str(work), "push", "-q", str(hub), "develop")
                server.sync_github(st, p, tmp)
                rows = server.commit_list(st.snap(), {"days": "all"})["items"]
                self.assertEqual([(c["subject"], c["user"], c["added"], c["areas"], c["ref"]) for c in rows][::-1], [("화면 추가", uid, 2, ["ui"], "develop"), ("둘째", uid, 1, ["ui"], "develop")])
                self.assertEqual((p.sync["error"], p.sync["branch"]), ("", "develop"))
                subprocess.run(["git", "-C", str(server.bare_repo(tmp, p)), "config", "remote.origin.url", str(tmp / "gone")], check=True)
                server.sync_github(st, p, tmp)  # 받지 못해도 이미 받은 것은 남고, 오류를 알린다
                self.assertIn("받지 못함", p.sync["error"])
                self.assertEqual(server.commit_list(st.snap(), {"days": "all"})["total"], 2)
            st.db.close()


if __name__ == "__main__":
    unittest.main()
