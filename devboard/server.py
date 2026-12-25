#!/usr/bin/env python3
"""개발 기록 통합 관리 서버. 여러 프로젝트에서 누가 언제 무엇을, 어떤 프롬프트로, 토큰을 얼마나 써서 만들었는지 보여 준다.

기록은 세 곳에서 온다.
  1) 이 PC의 Claude Code·Codex 대화 (collect.py를 서버 안에서 2초마다 실행. --no-local이면 끔)
  2) 팀원 PC의 collect.py가 보내는 것 (POST /api/ingest, 사람마다 다른 키)
  3) GitHub 커밋 (60초마다 data/repos/<프로젝트>.git 복제본에 fetch. 작업 중인 저장소는 건드리지 않는다)
프로젝트와 개발 영역은 projects.json에서 정한다. 프롬프트 원문은 data/devboard.db에만 둔다.

권한은 프로젝트마다 따로다. 관리자가 주지 않은 프로젝트는 서버가 어떤 주소로도 내보내지 않는다(Store.snap).

실행: python3 devboard/server.py            → http://127.0.0.1:8791 (이 PC에서만 열림, 로그인 없이 이 PC 주인으로 본다)
다른 PC에서 열기: HOSTING.md
"""
import argparse, bisect, collections, hashlib, hmac, json, os, re, secrets, shutil, socket, sqlite3, subprocess, sys, threading, time, unicodedata
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import collect  # noqa: E402

KST = timezone(timedelta(hours=9))
GAP_MIN = 15          # 기록 사이가 이보다 길면 쉰 것으로 본다
LINK_DAYS = 7         # 고친 뒤 이 기간 안의 첫 커밋을 그 프롬프트의 커밋으로 본다
LIVE_SEC = 180
LOGIN_DAYS, INVITE_DAYS, BACKUP_DAYS = 30, 3, 30
TRIES, TRY_SEC = 10, 900       # 15분 안에 10번 틀리면 그 이름과 주소는 잠시 막는다
VEIL = "다른 프로젝트 내용이라 가림"
COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
          "/icon.svg": ("icon.svg", "image/svg+xml")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL, git_names TEXT NOT NULL DEFAULT '[]',
  key_hash TEXT, active INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL,
  role TEXT NOT NULL DEFAULT 'member', projects TEXT NOT NULL DEFAULT '[]', pw TEXT, claim TEXT NOT NULL DEFAULT '', invite TEXT, invite_until INTEGER);
CREATE TABLE IF NOT EXISTS gone(id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS logins(hash TEXT PRIMARY KEY, user INTEGER NOT NULL, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS prompts(id TEXT PRIMARY KEY, project TEXT, user INTEGER, session TEXT, source TEXT, kind TEXT, ts INTEGER, text TEXT, branch TEXT);
CREATE TABLE IF NOT EXISTS usage(id TEXT PRIMARY KEY, project TEXT, user INTEGER, session TEXT, source TEXT, ts INTEGER, model TEXT, tin INTEGER, tout INTEGER, cr INTEGER, cw INTEGER);
CREATE TABLE IF NOT EXISTS edits(id TEXT PRIMARY KEY, project TEXT, user INTEGER, session TEXT, source TEXT, ts INTEGER, file TEXT, added INTEGER, removed INTEGER, patch TEXT);
CREATE TABLE IF NOT EXISTS acts(user INTEGER, project TEXT, minute INTEGER, PRIMARY KEY(user, project, minute));
CREATE TABLE IF NOT EXISTS commits(sha TEXT PRIMARY KEY, project TEXT, author TEXT, ts INTEGER, subject TEXT, ref TEXT);
CREATE TABLE IF NOT EXISTS commit_files(sha TEXT, file TEXT, added INTEGER, removed INTEGER, PRIMARY KEY(sha, file));
"""


class Project:
    def __init__(self, p):
        self.id, self.name, self.repo, self.roots = p["id"], p["name"], p["repo"], p.get("roots", [])
        self.key = collect.repo_key(self.repo)
        self.areas = [(i, name, re.compile(rx)) for i, name, rx in p["areas"]]
        self.generated = re.compile(p["generated"])
        self.color, self.words = p.get("color", ""), re.compile(p["words"], re.I)
        self.sync = {"at": 0, "error": "", "branch": ""}
        self.local = None  # 이 PC에 있는 저장소. 처음 복제할 때와 내 커밋 이름을 알 때만 읽는다

    def area_of(self, file):
        return next(i for i, _, rx in self.areas if rx.search(file))


CONFIG = json.loads((HERE / "projects.json").read_text("utf8"))
PROJECTS = {p["id"]: Project(p) for p in CONFIG["projects"]}


def day_of(ts):
    return datetime.fromtimestamp(ts, KST).strftime("%Y-%m-%d")


def day_start(day):
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=KST).timestamp())


def epoch(text):
    """이상한 시각이면 0. 2020년 전이나 내일 뒤의 시각 하나가 모두의 화면을 멈출 수 있다."""
    try:
        ts = int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except (ValueError, OverflowError):
        return 0
    return ts if 1577836800 <= ts <= time.time() + 86400 else 0


def plain(text):
    """모양만 바꾼 글자(풀어 쓴 한글, 전각, 폭 없는 공백)를 보통 글자로 되돌린다."""
    return "".join(c for c in unicodedata.normalize("NFKC", text or "") if unicodedata.category(c) != "Cf")


def stretches(minutes):
    """정렬된 분 목록을 쉬지 않고 이어서 일한 구간으로 나눈다. 간격이 GAP_MIN 이하면 이어서 일한 것으로 본다."""
    out = []
    for m in minutes:
        if out and m - out[-1][1] <= GAP_MIN:
            out[-1][1] = m
        else:
            out.append([m, m])
    return out


def active_minutes(minutes):
    return sum(b - a + 1 for a, b in stretches(minutes))


def minutes_by_day(minutes):
    days = collections.defaultdict(list)
    for m in minutes:
        days[day_of(m * 60)].append(m)
    return {d: active_minutes(ms) for d, ms in days.items()}


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


SCRYPT = threading.Lock()  # 한 번에 하나만. 로그인을 한꺼번에 시도해 메모리를 다 쓰게 하지 못하게


def scrypt(password, salt):
    with SCRYPT:
        return hashlib.scrypt(unicodedata.normalize("NFC", password).encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3, maxmem=2**27).hex()


def new_password(password):
    if not isinstance(password, str) or not 10 <= len(password) <= 200:
        raise ValueError("비밀번호는 10자 이상으로 정해 주세요")
    salt = secrets.token_hex(16)
    return f"{salt}${scrypt(password, salt)}"


def first_role(git_names):
    """projects.json에 적은 관리자만 처음부터 관리자다. 가입한 사람이 적어 낸 이름에는 쓰지 않는다."""
    return "admin" if set(git_names) & set(CONFIG["admins"]) else "member"


def allowed(user):
    """이 사람이 볼 수 있는 프로젝트. 관리자는 전부, 나머지는 관리자가 준 것만."""
    return frozenset(PROJECTS if user["role"] == "admin" else set(json.loads(user["projects"])) & set(PROJECTS))


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA secure_delete=ON")  # 지운 글이 파일의 빈자리에 남지 않게
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.revs = collections.Counter({"": 1})  # 프로젝트마다 따로 센다. 못 보는 프로젝트에 새 기록이 생겼다는 것도 알리지 않는다
        self._snaps = {}
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        old = self.db.execute("SELECT 1 FROM sqlite_master WHERE name='prompts'").fetchone() and version < 2
        if old:  # 프로젝트 구분이 없던 때의 기록. 사용자와 키는 남기고, 나머지는 대화 기록과 GitHub에서 다시 읽는다
            shutil.copy(path, path.with_suffix(".v1.db"))
        with self.lock, self.db:
            if old:
                for table in ("prompts", "usage", "edits", "acts", "commits", "commit_files"):
                    self.db.execute(f"DROP TABLE {table}")
            self.db.executescript(SCHEMA)
            have = {c[1] for c in self.db.execute("PRAGMA table_info(users)")}
            for col in re.search(r"role TEXT.*?(?=\);)", SCHEMA)[0].split(", "):  # 권한이 없던 때의 사용자 표에 칸을 더한다
                if col.split()[0] not in have:
                    self.db.execute("ALTER TABLE users ADD COLUMN " + col)
            if version < 3:
                for uid, names in self.db.execute("SELECT id, git_names FROM users").fetchall():
                    self.db.execute("UPDATE users SET role=? WHERE id=?", (first_role(json.loads(names)), uid))
            self.db.execute("PRAGMA user_version=3")

    def rows(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def write(self, sql, args=()):
        with self.lock, self.db:
            cur = self.db.execute(sql, args)
            self.revs[""] += 1
            return cur.lastrowid

    # ---- 사용자
    def add_user(self, name, git_names, claim="", pw=None, role="member"):
        used = {u["color"] for u in self.rows("SELECT color FROM users")}
        color = next((c for c in COLORS if c not in used), "#7a7a75")
        # 지운 사람의 번호는 다시 쓰지 않는다. 새 사람이 앞사람의 기록을 물려받거나, 낡은 화면의 삭제가 새 사람을 지우지 않게
        return self.write("""INSERT INTO users(id,name,color,git_names,created,role,claim,pw)
            SELECT 1 + max((SELECT coalesce(max(id),0) FROM users), (SELECT coalesce(max(id),0) FROM gone)),?,?,?,?,?,?,?""",
                          (name, color, json.dumps(git_names, ensure_ascii=False), int(time.time()), role, claim, pw))

    def user(self, uid):
        return next(iter(self.rows("SELECT * FROM users WHERE id=? AND active=1", (uid,))), None)

    def name_taken(self, name, uid=None):
        return any(u["name"].casefold() == name.casefold() and u["id"] != uid for u in self.rows("SELECT id,name FROM users"))

    def drop_old_backups(self):
        for f in self.path.parent.glob("before-delete-*.db"):
            if time.time() - f.stat().st_mtime > BACKUP_DAYS * 86400:
                f.unlink()

    def delete_user(self, uid):
        """사람과 그 사람이 남긴 기록을 모두 지운다. 커밋은 GitHub의 사실이라 남고, 작성자만 연결이 끊긴다."""
        with self.lock:
            path = self.path.with_name(f"before-delete-{time.strftime('%Y%m%d-%H%M%S')}-{uid}.db")
            try:
                copy = sqlite3.connect(path)
                try:
                    self.db.backup(copy)
                finally:
                    copy.close()
            except sqlite3.Error:  # 디스크가 차면 여기서 멈춘다. 쓰다 만 백업은 자리만 차지하니 지운다
                path.unlink(missing_ok=True)
                raise
            with self.db:
                for table in ("prompts", "usage", "edits", "acts", "logins"):
                    self.db.execute(f"DELETE FROM {table} WHERE user=?", (uid,))
                self.db.execute("DELETE FROM users WHERE id=?", (uid,))
                self.db.execute("INSERT INTO gone VALUES(?)", (uid,))
                self.revs[""] += 1
        self.drop_old_backups()

    def new_key(self, uid):
        key = "fh_" + secrets.token_urlsafe(24)
        self.write("UPDATE users SET key_hash=? WHERE id=?", (sha256(key), uid))
        return key

    def user_by_key(self, key):
        return next(iter(self.rows("SELECT * FROM users WHERE key_hash=? AND active=1", (sha256(key),))), None) if key else None

    # ---- 로그인
    def login(self, name, password):
        found = next((u for u in self.rows("SELECT * FROM users WHERE active=1 AND pw IS NOT NULL") if u["name"].casefold() == name.casefold()), None)
        salt, want = (found["pw"] if found else "00$00").split("$")  # 없는 이름도 같은 시간이 걸리게 계산한다
        return found if hmac.compare_digest(scrypt(password, salt), want) else None

    def open_login(self, uid):
        token = secrets.token_urlsafe(32)
        with self.lock, self.db:
            self.db.execute("DELETE FROM logins WHERE until<?", (time.time(),))
            self.db.execute("INSERT INTO logins VALUES(?,?,?)", (sha256(token), uid, int(time.time()) + LOGIN_DAYS * 86400))
        return token

    def close_login(self, token):
        with self.lock, self.db:
            self.db.execute("DELETE FROM logins WHERE hash=?", (sha256(token),))

    def user_by_login(self, token):
        return next(iter(self.rows("SELECT u.* FROM users u JOIN logins l ON l.user=u.id WHERE l.hash=? AND l.until>? AND u.active=1", (sha256(token), time.time()))), None) if token else None

    def invite(self, uid):
        if not self.user(uid):
            raise ValueError("없는 사용자")
        token, until = secrets.token_urlsafe(24), int(time.time()) + INVITE_DAYS * 86400
        self.write("UPDATE users SET invite=?, invite_until=? WHERE id=?", (sha256(token), until, uid))
        return {"path": f"/#/invite/{token}", "expires": until}

    def accept(self, token, password):
        find = lambda: next(iter(self.rows("SELECT id FROM users WHERE invite=? AND invite_until>? AND active=1", (sha256(token), time.time()))), None)
        pw = find() and new_password(password)  # 맞는 초대일 때만 오래 걸리는 계산을 한다
        with self.lock, self.db:
            row = find()
            if not row or not pw:
                raise ValueError("이미 썼거나 기한이 지난 초대입니다. 관리자에게 새 링크를 받으세요")
            self.db.execute("UPDATE users SET pw=?, invite=NULL WHERE id=?", (pw, row["id"]))
            self.db.execute("DELETE FROM logins WHERE user=?", (row["id"],))  # 비밀번호를 바꾸면 예전 로그인은 모두 끊는다
        return row["id"]

    def titles(self):
        """커밋 제목의 한국어 번역 {번호 앞 10자리: 제목}. 비공개 저장소의 제목도 있어 data/에 둔다. 여기 없는 커밋은 원래 제목으로 나온다."""
        f = self.path.with_name("commit-ko.json")
        try:
            found = json.loads(f.read_text("utf-8-sig"))
        except (OSError, ValueError):  # 없거나 고쳐 쓰는 중이어도 화면은 나와야 한다
            return {}
        return found if isinstance(found, dict) else {}

    # ---- 받기
    def ingest(self, user, events):
        n = lambda v: max(0, min(int(v or 0), 10**10))
        s = lambda v, size: str(v or "")[:size].encode("utf8", "replace").decode()  # 반쪽만 남은 이모지는 저장할 수 없어, 그대로 두면 그 PC의 수집이 거기서 멈춘다
        sender = self.user(user)
        if not sender:
            raise PermissionError("기록이 꺼진 사용자입니다")
        mine = allowed(sender)
        by_key = {p.key: p.id for p in PROJECTS.values() if p.id in mine}
        unknown = {s(e.get("repo"), 200) for e in events if e.get("repo") not in by_key}
        if unknown:  # 조용히 버리면 팀원은 기록되는 줄 안다. 등록 안 된 것과 권한 없는 것은 구분해 주지 않는다
            raise PermissionError("기록할 권한이 없는 저장소: " + ", ".join(sorted(unknown)) + ". 관리자에게 권한을 요청하거나 --root에서 빼 주세요")
        clean, skipped = [], 0
        for e in events:  # 가리기는 오래 걸릴 수 있어 잠그기 전에 한다
            e = {**e, **{k: collect.redact(s(e.get(k), size)) for k, size in (("text", 12000), ("patch", 8000)) if k in e}}
            times = [m + ":00Z" for m in e["minutes"][:5000]] if e.get("t") == "act" else [e["ts"]]
            e["at"] = [at for at in map(epoch, times) if at]
            skipped += len(times) - len(e["at"])  # 시각이 이상한 기록만 뺀다. 묶음을 통째로 거절하면 그 PC의 수집이 거기서 멈춘다
            clean += [e] if e["at"] else []
        with self.lock, self.db:
            if not self.user(user):  # 가리는 동안 지워진 사람의 기록이 주인 없이 남지 않게
                raise PermissionError("기록이 꺼진 사용자입니다")
            for e in clean:
                t, src, project = e.get("t"), s(e.get("source"), 12), by_key[e["repo"]]
                sess = s(e.get("session"), 80)
                if t == "act":
                    self.db.executemany("INSERT OR IGNORE INTO acts VALUES(?,?,?)", [(user, project, at // 60) for at in e["at"]])
                    continue
                # 사람마다 id 앞에 번호를 붙여, 다른 사람 키로 남의 기록을 덮어쓸 수 없게 한다
                rid, ts = f"{user}:{s(e.get('id'), 160)}", e["at"][0]
                if t == "prompt":
                    self.db.execute("INSERT INTO prompts VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET text=excluded.text",
                                    (rid, project, user, sess, src, "agent" if e.get("kind") == "agent" else "human", ts, s(e.get("text"), 12000), s(e.get("branch"), 120)))
                elif t == "usage":  # 한 응답이 여러 줄로 나뉘어 기록되므로 가장 큰 값만 남긴다
                    self.db.execute("""INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                        tin=max(tin,excluded.tin), tout=max(tout,excluded.tout), cr=max(cr,excluded.cr), cw=max(cw,excluded.cw)""",
                                    (rid, project, user, sess, src, ts, s(e.get("model"), 60), n(e.get("in")), n(e.get("out")), n(e.get("cr")), n(e.get("cw"))))
                elif t == "edit":
                    self.db.execute("INSERT OR IGNORE INTO edits VALUES(?,?,?,?,?,?,?,?,?,?)",
                                    (rid, project, user, sess, src, ts, s(e.get("file"), 400), n(e.get("add")), n(e.get("del")), s(e.get("patch"), 8000)))
            self.revs.update({by_key[e["repo"]] for e in clean})
        return skipped

    # ---- 계산 (기록이 바뀔 때만 다시)
    def snap(self, viewer=None):
        """viewer가 볼 수 있는 프로젝트의 기록만으로 계산한 것. 화면에 주는 값은 모두 여기서 나오므로, 여기 없는 것은 어디로도 새지 않는다."""
        see = allowed(viewer) if viewer else frozenset(PROJECTS)
        with self.lock:
            rev = "-".join(str(self.revs[p]) for p in ("", *sorted(see)))  # 더하지 않는다. 권한이 바뀔 때 우연히 같은 수가 되면 화면이 바뀐 줄 모른다
            if see not in self._snaps or self._snaps[see]["rev"] != rev:
                self._snaps[see] = build(self, see, rev)
            snap = self._snaps[see]
        admin = not viewer or viewer["role"] == "admin"
        users = [u if admin else {**u, "git_names": []} for u in snap["users"] if u["id"] in snap["seen"] or (viewer and u["id"] == viewer["id"]) or (admin and u["id"] in snap["given"])]
        return {**snap, "users": users}


def build(store, see, rev):
    hidden = [PROJECTS[p].words for p in PROJECTS if p not in see]

    def veil(text):
        """볼 수 있는 프로젝트의 글에 못 보는 프로젝트 이름이 나오면 글 전체를 가린다."""
        return VEIL if hidden and any(w.search(plain(text)) for w in hidden) else text

    users = store.rows("SELECT id,name,color,git_names,active,created FROM users ORDER BY id")
    given = {u["id"] for u in store.rows("SELECT id,role,projects FROM users") if allowed(u)}
    by_git = {}
    for u in users:
        u["git_names"] = json.loads(u["git_names"])
        by_git.update({g: u["id"] for g in u["git_names"]})
    turns = [{**t, "text": veil(t["text"]), "branch": veil(t["branch"])} for t in store.rows("SELECT * FROM prompts ORDER BY ts, rowid") if t["project"] in see]
    sessions = collections.defaultdict(lambda: ([], []))
    humans = collections.defaultdict(lambda: ([], []))
    for t in turns:
        t.update(tin=0, tout=0, cr=0, cw=0, models={}, edits=[], agents=[], commits=[], parent=None, marks=[t["ts"]])
        # 팀원 모델은 부른 프롬프트와 같은 프로젝트 안에서만 찾는다. 동시에 켜 둔 다른 프로젝트의 대화에 붙지 않게
        for table, key in ((sessions, (t["user"], t["session"])), *(((humans, (t["user"], t["project"])),) if t["kind"] == "human" else ())):
            table[key][0].append(t["ts"]); table[key][1].append(t)

    def last_before(table, key, ts):
        times, items = table.get(key, ((), ()))
        i = bisect.bisect_right(times, ts) - 1
        return items[i] if i >= 0 else None

    for t in turns:
        if t["kind"] == "agent":  # 팀원 모델 호출은 그때 진행 중이던 사람 프롬프트에 붙인다
            parent = last_before(humans, (t["user"], t["project"]), t["ts"])
            if parent:
                t["parent"] = parent["id"]
                parent["agents"].append(t)
    usage = [u for u in store.rows("SELECT * FROM usage ORDER BY ts") if u["project"] in see]
    for u in usage:
        t = last_before(sessions, (u["user"], u["session"]), u["ts"])
        if t:
            for k in ("tin", "tout", "cr", "cw"):
                t[k] += u[k]
            t["models"][u["model"]] = t["models"].get(u["model"], 0) + u["tout"]
            t["marks"].append(u["ts"])
    edits = [e for e in store.rows("SELECT id,project,user,session,ts,file,added,removed FROM edits ORDER BY ts") if e["project"] in see]
    for e in edits:
        e["area"], e["commit"] = PROJECTS[e["project"]].area_of(e["file"]), None
        t = last_before(sessions, (e["user"], e["session"]), e["ts"])
        e["turn"] = t["id"] if t else None
        if t:
            t["edits"].append(e)
            t["marks"].append(e["ts"])
    titles = store.titles()

    def titled(c):
        ko = titles.get(c["sha"][:10], "")
        shown = veil(f"{ko}\n{c['subject']}") != VEIL  # 둘 중 하나에만 못 보는 이름이 나와도 둘 다 가린다
        return {"subject": (ko or c["subject"]) if shown else VEIL, "original": c["subject"] if ko and shown else ""}

    commits = [{**c, **titled(c), "ref": veil(c["ref"])} for c in store.rows("SELECT * FROM commits ORDER BY ts") if c["project"] in see]
    index = {c["sha"]: c for c in commits}
    touched = collections.defaultdict(lambda: ([], []))
    for c in commits:
        c.update(user=by_git.get(c["author"]), author=veil(c["author"]), files=[], added=0, removed=0, areas={}, turns=[])
    for f in store.rows("SELECT * FROM commit_files"):
        c = index.get(f["sha"])
        if not c:
            continue
        p = PROJECTS[c["project"]]
        gen, a = bool(p.generated.search(f["file"])), p.area_of(f["file"])
        c["files"].append({"file": f["file"], "added": f["added"], "removed": f["removed"], "area": a, "generated": gen})
        if not gen:  # 생성 파일은 줄 수에서 뺀다. 한 번에 11만 줄짜리 데이터가 사람 작업처럼 보이지 않게
            c["added"] += f["added"]; c["removed"] += f["removed"]
            c["areas"][a] = c["areas"].get(a, 0) + f["added"] + f["removed"]
    for c in commits:
        for f in c["files"]:
            times, items = touched[(c["project"], c["user"], f["file"])]
            times.append(c["ts"]); items.append(c)
    by_id = {t["id"]: t for t in turns}
    for e in edits:
        times, items = touched.get((e["project"], e["user"], e["file"]), ((), ()))
        i = bisect.bisect_left(times, e["ts"])
        if i < len(items) and times[i] - e["ts"] <= LINK_DAYS * 86400:
            e["commit"] = items[i]["sha"]
            t = by_id.get(e["turn"])
            while t and t["kind"] == "agent" and t["parent"]:
                t = by_id[t["parent"]]
            if t and e["commit"] not in t["commits"]:
                t["commits"].append(e["commit"]); items[i]["turns"].append(t["id"])
        e["file"] = veil(e["file"])
    for c in commits:
        for f in c["files"]:
            f["file"] = veil(f["file"])
    for t in turns:
        marks = sorted(t.pop("marks"))
        t["end"] = marks[-1]
        t["minutes"] = active_minutes(sorted({m // 60 for m in marks}))
        t["areas"] = collections.Counter()
        for e in t["edits"]:
            t["areas"][e["area"]] += e["added"] + e["removed"]
    acts = collections.defaultdict(lambda: collections.defaultdict(list))
    for a in store.rows("SELECT user,project,minute FROM acts ORDER BY minute"):
        if a["project"] in see:
            acts[a["user"]][a["project"]].append(a["minute"])
    seen = {r["user"] for rows in (turns, usage, edits, commits) for r in rows} | set(acts)
    return {"rev": rev, "see": see, "seen": seen, "given": given, "veil": veil, "users": users, "turns": turns, "by_id": by_id, "usage": usage, "edits": edits, "commits": commits, "index": index, "acts": acts}


# ---- 화면에 줄 값
def since(q):
    days = q.get("days", "30")
    if days == "all":
        return 0
    return day_start(day_of(time.time())) - 86400 * (max(1, min(int(days), 3650)) - 1)


def pick(q, row, areas=()):
    return (not q.get("project") or row["project"] == q["project"]) and (not q.get("user") or str(row["user"]) == q["user"]) and (not q.get("area") or q["area"] in areas)


def light_turn(t):
    team = [t, *t["agents"]]
    files = {e["file"] for x in team for e in x["edits"]}
    areas = sum((x["areas"] for x in team), collections.Counter())
    models = collections.Counter()
    for x in team:
        models.update(x["models"])
    return {"id": t["id"], "project": t["project"], "user": t["user"], "ts": t["ts"], "end": t["end"], "minutes": t["minutes"], "text": t["text"][:280], "source": t["source"], "branch": t["branch"],
            "tout": sum(x["tout"] for x in team), "tin": sum(x["tin"] + x["cw"] for x in team), "cr": sum(x["cr"] for x in team),
            "models": [m for m, _ in models.most_common(4)], "agents": len(t["agents"]), "files": len(files),
            "added": sum(e["added"] for x in team for e in x["edits"]), "removed": sum(e["removed"] for x in team for e in x["edits"]),
            "areas": [a for a, _ in areas.most_common(3)], "commits": t["commits"]}


def light_commit(c):
    return {k: c[k] for k in ("sha", "project", "author", "user", "ts", "subject", "original", "ref", "added", "removed", "turns")} | {
        "files": len(c["files"]), "areas": sorted(c["areas"], key=c["areas"].get, reverse=True)[:3], "generated": sum(f["generated"] for f in c["files"])}


def user_minutes(snap, uid, project=None):
    """한 사람이 기록을 남긴 분. 같은 시각에 두 프로젝트를 해도 한 번만 센다."""
    acts = snap["acts"].get(uid, {})
    return acts.get(project, []) if project else sorted(set().union(*acts.values())) if acts else []


def is_live(minutes, now):
    return bool(minutes) and now - minutes[-1] * 60 - 59 < LIVE_SEC


def board(snap, q):
    start, only, now = since(q), q.get("project"), time.time()
    today = day_start(day_of(now))
    blank = lambda: {"minutes": 0, "prompts": 0, "tout": 0, "tin": 0, "cr": 0, "commits": 0, "added": 0, "removed": 0}
    people = collections.defaultdict(blank)
    projects = {p.id: {"id": p.id, "name": p.name, "color": p.color, "repo": p.repo, "sync": p.sync, "last": 0, **blank(),
                       "areas": {i: {"id": i, "name": name, "by": collections.defaultdict(lambda: {"lines": 0, "commits": 0, "edits": 0})} for i, name, _ in p.areas}} for p in PROJECTS.values() if p.id in snap["see"]}
    daily = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(lambda: {"minutes": 0, "prompts": 0, "tout": 0, "commits": 0})))

    def add(row, **values):
        """한 건을 프로젝트 합계와 사람 합계, 날짜별 칸에 더한다. 프로젝트를 골랐으면 사람과 날짜는 그 프로젝트만."""
        mine = not only or row["project"] == only
        cells = [daily[day_of(row["ts"])][row["user"]][k] for k in ("all", row["project"])] if mine else []
        for target in (projects[row["project"]], *([people[row["user"]]] if mine else ()), *cells):
            for k, v in values.items():
                if k in target:
                    target[k] += v

    clock = {}
    for u in snap["users"]:
        uid = u["id"]
        for pid, minutes in snap["acts"].get(uid, {}).items():
            projects[pid]["last"] = max(projects[pid]["last"], minutes[-1] * 60)
            for d, m in minutes_by_day(minutes[bisect.bisect_left(minutes, start // 60):]).items():
                projects[pid]["minutes"] += m
                if not only or pid == only:
                    daily[d][uid][pid]["minutes"] = m
        days = minutes_by_day(user_minutes(snap, uid, only))
        for d, m in days.items():
            if day_start(d) >= start:
                daily[d][uid]["all"]["minutes"] = m
                people[uid]["minutes"] += m
        clock[uid] = {k: sum(m for d, m in days.items() if day_start(d) > today - 86400 * n) for k, n in (("today", 1), ("d7", 7), ("d30", 30), ("all", 10**5))}
    for t in snap["turns"]:
        if t["ts"] >= start and t["kind"] == "human":
            add(t, prompts=1)
    models = collections.defaultdict(lambda: {"calls": 0, "tin": 0, "tout": 0, "cr": 0, "by": collections.Counter()})
    for u in snap["usage"]:
        if u["ts"] >= start:
            add(u, tout=u["tout"], tin=u["tin"] + u["cw"], cr=u["cr"])
            if not only or u["project"] == only:
                m = models[u["model"]]
                m["calls"] += 1; m["tin"] += u["tin"] + u["cw"]; m["tout"] += u["tout"]; m["cr"] += u["cr"]; m["by"][u["user"]] += u["tout"]
    unmapped, last_commit = collections.Counter(), collections.Counter()
    for c in snap["commits"]:
        projects[c["project"]]["last"] = max(projects[c["project"]]["last"], c["ts"])
        if c["user"] is None:
            unmapped[c["author"]] += 1
        if not only or c["project"] == only:
            last_commit[c["user"]] = c["ts"]
        if c["ts"] < start:
            continue
        add(c, commits=1, added=c["added"], removed=c["removed"])
        for a, lines in c["areas"].items():
            by = projects[c["project"]]["areas"][a]["by"][c["user"]]
            by["lines"] += lines; by["commits"] += 1
    for e in snap["edits"]:
        if e["ts"] >= start:
            projects[e["project"]]["areas"][e["area"]]["by"][e["user"]]["edits"] += 1
    users = []
    for u in snap["users"]:
        minutes = user_minutes(snap, u["id"], only)
        live = is_live(minutes, now)
        cur = next((t for t in reversed(snap["turns"]) if t["user"] == u["id"] and t["kind"] == "human" and (not only or t["project"] == only)), None) if live else None
        # 대화를 여러 개 켜 두고 일하므로, 다른 대화가 고친 파일을 이 프롬프트의 것으로 보이지 않는다
        edit = max((e for t in [cur, *cur["agents"]] for e in t["edits"]), key=lambda e: e["ts"], default=None) if cur else None
        users.append({**u, **people[u["id"]], "time": clock[u["id"]], "recorded": bool(minutes), "last": max(minutes[-1] * 60 if minutes else 0, last_commit[u["id"]]), "live": live,
                      "now": cur and {**light_turn(cur), "file": edit and edit["file"]}})
    first = min((ms[0] * 60 for by in snap["acts"].values() for ms in by.values()), default=0)
    return {"rev": snap["rev"], "users": users, "projects": [{**p, "areas": list(p["areas"].values())} for p in projects.values()], "daily": daily, "start": start, "recordStart": first,
            "models": sorted(({"name": k, **v} for k, v in models.items()), key=lambda m: -m["tout"]), "unmapped": unmapped, "gap": GAP_MIN}


def timeline(snap, q):
    """누가 몇 시부터 몇 시까지 무엇을 고쳤나. day를 마지막 날로 하는 1일 또는 7일."""
    day, days, now = q.get("day") or day_of(time.time()), 7 if q.get("days") == "7" else 1, time.time()
    end = day_start(day) + 86400
    start = end - 86400 * days
    rows = {k: collections.defaultdict(list) for k in ("turns", "usage", "edits", "commits")}
    for k, by in rows.items():
        for r in snap[k]:
            if start <= r["ts"] < end and pick({**q, "area": None}, r):
                by[(r["user"], r["project"])].append(r)
    segments = []
    for uid, by in snap["acts"].items():
        for pid, minutes in by.items():
            if not pick({**q, "area": None}, {"user": uid, "project": pid}):
                continue
            inside = minutes[bisect.bisect_left(minutes, start // 60):bisect.bisect_left(minutes, end // 60)]
            per_day = collections.defaultdict(list)
            for m in inside:
                per_day[day_of(m * 60)].append(m)
            for a, b in (s for ms in per_day.values() for s in stretches(ms)):
                lo, hi = a * 60, b * 60 + 60
                part = {k: [r for r in rows[k][(uid, pid)] if lo <= r["ts"] < hi] for k in rows}
                files, areas = {}, collections.Counter()
                for e in part["edits"]:
                    f = files.setdefault(e["file"], {"file": e["file"], "added": 0, "removed": 0, "n": 0})
                    f["added"] += e["added"]; f["removed"] += e["removed"]; f["n"] += 1
                    areas[e["area"]] += e["added"] + e["removed"]
                segments.append({"user": uid, "project": pid, "start": lo, "end": hi, "minutes": b - a + 1, "areas": [x for x, _ in areas.most_common()],
                                 "files": sorted(files.values(), key=lambda f: -f["added"] - f["removed"])[:6], "fileCount": len(files),
                                 "added": sum(f["added"] for f in files.values()), "removed": sum(f["removed"] for f in files.values()),
                                 "prompts": [{"id": t["id"], "ts": t["ts"], "text": t["text"][:160]} for t in part["turns"] if t["kind"] == "human"],
                                 "agents": sum(t["kind"] == "agent" for t in part["turns"]), "tout": sum(u["tout"] for u in part["usage"]),
                                 "commits": [c["sha"] for c in part["commits"]], "live": now - hi < LIVE_SEC})
    commits = [{k: c[k] for k in ("sha", "user", "project", "ts", "subject")} for cs in rows["commits"].values() for c in cs]
    return {"day": day, "days": days, "segments": sorted(segments, key=lambda s: s["start"]), "commits": sorted(commits, key=lambda c: c["ts"])}


def turn_list(snap, q):
    start, text, out = since(q), q.get("q", "").lower(), []
    for t in reversed(snap["turns"]):
        if t["ts"] < start or t["kind"] != "human":
            continue
        areas = set(t["areas"]) | {a for x in t["agents"] for a in x["areas"]}
        if pick(q, t, areas) and (not text or text in t["text"].lower() or any(text in e["file"].lower() for e in t["edits"])):
            out.append(light_turn(t))
    return {"total": len(out), "items": out[:300]}


def commit_list(snap, q):
    start, text = since(q), q.get("q", "").lower()
    out = [light_commit(c) for c in reversed(snap["commits"]) if c["ts"] >= start and pick(q, c, c["areas"])
           and (not text or text in f"{c['subject']}\n{c['original']}".lower() or c["sha"].startswith(text) or any(text in f["file"].lower() for f in c["files"]))]
    return {"total": len(out), "items": out[:300]}


def file_list(snap, q):
    start = since(q)
    files = collections.defaultdict(lambda: {"by": collections.Counter(), "commits": 0, "edits": 0, "last": 0})
    for c in snap["commits"]:
        if c["ts"] >= start and pick({**q, "area": None}, c):
            for f in c["files"]:
                if not f["generated"] and (not q.get("area") or f["area"] == q["area"]):
                    x = files[(c["project"], f["file"], f["area"])]; x["by"][c["user"]] += f["added"] + f["removed"]; x["commits"] += 1; x["last"] = max(x["last"], c["ts"])
    for e in snap["edits"]:
        if e["ts"] >= start and pick(q, e, [e["area"]]):
            x = files[(e["project"], e["file"], e["area"])]; x["edits"] += 1; x["last"] = max(x["last"], e["ts"])
    rows = [{"project": p, "file": f, "area": a, **v} for (p, f, a), v in files.items()]
    return {"total": len(rows), "items": sorted(rows, key=lambda r: (-sum(r["by"].values()), -r["edits"]))[:200]}


def turn_detail(store, snap, tid):
    t = snap["by_id"].get(tid)
    if not t:
        return None
    team = [t, *t["agents"]]
    ids = [e["id"] for x in team for e in x["edits"]]
    patches = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        patches.update({r["id"]: r["patch"] for r in store.rows(f"SELECT id,patch FROM edits WHERE id IN ({','.join('?' * len(part))})", part)})
    models = collections.Counter()
    for x in team:
        models.update(x["models"])
    return {**light_turn(t), "text": t["text"], "modelTokens": models,
            "edits": [{**{k: e[k] for k in ("id", "project", "ts", "file", "added", "removed", "area", "commit")}, "patch": snap["veil"](patches.get(e["id"], ""))} for x in team for e in x["edits"]],
            "team": [{"ts": a["ts"], "models": list(a["models"]), "tout": a["tout"], "minutes": a["minutes"], "text": a["text"][:160]} for a in t["agents"]],
            "commitRows": [light_commit(snap["index"][s]) for s in t["commits"]]}


def commit_detail(snap, sha):
    c = snap["index"].get(sha)
    return c and {**light_commit(c), "fileRows": sorted(c["files"], key=lambda f: (f["generated"], -f["added"] - f["removed"])),
                  "turnRows": [light_turn(snap["by_id"][t]) for t in c["turns"]]}


def feed(snap, q):
    """지금 화면에 흐르는 최근 기록 60건."""
    recent = lambda rows, n: [r for r in rows if pick(q, r)][-n:]
    base = lambda k, r: {"k": k, "project": r["project"], "ts": r["ts"], "user": r["user"]}
    rows = [{**base("prompt", t), "text": t["text"][:160], "id": t["id"]} for t in recent(snap["turns"], 120) if t["kind"] == "human"]
    rows += [{**base("agent", t), "text": ", ".join(t["models"]) or t["source"], "id": t["parent"]} for t in recent(snap["turns"], 60) if t["kind"] == "agent"]
    files = {}
    for e in recent(snap["edits"], 600):  # 한 프롬프트에서 같은 파일을 여러 번 고친 것은 한 줄로 묶는다
        r = files.setdefault((e["turn"], e["project"], e["file"]), {**base("edit", e), "text": e["file"], "added": 0, "removed": 0, "n": 0, "id": e["turn"]})
        r.update(ts=e["ts"], added=r["added"] + e["added"], removed=r["removed"] + e["removed"], n=r["n"] + 1)
    rows += files.values()
    rows += [{**base("commit", c), "text": c["subject"], "id": c["sha"]} for c in recent(snap["commits"], 30)]
    return sorted(rows, key=lambda r: -r["ts"])[:60]


# ---- GitHub
def git(repo, *args, timeout=60):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    p = subprocess.run(["git", "-c", "core.quotepath=false", *(["-C", str(repo)] if repo else []), *args], capture_output=True, timeout=timeout, env=env)
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf8", "replace").strip()[-200:])
    return p.stdout.decode("utf8", "replace")


def bare_repo(data, project):
    return Path(data) / "repos" / f"{project.id}.git"


def sync_github(store, project, data, fetch=True):
    bare = bare_repo(data, project)
    if not bare.exists():  # 이 PC에 저장소가 있으면 거기서 복사해 시간을 줄이고, 주소만 GitHub로 바꾼다
        tmp = bare.with_suffix(".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.parent.mkdir(parents=True, exist_ok=True)
        git(None, "clone", "--bare", "--quiet", project.local or project.repo, str(tmp), timeout=1800)
        git(tmp, "config", "remote.origin.url", project.repo)
        git(tmp, "config", "remote.origin.fetch", "+refs/heads/*:refs/heads/*")
        tmp.rename(bare)
    error = ""
    if fetch:
        try:
            git(bare, "fetch", "--prune", "--quiet", "origin", timeout=600)
            if not project.sync["branch"]:
                head = re.match(r"ref: refs/heads/(\S+)", git(bare, "ls-remote", "--symref", "origin", "HEAD"))
                if head:
                    git(bare, "symbolic-ref", "HEAD", f"refs/heads/{head[1]}")
        except (RuntimeError, subprocess.TimeoutExpired) as e:  # 받지 못해도 이미 받은 커밋은 보여 준다
            error = f"GitHub에서 받지 못함: {e}"[:300]
    known = {r["sha"] for r in store.rows("SELECT sha FROM commits")}
    log = git(bare, "log", "--all", "--source", "--numstat", "--no-renames", "--format=%x1e%H%x1f%an%x1f%at%x1f%S%x1f%s", timeout=300)
    with store.lock, store.db:
        for block in log.split("\x1e")[1:]:
            head, *stats = block.strip("\n").split("\n")
            sha, author, ts, ref, subject = head.split("\x1f", 4)
            if sha in known:
                continue
            store.revs[project.id] += 1
            store.db.execute("INSERT OR IGNORE INTO commits VALUES(?,?,?,?,?,?)", (sha, project.id, author, int(ts), subject, ref.removeprefix("refs/heads/")))
            for line in stats:
                m = re.match(r"(\d+|-)\t(\d+|-)\t(.+)", line)
                if m:
                    store.db.execute("INSERT OR IGNORE INTO commit_files VALUES(?,?,?,?)", (sha, m[3], int(m[1]) if m[1] != "-" else 0, int(m[2]) if m[2] != "-" else 0))
    project.sync.update(at=project.sync["at"] if error else int(time.time()), error=error, branch=git(bare, "symbolic-ref", "--short", "HEAD").strip())


def seed_users(store):
    """처음 켤 때 커밋 작성자로 사용자를 만든다. 같은 사람의 다른 이름은 관리 화면에서 묶는다."""
    if store.rows("SELECT 1 FROM users LIMIT 1"):
        return
    names = [r["author"] for r in store.rows("SELECT author, count(*) n FROM commits GROUP BY author ORDER BY n DESC")]
    owners = {p.key.split("/")[1] for p in PROJECTS.values() if p.key.count("/") >= 2}
    initials = lambda n: "".join(w[0] for w in re.split(r"[\s-]+", n) if w).lower()
    aliases = {n: next((m for m in names if m != n and initials(m) == n.split("-")[0].lower()), None) for n in names if n.lower() in owners}  # LSB-afk → Lee seung bo
    for n in names:
        if not aliases.get(n):
            names = [n, *(a for a, real in aliases.items() if real == n)]
            store.add_user(n, names, role=first_role(names))


def loop(name, every, fn):
    def run():
        while True:
            try:
                fn()
            except Exception as e:  # 기록 수집이 실패해도 화면은 계속 열려 있어야 한다
                print(time.strftime("%H:%M:%S"), name, "실패:", e, flush=True)
            time.sleep(every)
    threading.Thread(target=run, daemon=True, name=name).start()


# ---- HTTP
class Limiter:
    """같은 이름이나 같은 주소로 TRY_SEC 안에 TRIES번 틀리면 잠시 막는다. 한꺼번에 보내도 넘지 못하게, 비밀번호를 맞춰 보기 전에 먼저 센다."""
    def __init__(self):
        self.log, self.lock = collections.defaultdict(list), threading.Lock()

    def take(self, *keys):
        with self.lock:
            since = time.time() - TRY_SEC
            self.log = collections.defaultdict(list, {k: kept for k, v in self.log.items() if (kept := [t for t in v if t > since])})
            if any(len(self.log.get(k, ())) >= TRIES for k in keys):
                return False
            for k in keys:
                self.log[k].append(time.time())
            return True

    def undo(self, *keys):
        with self.lock:
            for k in keys:
                if self.log.get(k):
                    self.log[k].pop()


class Server(ThreadingHTTPServer):
    """한꺼번에 200개까지만 받고, 60초 넘게 요청을 다 보내지 않는 연결은 끊는다."""
    daemon_threads, request_queue_size = True, 128

    def __init__(self, *a):
        super().__init__(*a)
        self.slots, self.began = threading.BoundedSemaphore(200), {}

    def service_actions(self):  # serve_forever가 0.5초마다 부른다
        for request, at in list(self.began.items()):
            if time.time() - at > 60:
                try:
                    request.shutdown(socket.SHUT_RD)
                except OSError:
                    pass

    def process_request(self, request, address):
        if self.slots.acquire(blocking=False):
            super().process_request(request, address)
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, address):
        self.began[request] = time.time()
        try:
            super().process_request_thread(request, address)
        finally:
            self.began.pop(request, None)
            self.slots.release()


class Denied(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


class Handler(BaseHTTPRequestHandler):
    store, data, web, hosts, local_id, limit = None, "", HERE, set(), None, Limiter()
    owner_id = None  # 이 PC에서 모은 기록의 주인. 로그인을 받게 켜도(--login) 그대로다
    timeout = 20

    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json", extra=()):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype + "; charset=utf-8"), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                     ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; font-src https://cdn.jsdelivr.net; frame-ancestors 'none'"), *extra):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    # ---- 누구인가
    def direct(self):
        """이 PC의 브라우저에서 바로 연 것인가. 터널이나 프록시를 거친 요청도 127.0.0.1에서 온 것처럼 보이므로 주소와 거쳐 온 흔적을 함께 본다."""
        passed = any(k.lower().startswith(("x-forwarded", "x-real-ip", "forwarded", "via", "cf-", "tailscale-", "true-client-ip")) for k in self.headers.keys())
        return self.local_id is not None and self.client_address[0] in ("127.0.0.1", "::1") and self.headers.get("Host", "") in self.hosts and not passed

    def who(self):
        token = re.search(r"(?:^|;\s*)devboard=([\w-]+)", self.headers.get("Cookie", ""))
        user = self.store.user_by_login(token[1]) if token else None
        self.local = not user and self.direct()
        return user or (self.store.user(self.local_id) if self.local else None)

    def me(self, user, local=False):
        see = allowed(user)
        return {"id": user["id"], "name": user["name"], "role": user["role"], "projects": [p for p in PROJECTS if p in see], "pending": not see, "has_key": bool(user["key_hash"]), "local": local}

    def ip(self):
        # 마지막 값은 바로 앞의 프록시가 붙인 것이라 보낸 사람이 꾸밀 수 없다
        return self.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or self.headers.get("Cf-Connecting-Ip") or self.client_address[0]

    def cookie(self, token):
        https = self.headers.get("X-Forwarded-Proto") == "https" or "https" in self.headers.get("Cf-Visitor", "")
        return "Set-Cookie", f"devboard={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={LOGIN_DAYS * 86400 if token else 0}" + ("; Secure" if https else "")

    def enter(self, uid):
        self.reply(200, self.me(self.store.user(uid)), extra=[self.cookie(self.store.open_login(uid))])

    # ---- 읽기
    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        path = u.path
        if path == "/collect.py":  # 팀원이 받아 가는 파일. 비밀이 없다
            return self.reply(200, (HERE / "collect.py").read_bytes(), "text/x-python")
        if path in STATIC:  # 로그인 화면을 그리는 데 필요하다. 기록은 들어 있지 않다
            name, ctype = STATIC[path]
            file = self.web / name
            return self.reply(200, file.read_bytes(), ctype) if file.is_file() else self.reply(404, {"error": "없는 파일"})
        user = self.who()
        if not user:
            return self.reply(401, {"error": "로그인이 필요합니다"})
        try:
            if path == "/api/me":
                return self.reply(200, self.me(user, self.local))
            if path == "/api/users":
                return self.reply(200, self.user_list()) if user["role"] == "admin" else self.reply(403, {"error": "관리자만 볼 수 있습니다"})
            snap = self.store.snap(user)
            if path == "/api/pulse":
                mine = [PROJECTS[p] for p in snap["see"]]
                return self.reply(200, {"rev": snap["rev"], "sync": max((p.sync["at"] for p in mine), default=0), "error": " / ".join(f"{p.name}: {p.sync['error']}" for p in mine if p.sync["error"]),
                                        "live": [u["id"] for u in snap["users"] if is_live(user_minutes(snap, u["id"]), time.time())]})
            fn = {"/api/board": board, "/api/timeline": timeline, "/api/turns": turn_list, "/api/commits": commit_list, "/api/files": file_list, "/api/feed": feed}.get(path)
            if fn:
                return self.reply(200, fn(snap, q))
            if path == "/api/turn":
                found = turn_detail(self.store, snap, q.get("id", ""))
            elif path == "/api/commit":
                found = commit_detail(snap, q.get("sha", ""))
            elif path == "/api/diff" and q.get("sha") in snap["index"] and q.get("file") in {f["file"] for f in snap["index"][q["sha"]]["files"]}:
                text = git(bare_repo(self.data, PROJECTS[snap["index"][q["sha"]]["project"]]), "show", "--format=", "--no-renames", q["sha"], "--", q["file"])
                found = {"patch": snap["veil"](text[text.find("@@"):][:120000]) if "@@" in text else "", "cut": len(text) > 120000}
            else:
                found = None
            return self.reply(200, found) if found else self.reply(404, {"error": "없는 기록"})
        except ValueError:
            return self.reply(400, {"error": "잘못된 조건"})
        except (RuntimeError, subprocess.TimeoutExpired):
            return self.reply(503, {"error": "커밋 내용을 아직 읽을 수 없습니다"})

    do_HEAD = do_GET

    def user_list(self):
        snap, asked = self.store.snap(), collections.Counter()
        asked.update(t["user"] for t in snap["turns"] if t["kind"] == "human")
        rows = [{**{k: u[k] for k in ("id", "name", "color", "claim", "role", "created")}, "git_names": json.loads(u["git_names"]), "projects": json.loads(u["projects"]), "active": bool(u["active"]),
                 "pending": bool(u["active"]) and not allowed(u), "has_key": bool(u["key_hash"]), "has_password": bool(u["pw"]),
                 "prompts": asked[u["id"]], "minutes": sum(minutes_by_day(user_minutes(snap, u["id"])).values()), "owner": u["id"] == self.owner_id} for u in self.store.rows("SELECT * FROM users ORDER BY id")]
        return {"items": rows, "projects": [{"id": p.id, "name": p.name} for p in PROJECTS.values()]}

    # ---- 쓰기
    def do_POST(self):
        if (self.headers.get("Content-Type") or "").split(";")[0] != "application/json":  # 다른 사이트의 화면에서 몰래 보내는 요청도 여기서 막힌다
            return self.reply(415, {"error": "JSON만 받습니다"})
        ingest = self.path == "/api/ingest"
        size = self.headers.get("Content-Length") or ""
        if not size.isdigit() or not 0 < int(size) <= (12_000_000 if ingest else 20_000):
            return self.reply(413, {"error": "너무 큰 요청"})
        sender = self.store.user_by_key(self.headers.get("Authorization", "").removeprefix("Bearer ").strip()) if ingest else None
        if ingest and not sender:
            return self.reply(401, {"error": "키가 맞지 않습니다"})
        try:
            body = json.loads(self.rfile.read(int(size)))
            if ingest:
                return self.reply(200, {"ok": True, "skipped": self.store.ingest(sender["id"], body["events"][:2000])})
            fn = {"/api/login": self.login, "/api/signup": self.signup, "/api/invite/accept": self.accept}.get(self.path)
            if fn:
                return fn(body)
            me = self.who()
            if not me:
                raise Denied(401, "로그인이 필요합니다")
            if self.path == "/api/logout":
                token = re.search(r"(?:^|;\s*)devboard=([\w-]+)", self.headers.get("Cookie", ""))
                self.store.close_login(token[1] if token else "")
                return self.reply(200, {"ok": True}, extra=[self.cookie("")])
            if self.path == "/api/users":
                return self.save_user(me, body)
            if self.path == "/api/invite":
                if me["role"] != "admin":
                    raise Denied(403, "관리자만 할 수 있습니다")
                return self.reply(200, self.store.invite(int(body["id"])))
        except Denied as e:
            return self.reply(e.code, {"error": str(e)})
        except PermissionError as e:
            return self.reply(403, {"error": str(e)})
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as e:
            return self.reply(400, {"error": f"잘못된 입력: {e}"})
        self.reply(404, {"error": "없는 주소"})

    def login(self, b):
        name = unicodedata.normalize("NFKC", str(b["name"])).strip()[:40]
        keys = ("이름", name.casefold()), ("주소", self.ip())
        if not self.limit.take(*keys):
            raise Denied(429, "여러 번 틀렸습니다. 15분 뒤에 다시 해 주세요")
        user = self.store.login(name, str(b["password"])[:200])
        if not user:
            raise Denied(401, "이름이나 비밀번호가 맞지 않습니다")
        self.limit.undo(*keys)
        self.enter(user["id"])

    def signup(self, b):
        """누구나 신청할 수 있지만, 관리자가 프로젝트를 주기 전에는 아무것도 보이지 않는다."""
        full = Denied(429, "신청이 너무 많습니다. 나중에 다시 하거나 관리자에게 초대 링크를 받으세요")
        if not self.limit.take(("가입", self.ip())):
            raise full
        name, pw = clean_name(b), new_password(b["password"])
        with self.store.lock:
            if sum(u["pw"] is not None and not allowed(u) for u in self.store.rows("SELECT * FROM users WHERE active=1")) >= 30:
                raise full
            if self.store.name_taken(name):
                raise ValueError("쓸 수 없는 이름입니다. 이미 등록되어 있다면 관리자에게 초대 링크를 받으세요")
            # 적어 낸 GitHub 이름은 관리자가 확인한 뒤에 연결한다. 남의 커밋을 자기 것으로 만들 수 없게
            uid = self.store.add_user(name, [], claim=str(b.get("git_name") or "").strip()[:80], pw=pw)
        self.enter(uid)

    def accept(self, b):
        key = ("초대", self.ip())
        if not self.limit.take(key):
            raise Denied(429, "여러 번 틀렸습니다. 15분 뒤에 다시 해 주세요")
        uid = self.store.accept(str(b["token"]), b["password"])
        self.limit.undo(key)
        self.enter(uid)

    def save_user(self, me, b):
        with self.store.lock:  # 두 관리자가 동시에 서로를 내려 관리자가 없어지지 않게, 확인과 저장을 한 번에 한다
            out = self._save_user(self.store.user(me["id"]), b)
        self.reply(200, out)

    def _save_user(self, me, b):
        if not me:  # 확인하는 사이에 접속이 막힌 사람
            raise Denied(401, "로그인이 필요합니다")
        uid, admin = int(b["id"]) if b.get("id") else None, me["role"] == "admin"
        if b.get("action") == "key":  # 자기 키는 권한을 받은 뒤 스스로 만들 수 있다
            if not (admin or (uid == me["id"] and allowed(me))):
                raise Denied(403, "관리자만 할 수 있습니다")
            if not self.store.user(uid):
                raise ValueError("없는 사용자")
            return {"key": self.store.new_key(uid)}
        if not admin:
            raise Denied(403, "관리자만 할 수 있습니다")
        everyone = {u["id"]: u for u in self.store.rows("SELECT * FROM users")}
        if b.get("action") == "delete":  # 지우는 사람은 관리자로 남으므로 관리자가 없어지는 일은 없다
            if uid not in everyone:
                raise ValueError("없는 사용자")
            if uid == me["id"]:
                raise ValueError("자기 자신은 지울 수 없습니다")
            if uid == self.owner_id:
                raise ValueError("이 PC의 기록을 모으는 사람이라 지울 수 없습니다. 지워도 곧 다시 쌓입니다")
            gone = next(u for u in self.user_list()["items"] if u["id"] == uid)
            try:
                self.store.delete_user(uid)
            except sqlite3.Error as e:
                raise Denied(500, f"백업을 만들지 못해 지우지 않았습니다. 서버의 남은 공간을 확인해 주세요 ({e})")
            return {"ok": True, "prompts": gone["prompts"], "minutes": gone["minutes"], "backup_days": BACKUP_DAYS}
        old = everyone[uid] if uid else {"role": "member", "projects": "[]", "active": 1, "git_names": "[]", "claim": ""}
        name = clean_name(b, old.get("name"))
        names = list(dict.fromkeys(str(g).strip()[:80] for g in b.get("git_names", json.loads(old["git_names"])) if str(g).strip()))
        role, projects, active = b.get("role", old["role"]), b.get("projects", json.loads(old["projects"])), 1 if b.get("active", old["active"]) else 0
        if role not in ("admin", "member") or not isinstance(projects, list) or not set(projects) <= set(PROJECTS):
            raise ValueError("없는 역할이나 프로젝트")
        if self.store.name_taken(name, uid):
            raise ValueError("이미 있는 이름입니다")
        clash = [f"{g}({u['name']})" for u in everyone.values() if u["id"] != uid for g in json.loads(u["git_names"]) if g in names]
        if clash:
            raise ValueError("이미 다른 사람에게 연결된 커밋 이름: " + ", ".join(clash))
        if uid and old["role"] == "admin" and (role != "admin" or not active) and not any(u["role"] == "admin" and u["active"] and u["id"] != uid for u in everyone.values()):
            raise ValueError("관리자가 한 명은 있어야 합니다")
        uid = uid or self.store.add_user(name, names)
        self.store.write("UPDATE users SET name=?, git_names=?, active=?, role=?, projects=?, claim=? WHERE id=?",
                         (name, json.dumps(names, ensure_ascii=False), active, role, json.dumps([p for p in PROJECTS if p in projects]), "" if old["claim"] in names else old["claim"], uid))
        if not active:  # 나중에 다시 켜도 예전 로그인, 초대, 키는 살아나지 않는다
            self.store.write("UPDATE users SET key_hash=NULL, invite=NULL WHERE id=?", (uid,))
            self.store.write("DELETE FROM logins WHERE user=?", (uid,))
        return {"id": uid}


def clean_name(b, old=None):
    name = unicodedata.normalize("NFKC", str(b.get("name") or "")).strip()[:40]
    if name != old and not re.fullmatch(r"[0-9A-Za-zÀ-ɏ가-힣 ._()'-]+", name):  # 보이지 않는 글자로 남의 이름과 똑같아 보이게 만들지 못하게
        raise ValueError("이름에는 한글, 영문, 숫자, 빈칸과 . _ - ( ) ' 만 쓸 수 있습니다")
    return name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--web", default=str(HERE), help="화면 파일이 있는 폴더")
    ap.add_argument("--no-fetch", action="store_true", help="GitHub에서 새로 받지 않음")
    ap.add_argument("--no-local", action="store_true", help="이 PC의 대화를 읽지 않고, 이 PC에서 열어도 로그인을 받음. 클라우드에 올릴 때 쓴다")
    ap.add_argument("--login", action="store_true", help="이 PC에서 열어도 로그인을 받음. PC를 함께 쓸 때 쓴다")
    a = ap.parse_args()
    os.umask(0o077)  # 기록은 이 서버를 켠 사람만 읽을 수 있게 만든다
    store = Store(Path(a.data) / "devboard.db")
    store.drop_old_backups()
    roots = [] if a.no_local else [r for p in PROJECTS.values() for r in p.roots if Path(r).is_dir()]
    local = collect.Collector(roots, state_path=Path(a.data) / "state.json") if roots else None
    for r in local.roots if local else ():
        next(p for p in PROJECTS.values() if p.key == r["key"]).local = r["repo"]
    ready = [p for p in PROJECTS.values() if p.local or bare_repo(a.data, p).exists()]
    for p in ready[:1] or list(PROJECTS.values())[:1]:  # 처음 켤 때 사용자를 만들려면 커밋이 하나는 있어야 한다. 나머지는 뒤에서 받는다
        try:
            sync_github(store, p, a.data, fetch=False)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            p.sync["error"] = str(e)[:300]
    seed_users(store)
    if local:
        me = git(local.roots[0]["repo"], "config", "user.name").strip()
        mine = next((u["id"] for u in store.rows("SELECT id, git_names FROM users") if me in json.loads(u["git_names"])), None) or store.add_user(me, [me], role=first_role([me]))
        Handler.owner_id, Handler.local_id = mine, None if a.login else mine
        loop("이 PC 기록 수집", 2, lambda: local.run_once(lambda ev: store.ingest(mine, ev)))
    if Handler.local_id is None and not store.rows("SELECT 1 FROM users WHERE role='admin' AND active=1 AND pw IS NOT NULL"):  # 로그인할 수 있는 관리자가 없으면 여기서만 첫 초대를 보여 준다
        for u in store.rows("SELECT id, name FROM users WHERE role='admin' AND active=1"):
            print(f"관리자 {u['name']} 첫 로그인: 대시보드주소{store.invite(u['id'])['path']}", flush=True)

    def sync_all():
        for p in PROJECTS.values():
            try:
                sync_github(store, p, a.data, fetch=not a.no_fetch)
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                p.sync["error"] = str(e)[:300]
    loop("GitHub 동기화", 60, sync_all)
    Handler.store, Handler.data, Handler.web = store, a.data, Path(a.web)
    Handler.hosts = {f"127.0.0.1:{a.port}", f"localhost:{a.port}"}
    print(f"개발 기록: http://127.0.0.1:{a.port}/", flush=True)
    Server((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
