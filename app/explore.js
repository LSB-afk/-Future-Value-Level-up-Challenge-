// 점검 기록은 이 탭에서만 유지한다. 단지 전체나 주변 동네에 매물 등급을 부여하지 않는다.
const reviewMap = (() => {
  const grades = { danger: "위험", caution: "주의", safe: "안심", none: "점검 전" };
  const severity = ["danger", "caution", "safe", "none"];
  const entries = new Map();
  const summaries = new Map();
  const storageKey = "fithome.checked-map.v1";
  const keyOf = ({ id, listingId }) => JSON.stringify([id, listingId || null]);
  const highest = (values) => severity.find(grade => values.includes(grade)) || "none";
  const gradeFor = id => summaries.get(id) || "none";
  const badge = grade => `<span class="review-label" data-grade="${grade}">${grades[grade]}</span>`;
  const valid = item => item && typeof item.id === "string" && item.id && severity.slice(0, 3).includes(item.grade)
    && typeof item.time === "number" && Date.now() - item.time < 86400000 && item.time <= Date.now();
  try {
    for (const item of JSON.parse(sessionStorage.getItem(storageKey) || "[]")) {
      if (valid(item)) entries.set(keyOf(item), item);
    }
  } catch { /* Private browsing may disable storage. */ }

  function reviewTitle(item) {
    if (item.deposit10k && item.deposit10k !== item.sourceDeposit10k) {
      return "입력 보증금 " + formatMoney10k(item.deposit10k);
    }
    return item.title || "단지 기준";
  }

  function update() {
    summaries.clear();
    for (const item of entries.values()) {
      if (!valid(item)) entries.delete(keyOf(item));
      else summaries.set(item.id, highest([gradeFor(item.id), item.grade]));
    }
    try { sessionStorage.setItem(storageKey, JSON.stringify([...entries.values()])); } catch { /* In-memory only. */ }
    const rows = [...entries.values()].reverse();
    document.getElementById("reviewCount").textContent = rows.length;
    document.getElementById("clearReviews").hidden = !rows.length;
    const list = document.getElementById("reviewItems");
    list.innerHTML = rows.length ? rows.map((item, i) => `
      <button type="button" data-review="${i}">
        <span>${escapeHtml(item.name)}<small>${escapeHtml(reviewTitle(item))} · ${new Date(item.time).toLocaleTimeString("ko-KR", {hour:"2-digit",minute:"2-digit"})}</small></span>
        ${badge(item.grade)}
      </button>`).join("") : "<p>매물에서 전세 점검을 열면 이곳에 기록됩니다.</p>";
    list.onclick = e => {
      const target = e.target.closest("[data-review]");
      if (!target) return;
      document.getElementById("reviewHistory").open = false;
      document.querySelector("#reviewHistory summary").focus({preventScroll:true});
      const item = rows[target.dataset.review];
      const listing = item.listingId ? {id:item.listingId, title:item.title} : null;
      window.FitHomeReport.open({id:item.id, listing, deposit10k:item.sourceDeposit10k ?? null});
    };
  }

  function marker(item, selected) {
    const grade = gradeFor(item.id);
    const title = `${item.name} · ${grade === "none" ? grades.none : "점검 기록 중 " + grades[grade]}`;
    return {
      title, alt: title, reviewGrade: grade, zIndexOffset: selected ? 1000 : grade === "none" ? 0 : 500,
      icon: L.divIcon({
        className: "property-price-wrapper",
        html: `<span class="property-price-marker${selected ? " is-selected" : ""}" data-grade="${grade}">
          <span class="property-home-icon" aria-hidden="true">
            ${grade === "none" ? '<svg viewBox="0 0 24 24" focusable="false"><path d="M3 11 12 3l9 8v10h-6v-7H9v7H3Z" fill="currentColor"/></svg>' : grades[grade]}
          </span></span>`,
        iconSize:[38,44], iconAnchor:[19,41], popupAnchor:[0,-38]
      })
    };
  }

  function clusterDot(grade) {
    return grade === "none" ? "" : `<i class="review-dot" data-grade="${grade}" title="점검 기록 중 ${grades[grade]}" aria-label="점검 기록 중 ${grades[grade]}"></i>`;
  }
  function searchInit() {
    const search = document.getElementById("complexSearch");
    const list = document.getElementById("complexResults");
    const normalize = value => (value || "").normalize("NFC").toLowerCase().replace(/\s/g,"");
    let results = [];
    function hide() {
      list.hidden = true;
      search.setAttribute("aria-expanded","false");
    }
    function show() {
      const term = normalize(search.value);
      results = term ? state.apartmentCandidates.filter(item =>
        [item.name,item.address,item.dong].some(v => normalize(v).includes(term))).slice(0,8) : [];
      list.hidden = false;
      search.setAttribute("aria-expanded","true");
      list.innerHTML = results.map((item,i) => `<button type="button" data-complex="${i}">
        <strong>${escapeHtml(item.name)}</strong><small>${escapeHtml(item.address || item.district)}</small>
      </button>`).join("") || `<p>${term ? "일치하는 단지가 없습니다. 도로명이나 동 이름을 확인하세요." : "대전 아파트 " + formatNumber(state.apartmentCandidates.length) + "개 단지에서 검색합니다."}</p>`;
    }
    function choose(item) {
      if (!item) return;
      hide();
      search.value = item.name;
      search.blur();
      if (state.mapMode !== "normal") setMapMode("normal");
      if (state.results.some(row => row.id === item.id)) {
        selectApartmentMatch(item.id, {source:"map", openDetailPanel:true});
      } else {
        openApartmentFeatureDetail(item);
        state.map?.instance?.setView([item.lat,item.lng], 17, {animate:false});
      }
      document.querySelector("#closeSubpanelButton")?.focus({preventScroll:true});
    }
    search.addEventListener("input", show);
    search.addEventListener("focus", show);
    list.addEventListener("click", e => choose(results[e.target.closest("[data-complex]")?.dataset.complex]));
    search.parentElement.addEventListener("keydown", e => {
      if (e.isComposing) return;
      if (e.key === "Escape") { search.focus(); hide(); }
      if (e.key === "Enter" && e.target === search && !list.hidden) choose(results[0]);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) show();
        const buttons = [search,...list.querySelectorAll("button")];
        const index = buttons.indexOf(e.target) + (e.key === "ArrowDown" ? 1 : -1);
        buttons[(index + buttons.length) % buttons.length].focus();
      }
    });
    search.parentElement.addEventListener("focusout", e => { if (!search.parentElement.contains(e.relatedTarget)) hide(); });
    document.addEventListener("pointerdown", e => {
      if (!search.parentElement.contains(e.target)) hide();
      const history = document.getElementById("reviewHistory");
      if (!history.contains(e.target)) history.open = false;
    });
  }

  function refresh() {
    update();
    renderMap();
    renderCards();
    const grade = gradeFor(state.selectedId);
    for (const badgeNode of document.querySelectorAll(".contract-overview .review-label, .precheck .review-label")) {
      badgeNode.textContent = grades[grade];
      badgeNode.dataset.grade = grade;
    }
    for (const line of document.querySelectorAll(".checked-brief")) line.hidden = grade === "none";
    for (const button of document.querySelectorAll("[data-listing-action=report]")) {
      const status = button.closest(".fh-listing").querySelector(".fh-listing-status");
      const current = listingGrade(button.dataset.id, button.dataset.listingId, Number(button.dataset.deposit));
      status.innerHTML = current === "none" ? "" : badge(current);
    }
    if (state.bookmarks.panelOpen) renderBookmarkPanel();
  }

  function listingGrade(id, listingId, deposit) {
    const item = entries.get(keyOf({id,listingId}));
    return item && item.sourceDeposit10k === deposit && item.deposit10k === deposit ? item.grade : "none";
  }

  function reconcileFeed({ id, listingFeed }) {
    if (listingFeed?.mode !== "live") return;
    const previous = entries.size;
    for (const [key, entry] of entries) {
      if (entry.id !== id || !entry.listingId?.startsWith("feed-")) continue;
      if (!listingFeed.items.some(row => row.id === entry.listingId && row.deposit10k === entry.sourceDeposit10k)) entries.delete(key);
    }
    if (entries.size !== previous) refresh();
  }

  function bindAddressCheck() {
    const dialog = document.getElementById("addressCheckDialog");
    const form = document.getElementById("addressCheckForm");
    const error = form.querySelector("[role=alert]");
    document.getElementById("checkAddress").onclick = () => {
      error.hidden = true;
      form.reset();
      dialog.showModal();
    };
    form.querySelector("[data-dismiss]").onclick = () => dialog.close();
    form.onsubmit = async event => {
      event.preventDefault();
      const data = new FormData(form);
      dialog.close();
      try {
        await window.FitHomeReport.openAddress(data.get("address"), data.get("housingType"));
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
        dialog.showModal();
      }
    };
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindAddressCheck();
    searchInit();
    update();
    const workspace = document.getElementById("recommend");
    function switchView(map) {
      workspace.classList.toggle("mobile-map", map);
      state.map?.instance?.invalidateSize({pan:false});
      document.querySelector(map ? "[data-show-filters]" : "[data-show-map]").focus();
    }
    document.querySelector("[data-show-map]").onclick = () => switchView(true);
    document.querySelector("[data-show-filters]").onclick = () => switchView(false);
    document.getElementById("refreshButton").addEventListener("click", () => { document.getElementById("complexSearch").value = ""; });
    document.getElementById("clearReviews").onclick = () => {
      entries.clear();
      refresh();
    };
    document.addEventListener("click", e => {
      const action = e.target.closest("[data-detail-tab]");
      if (action) activateDetailSubpanelTab(action.dataset.detailTab);
      if (e.target.closest("[data-ask-about]")) openAgentPanel();
    });
    window.addEventListener("fithome:listing-status", event => reconcileFeed(event.detail));
    window.addEventListener("fithome:verdict", ({ detail }) => {
      const {id, listingId, grade, deposit10k, sourceDeposit10k, title} = detail;
      const apartment = state.apartmentCandidates.find(a => a.id === id);
      if (!apartment || !severity.slice(0,3).includes(grade)) return;
      const row = {id, listingId, grade, deposit10k, sourceDeposit10k, name:apartment.name, title, time:Date.now()};
      entries.delete(keyOf(row));
      entries.set(keyOf(row),row);
      refresh();
    });
    window.addEventListener("pageshow", () => {
      if ([...entries.values()].some(row => !valid(row))) refresh();
    });
    setInterval(() => {
      if ([...entries.values()].some(row => !valid(row))) refresh();
    }, 60000);
  });
  return { gradeFor, highest, badge, marker, clusterDot, grades, listingGrade, reconcileFeed };
})();
