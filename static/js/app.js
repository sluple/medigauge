/* ══════════════════════════════════════════
   메디게이지 (MediGauge)
   포트: 5002
   ══════════════════════════════════════════ */

// ── 유틸 ──────────────────────────────────────────────────────────
const fmt = v => {
  if (v == null) return "-";
  const n = Number(v);
  if (isNaN(n)) return v;
  return new Intl.NumberFormat("ko-KR").format(Math.round(n));
};

function toast(msg, type = "") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  document.getElementById("toast-container").appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const json = await res.json();
  if (!res.ok) throw new Error(json.error || res.statusText);
  return json;
}

// ── 지표 한글명 (13개 핵심 재무비율) ────────────────────────────────
const INDICATOR_NAMES = {
  current_ratio:          "유동비율",
  debt_ratio:             "부채비율",
  equity_ratio:           "자기자본비율",
  profit_margin:          "의료이익률",
  net_profit_margin:      "당기순이익률",
  labor_cost_ratio:       "인건비율",
  asset_turnover:         "총자산회전율",
  revenue_per_bed:        "1병상당 의료수익(억)",
  total_assets_bil:       "자산총계(억)",
  research_ratio:         "연구수익비율",
  other_revenue_ratio:    "의료외수익비율",
  noncurrent_asset_ratio: "비유동자산비율",
  beds_log:               "병상수(log)",
};

const LOWER_IS_BETTER = new Set(["debt_ratio", "labor_cost_ratio"]);

const PCT_INDICATORS = new Set([
  "current_ratio", "debt_ratio", "equity_ratio",
  "profit_margin", "net_profit_margin", "labor_cost_ratio",
  "research_ratio", "other_revenue_ratio", "noncurrent_asset_ratio",
]);

function fmtGap(key, v) {
  if (v == null) return "-";
  if (PCT_INDICATORS.has(key)) return (v * 100).toFixed(1) + "%";
  return Number(v).toFixed(2);
}

function statusBadge(status) {
  if (status === "safe")    return `<span class="status-safe">✅ 안전</span>`;
  if (status === "warning") return `<span class="status-warning">⚠ 주의</span>`;
  if (status === "danger")  return `<span class="status-danger">❌ 위험</span>`;
  if (status === "info")    return `<span class="status-unknown">📊 참고</span>`;
  return `<span class="status-unknown">-</span>`;
}

// ── Chart.js 인스턴스 관리 (재렌더 시 destroy) ─────────────────────
const _charts = {};
function getOrCreateChart(id, config) {
  if (_charts[id]) { _charts[id].destroy(); }
  const ctx = document.getElementById(id);
  if (!ctx) return null;
  _charts[id] = new Chart(ctx, config);
  return _charts[id];
}

// ── 패널 전환 ──────────────────────────────────────────────────────
function showPanel(id) {
  document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".nav-item").forEach(n => n.classList.remove("active"));
  document.getElementById("panel-" + id)?.classList.add("active");
  document.querySelector(`[data-panel="${id}"]`)?.classList.add("active");
  const titles = { collect: "데이터 수집", finance: "재무제표 조회", compare: "병원 비교", diagnose: "AI 재무진단" };
  document.getElementById("topbar-title").textContent = titles[id] || "";
}
document.querySelectorAll(".nav-item").forEach(b =>
  b.addEventListener("click", () => showPanel(b.dataset.panel))
);


// ════════════════════════════════════════════════════════════════════
//  데이터 수집
// ════════════════════════════════════════════════════════════════════
let _searchResults = [];
let _bulkInterval  = null;
let _modalHosCode  = "";
let _searchPage    = 1;

async function searchHospitals(page = 1) {
  _searchPage = page;
  const year    = document.getElementById("search-year").value;
  const kind    = document.getElementById("search-kind").value;
  const keyword = document.getElementById("search-keyword").value.trim();
  const results = document.getElementById("search-results");
  const status  = document.getElementById("search-status");

  results.innerHTML = `<div class="loading-center"><div class="spinner"></div> HASPA에서 검색 중...</div>`;
  status.textContent = "";

  try {
    const { hospitals } = await api(
      `/api/hospitals/search?year=${year}&keyword=${encodeURIComponent(keyword)}&kind=${encodeURIComponent(kind)}&page=${page}`
    );
    _searchResults = hospitals;
    status.textContent = `${hospitals.length}개`;

    if (!hospitals.length) {
      results.innerHTML = `<div class="empty-state"><div class="title">검색 결과 없음</div></div>`;
      renderPagination(0);
      return;
    }

    results.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
        <span style="font-size:13px;color:var(--gray-500)">${hospitals.length}개 병원</span>
        <button class="btn btn-secondary btn-sm" onclick="downloadAllVisible()">전체 일괄 다운로드</button>
      </div>
      <div class="hosp-grid">` +
      hospitals.map(h => `
        <div class="hosp-card" onclick="openHospModal('${h.hos_code}','${(h.name||"").replace(/'/g,"\\'")}','${h.kind||""}','${h.sido||""}','${h.found||""}')">
          <div class="hosp-name">${h.name}</div>
          <div class="hosp-meta">
            <span class="badge ${h.kind?.includes("상급") ? "badge-purple" : "badge-blue"}">${h.kind||"기타"}</span>
            <span class="badge badge-gray">${h.found||""}</span><br>
            <small>${h.sido||""} · ${h.beds||"-"}병상</small>
          </div>
        </div>`).join("") + `</div>`;

    renderPagination(hospitals.length);
  } catch (e) {
    results.innerHTML = `<div class="alert alert-error">${e.message}</div>`;
  }
}

function renderPagination(count) {
  const wrap = document.getElementById("search-pagination");
  if (count < 10) { wrap.innerHTML = ""; return; }
  const prev = _searchPage > 1
    ? `<button class="btn btn-sm btn-secondary" onclick="searchHospitals(${_searchPage - 1})">← 이전</button>`
    : "";
  wrap.innerHTML = `${prev}
    <span style="font-size:13px;color:var(--gray-500);padding:0 8px">${_searchPage}페이지</span>
    <button class="btn btn-sm btn-secondary" onclick="searchHospitals(${_searchPage + 1})">다음 →</button>`;
}

document.getElementById("search-keyword")
  .addEventListener("keydown", e => { if (e.key === "Enter") searchHospitals(1); });

async function downloadAllVisible() {
  if (!_searchResults.length) { toast("검색 결과가 없습니다", "error"); return; }
  const year = document.getElementById("search-year").value;
  const hospitals = _searchResults.map(h => ({ hos_code: h.hos_code, name: h.name }));

  document.getElementById("bulk-progress-wrap").style.display = "block";
  document.getElementById("bulk-progress-bar").style.width = "0%";
  document.getElementById("bulk-progress-text").textContent = `0 / ${hospitals.length}`;

  await api("/api/download/bulk", { method: "POST", body: JSON.stringify({ hospitals, year }) });

  _bulkInterval = setInterval(async () => {
    const st = await api("/api/download/status");
    const pct = st.total > 0 ? Math.round(st.done / st.total * 100) : 0;
    document.getElementById("bulk-progress-bar").style.width = pct + "%";
    document.getElementById("bulk-progress-text").textContent = `${st.done} / ${st.total}`;
    if (!st.running) {
      clearInterval(_bulkInterval);
      document.getElementById("bulk-progress-wrap").style.display = "none";
      toast(`${st.done}개 병원 다운로드 완료`, "success");
      refreshAllLists();
    }
  }, 800);
}

async function stopBulk() {
  await api("/api/download/stop", { method: "POST" });
  clearInterval(_bulkInterval);
  document.getElementById("bulk-progress-wrap").style.display = "none";
  const pw = document.getElementById("allyears-progress-wrap");
  if (pw) pw.style.display = "none";
  const sb = document.getElementById("allyears-stop-btn");
  if (sb) sb.style.display = "none";
  const btn = document.getElementById("allyears-btn");
  if (btn) btn.disabled = false;
  toast("다운로드 중단됨");
}

async function startAllYears() {
  const btn = document.getElementById("allyears-btn");
  const stopBtn = document.getElementById("allyears-stop-btn");
  const phase = document.getElementById("allyears-phase");
  const progWrap = document.getElementById("allyears-progress-wrap");
  const progBar = document.getElementById("allyears-progress-bar");
  const progText = document.getElementById("allyears-progress-text");
  const badge = document.getElementById("allyears-badge");

  btn.disabled = true;
  stopBtn.style.display = "inline-block";
  phase.textContent = "병원 목록 수집 중...";
  progWrap.style.display = "block";
  progBar.style.width = "0%";
  progText.textContent = "";

  try {
    await api("/api/download/all-years", {
      method: "POST",
      body: JSON.stringify({ years: ["2016","2017","2018","2019","2020","2021","2022","2023","2024"], kinds: [] }),
    });

    _bulkInterval = setInterval(async () => {
      const st = await api("/api/download/status");
      phase.textContent = st.phase || "";
      if (st.total > 0) {
        const pct = Math.round(st.done / st.total * 100);
        progBar.style.width = pct + "%";
        progText.textContent = `${st.done} / ${st.total} 건`;
        badge.textContent = `${st.done}/${st.total}`;
        badge.className = "badge badge-blue";
      } else if (st.running) {
        progBar.style.width = "5%";
        progText.textContent = "병원 목록 수집 중...";
      } else {
        // total이 끝까지 0인 채로 종료 — 신규로 받을 데이터가 없었던 경우 (이미 전체 수집됨)
        progBar.style.width = "100%";
        progText.textContent = "신규 데이터 없음 (이미 모두 수집됨)";
      }
      if (!st.running) {
        clearInterval(_bulkInterval);
        btn.disabled = false;
        stopBtn.style.display = "none";
        phase.textContent = "완료";
        badge.textContent = st.total > 0 ? `${st.done}건 완료` : "신규 없음";
        badge.className = "badge badge-green";
        toast(st.total > 0 ? `${st.done}건 수집 완료` : "이미 모든 데이터가 수집되어 있습니다", "success");
        refreshAllLists();
      }
    }, 1500);
  } catch (e) {
    btn.disabled = false;
    stopBtn.style.display = "none";
    phase.textContent = "";
    toast(e.message, "error");
  }
}

function openHospModal(hosCode, name, kind, sido, found) {
  _modalHosCode = hosCode;
  document.getElementById("modal-hosp-name").textContent = name;
  document.getElementById("modal-hosp-meta").textContent = `${kind} · ${sido} · ${found}`;
  document.getElementById("hosp-modal").style.display = "flex";
}

function closeModal() {
  document.getElementById("hosp-modal").style.display = "none";
}

async function downloadFromModal() {
  const year = document.getElementById("modal-year").value;
  const btn = document.getElementById("modal-download-btn");
  btn.disabled = true; btn.textContent = "다운로드 중...";
  try {
    const r = await api("/api/download", { method: "POST", body: JSON.stringify({ hos_code: _modalHosCode, year }) });
    toast(`${r.name} ${year}년 저장 완료`, "success");
    closeModal();
    refreshAllLists();
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false; btn.textContent = "다운로드";
  }
}

async function loadStats() {
  const body = document.getElementById("stats-body");
  try {
    const data = await api("/api/hospitals/stats");
    const total     = data.by_year.reduce((s, r) => s + r.count, 0);
    const hospTotal = data.by_kind.reduce((s, k) => s + k.count, 0);
    const tierTop   = (data.tier_history.find(t => t.tier === "상급종합") || {}).count || 0;

    const kindOrder = ["상급종합병원", "종합병원", "병원", "요양병원", "정신병원", "한방병원"];
    const sortedKinds = [...data.by_kind].sort((a, b) => {
      const ai = kindOrder.indexOf(a.kind), bi = kindOrder.indexOf(b.kind);
      return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi);
    });
    const kindSummary = sortedKinds.map(k => `${k.kind} ${k.count}개`).join(" · ");

    body.innerHTML = `
      <div class="grid-3" style="margin-bottom:0">
        <div class="stat-card">
          <div class="stat-icon" style="background:#ede9fe;color:#7c3aed;font-size:18px">📦</div>
          <div>
            <div class="stat-label">총 수집 건수</div>
            <div class="stat-value">${total.toLocaleString()}건</div>
            <div style="font-size:11px;color:var(--gray-400)">${data.by_year.length}개 연도</div>
          </div>
        </div>
        <div class="stat-card">
          <div class="stat-icon" style="background:#f3f4f6;color:#374151;font-size:16px">🏥</div>
          <div>
            <div class="stat-label">재무제표 보유 병원</div>
            <div class="stat-value">${hospTotal.toLocaleString()}개</div>
            <div style="font-size:11px;color:var(--gray-400);line-height:1.5;margin-top:2px">${kindSummary}</div>
          </div>
        </div>
        <div class="stat-card">
          <div class="stat-icon" style="background:#fef9c3;color:#ca8a04;font-size:16px">📋</div>
          <div>
            <div class="stat-label">등급 이력 등록 병원</div>
            <div class="stat-value">${tierTop}개 (상급종합 기수 포함)</div>
            <div style="font-size:11px;color:var(--gray-400)">tier_history 기준</div>
          </div>
        </div>
      </div>`;

    document.getElementById("stats-charts-wrap").style.display = "";
    renderStatsYearChart(data.by_year);
    renderStatsCrossTable(data.cross);
  } catch (e) {
    body.innerHTML = `<div class="alert alert-error">${e.message}</div>`;
  }
}

function renderStatsYearChart(byYear) {
  getOrCreateChart("chart-stats-year", {
    type: "bar",
    data: {
      labels: byYear.map(r => r.year + "년"),
      datasets: [{ label: "수집 병원수", data: byYear.map(r => r.count), backgroundColor: "#7c3aedcc", borderColor: "#7c3aed", borderWidth: 1, borderRadius: 4 }]
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { x: { grid: { display: false } }, y: { grid: { color: "#f1f5f9" }, beginAtZero: true } }
    }
  });
}

function renderStatsCrossTable(cross) {
  const years = [...new Set(cross.map(r => r.year))].sort();
  const allKinds = [...new Set(cross.map(r => r.kind))];
  const kinds = allKinds.sort((a, b) => {
    if (a.includes("상급")) return -1; if (b.includes("상급")) return 1;
    if (a.includes("종합") && !a.includes("상급")) return -1;
    if (b.includes("종합") && !b.includes("상급")) return 1;
    return 0;
  });
  const map = {};
  cross.forEach(r => { map[`${r.year}_${r.kind}`] = r.count; });

  const thead = document.querySelector("#stats-cross-table thead");
  const tbody = document.querySelector("#stats-cross-table tbody");
  thead.innerHTML = `<tr><th>연도</th>${kinds.map(k => `<th style="text-align:right">${k}</th>`).join("")}<th style="text-align:right;color:var(--primary)">합계</th></tr>`;
  tbody.innerHTML = years.map(yr => {
    const rowTotal = kinds.reduce((s, k) => s + (map[`${yr}_${k}`] || 0), 0);
    return `<tr>
      <td style="font-weight:600">${yr}년</td>
      ${kinds.map(k => {
        const v = map[`${yr}_${k}`] || 0;
        const color = k.includes("상급") ? "color:#7c3aed;font-weight:600" : "";
        return `<td style="text-align:right;${color}">${v || "-"}</td>`;
      }).join("")}
      <td style="text-align:right;font-weight:600;color:var(--primary)">${rowTotal}</td>
    </tr>`;
  }).join("");
}

async function refreshAllLists() {
  const { hospitals } = await api("/api/hospitals/downloaded");
  _hospAll = hospitals;

  document.getElementById("collected-count").textContent = `${hospitals.length}개`;
  const tbody = document.getElementById("collected-list");
  if (!hospitals.length) {
    tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state"><div class="title">수집된 데이터 없음</div></div></td></tr>`;
    return;
  }
  tbody.innerHTML = hospitals.map(h => `
    <tr>
      <td><strong>${h.name}</strong></td>
      <td><span class="badge ${h.kind?.includes("상급") ? "badge-purple" : "badge-blue"}">${h.kind||"-"}</span></td>
      <td>${h.sido||"-"}</td>
      <td>${h.beds||"-"}</td>
    </tr>`).join("");
}


// ════════════════════════════════════════════════════════════════════
//  병원 검색 공통 시스템 (진단·재무조회·비교·연도비교 공유)
// ════════════════════════════════════════════════════════════════════
let _hospAll   = [];
let _hospDdCtx = null;
let _hospDdIdx = -1;

const _hospCtxMap = {
  diag:    { inputId: "diag-hosp-search",    hiddenId: "diag-hosp-select",    onSelect: null },
  finance: { inputId: "finance-hosp-search", hiddenId: "finance-hosp-select", onSelect: (code, name) => selectHospForFinance(code, name) },
  compare: { inputId: "compare-hosp-search", hiddenId: "compare-hosp-select", onSelect: null },
  yr:      { inputId: "yr-hosp-search",      hiddenId: "yr-hosp-select",      onSelect: null },
};

function _hospDdRender(items) {
  const dd = document.getElementById("diag-hosp-dropdown");
  _hospDdIdx = -1;
  if (!items.length) {
    dd.innerHTML = `<div style="padding:10px 14px;color:var(--gray-400);font-size:13px">검색 결과 없음</div>`;
  } else {
    dd.innerHTML = items.map(h => {
      const name = h.name.replace(/'/g, "\\'");
      const kind = (h.kind || "").replace(/'/g, "\\'");
      return `<div class="diag-search-item" onmousedown="hospSearchSelect('${h.hos_code}','${name}','${kind}')">
        <strong>${h.name}</strong>
        <span style="font-size:11px;color:var(--gray-400);margin-left:6px">${h.kind||""} · ${h.sido||""}</span>
      </div>`;
    }).join("");
  }
  const input = document.getElementById(_hospDdCtx.inputId);
  const rect  = input.getBoundingClientRect();
  dd.style.left  = rect.left + "px";
  dd.style.top   = (rect.bottom + 4) + "px";
  dd.style.width = rect.width + "px";
  dd.style.display = "";
}

function hospSearchFocus(key) {
  _hospDdCtx = _hospCtxMap[key];
  document.getElementById(_hospDdCtx.hiddenId).value = "";
  const q = document.getElementById(_hospDdCtx.inputId).value.trim();
  const list = q ? _hospAll.filter(h => h.name.includes(q)).slice(0, 50) : _hospAll.slice(0, 50);
  _hospDdRender(list);
}

function hospSearchInput(key, query) {
  _hospDdCtx = _hospCtxMap[key];
  document.getElementById(_hospDdCtx.hiddenId).value = "";
  const q = query.trim();
  const list = q ? _hospAll.filter(h => h.name.includes(q)).slice(0, 50) : _hospAll.slice(0, 50);
  _hospDdRender(list);
}

function hospSearchKey(key, e) {
  const dd = document.getElementById("diag-hosp-dropdown");
  const items = dd.querySelectorAll(".diag-search-item");
  if (!items.length || dd.style.display === "none") return;

  if (e.key === "ArrowDown") { e.preventDefault(); _hospDdIdx = Math.min(_hospDdIdx + 1, items.length - 1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); _hospDdIdx = Math.max(_hospDdIdx - 1, 0); }
  else if (e.key === "Enter" && _hospDdIdx >= 0) { e.preventDefault(); items[_hospDdIdx].dispatchEvent(new MouseEvent("mousedown")); return; }
  else if (e.key === "Escape") { dd.style.display = "none"; return; }
  else { return; }

  items.forEach((el, i) => el.classList.toggle("diag-search-active", i === _hospDdIdx));
  items[_hospDdIdx]?.scrollIntoView({ block: "nearest" });
}

function hospSearchSelect(hosCode, name, kind) {
  if (!_hospDdCtx) return;
  const label = kind ? `${name} (${kind})` : name;
  document.getElementById(_hospDdCtx.inputId).value  = label;
  document.getElementById(_hospDdCtx.hiddenId).value = hosCode;
  document.getElementById("diag-hosp-dropdown").style.display = "none";
  if (_hospDdCtx.onSelect) _hospDdCtx.onSelect(hosCode, name);
}

document.addEventListener("click", e => {
  if (!e.target.closest("[id$='-hosp-search']") && !e.target.closest("#diag-hosp-dropdown")) {
    const dd = document.getElementById("diag-hosp-dropdown");
    if (dd) dd.style.display = "none";
  }
});

function onDiagFocus()   { hospSearchFocus("diag"); }
function onDiagSearch(v) { hospSearchInput("diag", v); }
function onDiagKey(e)    { hospSearchKey("diag", e); }


// ════════════════════════════════════════════════════════════════════
//  유틸 (재무제표 공통)
// ════════════════════════════════════════════════════════════════════
const fmtKor = v => {
  if (v == null) return "-";
  const abs = Math.abs(Number(v));
  const sign = Number(v) < 0 ? "-" : "";
  if (abs >= 1e12) return sign + (abs / 1e12).toFixed(1) + "조";
  if (abs >= 1e8)  return sign + (abs / 1e8).toFixed(1)  + "억";
  if (abs >= 1e4)  return sign + (abs / 1e4).toFixed(1)  + "만";
  return sign + fmt(abs);
};

function getIndent(code) {
  if (!code) return 14;
  const zeros = (code.match(/0+$/) || [""])[0].length;
  if (zeros >= 7) return 14;
  if (zeros >= 5) return 24;
  if (zeros >= 3) return 38;
  return 52;
}


// ════════════════════════════════════════════════════════════════════
//  재무제표 조회
// ════════════════════════════════════════════════════════════════════
let _finCurHosp = null;

async function selectHospForFinance(hosCode, name) {
  _finCurHosp = { hosCode, name };
  const yearSel = document.getElementById("finance-year-select");
  yearSel.innerHTML = `<option>로딩 중...</option>`;

  const { years } = await api(`/api/hospitals/${hosCode}/years`);
  if (!years.length) {
    yearSel.innerHTML = `<option value="">데이터 없음</option>`;
    return;
  }
  yearSel.innerHTML = years.map(y => `<option value="${y}">${y}년</option>`).join("");
  document.getElementById("finance-hosp-select").value = hosCode;
  loadFinanceData();
}

async function loadFinanceData() {
  if (!_finCurHosp) return;
  const year = document.getElementById("finance-year-select").value;
  if (!year) return;
  const tab = document.querySelector(".fin-tab.active")?.dataset.tab || "bs";
  if (tab === "bs") await loadFinBS(_finCurHosp.hosCode, year);
  else              await loadFinIS(_finCurHosp.hosCode, year);
}

async function loadFinBS(hosCode, year) {
  const tbody = document.getElementById("fin-bs-tbody");
  tbody.innerHTML = `<tr><td colspan="4" class="loading-center"><div class="spinner"></div></td></tr>`;
  try {
    const { items } = await api(`/api/hospitals/${hosCode}/balance-sheet?year=${year}`);
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state"><div class="title">데이터 없음</div></div></td></tr>`;
      return;
    }
    tbody.innerHTML = items.map(item => {
      const neg  = item.amount      < 0 ? "negative" : "";
      const neg2 = item.prev_amount < 0 ? "negative" : "";
      return `<tr>
        <td style="font-size:11px;color:var(--gray-500)">${item.item_code}</td>
        <td style="padding-left:${getIndent(item.item_code)}px">${item.item_name}</td>
        <td class="amount-cell ${neg}">${fmt(item.amount)}</td>
        <td class="amount-cell ${neg2}" style="color:var(--gray-500)">${fmt(item.prev_amount)}</td>
      </tr>`;
    }).join("");

    const get = code => items.find(i => i.item_code === code)?.amount || 0;
    const a = get("10000000"), l = get("20000000"), e = get("30000000");
    document.getElementById("bs-stat-assets").textContent = fmtKor(a) + "원";
    document.getElementById("bs-stat-liab").textContent   = fmtKor(l) + "원";
    document.getElementById("bs-stat-equity").textContent = fmtKor(e) + "원";
    document.getElementById("bs-stat-ratio").textContent  = e !== 0 ? (l / e * 100).toFixed(1) + "%" : "-";
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="4"><div class="alert alert-error">${e.message}</div></td></tr>`;
  }
}

async function loadFinIS(hosCode, year) {
  const tbody = document.getElementById("fin-is-tbody");
  tbody.innerHTML = `<tr><td colspan="4" class="loading-center"><div class="spinner"></div></td></tr>`;
  try {
    const { items } = await api(`/api/hospitals/${hosCode}/income-statement?year=${year}`);
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state"><div class="title">데이터 없음</div></div></td></tr>`;
      return;
    }
    tbody.innerHTML = items.map(item => {
      const neg  = item.amount      < 0 ? "negative" : "";
      const neg2 = item.prev_amount < 0 ? "negative" : "";
      return `<tr>
        <td style="font-size:11px;color:var(--gray-500)">${item.item_code}</td>
        <td style="padding-left:${getIndent(item.item_code)}px">${item.item_name}</td>
        <td class="amount-cell ${neg}">${fmt(item.amount)}</td>
        <td class="amount-cell ${neg2}" style="color:var(--gray-500)">${fmt(item.prev_amount)}</td>
      </tr>`;
    }).join("");

    const get = code => items.find(i => i.item_code === code)?.amount || 0;
    document.getElementById("is-stat-revenue").textContent = fmtKor(get("60100000")) + "원";
    document.getElementById("is-stat-expense").textContent = fmtKor(get("60200000")) + "원";
    document.getElementById("is-stat-net").textContent     = fmtKor(get("62000000")) + "원";
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="4"><div class="alert alert-error">${e.message}</div></td></tr>`;
  }
}

document.querySelectorAll(".fin-tab").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".fin-tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("fin-panel-bs").style.display = btn.dataset.tab === "bs" ? "" : "none";
    document.getElementById("fin-panel-is").style.display = btn.dataset.tab === "is" ? "" : "none";
    loadFinanceData();
  });
});


// ════════════════════════════════════════════════════════════════════
//  병원 비교
// ════════════════════════════════════════════════════════════════════
let _compareSelected = [];
let _compareChart    = null;
let _yrChart         = null;
let _cmpMode         = "hosp";
const CHART_COLORS   = ["#2563eb", "#16a34a", "#dc2626", "#d97706", "#7c3aed"];

function switchCompareMode(mode) {
  _cmpMode = mode;
  document.querySelectorAll(".cmp-mode-tab").forEach(b => b.classList.remove("active"));
  document.querySelector(`.cmp-mode-tab[data-mode="${mode}"]`)?.classList.add("active");
  document.getElementById("cmp-hosp-setup").style.display = mode === "hosp" ? "" : "none";
  document.getElementById("cmp-year-setup").style.display = mode === "year" ? "" : "none";
  document.getElementById("cmp-chart-card").style.display = mode === "hosp" ? "" : "none";
  document.getElementById("yr-chart-card").style.display  = "none";
  document.getElementById("compare-table-wrap").innerHTML = `<div class="empty-state"><div class="title">설정 후 비교를 실행하세요</div></div>`;
}

function addCompareHosp() {
  const hosCode = document.getElementById("compare-hosp-select").value;
  if (!hosCode) { toast("병원을 먼저 검색하여 선택하세요", "error"); return; }
  const h = _hospAll.find(h => h.hos_code === hosCode);
  const name = h ? h.name : hosCode;
  if (_compareSelected.find(h => h.hosCode === hosCode)) { toast("이미 선택됨", "error"); return; }
  if (_compareSelected.length >= 5)                      { toast("최대 5개", "error"); return; }
  _compareSelected.push({ hosCode, name });
  renderCompareTags();
}

function removeCompareHosp(hosCode) {
  _compareSelected = _compareSelected.filter(h => h.hosCode !== hosCode);
  renderCompareTags();
}

function renderCompareTags() {
  document.getElementById("compare-count").textContent = _compareSelected.length;
  document.getElementById("compare-tags").innerHTML = _compareSelected.map(h => `
    <div class="compare-tag">${h.name}<span class="remove" onclick="removeCompareHosp('${h.hosCode}')">×</span></div>`).join("");
}

async function runCompare() {
  if (_compareSelected.length < 2) { toast("최소 2개 선택", "error"); return; }
  const year = document.getElementById("compare-year").value;
  const type = document.querySelector(".cmp-tab.active")?.dataset.tab || "bs";
  const qStr = _compareSelected.map(h => `hos_code=${encodeURIComponent(h.hosCode)}`).join("&");
  const ep   = type === "bs" ? "balance-sheet" : "income-statement";

  document.getElementById("compare-table-wrap").innerHTML = `<div class="loading-center"><div class="spinner"></div> 비교 데이터 로딩...</div>`;
  try {
    const { rows } = await api(`/api/compare/${ep}?${qStr}&year=${year}`);
    const codesWithData = new Set(rows.map(r => r.hos_code));
    const missing = _compareSelected.filter(h => !codesWithData.has(h.hosCode));
    if (missing.length) toast(`${missing.map(h => h.name).join(", ")} — ${year}년 데이터 없음`, "error");
    renderCompareTable(rows, _compareSelected.map(h => ({ key: h.hosCode, label: h.name })));
    renderCompareChart(rows, type);
  } catch (e) {
    document.getElementById("compare-table-wrap").innerHTML = `<div class="alert alert-error">${e.message}</div>`;
  }
}

function renderCompareTable(rows, columns) {
  if (!rows.length) {
    document.getElementById("compare-table-wrap").innerHTML = `<div class="empty-state"><div class="title">데이터 없음</div></div>`;
    return;
  }
  const itemMap = new Map();
  for (const r of rows) {
    if (!itemMap.has(r.item_code)) itemMap.set(r.item_code, { name: r.item_name, vals: {} });
    const colKey = r.hos_code ?? r.year;
    itemMap.get(r.item_code).vals[colKey] = r.amount;
  }

  const heads = `<tr><th>코드</th><th>계정과목</th>${columns.map(c => `<th style="text-align:right">${c.label}</th>`).join("")}</tr>`;
  const body  = [...itemMap.entries()].map(([code, { name, vals }]) => {
    const presentCols = columns.filter(c => vals[c.key] != null);
    const missingCnt  = columns.length - presentCols.length;
    let badge = "";
    if (missingCnt > 0 && missingCnt < columns.length) {
      if (presentCols.length === 1) {
        badge = `<span class="unique-badge unique-sole" title="${presentCols[0].label}에만 존재">${presentCols[0].label} 전용</span>`;
      } else {
        badge = `<span class="unique-badge unique-partial" title="${presentCols.map(c=>c.label).join(", ")}에만 존재">일부 보유</span>`;
      }
    }
    const cells = columns.map(c => {
      const v = vals[c.key];
      const missingClass = v == null && missingCnt > 0 ? " cell-missing" : "";
      return `<td class="amount-cell${missingClass}${v != null && v < 0 ? " negative" : ""}">${v != null ? fmt(v) : "—"}</td>`;
    }).join("");
    const rowClass = missingCnt > 0 && missingCnt < columns.length ? " class=\"row-partial\"" : "";
    return `<tr${rowClass}><td style="font-size:11px;color:var(--gray-500)">${code}</td><td style="padding-left:${getIndent(code)}px">${name}${badge}</td>${cells}</tr>`;
  }).join("");

  document.getElementById("compare-table-wrap").innerHTML = `<div class="table-wrap"><table class="compare-table"><thead>${heads}</thead><tbody>${body}</tbody></table></div>`;
}

function renderCompareChart(rows, type) {
  const canvas = document.getElementById("compare-chart");
  const itemMap = new Map();
  for (const r of rows) {
    if (!itemMap.has(r.item_code)) itemMap.set(r.item_code, {});
    itemMap.get(r.item_code)[r.hos_code] = r.amount;
  }
  const KEY_CODES = type === "bs" ? ["10000000", "20000000", "30000000"] : ["60100000", "60200000", "62000000"];
  const topCodes  = KEY_CODES.filter(c => itemMap.has(c));
  const topLabels = topCodes.map(c => rows.find(r => r.item_code === c)?.item_name || c);
  const datasets  = _compareSelected.map((h, i) => ({
    label: h.name,
    data: topCodes.map(c => Math.round((itemMap.get(c)?.[h.hosCode] || 0) / 1e8)),
    backgroundColor: CHART_COLORS[i] + "cc", borderColor: CHART_COLORS[i], borderWidth: 1.5, borderRadius: 4,
  }));
  if (_compareChart) _compareChart.destroy();
  _compareChart = new Chart(canvas.getContext("2d"), {
    type: "bar",
    data: { labels: topLabels, datasets },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { position: "top" }, tooltip: { callbacks: { label: c => `${c.dataset.label}: ${c.parsed.y.toLocaleString("ko-KR")}억원` } } },
      scales: { y: { ticks: { callback: v => v.toLocaleString("ko-KR") + "억" }, grid: { color: "#f1f5f9" } }, x: { grid: { display: false } } },
    },
  });
}

document.querySelectorAll(".cmp-tab").forEach(btn => {
  btn.addEventListener("click", () => { document.querySelectorAll(".cmp-tab").forEach(b => b.classList.remove("active")); btn.classList.add("active"); });
});

async function runYearCompare() {
  const hosCode = document.getElementById("yr-hosp-select").value;
  if (!hosCode) { toast("병원을 검색하여 선택하세요", "error"); return; }
  const h = _hospAll.find(h => h.hos_code === hosCode);
  const hospName = h ? h.name : hosCode;

  const years = [...document.querySelectorAll(".yr-cb:checked")].map(cb => cb.value);
  if (years.length < 2) { toast("최소 2개 연도를 선택하세요", "error"); return; }

  const type = document.querySelector(".yr-tab.active")?.dataset.tab || "bs";
  const ep   = type === "bs" ? "balance-sheet" : "income-statement";
  const qStr = years.map(y => `year=${y}`).join("&") + `&hos_code=${encodeURIComponent(hosCode)}`;

  document.getElementById("cmp-table-title").textContent = `${hospName} — 연도 간 비교`;
  document.getElementById("compare-table-wrap").innerHTML = `<div class="loading-center"><div class="spinner"></div> 로딩...</div>`;

  try {
    const { rows, years: sortedYears } = await api(`/api/compare/years/${ep}?${qStr}`);
    const columns = sortedYears.map(y => ({ key: y, label: y + "년" }));
    renderCompareTable(rows, columns);
    renderYearCompareChart(rows, sortedYears, type);
  } catch (e) {
    document.getElementById("compare-table-wrap").innerHTML = `<div class="alert alert-error">${e.message}</div>`;
  }
}

function renderYearCompareChart(rows, sortedYears, type) {
  const card = document.getElementById("yr-chart-card");
  card.style.display = "";

  const KEY_CODES = type === "bs"
    ? ["10000000", "20000000", "30000000"]
    : ["60100000", "60200000", "62000000"];

  const itemMap = new Map();
  for (const r of rows) {
    if (!itemMap.has(r.item_code)) itemMap.set(r.item_code, { name: r.item_name, byYear: {} });
    itemMap.get(r.item_code).byYear[String(r.year)] = r.amount;
  }

  const validCodes = KEY_CODES.filter(c => itemMap.has(c));
  const datasets = validCodes.map((c, i) => {
    const item = itemMap.get(c);
    return {
      label: item.name,
      data: sortedYears.map(y => {
        const v = item.byYear[String(y)];
        return v != null ? Math.round(v / 1e8) : null;
      }),
      borderColor: CHART_COLORS[i],
      backgroundColor: CHART_COLORS[i] + "22",
      tension: 0.35,
      fill: false,
      pointRadius: 5,
      pointHoverRadius: 7,
      borderWidth: 2.5,
      spanGaps: true,
    };
  });

  const canvas = document.getElementById("yr-compare-chart");
  if (_yrChart) _yrChart.destroy();
  _yrChart = new Chart(canvas.getContext("2d"), {
    type: "line",
    data: { labels: sortedYears.map(y => y + "년"), datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { position: "top" },
        tooltip: {
          callbacks: {
            label: c => `${c.dataset.label}: ${c.parsed.y != null ? c.parsed.y.toLocaleString("ko-KR") + "억원" : "데이터 없음"}`,
          },
        },
      },
      scales: {
        y: { ticks: { callback: v => v.toLocaleString("ko-KR") + "억" }, grid: { color: "#f1f5f9" } },
        x: { grid: { display: false } },
      },
    },
  });
}

document.querySelectorAll(".yr-tab").forEach(btn => {
  btn.addEventListener("click", () => { document.querySelectorAll(".yr-tab").forEach(b => b.classList.remove("active")); btn.classList.add("active"); });
});


// ════════════════════════════════════════════════════════════════════
//  AI 재무진단 (메디게이지 차별점 — XGBoost/SHAP 대신 3중기준 + 생성형 AI)
// ════════════════════════════════════════════════════════════════════
let _diagHosCode = null;
let _diagYear     = null;
let _diagGap      = null;

async function runDiagAnalysis() {
  const hosCode = document.getElementById("diag-hosp-select").value;
  const year    = document.getElementById("diag-year").value;
  if (!hosCode) { toast("병원명을 검색하여 선택하세요", "error"); return; }

  _diagHosCode = hosCode;
  _diagYear    = year;

  const wrap = document.getElementById("diagnose-results");
  wrap.innerHTML = `<div class="loading-center"><div class="spinner"></div> 재무비율 계산 및 3중기준 비교 중 (미수집 연도는 HASPA에서 자동 수집)...</div>`;

  try {
    const data = await api(`/api/hospitals/${hosCode}/ratios?year=${year}`);
    _diagGap = {};
    data.ratios.forEach(r => { _diagGap[r.key] = r; });
    renderDiagGapTable(data);
  } catch (e) {
    wrap.innerHTML = `<div class="alert alert-error">${e.message}</div>`;
  }
}

function renderDiagGapTable(data) {
  const wrap = document.getElementById("diagnose-results");
  const statuses  = data.ratios.map(r => r.status);
  const dangerCnt  = statuses.filter(s => s === "danger").length;
  const warningCnt = statuses.filter(s => s === "warning").length;
  const safeCnt    = statuses.filter(s => s === "safe").length;

  wrap.innerHTML = `
    <div class="grid-3" style="margin-bottom:20px">
      <div class="stat-card">
        <div class="stat-icon" style="background:#fee2e2;color:#dc2626">✕</div>
        <div><div class="stat-label">위험 지표</div><div class="stat-value" style="font-size:22px;color:#dc2626">${dangerCnt}개</div></div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="background:#fef9c3;color:#d97706">△</div>
        <div><div class="stat-label">주의 지표</div><div class="stat-value" style="font-size:22px;color:#d97706">${warningCnt}개</div></div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="background:#dcfce7;color:#16a34a">✓</div>
        <div><div class="stat-label">안전 지표</div><div class="stat-value" style="font-size:22px;color:#16a34a">${safeCnt}개</div></div>
      </div>
    </div>

    <div class="card" style="margin-bottom:20px">
      <div class="card-header">
        <div class="card-title">${data.hospital.name} — 3중 기준 비교 (${data.year}년)</div>
        <span class="badge badge-gray">상급종합 중앙값 · 승격T-1 · 탈락T-1</span>
      </div>
      <div class="card-body" style="padding-bottom:0">
        <p class="section-desc">
          • <strong>상급종합 중앙값</strong> — 현재 상급종합병원들의 중앙값 (최종 목표 기준)<br>
          • <strong>승격그룹 T-1</strong> — 과거 상급종합으로 지정되기 직전 연도 병원들의 중앙값<br>
          • <strong>탈락그룹 T-1</strong> — 과거 탈락한 병원들의 탈락 직전 연도 중앙값 (경보 임계값의 기준)<br>
          <strong style="color:#dc2626">❌ 위험</strong>은 경보 임계값 이하, <strong style="color:#d97706">⚠ 주의</strong>는 임계값 초과·중앙값 미달, <strong style="color:#16a34a">✅ 안전</strong>은 중앙값 이상입니다.
        </p>
      </div>
      <div class="table-wrap">
        <table class="gap-table">
          <thead>
            <tr>
              <th>재무지표</th><th style="text-align:right">현재값</th>
              <th style="text-align:right">상급종합 중앙값</th><th style="text-align:right">승격그룹 T-1</th>
              <th style="text-align:right">경보 임계값</th><th style="text-align:center">상태</th>
            </tr>
          </thead>
          <tbody>
            ${data.ratios.map(r => `
              <tr>
                <td class="col-indicator">${r.label}</td>
                <td class="gap-val" style="text-align:right">${fmtGap(r.key, r.current)}</td>
                <td class="gap-val" style="text-align:right;color:var(--gray-500)">${fmtGap(r.key, r.top_tier_median)}</td>
                <td class="gap-val" style="text-align:right;color:var(--gray-500)">${fmtGap(r.key, r.promoted_t1)}</td>
                <td class="gap-val" style="text-align:right;color:var(--gray-500)">${fmtGap(r.key, r.threshold)}</td>
                <td style="text-align:center">${statusBadge(r.status)}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>

    <button class="btn btn-primary" id="btn-ai-diagnose" onclick="requestAiDiagnosis()" style="width:100%;margin-bottom:16px">
      AI 진단 리포트 요청 (Gemini)
    </button>
    <div id="ai-loading" class="loading-center hidden" style="display:none"><div class="spinner"></div> AI가 분석 중입니다...</div>
    <div id="ai-report-card" class="card" style="display:none;margin-bottom:20px">
      <div class="card-header"><div class="card-title">AI 진단 리포트</div><span class="badge badge-purple">Gemini 생성</span></div>
      <div class="card-body"><div class="report-box" id="ai-report-content"></div></div>
    </div>
    <div id="ai-chat-card" class="card" style="display:none">
      <div class="card-header"><div class="card-title">추가 질문하기</div><span class="badge badge-gray">같은 데이터 맥락 유지</span></div>
      <div class="card-body">
        <div class="chat-log" id="chat-log"></div>
        <div class="chat-input-row">
          <input type="text" class="form-control" id="chat-question" placeholder="예: 인건비율을 낮추려면 어떻게 해야 하나요?">
          <button class="btn btn-primary" onclick="askFollowup()">질문하기</button>
        </div>
      </div>
    </div>`;
}

async function requestAiDiagnosis() {
  const btn = document.getElementById("btn-ai-diagnose");
  const loading = document.getElementById("ai-loading");
  btn.disabled = true;
  loading.style.display = "flex";

  try {
    const data = await api(`/api/diagnose/${_diagHosCode}?year=${_diagYear}`, { method: "POST" });
    document.getElementById("ai-report-content").textContent = data.report;
    document.getElementById("ai-report-card").style.display = "";
    document.getElementById("ai-chat-card").style.display = "";
    document.getElementById("chat-log").innerHTML = "";
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
    loading.style.display = "none";
  }
}

async function askFollowup() {
  const input = document.getElementById("chat-question");
  const question = input.value.trim();
  if (!question) return;
  appendChat("user", question);
  input.value = "";

  try {
    const data = await api(`/api/diagnose/${_diagHosCode}/followup?year=${_diagYear}`, {
      method: "POST", body: JSON.stringify({ question }),
    });
    appendChat("assistant", data.answer);
  } catch (e) {
    appendChat("assistant", `(오류) ${e.message}`);
  }
}

function appendChat(role, text) {
  const div = document.createElement("div");
  div.className = `chat-msg ${role}`;
  div.textContent = text;
  document.getElementById("chat-log").appendChild(div);
  div.scrollIntoView({ block: "nearest" });
}

document.getElementById("diag-hosp-search")?.addEventListener("keydown", e => {
  // (자동완성 처리는 hospSearchKey가 별도로 수행)
});


// ════════════════════════════════════════════════════════════════════
//  엑셀 다운로드
// ════════════════════════════════════════════════════════════════════
async function exportExcel() {
  const btn = document.getElementById("excel-export-btn");
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  btn.textContent = "생성 중...";

  try {
    const resp = await fetch("/api/export/excel");
    if (!resp.ok) throw new Error(`서버 오류 (HTTP ${resp.status})`);
    const blob = await resp.blob();
    const url  = URL.createObjectURL(blob);
    const cd   = resp.headers.get("content-disposition") || "";
    const match = cd.match(/filename=([^;]+)/);
    const filename = match ? match[1].replace(/"/g, "") : "medigauge.xlsx";

    const a = document.createElement("a");
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    URL.revokeObjectURL(url);
  } catch (e) {
    alert("다운로드 실패: " + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "엑셀 다운로드";
  }
}


// ════════════════════════════════════════════════════════════════════
//  초기화
// ════════════════════════════════════════════════════════════════════
async function init() {
  await Promise.all([refreshAllLists(), loadStats()]);
}
init();
