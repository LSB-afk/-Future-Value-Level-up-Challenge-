// 개발 통합 관리 화면. 서버가 준 글자는 모두 esc()를 거쳐 넣는다(팀원 PC에서 온 글도 들어오기 때문).
const $ = (s, el = document) => el.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const get = async (path, params = {}) => {
  const all = { project: scope(), ...params };
  const res = await fetch(`/api/${path}?${new URLSearchParams(Object.entries(all).filter(([, v]) => v))}`);
  const body = await res.json();
  if (!res.ok) throw Object.assign(new Error(body.error || "불러오기 실패"), { status: res.status });
  return body;
};
const post = async (path, body) => {
  const res = await fetch(`/api/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json();
  if (!res.ok) throw Object.assign(new Error(out.error || "저장 실패"), { status: res.status });
  return out;
};
const memory = (key, first) => { try { return localStorage.getItem(`devboard.${key}`) ?? first; } catch { return first; } };
const remember = (key, v) => { try { localStorage.setItem(`devboard.${key}`, v); } catch { /* 저장이 막힌 브라우저에서는 이번에만 쓴다 */ } };

// ---- 표시 형식
const int = (n) => Math.round(n || 0).toLocaleString("ko-KR");
const big = (n) => (n >= 1e8 ? `${(n / 1e8).toFixed(1)}억` : n >= 1e4 ? `${int(n / 1e4)}만` : int(n));
const hours = (m) => { const n = Math.round(m || 0); return n >= 60 ? `${int(Math.floor(n / 60))}시간${n % 60 ? ` ${n % 60}분` : ""}` : `${n}분`; };
const kst = (ts, opt) => new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", ...opt }).format(ts * 1000);
const clock = (ts) => kst(ts, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const dayName = (ts) => kst(ts, { month: "long", day: "numeric", weekday: "short" });
const isoDay = (ts) => new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(ts * 1000);
const dayStart = (iso) => Date.parse(`${iso}T00:00:00+09:00`) / 1000;
const moveDay = (iso, n) => isoDay(dayStart(iso) + n * 86400 + 60);
const nowTs = () => Date.now() / 1000;
const today = () => isoDay(nowTs());
const when = (ts) => (isoDay(ts) === today() ? `오늘 ${clock(ts)}` : `${dayName(ts)} ${clock(ts)}`);
const ago = (ts) => {
  if (!ts) return "기록 없음";
  const s = nowTs() - ts;
  return s < 90 ? "방금" : s < 3600 ? `${Math.round(s / 60)}분 전` : s < 86400 ? `${Math.round(s / 3600)}시간 전` : s < 86400 * 365 ? `${Math.round(s / 86400)}일 전` : kst(ts, { year: "numeric", month: "long", day: "numeric" });
};

const PERIODS = [["1", "오늘"], ["7", "최근 7일"], ["30", "최근 30일"], ["all", "전체 기간"]];
const CREED = ["다들 꿈이라던 일,", "결국 우리가 해낸다"]; // 첫 화면과 로그인 화면의 한마디
const METRICS = [["minutes", "개발 시간", hours], ["prompts", "프롬프트", (n) => `${int(n)}개`], ["tout", "AI 출력 토큰", big], ["commits", "커밋", (n) => `${int(n)}개`]];
const state = { project: memory("project", ""), days: memory("days", "7"), metric: "minutes", day: "", span: "1", picked: "", me: null, admin: null, board: null, scope: "", sig: "", seen: new Set(), stars: null, sky: [], detail: "" };
const scope = () => { const r = route(); return r.page === "project" ? r.id : state.project; }; // 프로젝트 화면에서는 그 프로젝트만 센다
const users = () => state.board.users.filter((u) => u.active);
const user = (id) => state.board.users.find((u) => u.id === Number(id)) || { name: "연결 안 된 작성자", time: {} };
const projects = () => state.board.projects;
const project = (id) => projects().find((p) => p.id === id) || { id, name: id, areas: [] };
const shownProjects = () => projects().filter((p) => !scope() || p.id === scope());
const color = (id) => project(id).color || "#626a87"; // 이름과 색은 서버가 권한에 맞게 준 것만 쓴다
const onColor = (hex) => { const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)); return r * 0.3 + g * 0.59 + b * 0.11 > 115 ? "#02021a" : "#ffffff"; };
const areaName = (pid, id) => project(pid).areas.find((a) => a.id === id)?.name || id;
const period = () => PERIODS.find(([k]) => k === state.days)[1];
const inks = (pid) => `--c:${color(pid)};--on:${onColor(color(pid))}`;
const paint = (pid) => `style="${inks(pid)}"`;
const proj = (pid) => `<span class="proj" ${paint(pid)}><span class="dot"></span>${esc(project(pid).name)}</span>`;
const lines = (a, d) => `<span class="plus">+${int(a)}</span> <span class="minus">−${int(d)}</span>`;
const file = (path) => { const at = path.replace(/^(\.\.\/)+/, ""), name = base(at), dir = at.slice(0, -name.length - 1); return `<b>${esc(name)}</b>${dir ? ` <small>${esc(dir)}</small>` : ""}`; }; // 파일 이름을 앞에, 폴더는 뒤에 흐리게
const base = (path) => path.split("/").pop();
const setHTML = (el, html) => { if (el && el._html !== html) { el.innerHTML = html; el._html = html; } };
const said = (text) => esc(String(text).replace(/❯\s*/g, "")); // 터미널에서 복사해 붙인 화살표는 뺀다
const lost = (t) => t.id.includes(":history:"); // Claude Code가 대화 파일을 지워 프롬프트와 시각만 남은 것
const section = (title, body, { side = "", cls = "" } = {}) => `<section class="card ${cls}"><div class="head"><h2>${title}</h2>${side}</div>${body}</section>`;
const empty = (text) => `<p class="empty">${text}</p>`;

function route() {
  const [path, query] = location.hash.replace(/^#/, "").split("?");
  const [, page = "", id] = (path || "/").split("/");
  return { page, id, q: Object.fromEntries(new URLSearchParams(query)) };
}
const link = (page, q = {}) => { const s = new URLSearchParams(Object.entries(q).filter(([, v]) => v)).toString(); return `#/${page}${s ? `?${s}` : ""}`; };

// ---- 작업 시간표
function minutesOf(list) { // 두 프로젝트를 동시에 한 시간은 한 번만 센다
  let end = 0;
  return [...list].sort((a, b) => a.start - b.start).reduce((n, s) => { const add = Math.max(0, s.end - Math.max(s.start, end)); end = Math.max(end, s.end); return n + add; }, 0) / 60;
}
const names = (s, n) => { const all = [...new Set(s.files.map((f) => base(f.file)))], cut = all.slice(0, n), rest = s.fileCount - cut.length; return cut.length ? `${cut.map(esc).join(", ")}${rest > 0 ? ` 외 ${rest}개` : ""}` : ""; };
const didText = (s) => (s.areas.length ? s.areas.slice(0, 2).map((a) => esc(areaName(s.project, a))).join(", ") : "질문·조사·문서");
const segKey = (s) => `${s.user}-${s.project}-${s.start}`;
function track(day, segs, commits, note) {
  const from = dayStart(day), pct = (ts) => (Math.min(86400, Math.max(0, ts - from)) / 864).toFixed(3);
  const rows = projects().map((p) => segs.filter((s) => s.project === p.id)).filter((r) => r.length).map((r) => r.sort((a, b) => a.start - b.start));
  const now = day === today() ? Number(pct(nowTs())) : -1, after = (s) => { const at = Number(pct(s.end)); return now > at && now - at < 4 ? now : at; }; // 방금 끝난 막대의 글자는 '지금' 선 뒤에서 시작한다
  const only = () => { // 막대 없이 커밋만 있는 줄: 마지막 커밋의 오른쪽과 첫 커밋의 왼쪽 중 넓은 쪽에 쓴다
    const [first, last] = [commits.reduce((a, b) => (b.ts < a.ts ? b : a)), commits.reduce((a, b) => (b.ts > a.ts ? b : a))], at = after({ end: last.ts }), right = (now > at ? now : 100) - at, left = Number(pct(first.ts));
    return `<span class="aside" style="${right >= left ? `left:calc(${at}% + 6px);max-width:calc(${right}% - 10px)` : `right:calc(${100 - left}% + 6px);max-width:calc(${left}% - 10px)`}"><b>커밋 ${commits.length}개</b> ${esc(last.subject)}</span>`;
  };
  let full = null; // 오른쪽 빈자리에 글자를 쓴 막대. 그 자리에 다음 막대의 글자가 겹치지 않게 한다
  const block = (s, i, row) => {
    const w = Math.max(s.end - s.start, 60) / 864, slim = w < 13, next = row[i + 1], prev = row[i - 1], label = `<b>${didText(s)}</b> ${names(s, 1)}`;
    // 막대가 좁으면 글자를 옆 빈자리에 쓴다: 오른쪽이 넓으면 오른쪽, 아니면 왼쪽
    const right = Math.min(next ? pct(next.start) : 100, now > after(s) ? now : 100) - after(s), left = prev && prev === full ? 0 : pct(s.start) - (prev ? pct(prev.end) : 0), room = slim && Math.max(right, left) > 15;
    if (room && right > 15) full = s;
    const aside = !room ? "" : right > 15 ? `<span class="aside" style="left:${after(s)}%;max-width:calc(${right}% - 4px)">${label}</span>` : `<span class="aside" style="right:${100 - pct(s.start)}%;max-width:${left}%">${label}</span>`;
    const tip = `<b>${clock(s.start)}–${clock(s.end)} · ${esc(project(s.project).name)}</b>${esc(user(s.user).name)}, 작업 ${hours(s.minutes)}<br>${didText(s)}${s.files.length ? `<br>${names(s, 3)}` : ""}`;
    return `${aside}<button class="block${slim ? " slim" : ""}" data-seg="${segKey(s)}" data-tip="${esc(tip)}" aria-label="${clock(s.start)}부터 ${clock(s.end)}까지 ${esc(project(s.project).name)} ${didText(s)}" aria-pressed="${state.picked === segKey(s)}" style="${inks(s.project)};left:${pct(s.start)}%;width:${w}%"><span>${didText(s)}</span><span>${names(s, 1) || hours(s.minutes)}</span></button>`;
  };
  const marks = commits.map((c) => `<a class="mark" href="${link("commits", { sha: c.sha })}" data-tip="${esc(`<b>${clock(c.ts)} 커밋 · ${esc(project(c.project).name)}</b>${esc(c.subject)}`)}" aria-label="${clock(c.ts)} 커밋 ${esc(c.subject)}" style="left:${pct(c.ts)}%"></a>`).join("");
  return `<div class="track${rows.length ? "" : " only"}">${rows.map((r) => `<div class="row">${r.map(block).join("")}</div>`).join("") || `<div class="row">${commits.length ? only() : `<span class="none"${now >= 0 && now < 25 ? ` style="left:calc(${now}% + 8px)"` : ""}>${note}</span>`}</div>`}${marks}${day === today() ? `<i class="line" style="left:${pct(nowTs())}%"></i>` : ""}</div>`;
}
const axis = (hasNow) => `<div class="axis"><div></div><div>${[0, 3, 6, 9, 12, 15, 18, 21, 24].filter((h) => !hasNow || Math.abs(h - (nowTs() - dayStart(today())) / 3600) > 1.7).map((h) => `<span${h === 24 ? ' class="end"' : ""} style="left:${h / 0.24}%">${h}시</span>`).join("")}${hasNow ? `<span class="at" style="left:${((nowTs() - dayStart(today())) / 864).toFixed(2)}%">지금 ${clock(nowTs())}</span>` : ""}</div></div>`;
const key = () => `<div class="key">${shownProjects().map((p) => `<span ${paint(p.id)}><span class="dot"></span>${esc(p.name)}</span>`).join("")}<span><span class="mark"></span>커밋</span><span class="muted">막대는 AI와 이어서 일한 시간. 15분 넘게 쉬면 끊김</span></div>`;
function sheet(tl, us) { // 하루: 사람마다 한 줄. 7일: 날짜와 사람마다 한 줄
  const days = Array.from({ length: Number(tl.days) }, (_, i) => moveDay(tl.day, -i)), many = days.length > 1;
  const on = (list, day, id, k) => list.filter((x) => x.user === id && isoDay(x[k]) === day);
  const rows = days.flatMap((d) => us.map((u) => ({ d, u, segs: on(tl.segments, d, u.id, "start"), cs: on(tl.commits, d, u.id, "ts") }))).filter((r) => !many || r.segs.length || r.cs.length);
  if (!rows.length) return empty("이 기간에 작업 기록 없음");
  const team = many && us.length > 1; // 여러 명을 7일로 볼 때는 날짜를 한 번만 쓰고 그 아래에 사람을 늘어놓는다
  return `<div class="sheet"><div>${axis(!many && tl.day === today())}${rows.map(({ d, u, segs, cs }, i) => `${team && rows[i - 1]?.d !== d ? `<div class="date"><span>${dayName(dayStart(d) + 60)}</span></div>` : ""}<div class="lane"><a href="#/person/${u.id}"><b>${many && !team ? dayName(dayStart(d) + 60) : esc(u.name)}</b><small>${segs.length ? hours(minutesOf(segs)) : u.recorded ? "작업 없음" : "커밋만 표시"}</small></a>${track(d, segs, cs, u.recorded ? "이날 작업 기록 없음" : "연결 전이라 커밋만 표시됨")}</div>`).join("")}</div></div>${key()}`;
}
function log(tl, { person = true, limit = 0 } = {}) { // 언제, 누가, 무엇을 고쳤나를 글로 읽는 표
  const segs = [...tl.segments].sort((a, b) => b.start - a.start), many = Number(tl.days) > 1;
  if (!segs.length) return empty("이 기간에 AI와 작업한 기록 없음");
  return `<div class="log">${(limit ? segs.slice(0, limit) : segs).map((s) => `<details id="s${segKey(s)}"${state.picked === segKey(s) ? " open" : ""} ${paint(s.project)}>
    <summary><div><span class="t">${clock(s.start)}–${s.live ? "지금" : clock(s.end)}</span>${s.live ? ' <span class="tag on">작업 중</span>' : ""}<small>${many ? `${dayName(s.start)}, ` : ""}작업 ${hours(s.minutes)}</small></div>
      <div class="by">${person ? `<b>${esc(user(s.user).name)}</b><small>${proj(s.project)}</small>` : proj(s.project)}</div>
      <div class="did"><b>${didText(s)}${s.files.length ? ` <span style="font-weight:400">· ${names(s, 2)}</span>` : ""}</b><p>${s.prompts.length ? said(s.prompts.at(s.live ? -1 : 0).text) : "앞에서 시킨 작업을 이어서 진행"}</p></div>
      <div class="out">${s.fileCount ? lines(s.added, s.removed) : "코드 수정 없음"}<br>${s.commits.length ? `커밋 ${s.commits.length}개` : `프롬프트 ${s.prompts.length}개`}</div></summary>
    <div class="in"><div><h3>프롬프트 ${s.prompts.length}개</h3><ul>${s.prompts.map((p) => `<li><a class="meta" href="${link("prompts", { id: p.id })}"><b>${clock(p.ts)}</b></a><a href="${link("prompts", { id: p.id })}">${said(p.text)}</a></li>`).join("") || `<li class="none">이 시간에 새로 쓴 프롬프트 없음</li>`}</ul></div>
      <div><h3>고친 파일 ${s.fileCount}개</h3><ul class="pairs">${s.files.map((f) => `<li><span>${file(f.file)}</span><span>${lines(f.added, f.removed)}</span></li>`).join("")}</ul>${s.fileCount > s.files.length ? `<p class="muted">외 ${s.fileCount - s.files.length}개</p>` : ""}${s.commits.map((c) => `<p style="margin-top:8px"><a class="link" href="${link("commits", { sha: c })}">커밋 ${esc(c.slice(0, 7))} 보기</a></p>`).join("")}<p class="muted" style="margin-top:8px">AI 출력 ${big(s.tout)} 토큰${s.agents ? `, 팀원 모델 ${s.agents}번 호출` : ""}</p></div></div></details>`).join("")}</div>`;
}

// ---- 공통 조각
function trail(t) { // 코드가 바뀐 프롬프트에만 흐름선을 그린다
  if (!t.files) return "";
  const commit = t.commits.length ? `<i></i><span><span class="st c"></span>커밋 <code>${esc(t.commits[0].slice(0, 7))}</code>${t.commits.length > 1 ? ` 외 ${t.commits.length - 1}개` : ""}</span>` : `<i class="off"></i><span class="off"><span class="st c"></span>아직 커밋 전</span>`;
  return `<div class="trail" ${paint(t.project)}><span><span class="st p"></span>프롬프트</span><i></i><span><span class="st f"></span>파일 ${t.files}개 ${lines(t.added, t.removed)}</span>${commit}</div>`;
}
const result = (t) => (t.files ? "" : `<span>${lost(t) ? "토큰·수정 기록 지워짐" : "코드 수정 없음"}</span>`);
const turnRow = (t, { current, q, day } = {}) => `<a class="item" ${paint(t.project)} href="${link("prompts", { ...q, id: t.id })}"${current === t.id ? ' aria-current="true"' : ""}><div class="meta"><b>${day ? when(t.ts) : clock(t.ts)}</b><span>${esc(user(t.user).name)}</span>${proj(t.project)}<span>${hours(t.minutes)}</span>${result(t)}</div><p>${said(t.text)}</p>${trail(t)}</a>`;
const changed = (c) => (!c.files ? "<span>병합, 새로 바뀐 파일 없음</span>" : c.generated === c.files ? `<span>자동 생성 파일 ${c.files}개</span>` : `<span>파일 ${c.files}개</span><span>${lines(c.added, c.removed)}</span>`);
const commitRow = (c, { current, q, day } = {}) => `<a class="item" ${paint(c.project)} href="${link("commits", { ...q, sha: c.sha })}"${current === c.sha ? ' aria-current="true"' : ""}><div class="meta"><b>${day ? when(c.ts) : clock(c.ts)}</b><span>${esc(c.user ? user(c.user).name : c.author)}</span>${proj(c.project)}</div><p>${esc(c.subject)}</p><div class="meta" style="margin-top:6px">${changed(c)}${c.areas.map((a) => `<span class="tag">${esc(areaName(c.project, a))}</span>`).join("")}</div></a>`;
const byDay = (items, row) => { let last = ""; return items.map((i) => { const d = dayName(i.ts), h = d === last ? "" : `<div class="day">${isoDay(i.ts) === today() ? `오늘, ${d}` : d}</div>`; last = d; return h + row(i); }).join(""); };
function diff(patch) { // 줄 번호는 지운 줄이면 고치기 전, 나머지는 고친 뒤의 번호. 위치를 모르는 조각에는 번호를 쓰지 않는다
  let old = 0, now = 0, known = false;
  return `<div class="diff">${patch.replace(/\n$/, "").split("\n").map((l) => {
    const kind = l[0] === "+" ? "a" : l[0] === "-" ? "d" : l.startsWith("@@") ? "h" : "";
    if (kind === "h") { // git은 '@@ -3,7 +3,9 @@', AI의 수정 기록은 '@@ 3 → 3'
      const at = l.match(/^@@ -?(\d+)(?:,\d+)? (?:\+|→ )(\d+)/);
      known = Boolean(at);
      if (at) [old, now] = [Number(at[1]), Number(at[2])];
    }
    const counted = known && kind !== "h" && l[0] !== "\\", no = !counted ? "" : kind === "d" ? old : now; // '\ No newline at end of file'은 파일의 줄이 아니다
    if (counted) { if (kind !== "a") old += 1; if (kind !== "d") now += 1; }
    return `<div class="${kind}"><i>${no}</i>${esc(l) || " "}</div>`;
  }).join("")}</div>`;
}
const meter = (v, max, text, href, pid) => `<${href ? `a href="${href}"` : "div"} class="meter"${pid ? ` ${paint(pid)}` : ""}>${v ? `<i style="width:${(v / max) * 100}%"></i>` : ""}<span>${text}</span></${href ? "a" : "div"}>`;
// ---- 날짜별 막대. 자리의 실제 크기를 잰 뒤에 그린다(늘여 붙이면 글자가 찌그러진다)
function chart(ids, metric, W, H) {
  const [, name, fmt] = METRICS.find(([k]) => k === metric), ps = shownProjects().map((p) => p.id);
  const val = (d, p) => ids.reduce((n, i) => n + (state.board.daily[d]?.[i]?.[p]?.[metric] || 0), 0);
  const real = (d, v) => { // 프로젝트별 시간의 합이 실제 시간보다 크면(동시에 한 날) 실제 시간에 맞춰 비율대로 나눈다
    const sum = v.reduce((a, b) => a + b, 0), all = scope() || metric !== "minutes" ? sum : ids.reduce((n, i) => n + (state.board.daily[d]?.[i]?.all?.minutes ?? 0), 0) || sum;
    return sum > all ? v.map((x) => (x * all) / sum) : v;
  };
  const known = Object.keys(state.board.daily).filter((d) => ps.some((p) => val(d, p))).sort();
  if (!known.length) return empty(`${period()} ${name} 기록 없음`);
  let days = [];
  for (let d = state.days === "all" ? known[0] : isoDay(state.board.start + 60); d <= today(); d = moveDay(d, 1)) days.push({ d, label: dayName(dayStart(d) + 60), v: real(d, ps.map((p) => val(d, p))) });
  if (days.length > 62) days = days.reduce((w, x, i) => { if (i % 7 === 0) w.push({ d: x.d, label: `${x.label}부터 7일`, v: ps.map(() => 0) }); x.v.forEach((n, k) => { w.at(-1).v[k] += n; }); return w; }, []);
  const total = days.map((x) => x.v.reduce((a, b) => a + b, 0)), raw = Math.max(...total), unit = metric === "minutes" ? 60 : 1, mag = 10 ** Math.floor(Math.log10(raw / unit || 1));
  const step = [0.25, 0.5, 1, 2, 2.5, 5, 10].map((k) => k * mag * unit).find((s) => raw / s <= 4 && (unit === 1 ? metric === "tout" || s >= 1 : s >= 15)) || raw;
  const L = 66, B = 30, T = 8, top = Math.ceil(raw / step) * step, y = (v) => T + (H - T - B) * (1 - v / top), slot = (W - L) / days.length, bw = Math.min(36, Math.max(2, slot * 0.6)), every = Math.ceil(days.length / Math.max(3, Math.floor((W - L) / 76)));
  const grid = Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step).map((v) => `<line class="${v ? "" : "base"}" x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 10}" y="${y(v) + 4}" text-anchor="end">${v ? fmt(v) : 0}</text>`).join("");
  return `<svg width="${W}" height="${H}" role="group" aria-label="날짜별 ${name}"><rect x="${L}" y="${y(0) - 90}" width="${W - L}" height="90" fill="url(#dawn)"/>${grid}${days.map((x, i) => {
    let acc = 0; const last = x.v.findLastIndex((v) => v > 0), left = L + slot * i + (slot - bw) / 2;
    const bars = x.v.map((v, k) => { if (!v) return ""; const y1 = y(acc), y0 = y((acc += v)), h = Math.max(1.5, y1 - y0 - (k === last ? 0 : 2)), r = k === last ? Math.min(4, bw / 2, h) : 0; return `<path fill="${color(ps[k])}" d="M${left} ${y1}v${-(h - r)}q0 ${-r} ${r} ${-r}h${bw - 2 * r}q${r} 0 ${r} ${r}v${h - r}z"/>`; }).join("");
    const tip = `<b>${x.label}</b>${total[i] ? x.v.map((v, k) => (v ? `<div>${proj(ps[k])}<span>${fmt(v)}</span></div>` : "")).join("") + (x.v.filter(Boolean).length > 1 ? `<div><span>합계</span><span>${fmt(total[i])}</span></div>` : "") : "기록 없음"}`;
    return `<g class="col" tabindex="${total[i] ? 0 : -1}" data-tip="${esc(tip)}" aria-label="${x.label} ${name} ${fmt(total[i])}"><rect class="hit" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}"/>${bars}</g>${(days.length - 1 - i) % every === 0 ? `<text x="${L + slot * (i + 0.5)}" y="${H - 6}" text-anchor="middle"${x.d === today() ? ' class="today"' : ""}>${x.d === today() ? "오늘" : `${Number(x.d.slice(5, 7))}.${Number(x.d.slice(8))}`}</text>` : ""}`;
  }).join("")}</svg>`;
}
const fitCharts = () => document.querySelectorAll(".chart").forEach((el) => setHTML(el, chart(el.dataset.ids.split(",").map(Number), el.dataset.metric, Math.max(280, el.clientWidth), el.clientHeight)));
function chartSection(ids) {
  const list = ids.some((i) => user(i).recorded) ? METRICS : METRICS.slice(3), metric = list.some(([k]) => k === state.metric) ? state.metric : "commits";
  return section("날짜별 추이", `<div class="chart" data-ids="${ids.join(",")}" data-metric="${metric}"></div>`, { side: list.length > 1 ? `<div class="seg">${list.map(([k, n]) => `<button data-metric-pick="${k}" aria-pressed="${metric === k}">${n}</button>`).join("")}</div>` : `<small>연결 전이라 커밋만</small>` });
}

// 어떻게 프롬프팅했나: 프롬프트가 어디까지 이어졌는지와 언제, 어떤 모델로
const middle = (list) => { const s = [...list].sort((a, b) => a - b); return s.length ? s[Math.floor(s.length / 2)] : 0; };
function habit(t, id) {
  const items = t.items.filter((x) => !lost(x)), n = items.length, code = items.filter((x) => x.files), done = items.filter((x) => x.commits.length);
  if (!n) return empty(`${period()} 쓴 프롬프트 없음`);
  const step = (name, list, shape) => `<li><span class="st ${shape}"></span><span>${name}</span><i><em style="width:${(list.length / n) * 100}%"></em></i><b>${list.length}개</b></li>`;
  const at = Array(24).fill(0); items.forEach((x) => { at[Number(clock(x.ts).slice(0, 2))] += 1; });
  const top = Math.max(...at), models = state.board.models.map((m) => [m.name, id ? m.by[id] || 0 : m.tout]).filter(([, v]) => v).sort((a, b) => b[1] - a[1]), all = models.reduce((s, [, v]) => s + v, 0);
  return `<ul class="funnel">${step("쓴 프롬프트", items, "p")}${step("코드가 바뀜", code, "f")}${step("커밋까지 감", done, "c")}</ul>
    <dl class="facts"><div><dt>프롬프트 1개에 보통</dt><dd>${hours(middle(items.map((x) => x.minutes)))}</dd></div><div><dt>코드가 바뀐 것은 보통</dt><dd>${code.length ? hours(middle(code.map((x) => x.minutes))) : "없음"}</dd></div><div><dt>팀원 모델 부른 것</dt><dd>${items.filter((x) => x.agents).length}개</dd></div></dl>
    <h3>프롬프트를 쓴 시각</h3><div class="hours" role="img" aria-label="시간대별 프롬프트 수">${at.map((v, h) => `<span data-tip="${esc(`<b>${h}시대</b>프롬프트 ${v}개`)}"><i style="height:${v ? Math.max(5, (v / top) * 100) : 0}%"></i></span>`).join("")}</div><div class="hours-x"><span>0시</span><span>6시</span><span>12시</span><span>18시</span><span>24시</span></div>
    <h3>쓴 AI 모델</h3><ul class="pairs">${models.slice(0, 6).map(([m, v]) => `<li><span>${esc(m)}</span><span>출력 ${big(v)} 토큰, ${Math.round((v / all) * 100)}%</span></li>`).join("")}</ul>`;
}

// ---- 밤하늘. 작은 별 하나가 커밋 하나, 이름 있는 별이 사람. 별의 자리는 커밋 번호로 정해 늘 같은 곳에 뜬다
const STAR = "M0-1Q.1-.1 1 0 .1.1 0 1-.1.1-1 0-.1-.1 0-1z";
const starAt = (x, y, r, more = "") => `<svg x="${x.toFixed(1)}%" y="${y.toFixed(1)}%" overflow="visible"><circle r="9" fill="transparent"/><g class="star${more}">${r < 4 ? `<circle r="${(r / 2.6).toFixed(1)}"/>` : `<path d="${STAR}" transform="scale(${r.toFixed(1)})"/><circle r="${(r / 5).toFixed(1)}"/>`}</g></svg>`;
const ground = `<div class="moon"></div><svg class="tree"><use href="#tree"/></svg><svg class="ground"><rect width="100%" height="16" fill="url(#grass)"/></svg>`;
function sky() {
  const known = state.stars, narrow = innerWidth < 900, crew = users().slice(0, 7), at = crew.map((u, i) => [crew.length > 1 ? 6 + (i / (crew.length - 1)) * 88 : 50, [82, 12, 96, 20, 78, 4, 90][i]]);
  const box = narrow ? [10, 80, 54.7, 11.8, 15, 11] : [51, 35, 23, 21.8, 6.5, 16]; // 별자리가 놓이는 곳과 이름 하나의 크기(%)
  const busy = [narrow ? [0, 97, 4, 48] : [1, 48, 10, 62], ...at.map(([x, y], i) => { const [cx, cy] = [box[0] + (x * box[1]) / 100, box[2] + (y * box[3]) / 100]; return [cx - box[4], cx + box[4], cy - (i % 2 ? box[5] : 4), cy + (i % 2 ? 4 : box[5])]; })]; // 글자가 있는 자리
  const spot = (sha) => { // 커밋 번호 여섯 자리씩을 자리로 읽다가 글자와 겹치지 않는 첫 자리를 쓴다
    let at;
    for (let i = 0; i < 6; i++) { const [a, b] = [i * 6, (i * 6 + 3) % 37].map((k) => parseInt(sha.slice(k, k + 3), 16) / 4095); at = [1 + a * 98, 3 + b * 68]; if (!busy.some(([l, r, t, u]) => at[0] > l && at[0] < r && at[1] > t && at[1] < u)) return [...at, 1]; }
    return [...at, 0];
  };
  state.stars = new Set(state.sky.map((c) => c.sha));
  const stars = state.sky.map((c) => {
    const [x, y, clear] = spot(c.sha), n = c.added + c.removed, r = !clear || n < 1500 ? 1.7 + Math.min(1.9, Math.log10(1 + n) * 0.6) : Math.min(12, 5 + Math.log2(n / 1500) * 1.7), fresh = known && !known.has(c.sha) ? " new" : ""; // 1,500줄 넘게 바꾼 커밋만 반짝인다
    return `<a href="${link("commits", { sha: c.sha })}" tabindex="-1" data-tip="${esc(`<b>${esc(c.subject)}</b>${esc(c.user ? user(c.user).name : c.author)}, ${esc(project(c.project).name)}, ${int(n)}줄<br>${when(c.ts)}`)}">${starAt(x, y, r, fresh)}</a>`;
  }).join("");
  const lines = at.slice(1).map(([x, y], i) => `<line x1="${at[i][0]}%" y1="${at[i][1]}%" x2="${x}%" y2="${y}%"/>`).join("");
  return `<svg>${stars}</svg>${ground}<div class="crew"><svg aria-hidden="true">${lines}</svg>${crew.map((u, i) => `<a class="who${u.live ? " live" : ""}${i % 2 ? " up" : ""}" href="#/person/${u.id}" style="left:${at[i][0]}%;top:${at[i][1]}%"><i></i><b>${esc(u.name)}</b><small>${u.live ? "지금 작업 중" : ago(u.last)}</small></a>`).join("")}</div>`;
}
const quietSky = () => { let n = 7; const next = () => (n = (n * 16807) % 2147483647) / 2147483647; return `<svg>${Array.from({ length: 110 }, () => { const [x, y, r] = [next() * 100, next() * 70, next() ** 5 * 8]; return starAt(x, y, (innerWidth < 900 ? x < 75 && y > 4 && y < 23 : x < 48 && y > 10 && y < 54) ? 1.5 : 1.6 + r); }).join("")}</svg>${ground}`; }; // 로그인 전에는 커밋을 알 수 없어 정해진 별을 띄운다

// ---- 화면. 메뉴 하나가 한 가지 일만 한다
const icon = (d) => `<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const ICON = {
  home: '<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/>',
  when: '<path d="M6 5h9M9 12h9M4 19h7"/>', prompts: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2zM8 8h8M8 12h5"/>',
  commits: '<path d="M12 3c.9 5.6 3.4 8.1 9 9-5.6.9-8.1 3.4-9 9-.9-5.6-3.4-8.1-9-9 5.6-.9 8.1-3.4 9-9z"/>', users: '<circle cx="9" cy="7" r="4"/><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M16 11l2 2 4-4"/>',
  me: '<path d="M12 22v-5M9 8V2M15 8V2M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8z"/>', brand: '<path d="M19.4 15.4A8.3 8.3 0 1 1 9.8 5.1a6.5 6.5 0 0 0 9.6 10.3z" fill="currentColor" stroke="none"/><path d="M18 2.6c.4 2.6 1.6 3.8 4.2 4.2-2.6.4-3.8 1.6-4.2 4.2-.4-2.6-1.6-3.8-4.2-4.2 2.6-.4 3.8-1.6 4.2-4.2z" fill="currentColor" stroke="none"/>',
};
const units = (v) => v.replace(/(시간|분|일|개|만|억)( 전)?/g, "<i>$&</i>"); // 숫자는 크게, 단위는 작게
const kpi = (name, value, note, cls = "") => `<div class="card kpi ${cls}"><span>${name}</span><b>${units(value)}</b><small>${note}</small></div>`;
const sum = (list, k) => list.reduce((n, x) => n + (x[k] || 0), 0);
const devTable = (us) => {
  const max = Math.max(1, ...us.map((u) => u.commits));
  return `<div class="scroll"><table><thead><tr><th>개발자</th><th class="n">오늘</th><th class="n">최근 7일</th><th class="n">최근 30일</th><th class="n">전체</th><th style="padding-left:32px">커밋 (${period()})</th><th class="n">바뀐 줄</th><th class="n">프롬프트</th><th class="n">마지막 활동</th></tr></thead><tbody>${us.map((u) => `<tr data-go="#/person/${u.id}"><td><a href="#/person/${u.id}"><b>${esc(u.name)}</b></a></td>${u.recorded ? ["today", "d7", "d30", "all"].map((k) => `<td class="n"><b>${hours(u.time[k])}</b></td>`).join("") : `<td class="none" colspan="4" style="padding-left:16px">연결 전이라 개발 시간을 모름</td>`}<td style="padding-left:32px;min-width:170px">${meter(u.commits, max, `${int(u.commits)}개`)}</td><td class="n">${u.commits ? lines(u.added, u.removed) : '<span class="none">없음</span>'}</td><td class="n">${u.recorded ? `${int(u.prompts)}개` : '<span class="none">모름</span>'}</td><td class="n">${u.live ? '<span class="tag on">작업 중</span>' : ago(u.last)}</td></tr>`).join("")}</tbody></table></div>`;
};
const PAGES = {
  "": {
    group: "현황", menu: "한눈에 보기", icon: "home", period: true, title: CREED.map((x) => `<span>${x}</span>`).join(" "), lede: () => `작은 별 하나가 커밋 하나, 지금까지 ${int(state.skyTotal)}개`,
    async draw() {
      const mine = drawing, us = users(), ps = shownProjects(), rec = us.filter((u) => u.recorded), [tl, rows, all] = await Promise.all([get("timeline", { day: today(), days: 1 }), get("feed"), get("commits", { days: "all" })]);
      if (mine === drawing) { state.sky = all.items; state.skyTotal = all.total; } // 로그아웃이나 권한 변경 뒤에 늦게 온 답은 버린다
      return `<div class="kpis">${kpi("개발 시간", hours(sum(us, "minutes")), `오늘 ${hours(rec.reduce((n, u) => n + u.time.today, 0))}`)}${kpi("프롬프트", `${int(sum(us, "prompts"))}개`, `기록 연결 ${us.length}명 중 ${rec.length}명`)}${kpi("AI 출력 토큰", big(sum(us, "tout")), `새 입력 ${big(sum(us, "tin"))}, 캐시 ${big(sum(us, "cr"))}`)}${kpi("커밋", `${int(sum(ps, "commits"))}개`, lines(sum(ps, "added"), sum(ps, "removed")))}</div>
        ${section("오늘 작업 시간표", sheet(tl, us), { side: `<a class="link" href="#/when">다른 날 보기</a>` })}
        <div class="split wide">${chartSection(us.map((u) => u.id))}${section("방금 있었던 일", feed(rows, 6))}</div>
        ${section("개발자별 개발량", devTable(us), { side: projects().length > 1 ? "<small>시간은 두 프로젝트를 동시에 해도 한 번만 셈</small>" : "" })}`;
    },
  },
  when: {
    group: "현황", menu: "작업 시간표", icon: "when", title: () => (state.span === "7" ? "최근 7일 작업 시간표" : `${dayName(dayStart(state.day || today()) + 60)} 작업 시간표`), lede: "누가 몇 시부터 몇 시까지 무엇을 고쳤는지. 막대를 누르면 아래에서 펼쳐짐",
    tools: () => `<div class="seg"><button data-span="1" aria-pressed="${state.span === "1"}">하루</button><button data-span="7" aria-pressed="${state.span === "7"}">7일</button></div><button class="outline" data-day="-1">이전</button><button class="outline" data-day="0">오늘</button><button class="outline" data-day="1"${(state.day || today()) >= today() ? " disabled" : ""}>다음</button>`,
    async draw() {
      const tl = await get("timeline", { day: state.day || today(), days: state.span });
      return `<section class="card">${sheet(tl, users())}</section>${section("시간순 작업 기록", log(tl), { side: "<small>줄을 누르면 프롬프트와 고친 파일</small>" })}`;
    },
  },
  prompts: {
    group: "기록", menu: "프롬프트", icon: "prompts", lede: "어떻게 시켰고, 그 결과 어떤 코드와 커밋이 나왔는지", period: true, find: "프롬프트 내용이나 파일 이름",
    async draw(r) {
      const { id, ...q } = r.q, list = await get("turns", listQuery(q));
      return `<div class="split read"><div class="card list">${byDay(list.items, (t) => turnRow(t, { current: id || list.items[0]?.id, q })) || empty("조건에 맞는 프롬프트 없음. 기간을 늘려 보기")}</div><div class="card detail" id="detail"></div></div>`;
    },
    async detail(r, el) {
      const cur = r.q.id || (await get("turns", listQuery(r.q))).items[0]?.id;
      if (!cur) return setHTML(el, empty("왼쪽에서 고르면 자세히 보임"));
      const t = await get("turn", { id: cur, project: "" }), key = `${t.id}:${t.edits.length}:${t.commits.length}:${t.tout}`;
      if (state.detail === key && el.innerHTML) return;
      const same = state.detail.startsWith(`${t.id}:`), open = new Set(same ? [...el.querySelectorAll("details[open]")].map((d) => d.dataset.file) : []), top = same ? el.scrollTop : 0;
      state.detail = key;
      const files = Object.entries(Object.groupBy(t.edits, (e) => e.file));
      setHTML(el, `<div class="meta"><b>${when(t.ts)}–${clock(t.end)}</b><a href="#/person/${t.user}">${esc(user(t.user).name)}</a>${proj(t.project)}<span>${t.source === "codex" ? "Codex" : "Claude Code"}</span></div>
        <div class="said">${said(t.text)}</div>
        <dl class="facts"><div><dt>작업 시간</dt><dd>${hours(t.minutes)}</dd></div><div><dt>AI 출력 토큰</dt><dd>${big(t.tout)}</dd></div><div><dt>새 입력</dt><dd>${big(t.tin)}</dd></div><div><dt>캐시 입력</dt><dd>${big(t.cr)}</dd></div></dl>
        <p class="muted" style="margin-top:6px">${Object.entries(t.modelTokens).map(([m, n]) => `${esc(m)} ${big(n)}`).join(", ")}</p>
        ${t.commitRows.length ? `<h3>이 프롬프트로 만든 커밋</h3>${t.commitRows.map((c) => commitRow(c, { day: true })).join("")}<p class="muted" style="margin-top:6px">같은 사람이 같은 파일을 고친 뒤 7일 안에 처음 올린 커밋으로 연결한 추정</p>` : ""}
        <h3>고친 파일 ${files.length}개</h3>${files.map(([f, es]) => `<details class="file" data-file="${esc(f)}"${open.has(f) ? " open" : ""}><summary><span class="path">${file(f)}</span><span class="meta"><span class="tag">${esc(areaName(t.project, es[0].area))}</span>${es.length > 1 ? `<span>${es.length}번</span>` : ""}<span>${lines(sum(es, "added"), sum(es, "removed"))}</span></span></summary>${es.map((e) => diff(e.patch || "내용 기록 없음")).join("")}</details>`).join("") || `<p class="muted">${lost(t) ? "대화 파일이 이미 지워져 토큰과 고친 코드는 남아 있지 않음" : "질문, 조사, 문서 작업만 한 프롬프트. 셸 명령으로 바꾼 파일은 여기 잡히지 않음"}</p>`}
        ${t.team.length ? `<h3>이때 부른 팀원 모델</h3><ul class="pairs">${t.team.map((a) => `<li><span>${clock(a.ts)} ${esc(a.models.join(", ") || "기록 없음")}</span><span>${hours(a.minutes)}, 출력 ${big(a.tout)}</span></li>`).join("")}</ul>` : ""}`);
      el.scrollTop = top;
    },
  },
  commits: {
    group: "기록", menu: "커밋", icon: "commits", lede: "GitHub에 올라간 코드가 어떻게 바뀌었는지. 1분마다 새 커밋 확인", period: true, find: "커밋 제목, 파일 이름, 번호",
    async draw(r) {
      const { sha, ...q } = r.q, list = await get("commits", listQuery(q));
      return `<div class="split read"><div class="card list">${byDay(list.items, (c) => commitRow(c, { current: sha || list.items[0]?.sha, q })) || empty(`${period()} 올린 커밋 없음. 기간을 늘려 보기`)}</div><div class="card detail" id="detail"></div></div>`;
    },
    async detail(r, el) {
      const cur = r.q.sha || (await get("commits", listQuery(r.q))).items[0]?.sha;
      if (!cur) return setHTML(el, empty("왼쪽에서 고르면 자세히 보임"));
      if (state.detail === cur && el.innerHTML) return;
      const c = await get("commit", { sha: cur, project: "" }), repo = project(c.project).repo || "";
      state.detail = cur;
      setHTML(el, `<div class="meta"><b>${when(c.ts)}</b>${c.user ? `<a href="#/person/${c.user}">${esc(user(c.user).name)}</a>` : esc(c.author)}${proj(c.project)}<span>${esc(c.ref)}</span><code>${esc(c.sha.slice(0, 7))}</code></div>
        <h2 style="margin:8px 0">${esc(c.subject)}</h2>${c.original ? `<p class="muted origin">${esc(c.original)}</p>` : ""}<div class="meta">${changed(c)}${c.generated && c.generated < c.files ? `<span>자동 생성 ${c.generated}개는 줄 수에서 뺌</span>` : ""}${repo.startsWith("https://github.com/") ? `<a class="link" href="${esc(repo)}/commit/${esc(c.sha)}" target="_blank" rel="noopener">GitHub에서 보기</a>` : ""}</div>
        ${c.turnRows.length ? `<h3>이 커밋이 된 프롬프트</h3>${c.turnRows.map((t) => turnRow(t, { day: true })).join("")}` : ""}
        ${c.fileRows.length ? "<h3>바뀐 파일</h3>" : ""}${c.fileRows.map((f) => `<details class="file" data-sha="${esc(c.sha)}" data-diff="${esc(f.file)}"><summary><span class="path">${file(f.file)}</span><span class="meta"><span class="tag">${esc(areaName(c.project, f.area))}</span><span>${f.generated ? "자동 생성" : lines(f.added, f.removed)}</span></span></summary><p class="muted wait">불러오는 중</p></details>`).join("")}`);
      el.scrollTop = 0;
    },
  },
  project: {
    group: "프로젝트", title: (r) => esc(project(r.id).name), lede: "이 프로젝트의 어디를 누가 고쳤는지", period: true, ok: (r) => projects().some((p) => p.id === r.id),
    async draw(r) {
      const p = project(r.id), us = users(), c = await get("commits", { days: state.days });
      const areas = p.areas.filter((a) => us.some((u) => a.by[u.id]?.lines || a.by[u.id]?.edits)), team = us.filter((u) => areas.some((a) => a.by[u.id])), max = Math.max(1, ...areas.flatMap((a) => team.map((u) => a.by[u.id]?.lines || 0)));
      return `<div class="kpis">${kpi("개발 시간", p.minutes ? hours(p.minutes) : "없음", "연결된 개발자 기준")}${kpi("프롬프트", `${int(p.prompts)}개`, `AI 출력 ${big(p.tout)} 토큰`)}${kpi("커밋", `${int(p.commits)}개`, lines(p.added, p.removed))}${kpi("마지막 활동", ago(p.last), p.last ? when(p.last) : "")}</div>
        ${section("누가 어디를 고쳤나", areas.length ? `<div class="scroll"><table><thead><tr><th>개발 영역</th>${team.map((u) => `<th>${esc(u.name)}</th>`).join("")}</tr></thead><tbody>${areas.map((a) => `<tr><td><b>${esc(a.name)}</b></td>${team.map((u) => { const v = a.by[u.id]; return `<td>${v?.lines ? meter(v.lines, max, `${int(v.lines)}줄, 커밋 ${v.commits}개`, link("commits", { user: u.id, area: a.id, p: p.id }), p.id) : `<span class="none">${v?.edits ? `커밋 없음, AI 수정 ${v.edits}번` : "없음"}</span>`}</td>`; }).join("")}</tr>`).join("")}</tbody></table></div>` : empty(`${period()} 바뀐 코드 없음`), { side: "<small>커밋에서 바뀐 줄 수. 자동으로 만든 파일은 뺌</small>" })}
        <div class="split">${chartSection(us.map((u) => u.id))}${section("최근 커밋", c.items.slice(0, 3).map((x) => commitRow(x, { day: true })).join("") || empty(`${period()} 커밋 없음`), { side: `<a class="link" href="${esc(p.repo?.startsWith("https://github.com/") ? p.repo : "#/commits")}" target="_blank" rel="noopener">GitHub 저장소</a>` })}</div>`;
    },
  },
  person: {
    group: "개발자", title: (r) => esc(user(r.id).name), period: true, ok: (r) => state.board.users.some((u) => u.id === Number(r.id)),
    lede: (r) => { const u = user(r.id); return u.live ? "지금 작업 중" : `마지막 활동 ${ago(u.last)}`; },
    async draw(r) {
      const u = user(r.id), q = { days: state.days, user: u.id }, [tl, t, c] = await Promise.all([get("timeline", { day: today(), days: 7, user: u.id }), get("turns", q), get("commits", q)]);
      const areas = shownProjects().flatMap((p) => p.areas.map((a) => ({ ...a, p: p.id, v: a.by[u.id] }))).filter((a) => a.v?.lines || a.v?.edits).sort((a, b) => b.v.lines - a.v.lines), max = Math.max(1, ...areas.map((a) => a.v.lines));
      const commits = section(`커밋 <small>${period()}</small>`, c.items.slice(0, u.recorded ? 3 : 6).map((x) => commitRow(x, { day: true, q: { user: u.id } })).join("") || empty("커밋 없음"), { side: `<a class="link" href="${link("commits", { user: u.id })}">전체 ${int(c.total)}개</a>` });
      const where = section(`고친 곳 <small>${period()}</small>`, areas.length ? `<table><tbody>${areas.slice(0, 9).map((a) => `<tr><td style="width:38%"><b>${esc(a.name)}</b><br>${proj(a.p)}</td><td>${meter(a.v.lines, max, a.v.lines ? `${int(a.v.lines)}줄, 커밋 ${a.v.commits}개` : `커밋 없음, AI 수정 ${a.v.edits}번`, link("commits", { user: u.id, area: a.id, p: a.p }), a.p)}</td></tr>`).join("")}</tbody></table>` : empty(`${period()} 바뀐 코드 없음`));
      if (!u.recorded) return `<p class="notice">아직 연결 전이라 GitHub 커밋만 보임. 연결하면 개발 시간, 프롬프트, 토큰이 실시간으로 쌓임${state.me.role === "admin" ? `. <a class="link" href="#/users">연결 키 만들기</a>` : ""}</p>${section("최근 7일, 언제 올렸나", sheet(tl, [u]))}<div class="split">${where}${commits}</div>${chartSection([u.id])}`;
      return `<div class="kpis">${[["1", "today", "오늘", 0], ["7", "d7", "최근 7일", 7], ["30", "d30", "최근 30일", 30], ["all", "all", "전체 기간", 0]].map(([d, k, n, div]) => kpi(n, hours(u.time[k]), div ? `하루 평균 ${hours(u.time[k] / div)}` : k === "all" && state.board.recordStart ? `${kst(state.board.recordStart, { year: "numeric", month: "long", day: "numeric" })}부터` : "0시부터 지금까지", state.days === d ? "sel" : "")).join("")}</div>
        ${section("최근 7일, 언제 무엇을 했나", sheet(tl, [u]), { side: `<a class="link" href="#/when">작업 시간표</a>` })}${section("작업 기록", log(tl, { person: false, limit: 6 }))}
        <div class="split">${where}${section(`프롬프팅 방식 <small>${period()}</small>`, habit(t, u.id), { side: `<a class="link" href="${link("prompts", { user: u.id })}">프롬프트 ${int(t.total)}개</a>` })}</div>
        <div class="split">${chartSection([u.id])}${commits}</div>`;
    },
  },
  users: {
    group: "관리", menu: "사용자와 권한", icon: "users", lede: "관리자가 권한을 준 프로젝트만 그 사람에게 보임", ok: () => state.me.role === "admin",
    tools: () => `<button class="primary" data-edit="new">개발자 추가</button>`,
    async draw() {
      state.admin = await get("users", { project: "" });
      const { items, projects: ps } = state.admin, wait = items.filter((u) => u.pending && u.active && (u.claim || u.has_password)), rest = items.filter((u) => !wait.includes(u));
      return `${wait.length ? section(`권한을 기다리는 사람 <small>${wait.length}명</small>`, wait.map((u) => `<form class="ask" data-approve="${u.id}"><div><b>${esc(u.name)}</b><small style="display:block">GitHub 이름: ${esc(u.claim || u.git_names.join(", ") || "적지 않음")}</small></div><div class="chips">${ps.map((p) => `<label class="check"><input type="checkbox" name="p" value="${esc(p.id)}">${proj(p.id)}</label>`).join("")}${u.claim ? `<label class="check"><input type="checkbox" name="claim">GitHub 이름이 본인 것이 맞음</label>` : ""}</div><div class="acts"><button type="button" class="link red" data-remove="${u.id}">거절</button><button class="primary">승인</button></div><p class="err" role="alert" hidden></p></form>`).join(""), { cls: "wait" }) : ""}
        ${section("사용자", `<div class="scroll"><table><thead><tr><th>이름</th><th>GitHub 커밋 이름</th><th>볼 수 있는 프로젝트</th><th>로그인</th><th>실시간 기록</th><th></th></tr></thead><tbody>${rest.map((u) => `<tr><td><b>${esc(u.name)}</b> ${u.role === "admin" ? '<span class="tag blue">관리자</span>' : ""}${u.active ? "" : '<span class="tag">숨김</span>'}</td><td>${u.git_names.map((g) => `<span class="tag">${esc(g)}</span>`).join(" ") || '<span class="none">없음</span>'}</td><td>${u.role === "admin" ? "모든 프로젝트" : `<div class="chips">${ps.map((p) => `<button class="chip" ${paint(p.id)} data-grant="${u.id}" data-to="${esc(p.id)}" aria-pressed="${u.projects.includes(p.id)}"><span class="dot"></span>${esc(p.name)}</button>`).join("")}</div>`}</td><td>${u.has_password ? "사용 중" : '<span class="none">초대 전</span>'}</td><td>${user(u.id).recorded ? "기록 중" : u.has_key ? "키 있음, 기록 전" : '<span class="none">연결 전</span>'}</td><td><div class="acts"><button class="outline" data-edit="${u.id}">수정</button><button class="outline" data-invite="${u.id}">초대 링크</button><button class="outline" data-key="${u.id}">연결 키</button><button class="link red" data-remove="${u.id}"${u.owner || u.id === state.me.id ? ` disabled title="${u.owner ? "이 PC의 기록을 모으는 계정" : "내 계정"}이라 지울 수 없음"` : ""}>삭제</button></div></td></tr>`).join("")}</tbody></table></div>`, { side: "<small>프로젝트를 누르면 바로 권한이 바뀜</small>" })}
        ${Object.keys(state.board.unmapped || {}).length ? `<p class="notice">누구인지 모르는 커밋 이름: ${Object.entries(state.board.unmapped).map(([n, c]) => `${esc(n)} ${c}개`).join(", ")}. '수정'에서 그 사람의 GitHub 이름에 넣으면 합쳐짐</p>` : ""}
        ${section("연결된 프로젝트", `<div class="scroll"><table><thead><tr><th>프로젝트</th><th>GitHub 저장소</th><th>기본 브랜치</th><th>마지막 확인</th></tr></thead><tbody>${projects().map((p) => `<tr><td>${proj(p.id)}</td><td><code>${esc((p.repo || "").replace("https://github.com/", ""))}</code></td><td>${esc(p.sync.branch || "")}</td><td>${p.sync.error ? `<span class="minus">${esc(p.sync.error)}</span>` : p.sync.at ? when(p.sync.at) : "확인 전"}</td></tr>`).join("")}</tbody></table></div>`)}
        <div class="split">${section("무엇을 기록하나", `<ul class="bul"><li>직접 쓴 프롬프트, AI가 고친 파일과 줄, 모델별 토큰, 작업한 시각</li><li>GitHub에 올린 커밋 전체</li><li>연결된 프로젝트 폴더의 대화만. 다른 폴더, AI 답변 본문, 명령 결과는 보내지 않음</li><li>API 키, 비밀번호, 메일, 전화번호는 보내기 전에 가림</li></ul>`)}${section("개발 시간 계산", `<ul class="bul"><li>프롬프트와 AI 작업 기록이 ${state.board.gap}분 안에 이어지면 계속 일한 것으로 봄</li><li>AI가 혼자 일한 시간도 포함</li><li>편집기로 직접 고친 시간과 회의 시간은 잡히지 않음</li></ul>`)}</div>`;
    },
  },
  me: {
    group: "내 설정", menu: "내 PC 연결", icon: "me", lede: "내 PC의 개발 기록을 이 화면으로 보내기",
    async draw() {
      return `${section("볼 수 있는 프로젝트", `<div class="chips">${projects().map((p) => `<span class="chip">${proj(p.id)}</span>`).join("")}</div><p class="muted" style="margin-top:10px">다른 프로젝트가 필요하면 관리자에게 요청</p>`)}
        ${section("연결 명령", `<p>명령을 한 번 실행하면 그때부터 프롬프트, 개발 시간, 고친 파일이 실시간으로 올라감</p><div style="margin-top:14px"><button class="primary" data-key="${state.me.id}">연결 명령 만들기</button></div>`)}
        ${section("무엇이 올라가나", `<ul class="bul"><li>위 프로젝트 폴더에서 직접 쓴 프롬프트, AI가 고친 파일과 줄, 모델별 토큰, 작업한 시각</li><li>다른 폴더의 대화, AI 답변 본문, 명령 결과는 올라가지 않음</li><li>API 키, 비밀번호, 메일, 전화번호는 보내기 전에 가림</li><li>같은 프로젝트 권한이 있는 사람과 관리자가 볼 수 있음</li></ul>`)}`;
    },
  },
};
function feed(rows, size) {
  const first = !state.seen.size, name = { prompt: "", edit: "수정 ", agent: "팀원 모델 ", commit: "커밋 " }, shape = { prompt: "p", edit: "f", agent: "g", commit: "c" };
  return `<ul class="feed">${rows.slice(0, size).map((r) => {
    const id = `${r.k}${r.ts}${r.id}${r.text}`, fresh = !first && !state.seen.has(id);
    state.seen.add(id);
    return `<li class="${fresh ? "new" : ""}" ${paint(r.project)}><time>${isoDay(r.ts) === today() ? clock(r.ts) : `${Number(isoDay(r.ts).slice(5, 7))}.${Number(isoDay(r.ts).slice(8))}`}</time><span class="st ${shape[r.k]}"></span><a href="${r.k === "commit" ? link("commits", { sha: r.id }) : r.id ? link("prompts", { id: r.id }) : "#/"}">${name[r.k]}${r.k === "edit" ? file(r.text) : said(r.text)}</a><span class="meta"><span>${esc(r.user ? user(r.user).name : "")}</span>${proj(r.project)}${r.k === "edit" ? `<span>${lines(r.added, r.removed)}</span>` : ""}</span></li>`;
  }).join("")}</ul>` || empty("아직 없음");
}

// ---- 틀
function drawFrame(r) {
  const p = PAGES[r.page], text = (v) => (typeof v === "function" ? v(r) : v || ""), admin = state.me.role === "admin", busy = users().filter((u) => u.now), wait = admin ? (state.admin?.items || []).filter((u) => u.pending && u.active && (u.claim || u.has_password)).length : 0;
  const nav = (href, mark, name, em = "", on = false) => `<a class="nav" href="${href}"${on ? ' aria-current="page"' : ""}>${mark}<span>${esc(name)}</span>${em}</a>`, menu = (k, em) => nav(`#/${k}`, icon(ICON[PAGES[k].icon]), PAGES[k].menu, em, r.page === k);
  setHTML($("#side"), `<a class="brand" href="#/"><i>${icon(ICON.brand)}</i>개발 통합 관리</a>
    ${busy.length ? `<a class="now" href="#/person/${busy[0].id}"><span>지금 작업 중</span>${busy.slice(0, 3).map((u) => `<b>${esc(u.name)}</b><p>${esc([project(u.now.project).name, ...u.now.areas.slice(0, 1).map((a) => areaName(u.now.project, a))].join(", "))}</p><p>${u.now.file ? `${esc(base(u.now.file))} 고치는 중` : said(u.now.text)}</p>`).join("")}</a>` : `<div class="now off"><span>지금 작업 중</span><b>없음</b></div>`}
    <nav aria-label="메뉴"><p>현황</p>${menu("")}${menu("when")}<p>기록</p>${menu("prompts")}${menu("commits")}
      <p>프로젝트</p>${projects().map((x) => nav(`#/project/${x.id}`, `<i class="dot" ${paint(x.id)}></i>`, x.name, "", r.page === "project" && r.id === x.id)).join("")}
      <p>개발자</p>${users().map((u) => nav(`#/person/${u.id}`, icon('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'), u.name, u.live ? '<em class="lit" role="img" aria-label="작업 중"></em>' : "", r.page === "person" && Number(r.id) === u.id)).join("")}
      <p>${admin ? "관리" : "내 설정"}</p>${admin ? menu("users", wait ? `<em class="hot">승인 ${wait}</em>` : "") : menu("me")}</nav>
    <div class="me"><div><b>${esc(state.me.name)}</b><small>${admin ? "관리자" : "개발자"}</small></div>${state.me.local ? "" : `<button class="link" data-logout>로그아웃</button>`}</div>`);
  const filter = !["project", "users", "me"].includes(r.page) && projects().length > 1;
  setHTML($("#projects"), filter ? [{ id: "", name: "전체" }, ...projects()].map((x) => `<button class="chip" data-project="${esc(x.id)}" aria-pressed="${state.project === x.id}"${x.id ? ` ${paint(x.id)}` : ""}>${x.id ? '<span class="dot"></span>' : ""}${esc(x.name)}</button>`).join("") : "");
  document.body.dataset.page = r.page || "home"; setHTML($("#sky"), r.page ? "" : sky());
  setHTML($("#title"), text(p.title) || p.menu); setHTML($("#lede"), text(p.lede));
  setHTML($("#crumb"), `${p.group} / <b>${p.menu || text(p.title)}</b>`);
  document.title = `${r.page ? $("#title").textContent : p.menu} | 개발 통합 관리`;
  setHTML($("#tools"), p.tools ? p.tools(r) : p.period ? `<div class="seg" role="group" aria-label="기간">${PERIODS.map(([k, n]) => `<button data-days="${k}" aria-pressed="${state.days === k}">${n}</button>`).join("")}</div>` : "");
  setHTML($("#sync"), projects().map((x) => `<span>${esc(x.name)} GitHub ${x.sync.error ? `<span class="minus">확인 실패</span>` : `확인 ${x.sync.at ? clock(x.sync.at) : "전"}`}</span>`).join("") + "<span>개발 시간에는 AI가 혼자 일한 시간도 들어감</span>");
}
const listQuery = ({ id, sha, p, ...q }) => ({ days: state.days, ...q, ...(p && { project: p }) });
function findBar(r) {
  const opt = (list, cur, all) => `<option value="">${all}</option>${list.map(([v, n]) => `<option value="${esc(v)}"${String(cur) === String(v) ? " selected" : ""}>${esc(n)}</option>`).join("")}`;
  const ps = shownProjects(), areas = ps.flatMap((p) => p.areas.map((a) => [`${p.id}:${a.id}`, ps.length > 1 ? `${p.name} ${a.name}` : a.name]));
  return `<div class="find"><input type="search" data-q placeholder="${PAGES[r.page].find} 찾기" aria-label="찾기" value="${esc(r.q.q || "")}"><select data-f="user" aria-label="개발자">${opt(users().map((u) => [u.id, u.name]), r.q.user, "모든 개발자")}</select><select data-f="area" aria-label="개발 영역">${opt(areas, `${r.q.p}:${r.q.area}`, "모든 영역")}</select></div>`;
}
let drawing = 0, routeKey = "";
function wipe() { // 보는 사람이나 볼 수 있는 프로젝트가 바뀌면 앞서 그린 것과 받아 둔 자료를 모두 지운다. 그리던 중인 것도 멈춘다
  drawing += 1; routeKey = "";
  for (const id of ["side", "crumb", "projects", "title", "lede", "tools", "sky", "view", "sync"]) setHTML($(`#${id}`), "");
  modal.close(); modal.innerHTML = ""; tip.hidden = true; tip.innerHTML = "";
  Object.assign(state, { board: null, admin: null, sig: "", detail: "", picked: "", seen: new Set(), stars: null, sky: [] });
}
const openApp = () => { $("#gate").hidden = true; $("#gate").innerHTML = ""; $("#app").hidden = false; };
async function draw(fresh) {
  if (!state.me || state.me.pending) return;
  let mine = ++drawing;
  try {
    if (fresh || !state.board || state.scope !== scope()) {
      const me = await get("me", { project: "" }), was = state.me; // 관리자가 방금 바꾼 권한을 바로 따른다
      if (mine !== drawing) return;
      state.me = me;
      if (me.pending) return drawGate("pending");
      if (state.board && [was.id, was.role, ...was.projects].join() !== [me.id, me.role, ...me.projects].join()) { wipe(); mine = drawing; }
      if (state.project && !me.projects.includes(state.project)) { state.project = ""; remember("project", ""); }
      const want = route().page === "project" ? route().id : route().q.p; // 주소에 남은 프로젝트를 이제 볼 수 없으면 첫 화면으로
      if (want && !me.projects.includes(want)) { location.hash = "#/"; return; }
      const at = scope(), [board, admin] = await Promise.all([get("board", { days: state.days }), me.role === "admin" ? get("users", { project: "" }) : null]);
      if (mine !== drawing) return;
      state.board = board; state.admin = admin; state.scope = at;
    }
    const r = route(), page = PAGES[r.page];
    if (!page || (page.ok && !page.ok(r))) { location.hash = "#/"; return; }
    const body = await page.draw(r);
    if (mine !== drawing) return;
    drawFrame(r); openApp();
    const key = `${r.page}/${r.id || ""}`, view = $("#view"), opened = [...document.querySelectorAll(".log details[open]")].map((d) => d.id);
    if (routeKey !== key) { routeKey = key; state.detail = ""; setHTML(view, `${page.find ? findBar(r) : ""}<div id="body" class="stack"></div>`); scrollTo(0, 0); $(".nav[aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" }); }
    const el = $("#body"), keep = $(".list", el)?.scrollTop || 0, side = $(".sheet", el)?.scrollLeft || 0, old = $("#detail", el), typing = el.contains(document.activeElement) && document.activeElement.matches("form input");
    if (el._html !== body && !typing) { // 승인 칸을 고르는 중이면 새로 그리지 않는다
      setHTML(el, body);
      if (old && $("#detail", el)) { const top = old.scrollTop; $("#detail", el).replaceWith(old); old.scrollTop = top; }
      if ($(".list", el)) $(".list", el).scrollTop = keep;
      if ($(".sheet", el)) $(".sheet", el).scrollLeft = side || (innerWidth < 900 ? 9999 : 0);
      opened.forEach((id) => { const d = document.getElementById(id); if (d) d.open = true; });
    }
    fitCharts();
    if (page.detail && $("#detail")) await page.detail(r, $("#detail")).catch((e) => { if (e.status !== 404) throw e; state.detail = ""; setHTML($("#detail"), empty("없는 기록이거나 볼 권한이 없음")); });
  } catch (e) {
    if (mine !== drawing) return;
    if (e.status === 401) return boot();
    openApp(); setHTML($("#view"), empty(`불러오지 못함: ${esc(e.message)}`)); routeKey = "";
  }
}
const setQuery = (patch) => { const r = route(); location.hash = link(r.page + (r.id ? `/${r.id}` : ""), { ...r.q, ...patch }); };

// ---- 로그인, 가입, 초대, 승인 대기
let door = "login";
function drawGate(kind) {
  const night = `<div class="sky">${quietSky()}</div><div class="creed"><div class="brand"><i>${icon(ICON.brand)}</i>개발 통합 관리</div><h1>${CREED.join("<br>")}</h1><p>서로를 의심하지 않고 끝까지 같이 가는 사람들</p></div>`, pass = (label, name, auto, note = "") => `<label class="field">${label}<input name="${name}" type="password" required ${auto === "new-password" ? 'minlength="10"' : ""} autocomplete="${auto}">${note ? `<small>${note}</small>` : ""}</label>`;
  const body = {
    login: `<label class="field">이름<input name="name" required autocomplete="username"></label>${pass("비밀번호", "password", "current-password")}<p class="err" role="alert"></p><button class="primary">로그인</button>`,
    signup: `<label class="field">이름<input name="name" required maxlength="40" autocomplete="username"></label><label class="field">GitHub 커밋 이름<input name="git_name" maxlength="80" autocomplete="off"><small>git config user.name 값. 관리자가 확인한 뒤 연결됨</small></label>${pass("비밀번호", "password", "new-password", "10자 이상")}<p class="err" role="alert"></p><button class="primary">가입하고 승인 요청</button>`,
    invite: `${pass("새 비밀번호", "password", "new-password", "10자 이상. 다음부터 이름과 이 비밀번호로 로그인")}<p class="err" role="alert"></p><button class="primary">시작하기</button>`,
  };
  const gate = $("#gate");
  wipe(); $("#app").hidden = true; gate.hidden = false; document.title = "개발 통합 관리";
  gate.innerHTML = `${night}<div class="card door">${kind === "pending" ? `<h2>승인을 기다리는 중</h2><p>관리자가 프로젝트 권한을 주면 이 화면이 자동으로 바뀜</p><p class="notice" style="margin-top:18px">${esc(state.me.name)} 이름으로 요청함</p><button class="primary" data-logout>로그아웃</button>`
    : kind === "invite" ? `<h2>초대받은 계정 시작하기</h2><p>비밀번호를 정하면 바로 들어감</p><form>${body.invite}</form>`
      : `<div class="seg"><button data-door="login" aria-pressed="${kind === "login"}">로그인</button><button data-door="signup" aria-pressed="${kind === "signup"}">처음 가입</button></div><form>${body[kind]}</form>`}</div>`;
  const form = $("form", gate);
  if (form) form.onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(form)), go = $(".primary", form);
    go.disabled = true;
    try {
      if (kind === "invite") { await post("invite/accept", { token: location.hash.slice("#/invite/".length), password: v.password }); history.replaceState(null, "", "#/"); } else await post(kind, v);
      await boot();
    } catch (err) { $(".err", form).textContent = err.message; go.disabled = false; }
  };
}
async function boot() {
  if (location.hash.startsWith("#/invite/")) return drawGate("invite");
  try { state.me = await get("me", { project: "" }); } catch (e) { state.me = null; drawGate(door); if (e.status !== 401) $("#gate .door").innerHTML = `${empty("서버에 연결할 수 없음. 서버가 켜져 있는지 확인")}`; return; }
  if (state.me.pending) return drawGate("pending");
  await draw(true);
}

// ---- 사용자 추가, 권한, 연결
const modal = $("#modal");
const account = (id) => state.admin?.items.find((u) => u.id === Number(id));
const save = (u, patch) => post("users", { id: u.id, name: u.name, git_names: u.git_names, active: !!u.active, role: u.role, projects: u.projects, ...patch });
const openModal = (html) => { modal.innerHTML = html; if (!modal.open) modal.showModal(); };
function editUser(id) {
  const fresh = id === "new", u = fresh ? { name: "", git_names: [], active: 1, role: "member", projects: [] } : account(id);
  openModal(`<form method="dialog"><h2>${fresh ? "개발자 추가" : "개발자 수정"}</h2>
    <label class="field">이름<input name="name" required maxlength="40" value="${esc(u.name)}" autocomplete="off"></label>
    <label class="field">GitHub 커밋 이름<input name="git" value="${esc(u.git_names.join(", "))}" autocomplete="off"><small>git config user.name 값. 여러 개면 쉼표로 구분</small></label>
    <label class="field">역할<select name="role"><option value="member">개발자: 권한을 준 프로젝트만 봄</option><option value="admin"${u.role === "admin" ? " selected" : ""}>관리자: 모든 프로젝트를 보고 권한을 줌</option></select></label>
    ${fresh ? `<div class="field">볼 수 있는 프로젝트<div class="chips">${state.admin.projects.map((p) => `<label class="check"><input type="checkbox" name="p" value="${esc(p.id)}">${proj(p.id)}</label>`).join("")}</div></div>` : `<label class="check" style="margin-top:16px"><input type="checkbox" name="off"${u.active ? "" : " checked"}>화면에서 숨기고 접속과 기록을 막기</label><small style="display:block;margin:4px 0 0 26px">초대와 연결 키도 없어짐. 다시 켜면 새로 만들어야 함</small>`}
    <p class="err" role="alert"></p><div class="acts"><button type="button" class="outline" data-close>취소</button><button class="primary">${fresh ? "추가하고 초대 링크 만들기" : "저장"}</button></div></form>`);
  $("form", modal).onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    try {
      const out = await save(u, { name: f.get("name"), git_names: f.get("git").split(",").map((s) => s.trim()).filter(Boolean), role: f.get("role"), active: !f.get("off"), ...(fresh && { projects: f.getAll("p") }) });
      await draw(true);
      if (fresh) await showInvite(out.id); else modal.close();
    } catch (err) { $(".err", modal).textContent = err.message; }
  };
}
function removeUser(id) { // 되돌릴 수 없는 일이라 무엇이 사라지는지 먼저 보여 주고, 기록이 있으면 이름을 적어야 눌린다
  const u = account(id), n = u.prompts || 0, typed = n > 0 || u.minutes > 0;
  openModal(`<form method="dialog"><h2>${esc(u.name)} 삭제</h2><p>이 화면에서는 되돌릴 수 없음</p>
    <div class="split"><div><h3>지워지는 것</h3><ul class="bul"><li>로그인, 프로젝트 권한, 초대, 연결 키</li><li>${n ? `프롬프트 ${int(n)}개와 고친 파일, 토큰 기록` : "쌓인 프롬프트 기록은 없음"}</li>${u.minutes ? `<li>개발 시간 ${hours(u.minutes)}</li>` : ""}</ul></div>
    <div><h3>남는 것</h3><ul class="bul"><li>GitHub에 올린 커밋. 이름만 '누구인지 모르는 커밋'으로 옮겨짐</li><li>서버의 백업 30일</li></ul></div></div>
    ${typed ? `<label class="field">확인을 위해 이름 적기<input name="name" autocomplete="off" placeholder="${esc(u.name)}"></label>` : ""}
    <p class="err" role="alert"></p><div class="acts"><button type="button" class="outline" data-close>취소</button>${u.active && !(u.pending && (u.claim || u.has_password)) ? `<button type="button" class="outline" data-hide="${u.id}">지우지 않고 숨기기</button>` : ""}<button class="danger"${typed ? " disabled" : ""}>삭제</button></div></form>`);
  const form = $("form", modal), go = $(".danger", form);
  if (typed) form.elements.name.oninput = (e) => { go.disabled = e.target.value.trim() !== u.name; };
  form.onsubmit = async (e) => {
    e.preventDefault(); go.disabled = true;
    try { await post("users", { id: u.id, action: "delete" }); modal.close(); await draw(true); } catch (err) { $(".err", form).textContent = err.message; go.disabled = false; }
  };
}
const here = () => (["127.0.0.1", "localhost"].includes(location.hostname) ? "https://팀원용주소" : location.origin);
const away = () => (here() === location.origin ? "" : `<p class="notice" style="margin-top:12px">지금은 이 PC에서만 열려 있음. '팀원용주소'를 실제로 연 주소로 바꿔서 보내야 함. 여는 방법은 <code>devboard/HOSTING.md</code></p>`);
async function showInvite(id) {
  const out = await post("invite", { id: Number(id) });
  openModal(`<h2>${esc(account(id)?.name)} 초대 링크</h2><p style="margin-top:6px">본인에게만 보내기. 한 번만 쓸 수 있고 ${when(out.expires)}에 만료됨</p><div class="cmd" id="cmd">${esc(here() + out.path)}</div>${away()}<div class="acts"><button class="outline" data-copy>복사</button><button class="primary" data-close>닫기</button></div>`);
}
async function showKey(id) {
  const who = account(id) || state.me, seen = who.role === "admin" ? projects() : projects().filter((p) => who.projects.includes(p.id));
  if (who.has_key && !confirm(`${who.name}의 새 키를 만들면 전에 준 키는 못 씁니다. 만들까요?`)) return;
  const { key } = await post("users", { action: "key", id: Number(id) });
  openModal(`<h2>${esc(who.name)} PC 연결</h2><p style="margin-top:6px">그 PC에서 한 번만 실행. 키는 지금만 보임</p>
    <div class="cmd" id="cmd">curl -s ${esc(here())}/collect.py -o ~/devboard_collect.py
python3 ~/devboard_collect.py --server ${esc(here())} --key ${esc(key)} ${seen.map((p) => `--root "${esc(p.name)} 폴더"`).join(" ")} --watch</div>
    <p class="muted">폴더 자리에는 그 PC의 프로젝트 폴더 주소를 넣음. 다음부터는 <code>python3 ~/devboard_collect.py --watch</code></p>${away()}
    <div class="acts"><button class="outline" data-copy>명령 복사</button><button class="primary" data-close>닫기</button></div>`);
}

// ---- 이벤트
addEventListener("hashchange", () => (location.hash.startsWith("#/invite/") || !state.me ? boot() : draw()));
addEventListener("resize", () => { if (state.board) fitCharts(); });
document.addEventListener("click", async (e) => {
  const row = e.target.closest("tr[data-go]");
  if (row && !e.target.closest("a, button")) { location.hash = row.dataset.go; return; }
  const b = e.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  try {
    if ("project" in d) { state.project = d.project; remember("project", d.project); state.detail = ""; state.seen.clear(); state.stars = null; routeKey = ""; const r = route(); if (r.q.p || r.q.id || r.q.sha || r.q.area) setQuery({ p: "", id: "", sha: "", area: "" }); draw(true); }
    else if (d.days) { state.days = d.days; remember("days", d.days); state.detail = ""; draw(true); }
    else if (d.metricPick) { state.metric = d.metricPick; draw(); }
    else if (d.span) { state.span = d.span; state.picked = ""; draw(); }
    else if (d.day) { const next = d.day === "0" ? today() : moveDay(state.day || today(), Number(d.day) * Number(state.span)); state.day = next >= today() ? "" : next; state.picked = ""; draw(); }
    else if (d.seg) {
      state.picked = d.seg;
      if (!document.getElementById(`s${d.seg}`)) { const at = isoDay(Number(d.seg.split("-").at(-1))); state.span = "1"; state.day = at === today() ? "" : at; location.hash = "#/when"; await new Promise((ok) => setTimeout(ok, 60)); }
      await draw();
      document.getElementById(`s${d.seg}`)?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    } else if (d.door) { door = d.door; drawGate(door); }
    else if ("logout" in d) { await post("logout", {}); state.me = null; drawGate((door = "login")); }
    else if (d.edit) editUser(d.edit);
    else if (d.remove) removeUser(d.remove);
    else if (d.hide) { await save(account(d.hide), { active: false }); modal.close(); await draw(true); }
    else if (d.invite) await showInvite(d.invite);
    else if (d.key) { await showKey(d.key); draw(true); }
    else if (d.grant) { const u = account(d.grant), has = u.projects.includes(d.to); b.disabled = true; await save(u, { projects: has ? u.projects.filter((p) => p !== d.to) : [...u.projects, d.to] }); await draw(true); }
    else if ("close" in d) modal.close();
    else if ("copy" in d) { await navigator.clipboard.writeText($("#cmd").textContent); b.textContent = "복사됨"; }
  } catch (err) { b.disabled = false; openModal(`<h2>처리하지 못함</h2><p style="margin-top:8px">${esc(err.message)}</p><div class="acts"><button class="primary" data-close>닫기</button></div>`); }
});
document.addEventListener("submit", async (e) => {
  const id = e.target.dataset?.approve;
  if (!id) return;
  e.preventDefault();
  const f = new FormData(e.target), u = account(id), err = $(".err", e.target), list = f.getAll("p");
  const say = (text) => { err.hidden = false; err.textContent = text; };
  if (!list.length) return say("볼 수 있는 프로젝트를 하나 이상 고르기");
  try { await save(u, { projects: list, git_names: f.get("claim") ? [...new Set([...u.git_names, u.claim])] : u.git_names }); document.activeElement.blur(); await draw(true); } catch (x) { say(x.message); }
});
let typing;
document.addEventListener("input", (e) => { if ("q" in e.target.dataset) { clearTimeout(typing); typing = setTimeout(() => setQuery({ q: e.target.value, id: "", sha: "" }), 250); } });
document.addEventListener("change", (e) => { const f = e.target.dataset.f, v = e.target.value; if (f) setQuery({ ...(f === "area" ? { p: v.split(":")[0], area: v.split(":")[1] || "" } : { [f]: v }), id: "", sha: "" }); });
document.addEventListener("toggle", async (e) => {
  const el = e.target;
  if (!el.dataset?.diff || !el.open || el.dataset.done) return;
  el.dataset.done = "1";
  const slot = $(".wait", el);
  try { const d = await get("diff", { sha: el.dataset.sha, file: el.dataset.diff, project: "" }); slot.outerHTML = d.patch ? diff(d.patch) + (d.cut ? '<p class="muted">길어서 앞부분만 표시</p>' : "") : '<p class="muted">글자로 볼 수 없는 파일</p>'; }
  catch (err) { slot.textContent = err.message; }
}, true);
const tip = $("#tip");
const showTip = (g, x, y) => { tip.innerHTML = g.dataset.tip; tip.hidden = false; tip.style.left = `${Math.min(innerWidth - tip.offsetWidth - 8, Math.max(8, x + 14))}px`; tip.style.top = `${y - tip.offsetHeight - 14 < 8 ? y + 22 : y - tip.offsetHeight - 14}px`; };
document.addEventListener("pointermove", (e) => { const g = e.target.closest?.("[data-tip]"); if (g) showTip(g, e.clientX, e.clientY); else tip.hidden = true; });
addEventListener("scroll", () => { tip.hidden = true; }, true);
document.addEventListener("focusin", (e) => { const g = e.target.closest?.("[data-tip]"); if (g) { const b = g.getBoundingClientRect(); showTip(g, b.left, b.top); } else tip.hidden = true; });

let minute = "";
async function pulse() {
  try {
    if (state.me?.pending) { if (!(await get("me", { project: "" })).pending) await boot(); }
    else if (state.me && state.board) {
      const p = await get("pulse"), sig = `${p.rev}|${p.live}|${p.error}`;
      if (!document.hidden && (sig !== state.sig || minute !== clock(nowTs()))) { const same = !state.sig && p.rev === state.board.rev; state.sig = sig; minute = clock(nowTs()); if (!same) await draw(true); } // 처음에는 방금 그린 것과 같은 판인지 본다
    }
  } catch (e) { if (e.status === 401 && state.me) await boot(); /* 그 밖에는 서버가 다시 켜지면 다음 차례에 이어진다 */ }
  setTimeout(pulse, 2000);
}
boot().then(pulse);
