(() => {
  const BROKER_NAMES = ["가람", "한빛", "새솔", "온누리", "보람", "다온"];
  const DIRECTIONS = ["남향", "남동향", "남서향", "동향"];
  const NOTES = ["도배·장판 신규", "채광 양호 · 조용한 동", "입주일 협의 가능", "역 도보권"];
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  function hash(text) {
    let h = 2166136261;
    for (const ch of String(text)) {
      h ^= ch.charCodeAt(0);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }
  function seeded(seed) {
    let x = seed || 1;
    return () => {
      x ^= x << 13;
      x ^= x >>> 17;
      x ^= x << 5;
      return ((x >>> 0) % 10000) / 10000;
    };
  }
  function money(value) {
    const amount = Math.round(Number(value) || 0);
    const eok = Math.floor(amount / 10000);
    const man = amount % 10000;
    if (eok && man) return `${eok}억 ${man.toLocaleString()}`;
    if (eok) return `${eok}억`;
    return `${man.toLocaleString()}만`;
  }

  function demoListings(detail) {
    const rand = seeded(hash(detail.id));
    const price = detail.price || {};
    const jeonse = Number(price.recentJeonse10k) || 20000;
    const areas = (detail.areaOptions || []).map((a) => Number(a.exclusiveM2)).filter(Boolean);
    const count = 2 + Math.floor(rand() * 3);
    return Array.from({ length: count }, (_, i) => {
      const deposit10k = Math.round((jeonse * (0.9 + rand() * 0.2)) / 500) * 500;
      const area = areas.length ? areas[Math.floor(rand() * areas.length)] : [59, 84][i % 2];
      const total = 12 + Math.floor(rand() * 14);
      const floor = 2 + Math.floor(rand() * (total - 2));
      rand(); // Keep the existing demo listing IDs aligned with their seeded features.
      const name = BROKER_NAMES[Math.floor(rand() * BROKER_NAMES.length)];
      return {
        id: `${detail.id}-L${i + 1}`,
        title: `전세 ${money(deposit10k)} · ${Math.round(area)}㎡ ${floor}층`,
        deposit10k,
        area,
        floorLabel: `${floor}/${total}층`,
        direction: DIRECTIONS[Math.floor(rand() * DIRECTIONS.length)],
        note: NOTES[Math.floor(rand() * NOTES.length)],
        broker: {
          name: `${detail.dong || ""} ${name}공인중개사사무소`.trim(),
          ceo: `대표 ${["김", "이", "박", "최"][Math.floor(rand() * 4)]}○○`,
          regNo: `시연-${(detail.id || "").slice(-5)}-${100 + Math.floor(rand() * 899)}`,
          phone: `0507-0000-${String(1000 + Math.floor(rand() * 8999))}`,
        },
      };
    });
  }

  function gallery(item) {
    if (!item.photos?.length) return "";
    return `<div class="listing-photos" role="region" tabindex="0" aria-label="${esc(item.title)} 사진 ${item.photos.length}장">
      ${item.photos.map((photo,i) => `<figure>
        <a href="${esc(photo.url)}" target="_blank" rel="noopener noreferrer" aria-label="${esc(photo.caption || "매물 사진")} 크게 보기">
          <img loading="lazy" referrerpolicy="no-referrer" src="${esc(photo.url)}" alt="${esc(photo.caption || "매물 사진 " + (i+1))}">
        </a>
        <figcaption>${i+1} / ${item.photos.length}　${esc(photo.caption)}　${esc(photo.takenAt)} 촬영</figcaption>
      </figure>`).join("")}
    </div>`;
  }

  function status(item, detail) {
    const grade = reviewMap.listingGrade(detail.id, item.id, item.deposit10k);
    return grade === "none" ? "" : reviewMap.badge(grade);
  }

  function messageFor(detail, item) {
    return `안녕하세요. 핏홈에서 ${detail.name} ${item.title} 매물을 보고 연락드립니다. 계약 전에 등기부등본과 확정일자 부여현황, 임대인 납세증명서를 확인할 수 있을까요?`;
  }

  function render(container, { detail, isLoading, error } = {}) {
    if (isLoading) {
      container.innerHTML = `<div class="fh-empty">매물 조회 중</div>`;
      return;
    }
    if (error || !detail) {
      container.innerHTML = `<div class="fh-empty">${error ? esc(error) : "단지 선택 필요(매물·중개사 조회)"}</div>`;
      return;
    }
    const feed = detail.listingFeed;
    const demo = !feed || feed.mode === "unconfigured";
    const items = demo ? demoListings(detail) : feed.items;
    const note = demo ? "시연용 매물입니다. 실제 중개사 정보와 현장 사진은 제공되지 않습니다."
      : feed.mode === "unavailable" ? "매물 정보를 갱신하지 못했습니다. 잠시 후 다시 확인하세요."
      : items.length ? "매물 확인일과 사진 촬영일을 함께 확인하세요." : "현재 이 단지에 등록된 전세 매물이 없습니다.";
    container.innerHTML = `
      <div class="fh-listing-head">
        <strong>${demo ? "전세 매물 예시" : "전세 매물"} ${items.length}건</strong>
        ${demo ? "" : '<button class="feed-refresh" type="button" data-listing-action="refresh">새로고침</button>'}
      </div>
      <div class="fh-demo-note">${note}</div>
      <ul class="fh-listing-list">
        ${items.map(item => `<li class="fh-listing" data-listing="${esc(item.id)}">
          ${gallery(item)}
          <div class="fh-listing-top">
            <strong class="fh-price">전세 ${esc(money(item.deposit10k))}</strong>
            <span class="fh-listing-status">${status(item, detail)}</span>
          </div>
          <p class="fh-spec">${["아파트",formatAreaM2(item.area),item.floorLabel,item.direction].filter(Boolean).map(esc).join(" · ")}</p>
          ${item.note ? `<p class="fh-note">${esc(item.note)}</p>` : ""}
          ${demo ? "" : `<p class="fh-note">${esc(item.checkedAt)} 매물 확인${item.photos.length ? "" : " · 제공된 사진 없음"}</p>`}
          <div class="fh-broker">
            <div><strong>${esc(item.broker.name)}</strong>
              <span>${item.broker.ceo ? esc(item.broker.ceo) + " · " : ""}등록번호 ${esc(item.broker.regNo)}</span>
            </div>
          </div>
          <div class="fh-listing-actions">
            ${demo ? "" : `<a class="fh-btn" href="tel:${esc(item.broker.phone)}">전화 문의</a>`}
            <button type="button" class="fh-btn" data-listing-action="sms" data-text="${esc(messageFor(detail, item))}">문의 문구 복사</button>
            <button type="button" class="fh-btn primary" data-listing-action="report" data-id="${esc(detail.id)}" data-deposit="${item.deposit10k}" data-listing-id="${esc(item.id)}" data-title="${esc(item.title)}">매물 전세 점검</button>
          </div>
          <p class="fh-call" hidden></p>
        </li>`).join("")}
      </ul>`;
    container.querySelectorAll("img").forEach(img => img.addEventListener("error", () => {
      img.closest("figure").textContent = "사진을 불러오지 못했습니다.";
    }, {once:true}));
  }

  let sequence = 0;
  async function refresh(detail) {
    if (!detail?.listingFeed || detail.listingFeed.mode === "unconfigured") return;
    const token = ++sequence;
    let feed;
    try {
      feed = await fetchJson(`/api/listing-feed?id=${encodeURIComponent(detail.id)}`);
    } catch {
      feed = {mode:"unavailable", items:[]};
    }
    if (token !== sequence || detail !== state.property.detail) return;
    if (feed.mode === "unconfigured") feed = {mode:"unavailable",items:[]};
    if (JSON.stringify(detail.listingFeed) === JSON.stringify(feed)) return;
    detail.listingFeed = feed;
    reviewMap.reconcileFeed(detail);
    renderListingsPanel();
  }
  window.setInterval(() => {
    if (!document.hidden && state.detailPanelOpen && state.detailSubpanelTab === "listing"
      && document.getElementById("reportOverlay").hidden) refresh(state.property.detail);
  }, 60000);

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      return false;
    }
  }

  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-listing-action]");
    if (!button) return;
    const card = button.closest(".fh-listing");
    const out = card?.querySelector(".fh-call");
    const action = button.dataset.listingAction;
    if (action === "refresh") {
      button.disabled = true;
      button.textContent = "갱신 중";
      await refresh(state.property.detail);
      button.disabled = false;
      button.textContent = "새로고침";
    } else if (action === "sms" && out) {
      const ok = await copy(button.dataset.text);
      out.hidden = false;
      out.textContent = ok ? "문의 문구를 복사했습니다." : button.dataset.text;
    } else if (action === "report") {
      window.FitHomeReport?.open({
        id: button.dataset.id,
        deposit10k: Number(button.dataset.deposit),
        listing: { id: button.dataset.listingId, title: button.dataset.title },
      });
    }
  });

  window.FitHomeListings = { render, refresh };
})();
