// 나의 주거 조건: 문장을 조건표로 바꾸고, 단지마다 맞는지와 방문할 때 물어볼 것을 보여 준다.
// 표에 보이는 조건이 곧 추천에 쓰는 조건이다. 순위는 사용자가 '추천 단지 보기'를 눌러야 바뀐다.
const lifeProfile = (() => {
  const LIMITS = { distance: [200, 300, 500, 800, 1000, 1600, 2000], age: [5, 10, 15, 20, 30] };
  const LEVELS = { must: "필수", prefer: "선호" };
  const byId = (id) => document.getElementById(id);
  // 서버 목록(api/life_profile.py)을 받기 전이나 서버가 없을 때 쓰는 기본 항목. 기준 거리는 서버와 같아야 한다.
  let catalog = [["medical", "병원", 1600], ["education", "초·중·고", 800], ["park", "공원", 800]]
    .map(([key, label, limit]) => ({ key, label, kind: "distance", limit, questions: [] }));
  let currentYear = 0;
  let includesMaintenance = false;
  let readId = 0;
  let engine = "";  // 문장을 어디로 보내는지 화면에 알린 뒤에만 채운다. 비어 있으면 AI를 부르지 않는다.

  const scored = () => state.lifeConditions.filter((item) => item.kind !== "ask");
  const queryValue = () => scored().map((item) => `${item.key}:${item.level}:${item.limit}`).join(",");
  const valueText = (kind, value) => kind === "age" ? `${formatNumber(value)}년` : formatDistance(value);
  const defaults = (keys) => keys.map((key) => catalog.find((item) => item.key === key)).filter(Boolean)
    .map((item) => ({ ...item, level: "prefer" }));

  // api/movevalue_api.py의 fit_items·fit_scores와 같은 식. 0이면 100점, 기준값이면 0점, 자료가 없으면 점수를 내지 않는다.
  function fitItems(home, conditions) {
    return conditions.map(({ key, label, kind, level, limit }) => {
      const [name, value] = kind === "age"
        ? ["", home.approvalYear ? Math.max(0, currentYear - home.approvalYear) : null]
        : home.nearby?.[key] || ["", null];
      return {
        key, label, kind, level, limit, name, value,
        score: value == null ? null : Math.round(clamp(100 * (1 - value / limit))),
        status: value == null ? "unknown" : value <= limit ? "pass" : "fail"
      };
    });
  }

  function fitScores(home) {
    const chosen = scored();
    const weights = { medical: state.preferMedical ? 3 : 1, education: state.preferEducation ? 2 : 1 };
    const items = fitItems(home, chosen.length ? chosen : defaults(["medical", "education"]))
      .map((item) => ({ ...item, weight: chosen.length ? 1 : weights[item.key] }));
    const park = items.find((item) => item.key === "park") || fitItems(home, defaults(["park"]))[0];
    const pick = (field) => Object.fromEntries(items.map((item) => [item.key, item[field]]));
    const must = items.filter((item) => item.level === "must");
    return {
      items, park, service: weightedMatchScore(pick("score"), pick("weight")).total,
      missed: must.filter((item) => item.status === "fail").length,
      unknown: must.filter((item) => item.status === "unknown").length
    };
  }

  function changed() {
    renderRows();
    scheduleRefresh();
  }

  function renderRows() {
    byId("lifeRows").innerHTML = state.lifeConditions.map((item, index) => {
      const label = escapeHtml(item.label);
      const limits = item.kind === "ask" ? [] : [...new Set([...LIMITS[item.kind], item.limit])].sort((a, b) => a - b);
      const controls = item.kind === "ask" ? `<span class="life-ask">방문할 때 확인</span>` : `
        <select data-life-level="${index}" aria-label="${label} 중요도">${Object.entries(LEVELS).map(([key, text]) =>
          `<option value="${key}"${key === item.level ? " selected" : ""}>${text}</option>`).join("")}</select>
        <select data-life-limit="${index}" aria-label="${label} 기준">${limits.map((value) =>
          `<option value="${value}"${value === item.limit ? " selected" : ""}>${valueText(item.kind, value)} 안</option>`).join("")}</select>`;
      return `<li>
        <div class="life-name"><strong>${label}</strong>${item.source === "ai" ? "<small>문맥으로 추정</small>" : ""}
          ${item.quote ? `<q>${escapeHtml(item.quote)}</q>` : ""}</div>
        ${controls}
        <button type="button" data-life-remove="${index}" aria-label="${label} 조건 빼기">×</button>
      </li>`;
    }).join("");
    const rest = catalog.filter((item) => !state.lifeConditions.some((chosen) => chosen.key === item.key));
    byId("lifeAdd").innerHTML = `<option value="">조건 직접 추가</option>${rest.map((item) =>
      `<option value="${item.key}">${escapeHtml(item.label)}${item.kind === "ask" ? " (방문 질문)" : ""}</option>`).join("")}`;
    byId("lifeAdd").hidden = !rest.length;
    byId("lifeClear").hidden = !state.lifeConditions.length && !byId("lifeText").value;
    byId("lifeHelp").hidden = !scored().length;
    // 생활 조건을 고르면 병원·학교 기본 선택 대신 고른 조건으로만 계산한다.
    document.querySelector(".facility-preferences").hidden = Boolean(scored().length);
  }

  // 문장에 나온 예산·통근 수단·목적지는 원래 있던 입력칸에 채워 사용자가 그 자리에서 고치게 한다.
  function fillForm(result) {
    const filled = [];
    includesMaintenance = Boolean(result.budget?.includesMaintenance);
    if (result.budget) {
      setBudgetMode(result.budget.mode, { refresh: false });
      const { step } = budgetConfig();
      setBudget(Math.floor(result.budget.value10k / step) * step, { refresh: false });  // 말한 금액을 넘지 않게 내린다.
      filled.push(`${budgetConfig().shortLabel} 예산 ${formatBudgetValue(state.budget)}`);
    }
    if (result.commuteMode && result.commuteMode.value !== state.commuteMode) {
      const untouched = JSON.stringify(state.weights) === JSON.stringify(matchDefaultWeights());
      state.commuteMode = state.route.transportMode = result.commuteMode.value;
      if (untouched) applyPersonaDefaultWeights(state.persona, false);  // 사용자가 고친 비중은 그대로 둔다.
    }
    if (result.commuteMode) filled.push(result.commuteMode.value === "car" ? "자동차" : "대중교통");
    if (result.destination) {
      setDestinationFromSuggestion({ ...result.destination, selectable: true });
      filled.push(`목적지 ${result.destination.label}`);
    }
    return filled;
  }

  function renderNotes(result, filled) {
    const lines = [];
    if (filled.length) lines.push(`아래 칸에 채웠습니다: ${filled.join(", ")}.`);
    if (result.skipped.length) lines.push(`필요 없다고 하신 조건은 뺐습니다: ${result.skipped.map((item) => item.label).join(", ")}.`);
    const outside = result.outside.filter((name) => !result.unread.some((line) => line.includes(name)));
    if (outside.length) lines.push(`아직 추천에 쓰지 못하는 내용입니다: ${outside.join(", ")}.`);
    if (result.unread.length) lines.push(`조건으로 바꾸지 못한 말입니다: ${result.unread.map((line) => `“${line}”`).join(" ")}`);
    if (!state.lifeConditions.length && !filled.length) lines.push("찾은 조건이 없습니다. 아래 목록에서 직접 추가할 수 있습니다.");
    byId("lifeNotes").innerHTML = lines.map((line) => `<li>${escapeHtml(line)}</li>`).join("");
  }

  async function request(text, ai) {
    const response = await fetch("/api/life-profile", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, ai })
    }).catch(() => { throw new Error("서버에 연결하지 못했습니다. 조건은 아래 목록에서 직접 추가할 수 있습니다."); });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "조건을 정리하지 못했습니다.");
    return payload;
  }

  // 규칙 결과를 바로 보여 준 뒤, AI가 있으면 규칙이 못 읽은 말에서만 조건을 더 찾는다.
  async function read() {
    const id = ++readId;
    const text = byId("lifeText").value;
    const status = byId("lifeStatus");
    byId("lifeRead").disabled = true;
    status.textContent = "조건을 정리하고 있습니다.";
    try {
      const first = await request(text, false);
      if (id !== readId) return;
      const found = new Set(first.conditions.map((item) => item.key));
      // 문장을 고쳐 다시 읽어도 사용자가 직접 추가한 조건은 남긴다.
      state.lifeConditions = [...first.conditions, ...state.lifeConditions.filter((item) => item.source === "user" && !found.has(item.key))];
      const filled = fillForm(first);
      changed();
      renderNotes(first, filled);
      byId("lifeRead").disabled = false;
      const ask = engine && first.unread.length;
      status.textContent = ask ? "문맥을 더 살펴보고 있습니다. 기다리지 않고 추천을 받아도 됩니다." : "";
      if (!ask) return;
      const second = await request(text, engine).catch(() => first);
      if (id !== readId) return;
      const extra = second.conditions.filter((item) => !found.has(item.key) && !state.lifeConditions.some((row) => row.key === item.key));
      status.textContent = "";
      if (!extra.length) return;
      if (state.hasMatched) {  // 이미 받은 추천을 지우지 않는다.
        status.textContent = `더 찾은 조건: ${extra.map((item) => item.label).join(", ")}. 필요하면 목록에서 추가하세요.`;
        return;
      }
      state.lifeConditions = [...state.lifeConditions, ...extra];
      changed();
      renderNotes(second, filled);
    } catch (error) {
      if (id === readId) status.textContent = error.message;
    } finally {
      if (id === readId) byId("lifeRead").disabled = false;
    }
  }

  function clear() {
    readId += 1;
    state.lifeConditions = [];
    includesMaintenance = false;
    byId("lifeText").value = "";
    byId("lifeStatus").textContent = "";
    byId("lifeNotes").innerHTML = "";
    byId("lifeRead").disabled = false;
    changed();
  }

  async function init() {
    byId("lifeRead").addEventListener("click", read);
    byId("lifeClear").addEventListener("click", clear);
    byId("lifeText").addEventListener("input", () => { byId("lifeClear").hidden = !state.lifeConditions.length && !byId("lifeText").value; });
    byId("lifeAdd").addEventListener("change", (event) => {
      const item = catalog.find((entry) => entry.key === event.target.value);
      if (!item) return;
      state.lifeConditions = [...state.lifeConditions, { ...item, level: "prefer", quote: "", source: "user" }];
      changed();
    });
    byId("lifeRows").addEventListener("change", ({ target }) => {
      const index = Number(target.dataset.lifeLevel ?? target.dataset.lifeLimit);
      const change = target.dataset.lifeLevel != null ? { level: target.value } : { limit: Number(target.value) };
      state.lifeConditions = state.lifeConditions.map((item, i) => i === index ? { ...item, ...change } : item);
      scheduleRefresh();
    });
    byId("lifeRows").addEventListener("click", ({ target }) => {
      if (target.dataset.lifeRemove == null) return;
      state.lifeConditions = state.lifeConditions.filter((_, i) => i !== Number(target.dataset.lifeRemove));
      changed();
      byId("lifeAdd").focus();
    });
    nodes.detailContent.addEventListener("click", async ({ target }) => {
      if (!target.matches("[data-copy-questions]")) return;
      const text = [...nodes.detailContent.querySelectorAll(".visit-questions li")].map((line, i) => `${i + 1}. ${line.textContent}`).join("\n");
      target.textContent = await copyTextToClipboard(text) ? "복사했습니다" : "복사하지 못했습니다";
    });
    try {
      const payload = await fetchJson("/api/life-conditions");
      catalog = payload.conditions;
      currentYear = payload.currentYear;
      byId("lifeText").maxLength = payload.maxText;
      renderRows();
    } catch {
      byId("lifeProfile").hidden = true;  // 서버가 없으면 문장을 읽을 수 없다.
      return;
    }
    const status = await fetchJson("/api/agent-status").catch(() => ({}));
    if (!status.available) return;
    if (status.backend !== "ollama" || !status.local) {
      byId("lifePrivacy").textContent = `문장은 저장하지 않지만, 조건을 찾으려고 ${status.backend === "claude" ? "외부 AI(Anthropic Claude)로" : "외부 AI 서버로"} 보냅니다. 이름이나 연락처는 적지 마세요.`;
    }
    engine = status.backend;
  }

  // --- 단지 상세와 목록 ---

  function cardText(item) {
    if (!scored().length || !item.fitItems) return "";
    const must = (status) => item.fitItems.filter((fit) => fit.level === "must" && fit.status === status).map((fit) => fit.label).join(", ");
    const rough = item.coordinatePrecision === "street" && item.fitItems.some((fit) => fit.kind === "distance") ? " (위치 대략값)" : "";
    if (must("fail")) return `필수 조건 안 맞음: ${must("fail")}${rough}`;
    if (must("unknown")) return `필수 조건 자료 없음: ${must("unknown")}`;
    return `생활 조건 ${item.fitItems.length}개 중 ${item.fitItems.filter((fit) => fit.status === "pass").length}개 맞음${rough}`;
  }

  function fitLine(item) {
    if (item.status === "unknown") return ["확인 필요", "자료 없음"];
    const what = item.kind === "age" ? `준공 ${valueText("age", item.value)}` : `${item.name} ${valueText(item.kind, item.value)}`;
    const over = item.value - item.limit;
    return item.status === "pass" ? ["맞음", `${what} (기준 ${valueText(item.kind, item.limit)})`]
      : ["안 맞음", `${what}. 기준보다 ${valueText(item.kind, over)} 더 ${item.kind === "age" ? "오래됐습니다" : "멉니다"}`];
  }

  function questionsFor(home) {
    const questions = state.lifeConditions.flatMap((item) => catalog.find((entry) => entry.key === item.key)?.questions || []);
    if (includesMaintenance && state.budgetMode === "monthly" && state.budget) {
      questions.unshift(`월세와 관리비를 더해 ${formatBudgetValue(state.budget)}을 넘지 않나요?`);
    }
    if (home.approvalYear && currentYear - home.approvalYear >= 25) {
      questions.push(`${home.approvalYear}년에 준공한 집입니다. 배관과 창호는 언제 바꿨나요? 물을 틀어 수압과 녹물을 확인할 수 있나요?`);
    }
    const far = fitItems(home, scored()).filter((item) => item.kind === "distance").map((item) => item.label);
    if (far.length) questions.push(`${far.join(", ")}까지 직접 걸어 보고 걸린 시간을 적어 두세요. 화면의 거리는 직선거리입니다.`);
    return questions;
  }

  function detailHtml(home) {
    if (!state.lifeConditions.length) return "";
    const items = fitItems(home, scored());
    const asks = state.lifeConditions.filter((item) => item.kind === "ask");
    const rows = items.map((item) => {
      const [result, detail] = fitLine(item);
      return `<li data-status="${item.status}"><strong>${escapeHtml(item.label)} <small>${LEVELS[item.level]}</small></strong>
        <b>${result}</b><span>${escapeHtml(detail)}</span></li>`;
    });
    if (asks.length) {
      rows.push(`<li data-status="unknown"><strong>${escapeHtml(asks.map((item) => item.label).join(", "))}</strong>
        <b>확인 필요</b><span>공개 자료가 없어 점수에 넣지 않았습니다.</span></li>`);
    }
    return `<section class="life-fit">
      <h3>나의 주거 조건</h3>
      <ul>${rows.join("")}</ul>
      ${home.coordinatePrecision === "street" && items.length ? "<p>이 단지는 위치가 대략값입니다. 실제 거리와 보통 100m, 많게는 500m까지 다를 수 있습니다.</p>" : ""}
      <p>생활 조건이 잘 맞아도 계약이 안전하다는 뜻은 아닙니다. 전세 점검은 따로 확인하세요.</p>
    </section>
    <section class="visit-questions">
      <h3>방문할 때 확인할 것</h3>
      <ol>${questionsFor(home).map((line) => `<li>${escapeHtml(line)}</li>`).join("")}</ol>
      <button type="button" class="ghost-button" data-copy-questions>질문 복사</button>
    </section>`;
  }

  return { init, scored, queryValue, fitScores, cardText, detailHtml, valueText };
})();
