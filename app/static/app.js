/* FinMatch AI — Real-Time Flagship Wealth-Tech Frontend */
(() => {
  "use strict";

  const state = {
    view: "search",
    mode: "hybrid",
    market: "all",
    query: "",
    overrides: {},
    compareIds: [],
    lastSearchResponse: null,
    lastCatalogItems: [],
    lastCompareItems: [],
    lastPortfolioAllocs: [],
    lastPortfolioResponse: null,
    lastPortfolioTax: null,
    lastPortfolioStress: null,
    lastRebalance: null,
    lastGoalResponse: null,
    lastBacktestResponse: null,
    lastProfilerResponse: null,
    fxSynced: false,
    btIds: ["Y-NIFTYBEES_NS", "Y-GOLDBEES_NS", "Y-SPY"],
    btPeriod: "3y",
    sparkPeriod: "1y",
    currency: localStorage.getItem("fm_currency") || "INR",
    fxRate: 92.31,
    authToken: localStorage.getItem("fm_token") || "",
    currentUser: null,
  };

  const MARKET_LABELS = {
    india_mf: ["India MF", "badge-blue"],
    india_etf: ["India ETF", "badge-ok"],
    global_us: ["Global / US", "badge-warn"],
    uploaded: ["Uploaded Doc", "badge-neutral"],
  };

  const SOURCE_LABELS = {
    yahoo_finance: "Yahoo Finance",
    yahoo_api: "Yahoo Finance",
    amfi_mfapi: "AMFI India",
    amfi_api: "AMFI India",
    document_upload: "PDF / Factsheet",
    live: "Live Feed",
    manual: "Custom",
  };
  function fmtSource(raw) {
    return SOURCE_LABELS[String(raw || "").toLowerCase()] || String(raw || "Live Feed");
  }

  const INGEST_SAMPLES = {
    fd: {
      name: "bank_fd_offer.md",
      content: `# SBI Amrit Vrishti Fixed Deposit\n- **Provider**: State Bank of India\n- **Category**: Bank Fixed Deposit\n- **Minimum Investment**: ₹10,000\n- **Tenure**: 15 months\n- **Risk**: Low\n- **Expected Return**: 6.6% p.a.`,
    },
    bond: {
      name: "rbi_tbill_note.txt",
      content: `DOC-TBILL1\nIndia 364-Day Treasury Bill\nProvider: Reserve Bank of India\nCategory: Government Bonds\nMinimum investment is ₹10,000; tenure 12 months; risk Low. Stated return information: 6.5% p.a. indicative. Returns are not guaranteed.`,
    },
    json: {
      name: "custom_bonds.json",
      content: JSON.stringify([{
        opportunity_id: "DOC-FD01", name: "HDFC Bank Senior FD", provider: "HDFC Bank",
        category: "Bank Fixed Deposit", minimum_investment_inr: 25000, tenure_min_months: 12,
        tenure_max_months: 24, risk: "Low", expected_return_min_pct: 6.8, expected_return_max_pct: 7.2,
        return_type: "range", source_document: "custom_bonds.json", extraction_confidence: 1.0,
      }], null, 2),
    },
    csv: {
      name: "custom_rates.csv",
      content: `opportunity_id,name,provider,category,minimum_investment_inr,tenure_min_months,tenure_max_months,risk,expected_return_min_pct,expected_return_max_pct,return_type\nDOC-FD02,ICICI Fixed Deposit 18M,ICICI Bank,Bank Fixed Deposit,10000,18,18,Low,6.7,6.7,indicative`,
    },
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));
  let svgCounter = 0;

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function fmtINR(v) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "—";
    let num = Number(v);
    const neg = num < 0 && Math.abs(num) >= 0.5;
    if (Math.abs(num) < 0.5) num = 0;
    const abs = Math.abs(num);
    if (state.currency === "USD" && state.fxRate > 0) {
      return (neg ? "-" : "") + "$" + (abs / state.fxRate).toLocaleString("en-US", { maximumFractionDigits: 0 });
    }
    return (neg ? "-" : "") + "₹" + abs.toLocaleString("en-IN", { maximumFractionDigits: 0 });
  }

  function curSymbol() {
    return state.currency === "USD" ? "$" : "₹";
  }

  function fxOr1() {
    return state.fxRate > 0 ? state.fxRate : 92.31;
  }

  function inputToINR(val) {
    const n = Number(val);
    if (!Number.isFinite(n)) return 0;
    return state.currency === "USD" ? Math.round(n * fxOr1()) : n;
  }

  function inrToInputVal(inrVal) {
    const n = Number(inrVal);
    if (!Number.isFinite(n)) return "";
    if (state.currency === "USD") {
      const usd = n / fxOr1();
      return usd >= 100 ? Math.round(usd) : Number(usd.toFixed(2));
    }
    return Math.round(n);
  }

  function fmtAxisCompact(inrVal) {
    if (inrVal === null || inrVal === undefined || !Number.isFinite(Number(inrVal))) return "—";
    let num = Number(inrVal);
    const neg = num < 0 && Math.abs(num) >= 0.5;
    if (Math.abs(num) < 0.5) num = 0;
    const abs = Math.abs(num);
    if (state.currency === "USD") {
      const usd = abs / fxOr1();
      if (usd >= 1e6) return (neg ? "-" : "") + `$${(usd / 1e6).toFixed(1)}M`;
      if (usd >= 1e3) return (neg ? "-" : "") + `$${(usd / 1e3).toFixed(usd >= 1e4 ? 0 : 1)}K`;
      return (neg ? "-" : "") + `$${usd.toFixed(0)}`;
    }
    if (abs >= 1e7) return (neg ? "-" : "") + `₹${(abs / 1e7).toFixed(1)}Cr`;
    if (abs >= 1e5) return (neg ? "-" : "") + `₹${(abs / 1e5).toFixed(abs >= 1e6 ? 0 : 1)}L`;
    return (neg ? "-" : "") + "₹" + abs.toLocaleString("en-IN", { maximumFractionDigits: 0 });
  }

  function localizeCurrencyText(text) {
    if (state.currency !== "USD" || !state.fxRate || state.fxRate <= 0) return text;
    const fx = state.fxRate;
    return String(text || "").replace(/₹([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)(?:\s*(Cr|crore|crores|L|lakh|lakhs|K|k)\b)?/gi, (_, rawNum, unit) => {
      let val = Number(rawNum.replace(/,/g, ""));
      if (Number.isNaN(val)) return `₹${rawNum}${unit || ""}`;
      const u = (unit || "").toLowerCase();
      if (u === "cr" || u === "crore" || u === "crores") val *= 1e7;
      else if (u === "l" || u === "lakh" || u === "lakhs") val *= 1e5;
      else if (u === "k") val *= 1e3;
      if (u === "cr" || u === "crore" || u === "crores" || u === "l" || u === "lakh" || u === "lakhs") {
        return fmtAxisCompact(val);
      }
      return "$" + (val / fx).toLocaleString("en-US", { maximumFractionDigits: 0 });
    });
  }

  function getInputINR(sel) {
    const el = typeof sel === "string" ? $(sel) : sel;
    if (!el) return 0;
    const raw = el.value.trim();
    if (raw === "") return 0;
    const val = Number(raw);
    if (!Number.isFinite(val)) return 0;
    return inputToINR(val);
  }

  function setInputINR(sel, inrVal) {
    const el = typeof sel === "string" ? $(sel) : sel;
    if (!el || !Number.isFinite(Number(inrVal))) return;
    el.dataset.inrVal = String(Math.round(Number(inrVal)));
    el.value = inrToInputVal(Number(inrVal));
  }

  function bindCurrencyInput(el) {
    if (!el || el.dataset.curBound) return;
    el.dataset.curBound = "1";
    if (!el.dataset.inrVal && el.value !== "") {
      el.dataset.inrVal = String(Number(el.value) || 0);
    }
    el.addEventListener("input", () => {
      const n = Number(el.value);
      if (Number.isFinite(n)) el.dataset.inrVal = String(inputToINR(n));
    });
  }

  function updateCurrencyUI() {
    const sym = curSymbol();
    $$("[data-cur-sym]").forEach((el) => { el.textContent = sym; });
    $$("[data-cur-input]").forEach((el) => {
      bindCurrencyInput(el);
      if (el.dataset.inrVal !== undefined && el.dataset.inrVal !== "") {
        el.value = inrToInputVal(Number(el.dataset.inrVal));
      }
    });
    // Update Goal preset chip labels dynamically
    $$("[data-goal-preset]").forEach((btn) => {
      try {
        const p = JSON.parse(btn.dataset.goalPreset);
        const amtLbl = fmtAxisCompact(p.target);
        btn.textContent = p.name === "First ₹1 Crore" && state.currency === "USD"
          ? `First ${amtLbl} Milestone`
          : p.name === "First ₹1 Crore"
            ? "First ₹1 Crore"
            : `${p.name} (${amtLbl})`;
      } catch { /* ignore malformed */ }
    });
    const btSub = $("#btSubtitle");
    if (btSub) {
      btSub.textContent = `Compare real Growth of ${fmtINR(100000)}, Underwater Drawdowns, Sharpe Ratio, Alpha, Beta, and Pairwise Correlations against Nifty 50 or S&P 500.`;
    }
  }

  function returnVolRatio(rec) {
    const c = rec.cagr_1y_pct;
    const v = rec.volatility_pct;
    if (c == null || v == null || Number(v) <= 0) return null;
    return Number(c) / Number(v);
  }

  function downloadCSV(filename, headers, rows) {
    const escapeCell = (val) => `"${String(val ?? "").replace(/"/g, '""')}"`;
    const csv = [headers.map(escapeCell).join(","), ...rows.map((r) => r.map(escapeCell).join(","))].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast(`Exported ${filename}`);
  }

  function sortItems(items, sortKey) {
    const arr = items.slice();
    if (sortKey === "cagr1y") arr.sort((a, b) => (b.cagr_1y_pct ?? -999) - (a.cagr_1y_pct ?? -999));
    else if (sortKey === "cagr3y") arr.sort((a, b) => (b.cagr_3y_pct ?? -999) - (a.cagr_3y_pct ?? -999));
    else if (sortKey === "cagr5y") arr.sort((a, b) => (b.cagr_5y_pct ?? -999) - (a.cagr_5y_pct ?? -999));
    else if (sortKey === "vol") arr.sort((a, b) => (a.volatility_pct ?? 999) - (b.volatility_pct ?? 999));
    else if (sortKey === "ratio") arr.sort((a, b) => (returnVolRatio(b) ?? -999) - (returnVolRatio(a) ?? -999));
    else if (sortKey === "ticket") {
      arr.sort((a, b) => ((a.supporting_evidence?.minimum_investment_inr ?? a.minimum_investment_inr) || 0) - ((b.supporting_evidence?.minimum_investment_inr ?? b.minimum_investment_inr) || 0));
    }
    return arr;
  }

  function fmtPricePlain(rec) {
    if (rec.latest_price == null) return "—";
    if (state.currency === "USD") {
      const usdVal = rec.currency === "USD" ? Number(rec.latest_price) : (state.fxRate > 0 ? Number(rec.latest_price) / state.fxRate : Number(rec.latest_price));
      return "$" + usdVal.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    if (rec.currency === "USD" && rec.latest_price_inr != null) {
      return "₹" + Number(rec.latest_price_inr).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }
    return "₹" + Number(rec.latest_price).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtPrice(rec) {
    if (rec.latest_price == null) return "—";
    if (state.currency === "INR" && rec.currency === "USD") {
      return "$" + Number(rec.latest_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) +
        (rec.latest_price_inr ? ` <span class="muted small">(₹${Number(rec.latest_price_inr).toLocaleString("en-IN", { maximumFractionDigits: 0 })})</span>` : "");
    }
    return fmtPricePlain(rec);
  }

  function fmtPct(v, showSign = false) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const num = Number(v);
    return `${showSign && num > 0 ? "+" : ""}${num.toFixed(2)}%`;
  }

  function riskBadgeClass(risk) {
    if (risk === "Low") return "badge-ok";
    if (risk === "Low to Moderate") return "badge-blue";
    if (risk === "Moderate") return "badge-neutral";
    if (risk === "Moderate-High") return "badge-warn";
    return "badge-danger";
  }

  function marketBadge(mkt) {
    const [lbl, cls] = MARKET_LABELS[mkt] || ["Uploaded", "badge-neutral"];
    return `<span class="badge ${cls}">${esc(lbl)}</span>`;
  }

  function getSparklineForPeriod(rec, period = state.sparkPeriod) {
    if (!rec) return { points: [], label: "1Y TREND" };
    if (period === "5y" && Array.isArray(rec.sparkline_5y) && rec.sparkline_5y.length >= 2) {
      return { points: rec.sparkline_5y, label: "5Y TREND" };
    }
    if (period === "3y" && Array.isArray(rec.sparkline_3y) && rec.sparkline_3y.length >= 2) {
      return { points: rec.sparkline_3y, label: "3Y TREND" };
    }
    return { points: rec.sparkline || [], label: period === "1y" ? "1Y TREND" : "1Y (short hist)" };
  }

  // Gradient Area Sparkline with live endpoint pulse dot
  function renderAreaSparkline(points, w = 132, h = 42, showDot = true) {
    if (!Array.isArray(points) || points.length < 2) {
      return `<span class="muted small">—</span>`;
    }
    const id = `spk_${++svgCounter}`;
    const min = Math.min(...points);
    const max = Math.max(...points);
    const span = max - min || 1;
    const padX = showDot ? 5 : 2;
    const pts = points.map((p, i) => [
      (i / (points.length - 1)) * (w - padX * 2) + padX,
      h - 5 - ((p - min) / span) * (h - 10),
    ]);
    const linePath = pts.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    const areaPath = `${linePath} L${pts[pts.length - 1][0].toFixed(1)},${h} L${pts[0][0].toFixed(1)},${h} Z`;
    const up = points[points.length - 1] >= points[0];
    const color = up ? "#00e5a0" : "#ff6b7a";
    const [lx, ly] = pts[pts.length - 1];
    return `
      <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-label="1Y Price Trend" style="display:block;overflow:visible">
        <defs>
          <linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${color}" stop-opacity="0.32" />
            <stop offset="100%" stop-color="${color}" stop-opacity="0.0" />
          </linearGradient>
        </defs>
        <path d="${areaPath}" fill="url(#${id})" />
        <path d="${linePath}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        ${showDot ? `<circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3" fill="${color}" />` : ""}
      </svg>`;
  }

  // Circular Radial Fit Score Ring
  function renderScoreRing(score, isDiagnostic = false) {
    const pct = Math.max(0, Math.min(100, Number(score) || 0));
    const r = 24;
    const circ = 2 * Math.PI * r;
    const dash = (pct / 100) * circ;
    const stroke = isDiagnostic ? "#f5c56b" : pct >= 85 ? "#00e5a0" : pct >= 70 ? "#38bdf8" : "#f5c56b";
    return `
      <div class="score-ring" title="Suitability Fit Score: ${pct.toFixed(1)} / 100">
        <svg viewBox="0 0 58 58" width="58" height="58">
          <circle cx="29" cy="29" r="${r}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="4.5" />
          <circle cx="29" cy="29" r="${r}" fill="none" stroke="${stroke}" stroke-width="4.5"
            stroke-linecap="round" stroke-dasharray="${dash.toFixed(1)} ${circ.toFixed(1)}" />
        </svg>
        <div class="score-ring-val" style="color:${stroke}">${Math.round(pct)}</div>
      </div>`;
  }

  function toast(msg, ms = 3000) {
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    $("#toastContainer").appendChild(el);
    setTimeout(() => el.remove(), ms);
  }

  const tooltip = $("#chartTooltip");
  function showTip(e, html) {
    tooltip.innerHTML = html;
    tooltip.classList.remove("hidden");
    tooltip.style.left = `${Math.min(window.innerWidth - 270, e.clientX + 14)}px`;
    tooltip.style.top = `${Math.max(12, e.clientY - 14)}px`;
  }
  function hideTip() { tooltip.classList.add("hidden"); }

  async function api(url, opts = {}) {
    const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    if (state.authToken) headers["Authorization"] = `Bearer ${state.authToken}`;
    const res = await fetch(url, { ...opts, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      if (typeof data.detail === "string") msg = data.detail;
      else if (Array.isArray(data.detail)) {
        msg = data.detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
      }
      throw new Error(msg);
    }
    return data;
  }

  // Optional User Auth (Guest mode remains instant & default)
  let authMode = "login";
  function updateAuthUI() {
    const btn = $("#authNavBtn");
    if (!btn) return;
    if (state.currentUser) {
      const initials = (state.currentUser.name || "U").split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
      btn.textContent = `${initials} · Account`;
      btn.classList.add("active");
    } else {
      btn.textContent = "Sign In";
      btn.classList.remove("active");
    }
  }
  async function checkSession() {
    if (!state.authToken) { state.currentUser = null; updateAuthUI(); return; }
    try {
      const data = await api("/api/auth/me");
      state.currentUser = data.authenticated ? data.user : null;
      if (!state.currentUser) { state.authToken = ""; localStorage.removeItem("fm_token"); }
    } catch { state.currentUser = null; }
    updateAuthUI();
  }
  function openAuthModal() {
    $("#authError").classList.add("hidden");
    const signed = !!state.currentUser;
    $("#authForm").classList.toggle("hidden", signed);
    $("#authModeTabs").classList.toggle("hidden", signed);
    $("#authSignedInView").classList.toggle("hidden", !signed);
    if (signed) {
      $("#authModalTitle").textContent = "Your Account";
      $("#authUserDisplay").textContent = state.currentUser.name;
      $("#authUserEmail").textContent = state.currentUser.email;
    } else {
      $("#authModalTitle").textContent = authMode === "login" ? "Sign In to FinMatch AI" : "Create Free Account";
    }
    $("#authBackdrop").classList.remove("hidden");
  }
  $("#authNavBtn")?.addEventListener("click", openAuthModal);
  $("#authCloseBtn")?.addEventListener("click", () => $("#authBackdrop").classList.add("hidden"));
  $("#authBackdrop")?.addEventListener("click", (e) => { if (e.target.id === "authBackdrop") $("#authBackdrop").classList.add("hidden"); });
  $$("#authModeTabs .seg-btn").forEach((b) =>
    b.addEventListener("click", () => {
      $$("#authModeTabs .seg-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      authMode = b.dataset.authMode;
      $("#authNameField").classList.toggle("hidden", authMode !== "register");
      $("#authSubmitBtn").textContent = authMode === "register" ? "Create Account" : "Sign In";
      $("#authModalTitle").textContent = authMode === "register" ? "Create Free Account" : "Sign In to FinMatch AI";
      $("#authError").classList.add("hidden");
    })
  );
  $("#authForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#authError");
    errEl.classList.add("hidden");
    const endpoint = authMode === "register" ? "/api/auth/register" : "/api/auth/login";
    const body = { email: $("#authEmail").value.trim(), password: $("#authPassword").value };
    if (authMode === "register") body.name = $("#authName").value.trim();
    try {
      const res = await api(endpoint, { method: "POST", body: JSON.stringify(body) });
      state.authToken = res.token;
      state.currentUser = res.user;
      localStorage.setItem("fm_token", res.token);
      updateAuthUI();
      $("#authBackdrop").classList.add("hidden");
      $("#authPassword").value = "";
      toast(`Welcome, ${res.user.name}!`);
      refreshHealth();
      loadSavedQueries();
      if (state.view === "watchlist") loadWatchlistView();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });
  $("#authLogoutBtn")?.addEventListener("click", () => {
    state.authToken = "";
    state.currentUser = null;
    localStorage.removeItem("fm_token");
    updateAuthUI();
    $("#authBackdrop").classList.add("hidden");
    toast("Signed out (switched to guest mode).");
    refreshHealth();
    loadSavedQueries();
    if (state.view === "watchlist") loadWatchlistView();
  });

  // Navigation (+ Tools dropdown sync)
  const TOOL_VIEWS = new Set(["compare", "backtest", "profiler", "ingest", "analytics"]);
  const navMoreBtn = $("#navMoreBtn");
  const navToolsMenu = $("#navToolsMenu");
  function closeToolsMenu() {
    navToolsMenu?.classList.add("hidden");
    navMoreBtn?.setAttribute("aria-expanded", "false");
  }
  navMoreBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    const isOpen = !navToolsMenu.classList.contains("hidden");
    navToolsMenu.classList.toggle("hidden", isOpen);
    navMoreBtn.setAttribute("aria-expanded", String(!isOpen));
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest?.("#navMoreWrap")) closeToolsMenu();
  });

  function switchView(view) {
    state.view = view;
    $$(".nav-item[data-view]").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    navMoreBtn?.classList.toggle("active", TOOL_VIEWS.has(view));
    closeToolsMenu();
    $$(".view").forEach((s) => s.classList.toggle("active", s.id === `view-${view}`));
    if (view === "catalog") { loadCatalog(); loadFixedIncome(); }
    if (view === "compare") loadCompare();
    if (view === "watchlist") loadWatchlistView();
    if (view === "goals") { loadSavedGoals(); updateStepUpSip(); }
    if (view === "analytics") loadAnalytics();
    if (view === "backtest") initBacktestView();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  $$(".nav-item[data-view]").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  $("#brandHome").addEventListener("click", () => switchView("search"));
  // Restore persisted theme & currency toggle
  const savedTheme = localStorage.getItem("fm_theme");
  if (savedTheme) document.documentElement.setAttribute("data-theme", savedTheme);
  $("#themeToggle").addEventListener("click", () => {
    const html = document.documentElement;
    const next = html.getAttribute("data-theme") === "dark" ? "light" : "dark";
    html.setAttribute("data-theme", next);
    localStorage.setItem("fm_theme", next);
  });

  function updateCurrencyBtn() {
    $("#currencyToggle").textContent = state.currency === "USD" ? "$ USD" : "₹ INR";
  }
  updateCurrencyBtn();
  updateCurrencyUI();
  $("#currencyToggle").addEventListener("click", () => {
    state.currency = state.currency === "INR" ? "USD" : "INR";
    localStorage.setItem("fm_currency", state.currency);
    updateCurrencyBtn();
    updateCurrencyUI();
    toast(`Display currency: ${state.currency} (FX ₹${state.fxRate}/$)`);
    loadTickerTape();
    if (state.lastSearchResponse) renderSearchResults(state.lastSearchResponse);
    if (state.view === "catalog") { loadCatalog(); loadFixedIncome(); }
    if (state.view === "compare") loadCompare();
    if (state.view === "watchlist") loadWatchlistView();
    if (state.lastPortfolioResponse) renderPortfolioResult(state.lastPortfolioResponse, true);
    if (state.lastPortfolioTax) renderPortfolioTaxHtml(state.lastPortfolioTax, state.lastPortfolioAllocs);
    if (state.lastPortfolioStress) renderPortfolioStressHtml(state.lastPortfolioStress, state.lastPortfolioAllocs);
    if (state.lastRebalance) renderRebalanceHtml(state.lastRebalance);
    if (state.lastGoalResponse) renderGoalResult(state.lastGoalResponse);
    if (state.view === "goals" || ($("#savedGoalsList") && $("#savedGoalsList").dataset.loaded === "1")) loadSavedGoals();
    updateStepUpSip();
    if (state.lastBacktestResponse) renderBacktestResult(state.lastBacktestResponse);
    if (state.lastProfilerResponse) renderProfilerResult(state.lastProfilerResponse);
  });

  // Ctrl+K / Cmd+K Command Palette
  function openCmdPalette() {
    $("#cmdBackdrop").classList.remove("hidden");
    $("#cmdInput").value = "";
    renderCmdList("");
    setTimeout(() => $("#cmdInput").focus(), 20);
  }
  function closeCmdPalette() { $("#cmdBackdrop").classList.add("hidden"); }
  $("#cmdPaletteBtn").addEventListener("click", openCmdPalette);
  $("#cmdBackdrop").addEventListener("click", (e) => { if (e.target.id === "cmdBackdrop") closeCmdPalette(); });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openCmdPalette();
    } else if (e.key === "Escape") {
      closeCmdPalette();
      $("#docModal").classList.add("hidden");
    }
  });

  function renderCmdList(filter) {
    const q = filter.trim().toLowerCase();
    const actions = [
      { label: "Go to Live Search", meta: "View", run: () => switchView("search") },
      { label: "Go to Markets & Add Live", meta: "View", run: () => switchView("catalog") },
      { label: "Go to Side-by-Side Compare", meta: "View", run: () => switchView("compare") },
      { label: "Go to Watchlist & Alerts", meta: "View", run: () => switchView("watchlist") },
      { label: "Go to Portfolio Builder", meta: "View", run: () => switchView("portfolio") },
      { label: "Go to Goal-Based Planner", meta: "View", run: () => switchView("goals") },
      { label: "Go to Historical Backtester", meta: "View", run: () => switchView("backtest") },
      { label: "Go to Risk Quiz", meta: "View", run: () => switchView("profiler") },
      { label: "Go to PDF & Doc Upload", meta: "View", run: () => switchView("ingest") },
      { label: "Go to Market Analytics", meta: "View", run: () => switchView("analytics") },
      { label: "Open Grounded AI Copilot", meta: "Action", run: () => openCopilot() },
      { label: `Toggle Currency (currently ${state.currency})`, meta: "Action", run: () => $("#currencyToggle").click() },
      { label: "Switch Dark / Light Theme", meta: "Action", run: () => $("#themeToggle").click() },
      { label: "Sync Live Market Feeds Now", meta: "Action", run: () => $("#syncLiveBtn").click() },
      ...state.lastCatalogItems.map((o) => ({
        label: `${o.name}`,
        meta: `${o.opportunity_id} · ${fmtPct(o.cagr_1y_pct, true)}`,
        run: () => inspectOpportunity(o.opportunity_id),
      })),
    ];
    const matched = q ? actions.filter((a) => `${a.label} ${a.meta}`.toLowerCase().includes(q)).slice(0, 14) : actions.slice(0, 12);
    $("#cmdList").innerHTML = matched.length
      ? matched.map((a, i) => `<button class="cmd-item" data-cmd-idx="${i}"><span>${esc(a.label)}</span><small>${esc(a.meta)}</small></button>`).join("")
      : `<div class="muted small" style="padding:14px;text-align:center">No matching commands or instruments.</div>`;
    $$("[data-cmd-idx]").forEach((btn) =>
      btn.addEventListener("click", () => {
        closeCmdPalette();
        matched[Number(btn.dataset.cmdIdx)].run();
      })
    );
  }
  $("#cmdInput").addEventListener("input", (e) => renderCmdList(e.target.value));

  // Load Scrolling Live Market Ticker Tape
  async function loadTickerTape() {
    try {
      const data = await api("/api/opportunities");
      const items = data.items || [];
      if (!items.length) return;
      state.lastCatalogItems = items;
      const featured = items
        .filter((o) => o.latest_price != null)
        .sort((a, b) => (Math.abs(b.cagr_1y_pct || 0) - Math.abs(a.cagr_1y_pct || 0)))
        .slice(0, 14);

      const fxChip = data.usd_inr_rate ? `<span class="ticker-item"><strong>USD/INR</strong> ₹${data.usd_inr_rate}</span>` : "";
      const rowHtml = featured
        .map((o) => {
          const shortName = o.external_symbol && o.market !== "india_mf"
            ? o.external_symbol.replace(".NS", "")
            : o.name.split(" ").slice(0, 3).join(" ");
          const c = o.cagr_1y_pct;
          const cls = c == null ? "" : c >= 0 ? "ticker-up" : "ticker-dn";
          const pctStr = c == null ? "" : ` ${c >= 0 ? "▲" : "▼"}${Math.abs(c).toFixed(1)}%`;
          return `<button class="ticker-item" data-ticker-open="${esc(o.opportunity_id)}"><strong>${esc(shortName)}</strong> ${fmtPricePlain(o)} <span class="${cls}">${pctStr}</span></button>`;
        })
        .join("");

      const full = fxChip + rowHtml;
      $("#tickerTrack").innerHTML = full + full; // seamless infinite marquee loop
      $$("[data-ticker-open]").forEach((btn) =>
        btn.addEventListener("click", () => inspectOpportunity(btn.dataset.tickerOpen))
      );
      renderMarketPulseStrip(items);
    } catch { /* silent */ }
  }

  function renderMarketPulseStrip(items) {
    const strip = $("#marketPulseStrip");
    if (!strip || !items || !items.length) return;
    const findById = (id) => items.find((o) => o.opportunity_id === id);
    const picks = [
      { label: "Nifty 50 ETF", item: findById("Y-NIFTYBEES_NS") },
      { label: "Gold BeES", item: findById("Y-GOLDBEES_NS") },
      { label: "S&P 500 (US)", item: findById("Y-SPY") },
    ].filter((p) => p.item);

    // Fallback to top performers if curated IDs aren't present
    while (picks.length < 3 && items[picks.length]) {
      const candidate = items[picks.length];
      if (!picks.some((p) => p.item.opportunity_id === candidate.opportunity_id)) {
        picks.push({ label: candidate.name.split(" - ")[0].slice(0, 16), item: candidate });
      }
    }

    const tiles = picks.map(({ label, item }) => {
      const c = item.cagr_1y_pct;
      const cls = c == null ? "muted" : c >= 0 ? "cagr-pos" : "cagr-neg";
      const tone = c == null ? "tone-fx" : c >= 0 ? "tone-up" : "tone-dn";
      const chg = c == null ? "Live" : `${c >= 0 ? "▲" : "▼"} ${Math.abs(c).toFixed(1)}% (1Y)`;
      return `
        <button type="button" class="pulse-tile ${tone}" data-pulse-open="${esc(item.opportunity_id)}">
          <div style="min-width:0">
            <div class="pt-kicker">${esc(label)}</div>
            <div class="pt-val">${fmtPricePlain(item)}</div>
            <div class="pt-chg ${cls}">${chg}</div>
          </div>
          <div class="pt-spark">${renderAreaSparkline(item.sparkline, 66, 28, true)}</div>
        </button>`;
    });

    // 4th tile: Live USD/INR FX & Catalog count
    tiles.push(`
      <button type="button" class="pulse-tile tone-fx" id="pulseMarketsBtn">
        <div style="min-width:0">
          <div class="pt-kicker">USD / INR · Live FX</div>
          <div class="pt-val">₹${Number(state.fxRate || 85).toFixed(2)}</div>
          <div class="pt-chg" style="color:var(--blue)">${items.length} live instruments →</div>
        </div>
        <div class="pt-spark" style="font-size:1.3rem;opacity:0.75">🌐</div>
      </button>`);

    strip.innerHTML = tiles.join("");
    $$("[data-pulse-open]").forEach((btn) =>
      btn.addEventListener("click", () => inspectOpportunity(btn.dataset.pulseOpen))
    );
    $("#pulseMarketsBtn")?.addEventListener("click", () => switchView("catalog"));
  }

  // Live Sync Button
  $("#syncLiveBtn").addEventListener("click", async () => {
    const btn = $("#syncLiveBtn");
    btn.disabled = true;
    btn.textContent = "Syncing…";
    try {
      const res = await api("/api/live/sync", { method: "POST" });
      toast(`Synced ${res.synced_count} live instruments (USD/INR ₹${res.usd_inr_rate})`, 3800);
      await refreshHealth();
      await loadTickerTape();
      if (state.view === "search" && state.query) runSearch(state.query);
      if (state.view === "catalog") loadCatalog();
      if (state.view === "analytics") loadAnalytics();
    } catch (err) {
      toast(`Sync failed: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "↻ Sync";
    }
  });

  // Modal
  function openModal(title, subtitle, html) {
    $("#modalTitle").textContent = title;
    $("#modalSubtitle").textContent = subtitle;
    $("#modalBody").innerHTML = html;
    $("#docModal").classList.remove("hidden");
  }
  $("#closeModalBtn").addEventListener("click", () => $("#docModal").classList.add("hidden"));
  $("#docModal").addEventListener("click", (e) => { if (e.target.id === "docModal") $("#docModal").classList.add("hidden"); });

  function renderSipGrowthSVG(series, w = 620, h = 110) {
    if (!series.length) return "";
    const maxV = Math.max(...series.map((p) => p.total), 1);
    const ptsT = series.map((p, i) => [((i / (series.length - 1)) * (w - 16)) + 8, h - 10 - (p.total / maxV) * (h - 20)]);
    const ptsI = series.map((p, i) => [((i / (series.length - 1)) * (w - 16)) + 8, h - 10 - (p.invested / maxV) * (h - 20)]);
    const tLine = ptsT.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    const tArea = `${tLine} L${ptsT[ptsT.length - 1][0].toFixed(1)},${h - 10} L${ptsT[0][0].toFixed(1)},${h - 10} Z`;
    const iLine = ptsI.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">
      <path d="${tArea}" fill="rgba(0,229,160,0.18)" />
      <path d="${tLine}" fill="none" stroke="#00e5a0" stroke-width="2.2" />
      <path d="${iLine}" fill="none" stroke="#38bdf8" stroke-width="1.6" stroke-dasharray="4 3" />
    </svg>`;
  }

  async function inspectOpportunity(oppId) {
    try {
      const o = await api(`/api/opportunities/${encodeURIComponent(oppId)}`);
      const defaultRate = Math.max(4, Math.min(24, Number(o.cagr_3y_pct ?? o.cagr_1y_pct ?? 8))).toFixed(1);
      const ratio = returnVolRatio(o);
      const body = `
        <div class="metrics-row" style="margin-bottom:16px">
          <div class="metric-mini"><div class="lbl">Live Price / NAV</div><div class="val">${fmtPrice(o)}</div></div>
          <div class="metric-mini"><div class="lbl">1Y / 3Y / 5Y CAGR</div><div class="val" style="font-size:0.86rem">${fmtPct(o.cagr_1y_pct, true)} · ${fmtPct(o.cagr_3y_pct, true)} · ${fmtPct(o.cagr_5y_pct, true)}</div></div>
          <div class="metric-mini"><div class="lbl">Volatility · Ratio</div><div class="val">${fmtPct(o.volatility_pct)} · ${ratio != null ? ratio.toFixed(2) : "—"}</div></div>
          <div class="metric-mini"><div class="lbl">Max Drawdown</div><div class="val">${o.max_drawdown_pct != null ? "-" + Number(o.max_drawdown_pct).toFixed(2) + "%" : "—"}</div></div>
        </div>
        ${o.sparkline && o.sparkline.length > 1 ? `<div style="background:var(--surface-sub);border:1px solid var(--border);border-radius:14px;padding:16px;margin-bottom:14px"><div class="panel-header" style="margin-bottom:8px;flex-wrap:wrap;gap:8px"><span class="muted small" id="modalSparkTitle" style="font-family:var(--font-mono)">1-Year Historical Price / NAV Curve · As of ${esc(o.price_date || "latest")}</span><div style="display:flex;gap:6px;align-items:center"><div class="segmented" id="modalSparkToggle"><button type="button" class="seg-btn active" data-msp="1y">1Y</button><button type="button" class="seg-btn" data-msp="3y">3Y</button><button type="button" class="seg-btn" data-msp="5y">5Y</button></div>${o.data_source === "amfi_mfapi" || o.data_source === "yahoo_finance" ? `<button type="button" class="btn-ghost btn-sm" id="modalOpenBacktestBtn">📈 Full Chart →</button>` : ""}</div></div><div id="modalSparkSvg">${renderAreaSparkline(o.sparkline, 660, 120, true)}</div></div>` : ""}

        <div class="sip-box">
          <div class="panel-header" style="margin-bottom:10px">
            <h4 style="margin:0;font-size:0.9rem">Illustrative SIP / Lumpsum Simulator</h4>
            <div class="segmented" id="sipModeToggle">
              <button type="button" class="seg-btn active" data-sip="sip">Monthly SIP</button>
              <button type="button" class="seg-btn" data-sip="lump">Lumpsum</button>
            </div>
          </div>
          <div class="sip-controls">
            <label class="field"><span id="sipAmtLbl">Monthly Amount (${curSymbol()})</span><input type="number" id="sipAmount" class="input mono" value="${inrToInputVal(5000)}" min="1" step="any" data-cur-input data-inr-val="5000" /></label>
            <label class="field"><span>Years: <strong id="sipYearsVal" class="mono" style="color:var(--accent)">5</strong></span><input type="range" id="sipYears" class="slider" min="1" max="25" value="5" /></label>
            <label class="field"><span>Rate % p.a.: <strong id="sipRateVal" class="mono" style="color:var(--accent)">${defaultRate}%</strong></span><input type="range" id="sipRate" class="slider" min="2" max="25" step="0.5" value="${defaultRate}" /></label>
          </div>
          <div class="sip-summary" id="sipSummary"></div>
          <div id="sipChart"></div>
          <div class="muted" style="font-size:0.69rem;margin-top:6px">Solid green = projected value · Dashed blue = total invested. Illustrative compounding only — NOT guaranteed.</div>
        </div>

        <div class="pill-row" style="margin-bottom:14px">
          ${marketBadge(o.market)}
          <span class="badge ${riskBadgeClass(o.risk)}">${esc(o.risk)}</span>
          <span class="badge badge-neutral">${esc(o.provider)}</span>
          <span class="badge badge-neutral">Min Ticket: ${fmtINR(o.minimum_investment_inr)}</span>
          <span class="badge badge-neutral">Source: ${esc(o.data_source || o.source_format)}</span>
        </div>
        <h4 class="muted small" style="margin:14px 0 6px;text-transform:uppercase;letter-spacing:0.06em">Latest Market News (Live RSS)</h4>
        <div id="modalNewsBox" class="mini-results" style="margin-bottom:14px"><span class="muted small">Loading headlines…</span></div>
        <h4 class="muted small" style="margin:8px 0 6px;text-transform:uppercase;letter-spacing:0.06em">Live Record / Extracted Source</h4>
        <pre class="raw-pre">${esc(o.raw_text || "(No source text)")}</pre>`;
      openModal(o.name, `${o.opportunity_id} · ${o.category}`, body);
      $$("#modalSparkToggle .seg-btn").forEach((b) =>
        b.addEventListener("click", () => {
          $$("#modalSparkToggle .seg-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
          const p = b.dataset.msp;
          const sp = getSparklineForPeriod(o, p);
          const svgBox = $("#modalSparkSvg");
          const titleEl = $("#modalSparkTitle");
          if (svgBox) svgBox.innerHTML = renderAreaSparkline(sp.points, 660, 120, true);
          if (titleEl) titleEl.textContent = `${p.toUpperCase()} Historical Price / NAV Curve · ${sp.label === "1Y (short hist)" ? "1Y available" : "As of " + (o.price_date || "latest")}`;
        })
      );
      $("#modalOpenBacktestBtn")?.addEventListener("click", () => {
        $("#docModal").classList.add("hidden");
        state.btIds = [o.opportunity_id];
        state.btPeriod = "5y";
        $$("#btPeriodSelector .seg-btn").forEach((x) => x.classList.toggle("active", x.dataset.period === "5y"));
        switchView("backtest");
        setTimeout(() => $("#backtestForm")?.requestSubmit(), 120);
      });

      // Load live Google News RSS headlines asynchronously (zero Gemini tokens!)
      api(`/api/news?q=${encodeURIComponent(o.name)}`)
        .then((n) => {
          const nb = $("#modalNewsBox");
          if (!nb) return;
          if (!n.items?.length) {
            nb.innerHTML = `<span class="muted small">No recent RSS headlines found.</span>`;
            return;
          }
          nb.innerHTML = n.items
            .map((it) => `<a class="mini-row" href="${esc(it.link)}" target="_blank" rel="noopener" style="text-decoration:none;color:inherit"><span><strong>${esc(it.title)}</strong><div class="muted" style="font-size:0.69rem">${esc(it.source)}${it.published ? ` · ${esc(it.published)}` : ""}</div></span><span class="muted">↗</span></a>`)
            .join("");
        })
        .catch(() => { const nb = $("#modalNewsBox"); if (nb) nb.innerHTML = `<span class="muted small">News feed unavailable.</span>`; });

      // Wire interactive SIP / Lumpsum math
      let sipMode = "sip";
      bindCurrencyInput($("#sipAmount"));
      const recalc = () => {
        const amt = Math.max(0, getInputINR("#sipAmount"));
        const yrs = Number($("#sipYears").value) || 5;
        const rate = Number($("#sipRate").value) || 8;
        $("#sipYearsVal").textContent = yrs;
        $("#sipRateVal").textContent = `${rate.toFixed(1)}%`;
        const rM = rate / 100 / 12;
        const series = [];
        for (let y = 0; y <= yrs; y++) {
          const m = y * 12;
          if (sipMode === "sip") {
            const invested = amt * m;
            const total = m === 0 ? 0 : amt * (((Math.pow(1 + rM, m) - 1) / rM) * (1 + rM));
            series.push({ year: y, invested, total });
          } else {
            const invested = amt;
            const total = amt * Math.pow(1 + rate / 100, y);
            series.push({ year: y, invested, total });
          }
        }
        const final = series[series.length - 1];
        const gain = final.total - final.invested;
        $("#sipSummary").innerHTML = `
          <div class="metric-mini"><div class="lbl">Invested</div><div class="val">${fmtINR(final.invested)}</div></div>
          <div class="metric-mini"><div class="lbl">Est. Gain</div><div class="val cagr-pos">+${fmtINR(gain)}</div></div>
          <div class="metric-mini"><div class="lbl">Projected Total</div><div class="val">${fmtINR(final.total)}</div></div>`;
        $("#sipChart").innerHTML = renderSipGrowthSVG(series);
      };
      $$("#sipModeToggle .seg-btn").forEach((b) =>
        b.addEventListener("click", () => {
          $$("#sipModeToggle .seg-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
          sipMode = b.dataset.sip;
          $("#sipAmtLbl").textContent = sipMode === "sip" ? `Monthly Amount (${curSymbol()})` : `Lumpsum Amount (${curSymbol()})`;
          setInputINR("#sipAmount", sipMode === "sip" ? 5000 : 100000);
          recalc();
        })
      );
      ["#sipAmount", "#sipYears", "#sipRate"].forEach((s) => $(s).addEventListener("input", recalc));
      recalc();
    } catch (err) {
      toast(`Error: ${err.message}`);
    }
  }

  function fmtLocalSyncTime(isoStr) {
    if (!isoStr) return "Not synced yet";
    const norm = /(?:Z|[+-]\d{2}:\d{2})$/i.test(isoStr) ? isoStr : `${isoStr}Z`;
    const dt = new Date(norm);
    if (Number.isNaN(dt.getTime())) return String(isoStr).replace("T", " ").slice(0, 16) + " UTC";
    return dt
      .toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
        timeZoneName: "short",
      })
      .replace("GMT+5:30", "IST");
  }

  let coldStartTimer = null;
  let coldStartTries = 0;
  async function refreshHealth() {
    try {
      const h = await api("/api/health");
      $("#navCatalogCount").textContent = h.catalog_size;
      const wEl = $("#navWatchCount");
      if (wEl) {
        const trig = h.triggered_alerts_count || 0;
        wEl.textContent = trig > 0 ? `${trig}!` : (h.watchlist_count || 0);
        wEl.classList.toggle("accent", trig > 0);
      }
      if (h.usd_inr_rate) {
        const changed = Math.abs(Number(h.usd_inr_rate) - state.fxRate) > 0.005;
        state.fxRate = Number(h.usd_inr_rate);
        if (!state.fxSynced || changed) {
          state.fxSynced = true;
          if (state.currency === "USD") updateCurrencyUI();
        }
      }
      const metaEl = $("#topCatalogMeta");
      if (metaEl) metaEl.textContent = `${h.catalog_size} live · ${h.providers} providers`;
      const syncShort = fmtLocalSyncTime(h.last_synced_at);
      if (h.catalog_size === 0 && coldStartTries < 15) {
        coldStartTries += 1;
        $("#healthStatus").textContent = "Syncing live feeds…";
        if (coldStartTimer) clearTimeout(coldStartTimer);
        coldStartTimer = setTimeout(async () => {
          await refreshHealth();
          if (state.lastCatalogItems.length === 0) loadTickerTape();
        }, 3000);
        return;
      }
      if (h.catalog_size > 0 && coldStartTries > 0) {
        coldStartTries = 0;
        if (coldStartTimer) { clearTimeout(coldStartTimer); coldStartTimer = null; }
        loadTickerTape();
        if (state.view === "search" && state.query) runSearch(state.query);
        if (state.view === "catalog") loadCatalog();
        if (state.view === "analytics") loadAnalytics();
      }
      $("#healthStatus").textContent = `${h.catalog_size} live · FX ₹${state.fxRate} · Synced ${syncShort}`;
      const fNote = $("#footerSyncNote");
      if (fNote) fNote.textContent = `Synced ${syncShort} · Informational only, never guaranteed`;
    } catch {
      $("#healthStatus").textContent = "API Disconnected";
    }
  }

  function toggleCompare(oppId) {
    const idx = state.compareIds.indexOf(oppId);
    if (idx >= 0) {
      state.compareIds.splice(idx, 1);
      toast(`Removed ${oppId} from compare`);
    } else {
      if (state.compareIds.length >= 4) return toast("Compare supports up to 4 instruments.");
      state.compareIds.push(oppId);
      toast(`Added ${oppId} (${state.compareIds.length}/4)`);
    }
    $("#navCompareCount").textContent = state.compareIds.length;
    $$(`[data-compare="${oppId}"]`).forEach((b) => b.classList.toggle("active", state.compareIds.includes(oppId)));
    if (state.view === "compare") loadCompare();
  }

  // ================= LIVE SEARCH =================
  function getWeightConfig() {
    return {
      budget: Number($("#wBudget").value) / 100,
      risk: Number($("#wRisk").value) / 100,
      tenure: Number($("#wTenure").value) / 100,
      return: Number($("#wReturn").value) / 100,
      lexical: Number($("#wLexical").value) / 100,
      provider_category: Number($("#wPC").value) / 100,
    };
  }

  [
    ["#wBudget", "#wBudgetVal", "%"], ["#wRisk", "#wRiskVal", "%"],
    ["#wTenure", "#wTenureVal", "%"], ["#wReturn", "#wReturnVal", "%"],
    ["#wLexical", "#wLexicalVal", "%"], ["#wPC", "#wPCVal", "%"],
    ["#stretchSlider", "#stretchVal", "x"], ["#topKSlider", "#topKVal", ""],
    ["#pfCap", "#pfCapVal", "%"],
  ].forEach(([inp, out, suf]) => {
    const el = $(inp);
    if (el) el.addEventListener("input", () => ($(out).textContent = `${el.value}${suf}`));
  });

  $("#toggleWeightsBtn").addEventListener("click", () => $("#weightsDrawer").classList.toggle("hidden"));
  $("#resetWeightsBtn").addEventListener("click", () => {
    $("#wBudget").value = 25; $("#wBudgetVal").textContent = "25%";
    $("#wRisk").value = 20; $("#wRiskVal").textContent = "20%";
    $("#wTenure").value = 20; $("#wTenureVal").textContent = "20%";
    $("#wReturn").value = 15; $("#wReturnVal").textContent = "15%";
    $("#wLexical").value = 10; $("#wLexicalVal").textContent = "10%";
    $("#wPC").value = 10; $("#wPCVal").textContent = "10%";
    $("#stretchSlider").value = 1.5; $("#stretchVal").textContent = "1.5x";
    $("#topKSlider").value = 6; $("#topKVal").textContent = "6";
    state.overrides = {};
    if (state.query) runSearch(state.query);
  });
  $("#applyWeightsBtn").addEventListener("click", () => state.query && runSearch(state.query));

  $$("#modeSelector .seg-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      $$("#modeSelector .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.mode = btn.dataset.mode;
      if (state.query) runSearch(state.query);
    })
  );
  $$("#marketSelector .seg-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      $$("#marketSelector .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.market = btn.dataset.market;
      if (state.query) runSearch(state.query);
    })
  );
  $$("#view-search .sample-chips .chip").forEach((chip) =>
    chip.addEventListener("click", () => {
      $("#queryInput").value = chip.dataset.query;
      state.overrides = {};
      runSearch(chip.dataset.query);
    })
  );
  $("#searchForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("#queryInput").value.trim();
    if (!q) return;
    state.overrides = {};
    runSearch(q);
  });

  function syncSearchClear() {
    $("#searchClearBtn")?.classList.toggle("hidden", !($("#queryInput")?.value || "").length);
  }
  async function runSearch(q) {
    state.query = q;
    syncSearchClear();
    $("#searchBtn").textContent = "Ranking…";
    $("#searchBtn").disabled = true;
    // Show subtle skeleton shimmer on initial load
    if (!state.lastSearchResponse) {
      $("#resultsContainer").innerHTML = `<div class="skeleton"></div><div class="skeleton"></div>`;
    }
    try {
      const payload = {
        query: q, top_k: Number($("#topKSlider").value), mode: state.mode,
        market: state.market, weights: getWeightConfig(),
        budget_stretch_factor: Number($("#stretchSlider").value),
      };
      if (Object.keys(state.overrides).length > 0) payload.overrides = state.overrides;
      const data = await api("/api/query", { method: "POST", body: JSON.stringify(payload) });
      state.lastSearchResponse = data;
      renderSearchResults(data);
    } catch (err) {
      toast(`Search error: ${err.message}`);
    } finally {
      $("#searchBtn").textContent = "Analyze & Rank";
      $("#searchBtn").disabled = false;
    }
  }

  function renderConstraintChips(parsed, latencyMs) {
    const panel = $("#parsedConstraintsPanel");
    const box = $("#constraintChips");
    panel.classList.remove("hidden");
    $("#queryLatencyChip").textContent = `${latencyMs} ms · ${state.mode.toUpperCase()} · ${state.lastSearchResponse.candidate_pool_size} matched`;

    const chips = [];
    if (parsed.budget_inr != null) chips.push(["budget_inr", "Budget", fmtINR(parsed.budget_inr)]);
    if (parsed.risk_preference) chips.push(["risk_preference", "Risk", parsed.risk_preference]);
    if (parsed.tenure_min_months != null) chips.push(["tenure_min_months", "Horizon", parsed.tenure_max_months != null ? `${parsed.tenure_min_months}–${parsed.tenure_max_months}m` : `≥${parsed.tenure_min_months}m`]);
    if (parsed.desired_return_pct != null) chips.push(["desired_return_pct", "Return", `${parsed.return_operator || ">="} ${parsed.desired_return_pct}%`]);
    if (parsed.provider) chips.push(["provider", parsed.is_provider_known ? "Provider" : "Unknown", parsed.provider]);
    if (parsed.category) chips.push(["category", "Category", parsed.category]);
    if (parsed.requires_guarantee) chips.push(["requires_guarantee", "Guarantee", "Required"]);

    if (!chips.length) {
      box.innerHTML = `<span class="muted small">Open search — ranked by lexical relevance &amp; live signals</span>`;
      return;
    }
    box.innerHTML = chips
      .map(([k, lbl, val]) => `<span class="c-chip"><span>${esc(lbl)}</span> ${esc(val)} <button title="Remove constraint" data-drop-constraint="${k}">×</button></span>`)
      .join("");
    $$("[data-drop-constraint]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const k = btn.dataset.dropConstraint;
        if (k === "tenure_min_months") { state.overrides.tenure_min_months = null; state.overrides.tenure_max_months = null; }
        else if (k === "requires_guarantee") state.overrides.requires_guarantee = false;
        else state.overrides[k] = null;
        runSearch(state.query);
      })
    );
  }

  function renderOppCard(item, rankIdx, isDiagnostic = false) {
    const ev = item.supporting_evidence || {};
    const bd = item.score_breakdown || {};
    const isCompared = state.compareIds.includes(item.opportunity_id);
    const barDefs = [
      ["Budget", bd.budget_fit ?? 0], ["Risk", bd.risk_fit ?? 0],
      ["Tenure", bd.tenure_fit ?? 0], ["Return", bd.return_fit ?? 0],
      ["Lexical", bd.lexical_fit ?? 0], ["Prov/Cat", bd.provider_category_fit ?? 0],
    ];
    const c1 = item.cagr_1y_pct;
    const c1Class = c1 == null ? "" : c1 >= 0 ? "cagr-pos" : "cagr-neg";

    return `
      <article class="opp-card ${isDiagnostic ? "diagnostic" : rankIdx === 1 ? "rank-top" : ""}" style="--i:${Math.min(Math.max(rankIdx - 1, 0), 8)}">
        <div class="opp-head">
          <div style="min-width:0">
            <div class="opp-meta-top">
              <span class="rank-tag ${!isDiagnostic && rankIdx === 1 ? "gold" : ""}">${isDiagnostic ? "DIAGNOSTIC" : `#${rankIdx}`}</span>
              ${marketBadge(item.market)}
              <span class="badge ${riskBadgeClass(ev.risk)}">${esc(ev.risk)}</span>
            </div>
            <h3 class="opp-name">${esc(item.name)}</h3>
            <div class="opp-provider">${esc(ev.provider || "")} · ${esc(ev.category || "")} · ${esc(item.opportunity_id)}</div>
          </div>
          ${renderScoreRing(item.score, isDiagnostic)}
        </div>

        <div class="price-spark-row">
          <div>
            <div class="price-big">${fmtPricePlain(item)}</div>
            <div class="price-sub">${item.currency === "USD" && item.latest_price_inr ? `≈ ${fmtINR(item.latest_price_inr)} · ` : ""}As of ${esc(item.price_date || "uploaded")}</div>
          </div>
          <div class="spark-box">
            ${(() => { const sp = getSparklineForPeriod(item); return `${renderAreaSparkline(sp.points, 134, 42, true)}<div class="spark-caption">${sp.label}</div>`; })()}
          </div>
        </div>

        <div class="kpi-strip">
          <div class="kpi-cell"><div class="lbl">1Y CAGR</div><div class="val ${c1Class}">${fmtPct(item.cagr_1y_pct, true)}</div></div>
          <div class="kpi-cell"><div class="lbl">3Y CAGR</div><div class="val">${fmtPct(item.cagr_3y_pct, true)}</div></div>
          <div class="kpi-cell"><div class="lbl">5Y CAGR</div><div class="val">${fmtPct(item.cagr_5y_pct, true)}</div></div>
          <div class="kpi-cell"><div class="lbl">Volatility</div><div class="val">${fmtPct(item.volatility_pct)}</div></div>
          <div class="kpi-cell"><div class="lbl">Min Ticket</div><div class="val">${fmtINR(ev.minimum_investment_inr)}</div></div>
        </div>

        <details class="why-details">
          <summary>Why this matched <span class="why-caret">▾</span></summary>
          <div class="why-body">
            <div class="breakdown-grid">
              ${barDefs.map(([lbl, val]) => `<div class="bar-item"><div class="bar-top"><span>${lbl}</span><span>${Math.round(val * 100)}%</span></div><div class="bar-track"><div class="bar-fill" style="width:${Math.round(val * 100)}%"></div></div></div>`).join("")}
            </div>
            <ul class="reasons-list">${(item.reasons || []).slice(0, 3).map((r) => `<li>${esc(localizeCurrencyText(r))}</li>`).join("")}</ul>
            <div class="pill-row">
              ${(item.matched_attributes || []).slice(0, 3).map((m) => `<span class="badge badge-ok">✓ ${esc(localizeCurrencyText(m))}</span>`).join("")}
              ${(item.mismatched_attributes || []).slice(0, 2).map((m) => `<span class="badge badge-warn">△ ${esc(localizeCurrencyText(m))}</span>`).join("")}
            </div>
          </div>
        </details>

        <div class="opp-footer">
          <span class="source-pill">${esc(fmtSource(item.data_source || item.source_format))}</span>
          <div class="opp-actions">
            <button class="btn-ghost btn-sm" data-inspect="${esc(item.opportunity_id)}">Chart &amp; Info</button>
            <button class="btn-ghost btn-sm" data-watch="${esc(item.opportunity_id)}" title="Add to Watchlist">☆ Watch</button>
            <button class="btn-ghost btn-sm ${isCompared ? "active" : ""}" data-compare="${esc(item.opportunity_id)}">⇄</button>
            <button class="btn-ghost btn-sm" data-fb="${esc(item.opportunity_id)}" data-rating="1" title="Helpful">👍</button>
            <button class="btn-ghost btn-sm" data-fb="${esc(item.opportunity_id)}" data-rating="-1" title="Not helpful">👎</button>
          </div>
        </div>
      </article>`;
  }

  function renderSearchResults(data) {
    renderConstraintChips(data.parsed_constraints, data.latency_ms);
    const gPanel = $("#guardrailPanel");
    const alerts = [];
    if (data.unsupported_constraints?.length) {
      alerts.push(`<div class="alert alert-danger"><h4>⛔ Fiduciary Safety Guardrail Triggered</h4><ul>${data.unsupported_constraints.map((u) => `<li>${esc(u)}</li>`).join("")}</ul></div>`);
    }
    if (data.conflict_notes?.length) {
      alerts.push(`<div class="alert alert-warn"><h4>⚠ Constraint Conflict Detected</h4><ul>${data.conflict_notes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></div>`);
    }
    gPanel.innerHTML = alerts.join("");
    gPanel.classList.toggle("hidden", !alerts.length);

    const sorted = sortItems(data.results || [], $("#searchSort")?.value || "fit");
    $("#resultsContainer").innerHTML = sorted.length
      ? sorted.map((r, i) => renderOppCard(r, i + 1, false)).join("")
      : `<div class="card empty-state" style="grid-column:1/-1"><h3>0 supported recommendations returned</h3><p class="muted">No live instrument satisfies all mandatory constraints safely. Zero products or returns were fabricated.</p></div>`;

    const dPanel = $("#diagnosticsPanel");
    if (data.diagnostics?.length) {
      dPanel.classList.remove("hidden");
      dPanel.innerHTML = `<h3 style="margin:24px 0 12px;color:var(--gold)">Diagnostic Context (NOT Supported Recommendations)</h3><div class="results-list">${data.diagnostics.map((d, i) => renderOppCard(d, i + 1, true)).join("")}</div>`;
    } else {
      dPanel.classList.add("hidden");
      dPanel.innerHTML = "";
    }
    $("#searchDisclaimer").textContent = data.disclaimer || "";
    bindCardActions();
  }

  function bindCardActions() {
    $$("[data-inspect]").forEach((b) => b.addEventListener("click", () => inspectOpportunity(b.dataset.inspect)));
    $$("[data-compare]").forEach((b) => b.addEventListener("click", () => toggleCompare(b.dataset.compare)));
    $$("[data-watch]").forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          await api("/api/watchlist", { method: "POST", body: JSON.stringify({ opportunity_id: b.dataset.watch }) });
          b.textContent = "★ Saved";
          b.classList.add("active");
          toast(`Pinned ${b.dataset.watch} to Watchlist`);
          refreshHealth();
        } catch (err) { toast(`Error: ${err.message}`); }
      })
    );
    $$("[data-fb]").forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          await api("/api/feedback", {
            method: "POST",
            body: JSON.stringify({ opportunity_id: b.dataset.fb, query_text: state.query || "manual", rating: Number(b.dataset.rating) }),
          });
          toast(`Feedback saved for ${b.dataset.fb}`);
        } catch (err) { toast(`Error: ${err.message}`); }
      })
    );
  }

  // Saved Queries
  async function loadSavedQueries() {
    try {
      const data = await api("/api/saved");
      const bar = $("#savedQueriesBar");
      if (!data.items.length) return bar.classList.add("hidden");
      bar.classList.remove("hidden");
      bar.innerHTML = `<span class="chips-label">Saved:</span>` + data.items.map((s) => `<span class="saved-pill"><button data-run-saved="${esc(s.query_text)}">★ ${esc(s.label)}</button><button class="del" data-del-saved="${s.id}">×</button></span>`).join("");
      $$("[data-run-saved]").forEach((b) => b.addEventListener("click", () => { $("#queryInput").value = b.dataset.runSaved; state.overrides = {}; runSearch(b.dataset.runSaved); }));
      $$("[data-del-saved]").forEach((b) => b.addEventListener("click", async () => { await api(`/api/saved/${b.dataset.delSaved}`, { method: "DELETE" }); loadSavedQueries(); }));
    } catch { /* silent */ }
  }
  $("#saveQueryBtn").addEventListener("click", async () => {
    const q = $("#queryInput").value.trim() || state.query;
    if (!q) return toast("Enter a query first.");
    const label = prompt("Label for saved search:", q.slice(0, 32));
    if (!label) return;
    await api("/api/saved", { method: "POST", body: JSON.stringify({ label, query_text: q }) });
    toast("Saved to watchlist");
    loadSavedQueries();
  });

  // ================= MARKETS & ADD LIVE =================
  $("#mfSearchForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("#mfSearchInput").value.trim();
    if (q.length < 2) return toast("Type at least 2 characters.");
    const box = $("#mfSearchResults");
    box.innerHTML = `<div class="muted small">Searching AMFI…</div>`;
    try {
      const data = await api(`/api/live/search-mf?q=${encodeURIComponent(q)}`);
      if (!data.items.length) return (box.innerHTML = `<div class="muted small">No matching schemes found.</div>`);
      box.innerHTML = data.items.map((s) => `<div class="mini-row"><span><strong>${esc(s.scheme_name)}</strong> <span class="muted mono">(${s.scheme_code})</span></span><button class="btn-primary btn-sm" data-add-mf="${s.scheme_code}">+ Add</button></div>`).join("");
      $$("[data-add-mf]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          btn.disabled = true; btn.textContent = "Fetching…";
          try {
            const res = await api("/api/live/add-mf", { method: "POST", body: JSON.stringify({ scheme_code: Number(btn.dataset.addMf), min_investment_inr: 500 }) });
            toast(`Added ${res.instrument.name}`);
            btn.textContent = "✓ Added";
            refreshHealth(); loadTickerTape(); loadCatalog();
          } catch (err) { btn.disabled = false; btn.textContent = "+ Add"; toast(`Error: ${err.message}`); }
        })
      );
    } catch (err) { box.innerHTML = `<div class="muted small">${esc(err.message)}</div>`; }
  });

  async function addTickerLive(symbol) {
    const sym = symbol.trim().toUpperCase();
    if (!sym) return;
    const btn = $("#tickerAddBtn");
    btn.disabled = true; btn.textContent = "Fetching…";
    try {
      const res = await api("/api/live/add-ticker", { method: "POST", body: JSON.stringify({ symbol: sym }) });
      toast(`Added ${sym} (${res.instrument.name})`);
      $("#tickerInput").value = "";
      refreshHealth(); loadTickerTape(); loadCatalog();
    } catch (err) { toast(`Error adding ${sym}: ${err.message}`); }
    finally { btn.disabled = false; btn.textContent = "Fetch & Add"; }
  }
  $("#tickerAddForm").addEventListener("submit", (e) => { e.preventDefault(); addTickerLive($("#tickerInput").value); });
  $$("[data-quick-ticker]").forEach((b) => b.addEventListener("click", () => addTickerLive(b.dataset.quickTicker)));

  async function loadCatalog() {
    const params = new URLSearchParams();
    if ($("#catSearch").value.trim()) params.set("search", $("#catSearch").value.trim());
    if ($("#catMarket").value !== "all") params.set("market", $("#catMarket").value);
    if ($("#catRisk").value) params.set("risk", $("#catRisk").value);
    if ($("#catCategory").value) params.set("category", $("#catCategory").value);

    const data = await api(`/api/opportunities?${params.toString()}`);
    const items = sortItems(data.items || [], $("#catSort")?.value || "default");
    state.lastCatalogItems = items;
    const curRisk = $("#catRisk").value;
    $("#catRisk").innerHTML = `<option value="">All Risk Tiers</option>` + data.vocabulary.risk_levels.map((r) => `<option value="${esc(r)}" ${r === curRisk ? "selected" : ""}>${esc(r)}</option>`).join("");
    const curCat = $("#catCategory").value;
    $("#catCategory").innerHTML = `<option value="">All Categories</option>` + data.vocabulary.categories.map((c) => `<option value="${esc(c)}" ${c === curCat ? "selected" : ""}>${esc(c)}</option>`).join("");

    const tbody = $("#catalogTableBody");
    if (!items.length) return (tbody.innerHTML = `<tr><td colspan="12" style="text-align:center;padding:30px" class="muted">No live instruments match filters.</td></tr>`);
    tbody.innerHTML = items.map((o) => {
      const c1 = o.cagr_1y_pct == null ? "" : o.cagr_1y_pct >= 0 ? "cagr-pos" : "cagr-neg";
      const c3 = o.cagr_3y_pct == null ? "" : o.cagr_3y_pct >= 0 ? "cagr-pos" : "cagr-neg";
      const c5 = o.cagr_5y_pct == null ? "" : o.cagr_5y_pct >= 0 ? "cagr-pos" : "cagr-neg";
      return `<tr>
        <td><button class="btn-ghost btn-sm ${state.compareIds.includes(o.opportunity_id) ? "active" : ""}" data-compare="${esc(o.opportunity_id)}">⇄</button></td>
        <td>${marketBadge(o.market)}</td>
        <td><strong>${esc(o.name)}</strong><div class="muted" style="font-size:0.72rem">${esc(o.opportunity_id)} · ${esc(o.category)}</div></td>
        <td class="mono">${fmtPrice(o)}<div class="muted" style="font-size:0.69rem">${esc(o.price_date || "")}</div></td>
        <td>${renderAreaSparkline(o.sparkline, 92, 26, false)}</td>
        <td class="mono ${c1}">${fmtPct(o.cagr_1y_pct, true)}</td>
        <td class="mono ${c3}">${fmtPct(o.cagr_3y_pct, true)}</td>
        <td class="mono ${c5}">${fmtPct(o.cagr_5y_pct, true)}</td>
        <td class="mono">${fmtPct(o.volatility_pct)}</td>
        <td><span class="badge ${riskBadgeClass(o.risk)}">${esc(o.risk)}</span></td>
        <td><button class="btn-ghost btn-sm" data-watch="${esc(o.opportunity_id)}" title="Watch">☆</button> <button class="btn-ghost btn-sm" data-inspect="${esc(o.opportunity_id)}">View</button></td>
        <td><button class="btn-ghost btn-sm btn-danger" data-delete-opp="${esc(o.opportunity_id)}">×</button></td>
      </tr>`;
    }).join("");
    bindCardActions();
    $$("[data-delete-opp]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        if (!confirm(`Remove ${btn.dataset.deleteOpp}?`)) return;
        await api(`/api/opportunities/${encodeURIComponent(btn.dataset.deleteOpp)}`, { method: "DELETE" });
        toast(`Removed ${btn.dataset.deleteOpp}`);
        refreshHealth(); loadTickerTape(); loadCatalog();
      })
    );
  }
  ["#catSearch", "#catMarket", "#catRisk", "#catCategory", "#catSort"].forEach((s) => {
    $(s).addEventListener("input", () => loadCatalog());
    $(s).addEventListener("change", () => loadCatalog());
  });
  $("#searchSort")?.addEventListener("change", () => state.lastSearchResponse && renderSearchResults(state.lastSearchResponse));
  $("#catExportCsvBtn")?.addEventListener("click", () => {
    downloadCSV(
      "finmatch_live_markets.csv",
      ["ID", "Name", "Market", "Provider", "Category", "Currency", "Price", "Price_INR", "1Y_CAGR_Pct", "3Y_CAGR_Pct", "5Y_CAGR_Pct", "Volatility_Pct", "Max_DD_Pct", "Risk", "As_Of", "Source"],
      state.lastCatalogItems.map((o) => [o.opportunity_id, o.name, o.market, o.provider, o.category, o.currency, o.latest_price, o.latest_price_inr, o.cagr_1y_pct, o.cagr_3y_pct, o.cagr_5y_pct, o.volatility_pct, o.max_drawdown_pct, o.risk, o.price_date, o.data_source])
    );
  });
  $("#catClearBtn").addEventListener("click", () => {
    $("#catSearch").value = ""; $("#catMarket").value = "all"; $("#catRisk").value = ""; $("#catCategory").value = ""; $("#catSort").value = "default"; loadCatalog();
  });

  // ================= FIXED INCOME / FD / T-BILL REFERENCE =================
  async function loadFixedIncome() {
    const body = $("#fixedIncomeBody");
    if (!body) return;
    const slab = Number($("#fiSlab")?.value || 20);
    const amt = Math.max(1000, Math.round(getInputINR("#fiAmount") || 100000));
    try {
      const data = await api(`/api/fixed-income?slab_pct=${slab}&amount_inr=${amt}`);
      body.innerHTML = data.items
        .map((r) => `
          <tr>
            <td><strong>${esc(r.name)}</strong><div class="muted" style="font-size:0.7rem">${esc(r.source_note)}</div></td>
            <td><span class="badge ${r.is_live ? "badge-ok" : "badge-neutral"}">${esc(r.type)}</span></td>
            <td class="mono">${esc(r.tenure_label)}</td>
            <td class="mono">${fmtPct(r.pre_tax_rate_pct)}</td>
            <td class="mono cagr-pos"><strong>${fmtPct(r.post_tax_rate_pct)}</strong></td>
            <td class="mono">${fmtINR(r.net_annual_income_inr)}</td>
            <td>${r.is_live ? `<button class="btn-ghost btn-sm" data-inspect="${esc(r.id)}">Live Chart</button>` : `<span class="badge badge-warn">Reference</span>`}</td>
          </tr>`)
        .join("");
      $("#fiDisclaimer").textContent = data.disclaimer;
      bindCardActions();
    } catch (err) {
      body.innerHTML = `<tr><td colspan="7" class="muted small">Failed to load rates: ${esc(err.message)}</td></tr>`;
    }
  }
  $("#fiSlab")?.addEventListener("change", loadFixedIncome);
  $("#fiAmount")?.addEventListener("change", loadFixedIncome);

  // ================= GROUNDED AI ADVISOR COPILOT =================
  const copilotHistory = [];
  function openCopilot() {
    $("#copilotDrawer").classList.remove("hidden");
    $("#copilotFab").classList.add("hidden");
    setTimeout(() => $("#copilotInput").focus(), 40);
  }
  function closeCopilot() {
    $("#copilotDrawer").classList.add("hidden");
    $("#copilotFab").classList.remove("hidden");
  }
  $("#copilotFab")?.addEventListener("click", openCopilot);
  $("#copilotCloseBtn")?.addEventListener("click", closeCopilot);

  function renderMarkdownLite(text) {
    const codeSpans = [];
    let out = esc(text).replace(/`([^`]+)`/g, (_, code) => {
      const idx = codeSpans.push(`<code>${code}</code>`) - 1;
      return `\u0000CODE${idx}\u0000`;
    });
    out = out
      .replace(/^\s*(?:\*{3,}|-{3,})\s*$/gm, '<hr style="border:none;border-top:1px solid var(--border);margin:8px 0"/>')
      .replace(/^\s*[\*\-]\s+/gm, "• ")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?]|$)/g, "$1<em>$2</em>")
      .replace(/(^|[\s(])_(.+?)_(?=[\s).,!?]|$)/g, "$1<em>$2</em>")
      .replace(/\n/g, "<br/>");
    return out.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeSpans[Number(i)]);
  }

  async function sendCopilotMessage(msg) {
    const clean = msg.trim();
    if (!clean) return;
    const box = $("#copilotMessages");
    box.insertAdjacentHTML("beforeend", `<div class="cp-msg user">${esc(clean)}</div>`);
    const typingId = `cp_t_${Date.now()}`;
    box.insertAdjacentHTML("beforeend", `<div class="cp-msg assistant muted" id="${typingId}">Thinking with live catalog context…</div>`);
    box.scrollTop = box.scrollHeight;
    $("#copilotSendBtn").disabled = true;

    try {
      const data = await api("/api/copilot/chat", {
        method: "POST",
        body: JSON.stringify({ message: clean, history: copilotHistory }),
      });
      copilotHistory.push({ role: "user", content: clean });
      copilotHistory.push({ role: "assistant", content: data.reply });
      $("#copilotModeBadge").textContent = data.gemini_enabled && data.engine_mode !== "grounded-offline"
        ? `Powered by ${data.engine_mode} · Grounded`
        : "Grounded Offline Engine · Live SQLite data";

      const citesHtml = (data.citations || []).length
        ? `<div class="cp-cites">${data.citations.map((c) => `<button type="button" class="cp-cite" data-inspect="${esc(c.opportunity_id)}">${esc(c.opportunity_id)} · ${esc(c.name.slice(0, 18))}</button>`).join("")}</div>`
        : "";
      const el = document.getElementById(typingId);
      if (el) {
        el.classList.remove("muted");
        el.innerHTML = renderMarkdownLite(data.reply) + citesHtml;
      }
      bindCardActions();
      box.scrollTop = box.scrollHeight;
    } catch (err) {
      const el = document.getElementById(typingId);
      if (el) el.textContent = `Error: ${err.message}`;
    } finally {
      $("#copilotSendBtn").disabled = false;
    }
  }

  $("#copilotForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = $("#copilotInput").value;
    $("#copilotInput").value = "";
    sendCopilotMessage(val);
  });
  $$("[data-cp-q]").forEach((b) =>
    b.addEventListener("click", () => sendCopilotMessage(b.dataset.cpQ))
  );

  // ================= COMPARE =================
  async function loadCompare() {
    const box = $("#compareContent");
    if (state.compareIds.length < 2) {
      box.innerHTML = `<div class="empty-state"><h3>Select at least 2 instruments (${state.compareIds.length} selected)</h3><p class="muted">Click <strong>⇄</strong> on any card in Search or Markets.</p></div>`;
      return;
    }
    const data = await api("/api/compare", { method: "POST", body: JSON.stringify({ opportunity_ids: state.compareIds }) });
    const opps = data.opportunities; const hi = data.highlights;
    const periodKey = state.sparkPeriod === "5y" ? "cagr_5y_pct" : state.sparkPeriod === "3y" ? "cagr_3y_pct" : "cagr_1y_pct";
    const bestOf = (fn) => {
      const vals = opps.map((o) => [o.opportunity_id, fn(o)]).filter(([, v]) => v != null && Number.isFinite(Number(v)));
      if (vals.length < 2) return null;
      const maxV = Math.max(...vals.map(([, v]) => Number(v)));
      const winners = vals.filter(([, v]) => Number(v) === maxV);
      return winners.length === 1 ? winners[0][0] : null;
    };
    const minOf = (fn) => {
      const vals = opps.map((o) => [o.opportunity_id, fn(o)]).filter(([, v]) => v != null && Number.isFinite(Number(v)));
      if (vals.length < 2) return null;
      const minV = Math.min(...vals.map(([, v]) => Number(v)));
      const winners = vals.filter(([, v]) => Number(v) === minV);
      return winners.length === 1 ? winners[0][0] : null;
    };
    const RISK_ORD = { "Low": 1, "Low to Moderate": 2, "Moderate": 3, "Moderate-High": 4, "High": 5 };
    const top1y = bestOf((o) => o.cagr_1y_pct);
    const top3y = bestOf((o) => o.cagr_3y_pct);
    const top5y = bestOf((o) => o.cagr_5y_pct);
    const lowRisk = minOf((o) => RISK_ORD[o.risk] ?? 3);
    const lowTicket = minOf((o) => o.minimum_investment_inr);
    const rows = [
      ["Market", (o) => marketBadge(o.market)],
      ["Live Price / NAV", (o) => `<span class="mono">${fmtPrice(o)}</span>`],
      [`${state.sparkPeriod.toUpperCase()} Trend`, (o) => { const sp = getSparklineForPeriod(o); return renderAreaSparkline(sp.points, 128, 36, true); }],
      ["Trailing 1Y CAGR", (o) => `<span class="mono ${o.cagr_1y_pct >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(o.cagr_1y_pct, true)}</span>`, top1y, "Top"],
      ["Trailing 3Y CAGR", (o) => `<span class="mono ${o.cagr_3y_pct >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(o.cagr_3y_pct, true)}</span>`, top3y, "Top"],
      ["Trailing 5Y CAGR", (o) => `<span class="mono ${o.cagr_5y_pct >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(o.cagr_5y_pct, true)}</span>`, top5y, "Top"],
      ["Volatility (1Y)", (o) => `<span class="mono">${fmtPct(o.volatility_pct)}</span>`],
      ["Return / Vol Ratio", (o) => { const r = returnVolRatio(o); return `<span class="mono">${r != null ? r.toFixed(2) : "—"}</span>`; }],
      ["Max Drawdown", (o) => `<span class="mono">${o.max_drawdown_pct != null ? "-" + Number(o.max_drawdown_pct).toFixed(2) + "%" : "—"}</span>`],
      ["Risk Tier", (o) => `<span class="badge ${riskBadgeClass(o.risk)}">${esc(o.risk)}</span>`, lowRisk, "Lowest"],
      ["Min Ticket", (o) => `<span class="mono">${fmtINR(o.minimum_investment_inr)}</span>`, lowTicket, "Lowest"],
      ["As-Of Date", (o) => `<span class="mono">${esc(o.price_date || "uploaded")}</span>`],
    ];
    state.lastCompareItems = opps;
    box.innerHTML = `<div class="panel-header"><h3>Comparing ${opps.length} Live Instruments</h3><div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><div class="segmented" id="cmpSparkToggle"><button type="button" class="seg-btn ${state.sparkPeriod === "1y" ? "active" : ""}" data-csp="1y">1Y</button><button type="button" class="seg-btn ${state.sparkPeriod === "3y" ? "active" : ""}" data-csp="3y">3Y</button><button type="button" class="seg-btn ${state.sparkPeriod === "5y" ? "active" : ""}" data-csp="5y">5Y</button></div><button class="btn-primary btn-sm" id="compareToBacktestBtn">📈 1Y / 3Y / 5Y Chart →</button><button class="btn-ghost btn-sm" id="exportCompareCsvBtn">↓ CSV</button><button class="btn-ghost btn-sm" id="clearCompareBtn">Clear</button></div></div>
      <div class="table-scroll"><table class="data-table"><thead><tr><th>Metric</th>${opps.map((o) => `<th>${esc(o.name)}<div class="muted mono" style="font-weight:400;text-transform:none">${esc(o.opportunity_id)}</div></th>`).join("")}</tr></thead><tbody>
      ${rows.map(([lbl, fn, bestId, tag]) => `<tr><td><strong>${lbl}</strong></td>${opps.map((o) => `<td class="${bestId === o.opportunity_id ? "best-cell" : ""}">${fn(o)} ${bestId === o.opportunity_id ? `<span class="badge badge-ok" style="margin-left:4px">${tag}</span>` : ""}</td>`).join("")}</tr>`).join("")}
      </tbody></table></div>`;
    $$("#cmpSparkToggle .seg-btn").forEach((b) =>
      b.addEventListener("click", () => {
        state.sparkPeriod = b.dataset.csp;
        $$("#sparkPeriodSelector .seg-btn").forEach((x) => x.classList.toggle("active", x.dataset.sp === state.sparkPeriod));
        loadCompare();
      })
    );
    $("#compareToBacktestBtn")?.addEventListener("click", () => {
      state.btIds = opps.filter((o) => o.data_source === "amfi_mfapi" || o.data_source === "yahoo_finance").map((o) => o.opportunity_id).slice(0, 4);
      state.btPeriod = "5y";
      $$("#btPeriodSelector .seg-btn").forEach((x) => x.classList.toggle("active", x.dataset.period === "5y"));
      switchView("backtest");
      setTimeout(() => $("#backtestForm")?.requestSubmit(), 120);
    });
    $("#exportCompareCsvBtn")?.addEventListener("click", () => {
      downloadCSV(
        "finmatch_comparison.csv",
        ["ID", "Name", "Market", "Price", "1Y_CAGR_Pct", "3Y_CAGR_Pct", "5Y_CAGR_Pct", "Volatility_Pct", "Max_DD_Pct", "Risk", "Min_Ticket_INR"],
        state.lastCompareItems.map((o) => [o.opportunity_id, o.name, o.market, o.latest_price, o.cagr_1y_pct, o.cagr_3y_pct, o.cagr_5y_pct, o.volatility_pct, o.max_drawdown_pct, o.risk, o.minimum_investment_inr])
      );
    });
    $("#clearCompareBtn").addEventListener("click", () => { state.compareIds = []; $("#navCompareCount").textContent = "0"; loadCompare(); });
  }

  // ================= PORTFOLIO BUILDER =================
  const DONUT_COLORS = ["#00e5a0", "#38bdf8", "#b49bff", "#f5c56b", "#ff6b7a", "#2dd4bf", "#fb923c", "#818cf8"];
  function renderDonutSVG(allocs) {
    const r = 74, cx = 98, cy = 98, circ = 2 * Math.PI * r;
    let offset = 0;
    const slices = allocs.map((a, i) => {
      const len = (a.weight_pct / 100) * circ;
      const svg = `<circle class="donut-seg" data-name="${esc(a.name)}" data-amt="${fmtINR(a.allocated_inr)}" data-wt="${a.weight_pct}%"
        cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${DONUT_COLORS[i % DONUT_COLORS.length]}" stroke-width="22"
        stroke-dasharray="${Math.max(1, len - 2).toFixed(2)} ${(circ - len + 2).toFixed(2)}"
        stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})" style="cursor:pointer;transition:stroke-width 0.15s" />`;
      offset += len;
      return svg;
    });
    return `<svg viewBox="0 0 196 196" width="196" height="196"><circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="22" />${slices.join("")}
      <text id="donutCenterTop" x="${cx}" y="${cy - 4}" text-anchor="middle" fill="currentColor" font-family="JetBrains Mono, monospace" font-size="22" font-weight="800">${allocs.length}</text>
      <text id="donutCenterSub" x="${cx}" y="${cy + 14}" text-anchor="middle" fill="#76889d" font-size="10" font-weight="600" letter-spacing="1.2">ASSETS</text></svg>`;
  }

  function renderPortfolioResult(data, skipPanels = false) {
    const out = $("#portfolioResult");
    if (!out || !data) return;
    state.lastPortfolioResponse = data;
    if (data.status !== "ok") {
      state.lastPortfolioAllocs = [];
      state.lastPortfolioTax = null;
      state.lastPortfolioStress = null;
      state.lastRebalance = null;
      $("#portfolioTaxPanel")?.classList.add("hidden");
      $("#portfolioStressPanel")?.classList.add("hidden");
      out.innerHTML = `<div class="alert ${data.guardrail_triggered ? "alert-danger" : "alert-warn"}"><h4>${data.guardrail_triggered ? "⛔ Guardrail Active" : "⚠ Cannot Allocate"}</h4><p style="margin:0;font-size:0.86rem">${esc(localizeCurrencyText(data.message))}</p></div><div class="disclaimer-bar">${esc(localizeCurrencyText(data.disclaimer))}</div>`;
      return;
    }
    const s = data.summary;
    state.lastPortfolioAllocs = data.allocations;
    out.innerHTML = `
      <div class="panel-header">
        <div><h3 style="margin:0">Live Portfolio Allocation</h3><p class="muted small" style="margin:2px 0 0">${esc(localizeCurrencyText(data.message))}</p></div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button type="button" class="btn-ghost btn-sm" id="pfPrintBtn">🖨 PDF Report</button>
          <button type="button" class="btn-ghost btn-sm" id="pfBacktestBtn">📈 Backtest</button>
          <button type="button" class="btn-ghost btn-sm" id="pfCompareAllBtn">⇄ Compare All</button>
          <button type="button" class="btn-ghost btn-sm" id="pfExportCsvBtn">↓ CSV</button>
        </div>
      </div>
      <div class="portfolio-top">
        ${renderDonutSVG(data.allocations)}
        <div class="pf-stats">
          <div class="metric-mini"><div class="lbl">Allocated</div><div class="val">${fmtINR(s.total_allocated_inr)}</div></div>
          <div class="metric-mini"><div class="lbl">Utilization / Cash</div><div class="val">${s.utilization_pct}% · ${fmtINR(s.cash_remainder_inr)}</div></div>
          <div class="metric-mini"><div class="lbl">Weighted Risk</div><div class="val">${esc(s.weighted_risk_label)} (${s.weighted_risk_ordinal})</div></div>
          <div class="metric-mini"><div class="lbl">Wtd 1Y CAGR*</div><div class="val ${s.weighted_cagr_1y_pct >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(s.weighted_cagr_1y_pct, true)}</div></div>
          <div class="metric-mini"><div class="lbl">Wtd Volatility</div><div class="val">${fmtPct(s.weighted_volatility_pct)}</div></div>
          <div class="metric-mini"><div class="lbl">Diversification</div><div class="val">${s.diversification_score}/100</div></div>
        </div>
      </div>
      <div class="table-scroll"><table class="data-table compact"><thead><tr><th></th><th>Instrument</th><th>Market</th><th>1Y CAGR</th><th>Allocated</th><th>Weight</th></tr></thead><tbody>
      ${data.allocations.map((a, i) => `<tr><td><span style="display:inline-block;width:10px;height:10px;border-radius:3px;background:${DONUT_COLORS[i % DONUT_COLORS.length]}"></span></td><td><strong>${esc(a.name)}</strong><div class="muted" style="font-size:0.7rem">${esc(a.category)} · ${esc(a.risk)}</div></td><td>${marketBadge(a.market)}</td><td class="mono">${fmtPct(a.cagr_1y_pct, true)}</td><td class="mono">${fmtINR(a.allocated_inr)}</td><td class="mono"><strong>${a.weight_pct}%</strong></td></tr>`).join("")}
      </tbody></table></div>
      <div class="disclaimer-bar">* ${esc(localizeCurrencyText(data.disclaimer))}</div>`;

    // Interactive donut hover tooltip + action buttons
    $$(".donut-seg").forEach((seg) => {
      seg.addEventListener("mousemove", (ev) => {
        seg.setAttribute("stroke-width", "27");
        showTip(ev, `<strong>${esc(seg.dataset.name)}</strong><br/>${seg.dataset.amt} · ${seg.dataset.wt}`);
      });
      seg.addEventListener("mouseleave", () => { seg.setAttribute("stroke-width", "22"); hideTip(); });
    });
    $("#pfPrintBtn")?.addEventListener("click", () => window.print());
    $("#pfBacktestBtn")?.addEventListener("click", () => {
      const ids = data.allocations.filter((a) => a.data_source !== "document_upload").slice(0, 4).map((a) => a.opportunity_id);
      if (!ids.length) return toast("No live time-series assets in this plan.");
      state.btIds = ids;
      switchView("backtest");
      runBacktest();
    });
    $("#pfCompareAllBtn")?.addEventListener("click", () => {
      state.compareIds = data.allocations.slice(0, 4).map((a) => a.opportunity_id);
      $("#navCompareCount").textContent = state.compareIds.length;
      switchView("compare");
    });
    $("#pfExportCsvBtn")?.addEventListener("click", () => {
      downloadCSV(
        "finmatch_portfolio_plan.csv",
        ["ID", "Name", "Market", "Category", "Risk", "Allocated_INR", "Weight_Pct", "1Y_CAGR_Pct", "Volatility_Pct"],
        data.allocations.map((a) => [a.opportunity_id, a.name, a.market, a.category, a.risk, a.allocated_inr, a.weight_pct, a.cagr_1y_pct, a.volatility_pct])
      );
    });
    if (!skipPanels) {
      state.lastRebalance = null;
      renderPortfolioTaxAndOverlap(data.allocations, Number($("#pfTenure").value) || 24, 20);
      renderPortfolioStressAndRebalance(data.allocations);
    }
  }

  $("#portfolioForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const budgetInr = getInputINR("#pfBudget");
    if (!Number.isFinite(budgetInr) || budgetInr < 1000) {
      toast(`Minimum investment budget is ${fmtINR(1000)}.`);
      return;
    }
    const btn = $("#portfolioForm button[type='submit']");
    if (btn) { btn.disabled = true; btn.textContent = "Optimizing…"; }
    try {
      const data = await api("/api/portfolio/allocate", {
        method: "POST",
        body: JSON.stringify({
          budget_inr: budgetInr, market: $("#pfMarket").value,
          risk_preference: $("#pfRisk").value, tenure_months: Number($("#pfTenure").value) || null,
          max_single_asset_pct: Number($("#pfCap").value), min_assets: Number($("#pfMinAssets").value),
          max_assets: Number($("#pfMaxAssets").value), requires_guarantee: $("#pfGuarantee").checked,
        }),
      });
      renderPortfolioResult(data);
    } catch (err) {
      toast(`Allocation error: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Build Live Allocation Plan"; }
    }
  });

  // ================= ZERO-TOKEN STRESS TEST & REBALANCER =================
  function renderRebalanceHtml(rb) {
    const out = $("#rebalanceOutput");
    if (!out || !rb) return;
    state.lastRebalance = rb;
    out.innerHTML = `
      <div class="table-scroll"><table class="data-table compact">
        <thead><tr><th>Holding</th><th>Current</th><th>Target</th><th>Action</th><th>Trade Amount</th></tr></thead>
        <tbody>
          ${rb.trades.map((t) => `<tr>
            <td><strong>${esc(t.name.split(" - ")[0])}</strong></td>
            <td class="mono">${fmtINR(t.current_value_inr)} (${t.current_weight_pct}%)</td>
            <td class="mono">${fmtINR(t.target_value_inr)} (${t.target_weight_pct}%)</td>
            <td><span class="badge ${t.action === "BUY" ? "badge-ok" : t.action === "SELL" ? "badge-danger" : "badge-neutral"}">${t.action}</span></td>
            <td class="mono">${t.trade_amount_inr > 0 ? fmtINR(t.trade_amount_inr) : "—"}</td>
          </tr>`).join("")}
        </tbody>
      </table></div>`;
  }

  function renderPortfolioStressHtml(st, allocations) {
    const panel = $("#portfolioStressPanel");
    if (!panel || !st) return;
    panel.classList.remove("hidden");
    const prevCashInr = Number($("#rbCash")?.dataset?.inrVal || 25000);
    panel.innerHTML = `
      <div class="card">
        <div class="panel-header">
          <div>
            <h3 style="margin:0">Macro Stress Tester &amp; Fresh-Cash Rebalancer</h3>
            <p class="muted small" style="margin:2px 0 0">Hypothetical asset-class shocks on your ${fmtINR(st.total_value_inr)} plan.</p>
          </div>
          <div style="display:flex;gap:8px;align-items:center">
            <label class="muted small">Add Cash (<span data-cur-sym>${curSymbol()}</span>): <input type="number" id="rbCash" class="input mono" value="${inrToInputVal(prevCashInr)}" min="0" step="any" data-cur-input data-inr-val="${Math.round(prevCashInr)}" style="width:104px;padding:5px 8px" /></label>
            <button type="button" class="btn-ghost btn-sm" id="rbRunBtn">Compute Trades</button>
          </div>
        </div>
        <div class="table-scroll"><table class="data-table compact">
          <thead><tr><th>Scenario</th><th>Impact</th><th>Stressed Value</th><th>Worst Hit</th><th>Best Cushion</th></tr></thead>
          <tbody>
            ${st.scenarios.map((s) => {
              const cls = s.portfolio_delta_pct >= 0 ? "cagr-pos" : "cagr-neg";
              return `<tr>
                <td><strong>${esc(s.name)}</strong><div class="muted" style="font-size:0.69rem">${esc(localizeCurrencyText(s.description))}</div></td>
                <td class="mono ${cls}"><strong>${s.portfolio_delta_pct >= 0 ? "+" : ""}${s.portfolio_delta_pct}%</strong><div style="font-size:0.69rem">${s.portfolio_delta_inr >= 0 ? "+" : ""}${fmtINR(s.portfolio_delta_inr)}</div></td>
                <td class="mono">${fmtINR(s.stressed_value_inr)}</td>
                <td class="small">${s.worst_hit ? `${esc(s.worst_hit.name.slice(0, 22))} (${s.worst_hit.shock_pct}%)` : "—"}</td>
                <td class="small">${s.best_cushion ? `${esc(s.best_cushion.name.slice(0, 22))} (${s.best_cushion.shock_pct >= 0 ? "+" : ""}${s.best_cushion.shock_pct}%)` : "—"}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table></div>
        <div id="rebalanceOutput" style="margin-top:12px"></div>
        <div class="disclaimer-bar" style="margin-top:12px">${esc(localizeCurrencyText(st.disclaimer))}</div>
      </div>`;

    bindCurrencyInput($("#rbCash"));
    $("#rbRunBtn")?.addEventListener("click", async () => {
      try {
        const cashInr = Math.max(0, getInputINR("#rbCash"));
        const rb = await api("/api/portfolio/rebalance", {
          method: "POST",
          body: JSON.stringify({
            holdings: allocations.map((a) => ({ name: a.name, current_value_inr: a.allocated_inr, target_weight_pct: a.weight_pct })),
            new_cash_inr: cashInr,
            drift_threshold_pct: 3.0,
          }),
        });
        renderRebalanceHtml(rb);
      } catch (err) { toast(`Rebalance error: ${err.message}`); }
    });
  }

  async function renderPortfolioStressAndRebalance(allocations) {
    const panel = $("#portfolioStressPanel");
    if (!panel || !allocations?.length) return;
    panel.classList.remove("hidden");
    try {
      const st = await api("/api/portfolio/stress-test", {
        method: "POST",
        body: JSON.stringify({ allocations }),
      });
      state.lastPortfolioStress = st;
      renderPortfolioStressHtml(st, allocations);
    } catch { panel.classList.add("hidden"); }
  }

  // ================= PORTFOLIO TAX & OVERLAP =================
  function renderPortfolioTaxHtml(tax, allocations, holdingMonths, slabPct) {
    const panel = $("#portfolioTaxPanel");
    if (!panel || !tax) return;
    panel.classList.remove("hidden");
    const hm = holdingMonths ?? Number($("#txHoldMos")?.value) ?? Number($("#pfTenure")?.value) ?? 24;
    const sp = slabPct ?? Number($("#txSlab")?.value) ?? 20;
    const s = tax.summary;
    const warnHtml = tax.overlap_warnings?.length
      ? tax.overlap_warnings.map((w) => `<div class="alert ${w.severity === "high" ? "alert-danger" : "alert-warn"}" style="padding:10px 14px;margin-bottom:8px"><strong>${w.severity === "high" ? "⛔" : "⚠"} ${esc(w.title)}:</strong> <span class="small">${esc(localizeCurrencyText(w.detail))}</span></div>`).join("")
      : `<div class="safety-item" style="border-color:var(--accent-border);margin-bottom:10px">✓ <strong>Clean Diversification</strong> — no duplicate Nifty/category overlap or single-provider concentration detected.</div>`;

    panel.innerHTML = `
      <div class="card">
        <div class="panel-header">
          <div>
            <h3 style="margin:0">Overlap Check &amp; India Tax-Aware Estimate (FY24–25+ Rules)</h3>
            <p class="muted small" style="margin:2px 0 0">Adjust holding period or tax slab to compare STCG vs. LTCG post-tax gains.</p>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <label class="muted small">Hold (mos): <input type="number" id="txHoldMos" class="input mono" value="${hm}" min="1" max="240" style="width:74px;padding:5px 8px" /></label>
            <label class="muted small">Slab: <select id="txSlab" class="select select-sm">
              ${[0, 5, 10, 15, 20, 30].map((r) => `<option value="${r}" ${Number(sp) === r ? "selected" : ""}>${r}%</option>`).join("")}
            </select></label>
          </div>
        </div>

        ${warnHtml}

        <div class="metrics-row" style="margin:12px 0">
          <div class="metric-mini"><div class="lbl">Gross Est. Gain</div><div class="val cagr-pos">+${fmtINR(s.gross_gain_inr)}</div></div>
          <div class="metric-mini"><div class="lbl">Est. Tax Drag</div><div class="val cagr-neg">${s.estimated_tax_inr > 0 ? "-" : ""}${fmtINR(s.estimated_tax_inr)} (${s.effective_tax_rate_pct}%)</div></div>
          <div class="metric-mini"><div class="lbl">Net Post-Tax Gain</div><div class="val cagr-pos">+${fmtINR(s.net_post_tax_gain_inr)}</div></div>
          <div class="metric-mini"><div class="lbl">LTCG Exemption Used</div><div class="val">${fmtINR(s.equity_ltcg_exemption_used_inr)}</div></div>
        </div>
        ${s.elss_80c_eligible_inr > 0 ? `<div class="safety-item" style="border-color:var(--blue);margin-bottom:10px">★ <strong>ELSS Sec 80C Eligible:</strong> ${fmtINR(s.elss_80c_eligible_inr)} (est. tax saving ~${fmtINR(s.elss_estimated_80c_savings_inr)} under Old Tax Regime; 3-yr lock-in applies).</div>` : ""}

        <div class="table-scroll"><table class="data-table compact">
          <thead><tr><th>Holding</th><th>Regime</th><th>Assumed Rate</th><th>Gross Gain</th><th>Est. Tax</th><th>Net Gain</th></tr></thead>
          <tbody>
            ${tax.items.map((it) => `<tr><td><strong>${esc((it.name || "").split(" - ")[0])}</strong><div class="muted" style="font-size:0.69rem">${esc(localizeCurrencyText(it.note))}</div></td><td><span class="badge badge-neutral">${esc(it.regime_label)}</span></td><td class="mono">${it.assumed_rate_pct}%</td><td class="mono">+${fmtINR(it.gross_gain_inr)}</td><td class="mono cagr-neg">${it.tax_inr > 0 ? "-" : ""}${fmtINR(it.tax_inr)}</td><td class="mono cagr-pos">+${fmtINR(it.net_gain_inr)}</td></tr>`).join("")}
          </tbody>
        </table></div>
        <div class="disclaimer-bar" style="margin-top:12px">${esc(localizeCurrencyText(tax.disclaimer))}</div>
      </div>`;

    const rerun = () => renderPortfolioTaxAndOverlap(allocations, Number($("#txHoldMos").value) || 24, Number($("#txSlab").value) || 20);
    $("#txHoldMos")?.addEventListener("change", rerun);
    $("#txSlab")?.addEventListener("change", rerun);
  }

  async function renderPortfolioTaxAndOverlap(allocations, holdingMonths, slabPct) {
    const panel = $("#portfolioTaxPanel");
    if (!panel || !allocations?.length) return;
    panel.classList.remove("hidden");
    try {
      const tax = await api("/api/portfolio/tax-estimate", {
        method: "POST",
        body: JSON.stringify({ allocations, holding_months: holdingMonths, income_slab_pct: slabPct }),
      });
      state.lastPortfolioTax = tax;
      renderPortfolioTaxHtml(tax, allocations, holdingMonths, slabPct);
    } catch (err) {
      panel.innerHTML = `<div class="alert alert-warn">${esc(err.message)}</div>`;
    }
  }

  // ================= WATCHLIST & ALERTS =================
  async function loadWatchlistView() {
    if (!state.lastCatalogItems.length) {
      try { const d = await api("/api/opportunities"); state.lastCatalogItems = d.items || []; } catch { /* silent */ }
    }
    const sel = $("#alInstrument");
    if (sel) {
      sel.innerHTML = state.lastCatalogItems
        .map((o) => `<option value="${esc(o.opportunity_id)}">${esc(o.name)} (${fmtPricePlain(o)})</option>`)
        .join("");
    }
    const [wl, al] = await Promise.all([api("/api/watchlist"), api("/api/alerts")]);
    $("#alertStatusChip").textContent = `${al.triggered_count} triggered · ${al.count} active`;

    const wlBox = $("#watchlistContainer");
    if (!wl.items.length) {
      wlBox.innerHTML = `<div class="empty-state"><h3>Your watchlist is empty</h3><p class="muted">Click <strong>☆ Watch</strong> on any live card in Search or Markets to pin instruments and track unrealized P&amp;L.</p></div>`;
    } else {
      wlBox.innerHTML = `<div class="table-scroll"><table class="data-table">
        <thead><tr><th>Instrument</th><th>1Y Trend</th><th>Entry</th><th>Live Price</th><th>Units</th><th>P&amp;L</th><th></th></tr></thead>
        <tbody>
          ${wl.items.map((w) => {
            const pCls = w.pnl_pct == null ? "" : w.pnl_pct >= 0 ? "cagr-pos" : "cagr-neg";
            return `<tr>
              <td><strong>${esc(w.name)}</strong><div class="muted" style="font-size:0.72rem">${esc(w.opportunity_id)} · ${marketBadge(w.market)}</div></td>
              <td>${renderAreaSparkline(w.sparkline, 86, 26, false)}</td>
              <td class="mono"><input type="number" class="input mono" style="width:94px;padding:4px 7px;font-size:0.78rem" value="${w.entry_price ?? ""}" step="0.01" data-wl-entry="${esc(w.opportunity_id)}" /></td>
              <td class="mono">${fmtPrice(w)}</td>
              <td class="mono"><input type="number" class="input mono" style="width:74px;padding:4px 7px;font-size:0.78rem" value="${w.units || 0}" step="0.5" min="0" data-wl-units="${esc(w.opportunity_id)}" /></td>
              <td class="mono ${pCls}">${w.pnl_pct != null ? fmtPct(w.pnl_pct, true) : "—"}${w.pnl_inr != null ? `<div style="font-size:0.7rem">${w.pnl_inr >= 0 ? "+" : ""}${fmtINR(w.pnl_inr)}</div>` : ""}</td>
              <td style="white-space:nowrap">
                <button class="btn-ghost btn-sm" data-wl-save="${esc(w.opportunity_id)}">Save</button>
                <button class="btn-ghost btn-sm btn-danger" data-wl-del="${esc(w.opportunity_id)}">×</button>
              </td>
            </tr>`;
          }).join("")}
        </tbody></table></div>`;

      $$("[data-wl-save]").forEach((b) =>
        b.addEventListener("click", async () => {
          const oid = b.dataset.wlSave;
          const entry = Number($(`[data-wl-entry="${oid}"]`).value) || null;
          const units = Number($(`[data-wl-units="${oid}"]`).value) || 0;
          await api("/api/watchlist", { method: "POST", body: JSON.stringify({ opportunity_id: oid, entry_price: entry, units }) });
          toast(`Updated ${oid}`);
          loadWatchlistView();
        })
      );
      $$("[data-wl-del]").forEach((b) =>
        b.addEventListener("click", async () => {
          await api(`/api/watchlist/${encodeURIComponent(b.dataset.wlDel)}`, { method: "DELETE" });
          toast(`Removed ${b.dataset.wlDel}`);
          refreshHealth();
          loadWatchlistView();
        })
      );
    }

    const alBox = $("#alertsList");
    if (!al.items.length) {
      alBox.innerHTML = `<div class="empty-state"><p class="muted small">No alerts configured yet. Create one on the left.</p></div>`;
    } else {
      const condLbl = { price_above: "≥", price_below: "≤", drawdown_above: "Drawdown ≥" };
      alBox.innerHTML = `<div style="display:flex;flex-direction:column;gap:8px">` +
        al.items.map((a) => `
          <div class="safety-item" style="${a.triggered ? "border-color:var(--danger);background:var(--danger-soft)" : ""}">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
              <strong>${esc(a.name.split(" - ")[0])}</strong>
              <div style="display:flex;gap:6px;align-items:center">
                <span class="badge ${a.triggered ? "badge-danger" : "badge-ok"}">${a.triggered ? "TRIGGERED" : "Watching"}</span>
                <button class="btn-ghost btn-sm btn-danger" data-al-del="${a.id}">×</button>
              </div>
            </div>
            <div class="muted small mono" style="margin-top:4px">
              ${condLbl[a.condition] || a.condition} ${a.condition === "drawdown_above" ? `${a.threshold}%` : a.threshold} · Current: ${a.current_value != null ? (a.condition === "drawdown_above" ? `${a.current_value}%` : a.current_value) : "—"}
              ${a.note ? ` · "${esc(a.note)}"` : ""}
            </div>
          </div>`).join("") + `</div>`;
      $$("[data-al-del]").forEach((b) =>
        b.addEventListener("click", async () => {
          try {
            await api(`/api/alerts/${b.dataset.alDel}`, { method: "DELETE" });
            refreshHealth();
            loadWatchlistView();
          } catch (err) { toast(`Delete alert error: ${err.message}`); }
        })
      );
    }
  }

  $("#wlRefreshBtn")?.addEventListener("click", () => loadWatchlistView());
  $("#alertForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/alerts", {
        method: "POST",
        body: JSON.stringify({
          opportunity_id: $("#alInstrument").value,
          condition: $("#alCondition").value,
          threshold: Number($("#alThreshold").value),
          note: $("#alNote").value.trim(),
        }),
      });
      $("#alThreshold").value = "";
      $("#alNote").value = "";
      toast("Live alert created!");
      refreshHealth();
      loadWatchlistView();
    } catch (err) { toast(`Alert error: ${err.message}`); }
  });

  // Zero-Token Holdings CSV Audit & Tax-Loss Harvesting
  $("#haLoadSampleBtn")?.addEventListener("click", () => {
    $("#haCsvInput").value = [
      "name,category,invested_inr,current_value_inr,holding_months",
      "HDFC Flexi Cap Direct,Flexi Cap Equity,120000,148000,9",
      "Nippon India ETF IT BeES,Sector ETF,80000,68500,14",
      "Reliance Industries,Large Cap Stock,95000,79000,7",
      "Nippon India ETF Gold BeES,Gold ETF,50000,61500,18",
      "HDFC Liquid Fund,Liquid Fund,40000,42700,12",
    ].join("\n");
  });

  $("#holdingsAuditForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const csvText = $("#haCsvInput").value.trim();
    const out = $("#holdingsAuditResult");
    if (!csvText) return toast("Paste CSV or click Load Sample CSV first.");
    try {
      const r = await api("/api/holdings/audit", {
        method: "POST",
        body: JSON.stringify({ csv_text: csvText, income_slab_pct: Number($("#haSlab").value) || 20 }),
      });
      const s = r.summary;
      out.innerHTML = `
        <div class="metrics-row" style="margin-bottom:12px">
          <div class="metric-mini"><div class="lbl">Invested / Current</div><div class="val">${fmtINR(s.total_invested_inr)} / ${fmtINR(s.total_current_inr)}</div></div>
          <div class="metric-mini"><div class="lbl">Total P&amp;L</div><div class="val ${s.total_pnl_inr >= 0 ? "cagr-pos" : "cagr-neg"}">${s.total_pnl_inr >= 0 ? "+" : ""}${fmtINR(s.total_pnl_inr)} (${fmtPct(s.total_pnl_pct, true)})</div></div>
          <div class="metric-mini"><div class="lbl">Harvestable Loss</div><div class="val cagr-warn">${fmtINR(s.total_harvestable_loss_inr)} (${s.harvest_opportunities})</div></div>
          <div class="metric-mini"><div class="lbl">STCG→LTCG Waits</div><div class="val">${s.ltcg_wait_count}</div></div>
        </div>
        ${r.harvest_candidates.map((h) => `<div class="alert alert-warn" style="padding:9px 12px;margin-bottom:6px"><strong>Tax-Loss Harvest Candidate: ${esc(h.name)}</strong> — Unrealized loss ${fmtINR(h.unrealized_loss_inr)} (est. offset up to ~${fmtINR(h.estimated_tax_offset_inr)}).</div>`).join("")}
        ${r.ltcg_wait_hints.map((w) => `<div class="safety-item" style="border-color:var(--blue);margin-bottom:6px">⏳ <strong>${esc(w.name)}:</strong> Hold <strong>${w.months_to_ltcg} more month(s)</strong> to shift STCG (20%) → LTCG (12.5%), saving ~${fmtINR(w.potential_rate_saving_inr)}.</div>`).join("")}
        <div class="table-scroll" style="margin-top:10px"><table class="data-table compact">
          <thead><tr><th>Holding</th><th>Category</th><th>Invested</th><th>Current</th><th>P&amp;L</th><th>Held</th><th>Flag</th></tr></thead>
          <tbody>
            ${r.holdings.map((h) => `<tr>
              <td><strong>${esc(h.name)}</strong></td>
              <td>${esc(h.category)}</td>
              <td class="mono">${fmtINR(h.invested_inr)}</td>
              <td class="mono">${fmtINR(h.current_value_inr)}</td>
              <td class="mono ${h.pnl_inr >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(h.pnl_pct, true)}</td>
              <td class="mono">${h.holding_months}m</td>
              <td><span class="badge ${h.tax_flag === "HARVEST LOSS" ? "badge-warn" : h.tax_flag.startsWith("WAIT") ? "badge-blue" : "badge-ok"}">${esc(h.tax_flag)}</span></td>
            </tr>`).join("")}
          </tbody>
        </table></div>
        <div class="disclaimer-bar" style="margin-top:10px">${esc(r.disclaimer)}</div>`;
    } catch (err) {
      out.innerHTML = `<div class="alert alert-danger" style="padding:10px 12px">${esc(err.message)}</div>`;
    }
  });

  // ================= GOAL-BASED PLANNER =================
  function renderGoalChartSVG(points, w = 600, h = 190) {
    if (!points || points.length < 2) return "";
    const padL = 56, padR = 16, padT = 18, padB = 30;
    const plotW = w - padL - padR, plotH = h - padT - padB;
    const maxV = Math.max(...points.map((p) => Math.max(p.total_inr, p.target_inr)), 1) * 1.08;
    const xOf = (i) => padL + (i / (points.length - 1)) * plotW;
    const yOf = (v) => padT + plotH - (v / maxV) * plotH;

    let grid = "";
    for (let t = 0; t <= 4; t++) {
      const val = (maxV * t) / 4;
      const y = yOf(val);
      const lbl = fmtAxisCompact(val);
      grid += `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="rgba(255,255,255,0.07)" />`;
      grid += `<text x="${padL - 7}" y="${y + 3}" text-anchor="end" font-family="JetBrains Mono, monospace" font-size="8.5" fill="#76889d">${lbl}</text>`;
    }
    const targetY = yOf(points[0].target_inr);
    const tLine = points.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(p.total_inr).toFixed(1)}`).join(" ");
    const tArea = `${tLine} L${xOf(points.length - 1).toFixed(1)},${padT + plotH} L${xOf(0).toFixed(1)},${padT + plotH} Z`;
    const iLine = points.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(p.invested_inr).toFixed(1)}`).join(" ");
    const xLabels = points
      .filter((_, i) => i === 0 || i === points.length - 1 || i % Math.max(1, Math.ceil(points.length / 6)) === 0)
      .map((p) => `<text x="${xOf(p.year).toFixed(1)}" y="${h - 10}" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.5" fill="#76889d">Y${p.year}</text>`)
      .join("");

    return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">
      ${grid}
      <line x1="${padL}" y1="${targetY}" x2="${w - padR}" y2="${targetY}" stroke="#f5c56b" stroke-width="1.3" stroke-dasharray="5 4" />
      <text x="${w - padR - 4}" y="${Math.max(12, targetY - 5)}" text-anchor="end" font-size="8.5" fill="#f5c56b" font-weight="600">GOAL TARGET</text>
      <path d="${tArea}" fill="rgba(0,229,160,0.16)" />
      <path d="${tLine}" fill="none" stroke="#00e5a0" stroke-width="2.3" />
      <path d="${iLine}" fill="none" stroke="#38bdf8" stroke-width="1.6" stroke-dasharray="4 3" />
      ${xLabels}
    </svg>`;
  }

  ["#gpYears", "#gpRate", "#gpInfl"].forEach((sel) => {
    const el = $(sel);
    if (!el) return;
    el.addEventListener("input", () => {
      $("#gpYearsVal").textContent = `${$("#gpYears").value} yrs`;
      $("#gpRateVal").textContent = `${Number($("#gpRate").value).toFixed(1)}%`;
      $("#gpInflVal").textContent = `${Number($("#gpInfl").value).toFixed(1)}%`;
    });
  });
  $("#gpAdjustInfl")?.addEventListener("change", (e) => {
    $("#gpInflField").classList.toggle("hidden", !e.target.checked);
  });

  $$("[data-goal-preset]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const p = JSON.parse(btn.dataset.goalPreset);
      $("#gpName").value = p.name;
      setInputINR("#gpTarget", p.target);
      setInputINR("#gpCorpus", p.corpus);
      $("#gpYears").value = p.years; $("#gpYearsVal").textContent = `${p.years} yrs`;
      $("#gpRate").value = p.rate; $("#gpRateVal").textContent = `${Number(p.rate).toFixed(1)}%`;
      $("#gpAdjustInfl").checked = p.infl;
      $("#gpInflField").classList.toggle("hidden", !p.infl);
      runGoalPlan();
    })
  );

  $("#goalForm")?.addEventListener("submit", (e) => { e.preventDefault(); runGoalPlan(); });

  function renderGoalResult(data) {
    if (!data) return;
    state.lastGoalResponse = data;
    const b = data.scenarios.base;
    const scList = [data.scenarios.conservative, data.scenarios.base, data.scenarios.optimistic];
    $("#goalResult").innerHTML = `
      <div class="goal-hero">
        <div>
          <div class="muted small" style="text-transform:uppercase;letter-spacing:0.08em;font-weight:700">Required Monthly SIP (Base @ ${b.annual_return_pct}%)</div>
          <div class="goal-sip-big">${b.already_funded ? "Already Funded!" : `${fmtINR(b.required_monthly_sip_inr)}/mo`}</div>
          <div class="muted small mono" style="margin-top:4px">
            Target${data.adjust_for_inflation ? ` (inflation-adjusted @ ${data.inflation_pct}%)` : ""}: <strong>${fmtINR(data.inflation_adjusted_target_inr)}</strong> · Or lumpsum today: ${fmtINR(b.required_lumpsum_inr)}
          </div>
        </div>
        <span class="badge ${riskBadgeClass(data.recommended_risk)}" style="padding:6px 12px">Suggested: ${esc(data.recommended_risk)}</span>
      </div>

      <div class="scenario-grid">
        ${scList.map((sc) => `
          <div class="scenario-card ${sc.label === "Base" ? "base" : ""}">
            <div class="sc-lbl">${esc(sc.label)} · ${sc.annual_return_pct}% p.a.</div>
            <div class="sc-sip">${sc.already_funded ? `${curSymbol()}0/mo` : `${fmtINR(sc.required_monthly_sip_inr)}/mo`}</div>
            <div class="sc-sub">Invested: ${fmtINR(sc.total_invested_inr)}</div>
            <div class="sc-sub cagr-pos">Est. Gain: +${fmtINR(sc.estimated_gain_inr)}</div>
          </div>`).join("")}
      </div>

      <div style="background:var(--surface-sub);border:1px solid var(--border);border-radius:14px;padding:14px;margin-bottom:14px">
        <div class="bt-legend" style="margin-bottom:6px">
          <span class="bt-leg-item"><span class="bt-swatch" style="background:#00e5a0"></span>Projected Corpus</span>
          <span class="bt-leg-item"><span class="bt-swatch" style="background:#38bdf8"></span>Total Invested</span>
          <span class="bt-leg-item"><span class="bt-swatch" style="background:#f5c56b"></span>Target Milestone</span>
        </div>
        ${renderGoalChartSVG(data.yearly_projection)}
      </div>

      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button type="button" class="btn-primary btn-sm" id="goalToPortfolioBtn">Build Portfolio for This Goal →</button>
        <button type="button" class="btn-ghost btn-sm" id="goalSaveBtn">★ Save Goal</button>
        <button type="button" class="btn-ghost btn-sm" id="goalToSearchBtn">Search Matching Funds →</button>
      </div>
      <div class="disclaimer-bar" style="margin-top:14px">${esc(localizeCurrencyText(data.disclaimer))}</div>`;

    $("#goalSaveBtn")?.addEventListener("click", async () => {
      try {
        await api("/api/goals", {
          method: "POST",
          body: JSON.stringify({
            goal_name: data.goal_name,
            target_amount_inr: data.nominal_target_inr,
            current_corpus_inr: data.current_corpus_inr,
            years: data.years,
            expected_return_pct: data.base_return_pct,
            inflation_pct: data.inflation_pct,
            adjust_for_inflation: data.adjust_for_inflation,
          }),
        });
        toast(`Saved goal "${data.goal_name}"`);
        loadSavedGoals();
      } catch (err) { toast(`Save error: ${err.message}`); }
    });

    $("#goalToPortfolioBtn")?.addEventListener("click", () => {
      setInputINR("#pfBudget", data.suggested_portfolio_budget_inr);
      $("#pfRisk").value = data.recommended_risk;
      $("#pfTenure").value = data.suggested_tenure_months;
      switchView("portfolio");
      toast(`Pre-filled Portfolio Builder for "${data.goal_name}"`);
    });
    $("#goalToSearchBtn")?.addEventListener("click", () => {
      switchView("search");
      $("#queryInput").value = data.suggested_query;
      state.overrides = {};
      runSearch(data.suggested_query);
    });
  }

  async function runGoalPlan() {
    const targetInr = getInputINR("#gpTarget");
    const corpusInr = Math.max(0, getInputINR("#gpCorpus"));
    if (!Number.isFinite(targetInr) || targetInr < 1000) {
      toast(`Minimum target amount is ${fmtINR(1000)}.`);
      return;
    }
    const goalName = $("#gpName").value.trim() || "Financial Goal";
    const btn = $("#goalForm button[type='submit']");
    if (btn) { btn.disabled = true; btn.textContent = "Calculating…"; }
    try {
      const data = await api("/api/goal/plan", {
        method: "POST",
        body: JSON.stringify({
          goal_name: goalName,
          target_amount_inr: targetInr,
          current_corpus_inr: corpusInr,
          years: Number($("#gpYears").value),
          expected_return_pct: Number($("#gpRate").value),
          inflation_pct: Number($("#gpInfl").value),
          adjust_for_inflation: $("#gpAdjustInfl").checked,
        }),
      });
      renderGoalResult(data);
    } catch (err) {
      toast(`Goal error: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Calculate Goal Plan"; }
    }
  }

  // Saved Multi-Goal Tracker
  async function loadSavedGoals() {
    const box = $("#savedGoalsList");
    if (!box) return;
    try {
      const data = await api("/api/goals");
      box.dataset.loaded = "1";
      if (!data.items?.length) {
        box.innerHTML = `<p class="muted small">No saved goals yet. Calculate a goal above and click <strong>★ Save Goal</strong>.</p>`;
        return;
      }
      box.innerHTML = `<div class="scenario-grid" style="grid-template-columns:repeat(auto-fill, minmax(260px, 1fr))">` +
        data.items.map((g) => `
          <div class="scenario-card">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
              <strong style="font-size:0.9rem">${esc(g.goal_name)}</strong>
              <button type="button" class="btn-ghost btn-sm btn-danger" data-del-goal="${g.id}">×</button>
            </div>
            <div class="muted small mono" style="margin:4px 0 8px">
              Saved: ${fmtINR(g.current_corpus_inr)} / ${fmtINR(g.effective_target_inr)} (${g.years}y)
            </div>
            <div class="bar-track" style="height:7px;margin-bottom:8px"><div class="bar-fill" style="width:${g.progress_pct}%"></div></div>
            <div style="display:flex;justify-content:space-between;font-size:0.75rem" class="mono">
              <span class="cagr-pos">${g.progress_pct}% funded</span>
              <span>SIP: ${fmtINR(g.required_monthly_sip_inr)}/mo</span>
            </div>
          </div>`).join("") + `</div>`;
      $$("[data-del-goal]").forEach((b) =>
        b.addEventListener("click", async () => {
          try {
            await api(`/api/goals/${b.dataset.delGoal}`, { method: "DELETE" });
            toast("Goal removed");
            loadSavedGoals();
          } catch (err) { toast(`Delete goal error: ${err.message}`); }
        })
      );
    } catch { /* silent */ }
  }

  // Test Telegram Bot button
  $("#testTelegramBtn")?.addEventListener("click", async () => {
    try {
      const r = await api("/api/alerts/test-telegram", { method: "POST" });
      toast(r.sent ? "Telegram test alert sent!" : (r.detail || r.reason || "Telegram not configured."), 4500);
    } catch (err) { toast(`Error: ${err.message}`); }
  });

  // ================= REAL HISTORICAL BACKTESTER =================
  const BT_COLORS = ["#00e5a0", "#38bdf8", "#f5c56b", "#b49bff", "#ff6b7a", "#94a3b8"];

  async function initBacktestView() {
    if (!state.lastCatalogItems.length) {
      try {
        const d = await api("/api/opportunities");
        state.lastCatalogItems = d.items || [];
      } catch { /* silent */ }
    }
    const sel = $("#btAddSelect");
    const liveOnly = state.lastCatalogItems.filter((o) => o.data_source === "amfi_mfapi" || o.data_source === "yahoo_finance");
    sel.innerHTML = `<option value="">+ Add live instrument to backtest…</option>` +
      liveOnly.map((o) => `<option value="${esc(o.opportunity_id)}">${esc(o.name)} (${esc(o.opportunity_id)})</option>`).join("");
    renderBtSelectedChips();
  }

  function renderBtSelectedChips() {
    $("#btSelectedCount").textContent = `(${state.btIds.length}/4)`;
    const box = $("#btSelectedChips");
    const byId = Object.fromEntries(state.lastCatalogItems.map((o) => [o.opportunity_id, o]));
    box.innerHTML = state.btIds.map((id) => {
      const o = byId[id];
      const lbl = o ? o.name.split(" - ")[0].slice(0, 26) : id;
      return `<span class="c-chip">${esc(lbl)} <button type="button" data-bt-rm="${esc(id)}">×</button></span>`;
    }).join("") || `<span class="muted small">Select at least 1 instrument below.</span>`;
    $$("[data-bt-rm]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.btIds = state.btIds.filter((x) => x !== btn.dataset.btRm);
        renderBtSelectedChips();
      })
    );
  }

  $("#btAddSelect")?.addEventListener("change", (e) => {
    const val = e.target.value;
    e.target.value = "";
    if (!val) return;
    if (state.btIds.includes(val)) return toast("Already selected.");
    if (state.btIds.length >= 4) return toast("Backtest supports up to 4 instruments.");
    state.btIds.push(val);
    renderBtSelectedChips();
  });

  $$("#btPeriodSelector .seg-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      $$("#btPeriodSelector .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.btPeriod = btn.dataset.period;
    })
  );

  $$("[data-bt-preset]").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.btIds = JSON.parse(btn.dataset.btPreset);
      renderBtSelectedChips();
      runBacktest();
    })
  );

  $("#backtestForm")?.addEventListener("submit", (e) => { e.preventDefault(); runBacktest(); });

  function renderMultiLineSVG(dates, seriesList, { isDrawdown = false, h = 250 } = {}) {
    const w = 780, padL = 62, padR = 38, padT = 18, padB = 30;
    const plotW = w - padL - padR, plotH = h - padT - padB;
    const allVals = seriesList.flatMap((s) => s.values);
    let minV = isDrawdown ? Math.min(-2, ...allVals) * 1.1 : Math.min(...allVals) * 0.94;
    let maxV = isDrawdown ? 0 : Math.max(...allVals) * 1.05;
    if (maxV - minV < 1e-6) maxV = minV + 1;
    const xOf = (i) => padL + (i / Math.max(1, dates.length - 1)) * plotW;
    const yOf = (v) => padT + plotH - ((v - minV) / (maxV - minV)) * plotH;

    let grid = "";
    for (let i = 0; i <= 4; i++) {
      const val = minV + ((maxV - minV) * i) / 4;
      const y = yOf(val);
      const lbl = isDrawdown ? `${val.toFixed(0)}%` : fmtAxisCompact(val);
      grid += `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="rgba(255,255,255,0.07)" />`;
      grid += `<text x="${padL - 7}" y="${y + 3}" text-anchor="end" font-family="JetBrains Mono, monospace" font-size="8.5" fill="#76889d">${lbl}</text>`;
    }

    const lines = seriesList.map((s, si) => {
      const col = s.is_benchmark ? "#94a3b8" : BT_COLORS[si % BT_COLORS.length];
      const dash = s.is_benchmark ? 'stroke-dasharray="5 4"' : "";
      const width = s.is_portfolio ? 2.8 : s.is_benchmark ? 1.8 : 2.1;
      const d = s.values.map((v, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
      return `<path d="${d}" fill="none" stroke="${col}" stroke-width="${width}" ${dash} stroke-linejoin="round" />`;
    }).join("");

    const xTicks = [0, Math.floor(dates.length / 2), dates.length - 1]
      .filter((v, idx, arr) => v >= 0 && arr.indexOf(v) === idx)
      .map((idx) => `<text x="${xOf(idx).toFixed(1)}" y="${h - 10}" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.5" fill="#76889d">${esc(dates[idx])}</text>`)
      .join("");

    const legend = `<div class="bt-legend">${seriesList.map((s, si) => {
      const col = s.is_benchmark ? "#94a3b8" : BT_COLORS[si % BT_COLORS.length];
      const lbl = s.name.split(" - ")[0].replace("Nippon India ETF ", "").replace("State Street ", "");
      return `<span class="bt-leg-item"><span class="bt-swatch" style="background:${col}${s.is_benchmark ? ";opacity:0.7" : ""}"></span>${esc(lbl)}${s.is_benchmark ? " (Benchmark)" : ""}</span>`;
    }).join("")}</div>`;

    return `${legend}<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${grid}${lines}${xTicks}</svg>`;
  }

  function renderCorrHeatmap(cm) {
    if (!cm || !cm.matrix || cm.matrix.length < 2) return `<p class="muted small">Select 2+ instruments to view pairwise correlation.</p>`;
    const cellBg = (v) => {
      if (v >= 0.99) return "rgba(255,255,255,0.06)";
      if (v >= 0.7) return "rgba(255,107,122,0.28)";
      if (v >= 0.35) return "rgba(245,197,107,0.22)";
      return "rgba(0,229,160,0.22)";
    };
    return `
      <div class="table-scroll"><table class="corr-table">
        <thead><tr><th></th>${cm.labels.map((l) => `<th>${esc(l)}</th>`).join("")}</tr></thead>
        <tbody>
          ${cm.matrix.map((row, i) => `<tr><th style="text-align:left">${esc(cm.labels[i])}</th>${row.map((val) => `<td class="corr-cell" style="background:${cellBg(val)}">${val.toFixed(2)}</td>`).join("")}</tr>`).join("")}
        </tbody>
      </table></div>
      <div class="muted small" style="margin-top:8px">Green (&lt;0.35) = strong diversification · Amber (0.35–0.70) = moderate · Red (&gt;0.70) = high overlap</div>`;
  }

  function renderBacktestResult(data) {
    const out = $("#backtestResult");
    if (!out || !data) return;
    state.lastBacktestResponse = data;
    out.innerHTML = `
      <div class="card">
        <div class="panel-header">
          <h3>Growth of ${fmtINR(data.initial_amount_inr)} (${esc(data.start_date)} → ${esc(data.end_date)})</h3>
          <span class="meta-chip">${data.trading_days} aligned trading days · vs ${esc(data.benchmark_symbol)}</span>
        </div>
        ${renderMultiLineSVG(data.dates, data.growth_series, { isDrawdown: false, h: 270 })}
      </div>

      <div class="card table-card">
        <div class="table-scroll">
          <table class="data-table compact">
            <thead><tr><th>Instrument</th><th>Final Value</th><th>Total Ret</th><th>CAGR</th><th>Vol</th><th>Sharpe</th><th>Max DD</th><th>Beta</th><th>Alpha</th><th>Corr</th></tr></thead>
            <tbody>
              ${data.metrics.map((m) => `
                <tr style="${m.is_portfolio ? "background:rgba(0,229,160,0.06)" : ""}">
                  <td><strong>${esc(m.name.split(" - ")[0])}</strong> ${m.is_benchmark ? '<span class="badge badge-neutral">Bench</span>' : m.is_portfolio ? '<span class="badge badge-ok">Blend</span>' : ""}</td>
                  <td class="mono"><strong>${fmtINR(m.final_value_inr)}</strong></td>
                  <td class="mono ${m.total_return_pct >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(m.total_return_pct, true)}</td>
                  <td class="mono ${m.cagr_pct >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(m.cagr_pct, true)}</td>
                  <td class="mono">${fmtPct(m.volatility_pct)}</td>
                  <td class="mono">${m.sharpe_ratio.toFixed(2)}</td>
                  <td class="mono cagr-neg">-${m.max_drawdown_pct.toFixed(2)}%</td>
                  <td class="mono">${m.beta.toFixed(2)}</td>
                  <td class="mono ${m.alpha_pct >= 0 ? "cagr-pos" : "cagr-neg"}">${fmtPct(m.alpha_pct, true)}</td>
                  <td class="mono">${m.correlation_to_benchmark != null ? m.correlation_to_benchmark.toFixed(2) : "—"}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="two-col equal">
        <div class="card">
          <h3>Underwater Drawdown Curve</h3>
          ${renderMultiLineSVG(data.dates, data.drawdown_series, { isDrawdown: true, h: 210 })}
        </div>
        <div class="card">
          <h3>Pairwise Correlation Matrix</h3>
          ${renderCorrHeatmap(data.correlation_matrix)}
        </div>
      </div>
      <div class="disclaimer-bar">${esc(localizeCurrencyText(data.disclaimer))}</div>`;
  }

  async function runBacktest() {
    if (!state.btIds.length) return toast("Select at least 1 live instrument.");
    const amountInr = getInputINR("#btAmount") || 100000;
    if (!Number.isFinite(amountInr) || amountInr < 1000) {
      toast(`Minimum backtest amount is ${fmtINR(1000)}.`);
      return;
    }
    const btn = $("#btRunBtn");
    const out = $("#backtestResult");
    btn.disabled = true; btn.textContent = "Backtesting…";
    out.innerHTML = `<div class="skeleton"></div>`;
    try {
      const data = await api("/api/backtest", {
        method: "POST",
        body: JSON.stringify({
          opportunity_ids: state.btIds,
          benchmark_symbol: $("#btBenchmark").value,
          period: state.btPeriod,
          initial_amount_inr: amountInr,
          risk_free_rate_pct: Number($("#btRf").value) || 6.5,
        }),
      });
      renderBacktestResult(data);
    } catch (err) {
      out.innerHTML = `<div class="alert alert-danger"><h4>Backtest Error</h4><p style="margin:0;font-size:0.86rem">${esc(err.message)}</p></div>`;
    } finally {
      btn.disabled = false; btn.textContent = "Run Backtest";
    }
  }

  // ================= RISK PROFILER =================
  function renderProfilerResult(p) {
    const out = $("#profilerResult");
    if (!out || !p) return;
    state.lastProfilerResponse = p;
    const displayQuery = localizeCurrencyText(p.suggested_query);
    out.innerHTML = `
      <div class="panel-header"><h3>${esc(p.persona)}</h3><span class="badge ${riskBadgeClass(p.risk_preference)}" style="padding:5px 12px">${esc(p.risk_preference)}</span></div>
      <div class="bar-track" style="height:10px;margin:14px 0"><div class="bar-fill" style="width:${(p.score / p.max_score) * 100}%"></div></div>
      <p class="small muted mono">Suitability Score: ${p.score} / ${p.max_score} · Horizon: ${esc(p.suggested_horizon)} · Budget: ${fmtINR(p.suggested_budget_inr)}</p>
      <p style="color:var(--text-secondary)">${esc(p.description)}</p>
      <div style="background:var(--surface-sub);border:1px solid var(--border);border-radius:14px;padding:16px;margin-top:14px">
        <div class="muted small">Recommended Live Query</div>
        <p style="margin:6px 0 14px;font-weight:600">"${esc(displayQuery)}"</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button type="button" class="btn-primary btn-sm" id="launchProfilerSearch">Search Live Funds →</button>
          <button type="button" class="btn-ghost btn-sm" id="launchProfilerPortfolio">Open Portfolio Builder →</button>
        </div>
      </div>`;
    $("#launchProfilerSearch")?.addEventListener("click", () => {
      switchView("search");
      $("#queryInput").value = p.suggested_query;
      state.overrides = {};
      runSearch(p.suggested_query);
    });
    $("#launchProfilerPortfolio")?.addEventListener("click", () => {
      setInputINR("#pfBudget", p.suggested_budget_inr);
      $("#pfRisk").value = p.risk_preference;
      switchView("portfolio");
    });
  }

  $("#profilerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = $("#profilerResult");
    const btn = $("#rpSubmitBtn") || $("#profilerForm button[type='submit']");
    const budgetInr = Math.round(getInputINR("#rpBudget"));
    if (!Number.isFinite(budgetInr) || budgetInr < 1000) {
      toast(`Minimum budget is ${fmtINR(1000)}.`);
      out.innerHTML = `<div class="alert alert-warn"><h4>Check Budget Amount</h4><p style="margin:0;font-size:0.86rem">Please enter at least ${fmtINR(1000)} to calculate your risk profile.</p></div>`;
      return;
    }
    if (btn) { btn.disabled = true; btn.textContent = "Calculating…"; }
    try {
      const p = await api("/api/risk-profile", {
        method: "POST",
        body: JSON.stringify({
          horizon: Number($("#rpHorizon").value) || 3,
          loss_tolerance: Number($("#rpLoss").value) || 3,
          experience: Number($("#rpExp").value) || 3,
          income_stability: Number($("#rpIncome").value) || 3,
          return_goal: Number($("#rpGoal").value) || 3,
          budget_inr: budgetInr,
        }),
      });
      renderProfilerResult(p);
      out.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      out.innerHTML = `<div class="alert alert-danger"><h4>Risk Profile Error</h4><p style="margin:0;font-size:0.86rem">${esc(err.message)}</p></div>`;
      toast(`Risk profile error: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Calculate My Risk Profile"; }
    }
  });

  // ================= PDF & DOC UPLOAD =================
  const dropzone = $("#dropzone"), fileInput = $("#fileInput");
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("dragover", (e) => { e.preventDefault(); dropzone.classList.add("drag"); });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("drag"));
  dropzone.addEventListener("drop", (e) => { e.preventDefault(); dropzone.classList.remove("drag"); if (e.dataTransfer.files[0]) handleUploadedFile(e.dataTransfer.files[0]); });
  fileInput.addEventListener("change", () => { if (fileInput.files[0]) handleUploadedFile(fileInput.files[0]); });

  function renderIngestReport(report) {
    $("#ingestResult").innerHTML = `
      <h3>Extraction Report — ${esc(report.filename)}</h3>
      <div class="pill-row" style="margin-bottom:12px">
        <span class="badge badge-blue">Format: ${esc(report.format)}</span>
        ${report.page_count ? `<span class="badge badge-neutral">Pages: ${report.page_count}</span>` : ""}
        <span class="badge badge-ok">Accepted: ${report.accepted_count}</span>
        <span class="badge ${report.rejected_count ? "badge-danger" : "badge-neutral"}">Rejected: ${report.rejected_count}</span>
      </div>
      ${report.accepted.map((r) => `<div class="safety-item" style="margin-bottom:8px;border-color:var(--accent-border)"><strong>${esc(r.opportunity_id)} — ${esc(r.name)}</strong><div class="muted small">${esc(r.provider)} · ${esc(r.category)} · ${fmtINR(r.minimum_investment_inr)} · ${esc(r.risk)}</div></div>`).join("")}
      ${report.rejected.map((rej) => `<div class="alert alert-danger" style="padding:12px"><strong>${esc(rej.item)}</strong><ul>${(rej.errors || []).map((err) => `<li>${esc(err)}</li>`).join("")}</ul></div>`).join("")}
      ${report.extracted_text_preview ? `<h4 class="small muted" style="margin:12px 0 6px;text-transform:uppercase">Extracted PDF Text</h4><pre class="raw-pre" style="max-height:220px;overflow-y:auto">${esc(report.extracted_text_preview)}</pre>` : ""}`;
    refreshHealth(); loadTickerTape();
  }

  function handleUploadedFile(file) {
    if (file.name.toLowerCase().endsWith(".pdf")) {
      toast(`Parsing PDF ${file.name}…`);
      const reader = new FileReader();
      reader.onload = async () => {
        try {
          const rep = await api("/api/ingest/pdf", { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: String(reader.result || "") }) });
          renderIngestReport(rep);
          toast(rep.accepted_count ? `Added PDF ${file.name}` : "Review extracted schema warnings");
        } catch (err) { toast(`PDF error: ${err.message}`); }
      };
      reader.readAsDataURL(file);
    } else {
      const reader = new FileReader();
      reader.onload = () => { $("#ingestFilename").value = file.name; $("#ingestContent").value = String(reader.result || ""); toast(`Loaded ${file.name}`); };
      reader.readAsText(file);
    }
  }
  $$("[data-tpl]").forEach((btn) => btn.addEventListener("click", () => { const s = INGEST_SAMPLES[btn.dataset.tpl]; $("#ingestFilename").value = s.name; $("#ingestContent").value = s.content; }));
  $("#ingestForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const content = $("#ingestContent").value;
    if (!content.trim()) return toast("Paste text or upload a file first.");
    const rep = await api("/api/ingest", { method: "POST", body: JSON.stringify({ filename: $("#ingestFilename").value.trim(), content }) });
    renderIngestReport(rep);
    toast(rep.accepted_count ? `Added ${rep.accepted_count} record(s)` : "Rejected — check schema errors");
  });

  // ================= ANALYTICS =================
  function renderScatterSVG(points) {
    if (!points.length) return `<p class="muted small">No live historical points yet. Click Sync Live.</p>`;
    const w = 540, h = 300, padL = 48, padB = 52, padT = 18, padR = 16;
    const plotW = w - padL - padR, plotH = h - padT - padB;
    const maxVol = Math.max(10, ...points.map((p) => p.volatility_pct)) * 1.1;
    const minRet = Math.min(-5, ...points.map((p) => p.cagr_1y_pct)) - 6;
    const maxRet = Math.max(15, ...points.map((p) => p.cagr_1y_pct)) + 2;
    const mktColors = { india_mf: "#38bdf8", india_etf: "#00e5a0", global_us: "#f5c56b", uploaded: "#b49bff" };

    let grid = "";
    for (let i = 0; i <= 4; i++) {
      const yVal = minRet + ((maxRet - minRet) * i) / 4;
      const y = padT + plotH - (i / 4) * plotH;
      grid += `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="rgba(255,255,255,0.07)" />`;
      grid += `<text x="${padL - 7}" y="${y + 3}" text-anchor="end" font-family="JetBrains Mono, monospace" font-size="9" fill="#76889d">${Math.abs(yVal) < 0.5 ? "0" : yVal.toFixed(0)}%</text>`;

      const xVal = (maxVol * i) / 4;
      const x = padL + (i / 4) * plotW;
      grid += `<line x1="${x}" y1="${padT}" x2="${x}" y2="${padT + plotH}" stroke="rgba(255,255,255,0.045)" />`;
      grid += `<text x="${x}" y="${padT + plotH + 14}" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="9" fill="#76889d">${xVal.toFixed(0)}%</text>`;
    }
    grid += `<text x="${padL + plotW / 2}" y="${padT + plotH + 28}" text-anchor="middle" font-size="8.5" fill="#76889d" letter-spacing="0.8">ANNUALIZED VOLATILITY (1Y)</text>`;
    const zeroY = padT + plotH - ((0 - minRet) / (maxRet - minRet)) * plotH;
    if (zeroY >= padT && zeroY <= padT + plotH) {
      grid += `<line x1="${padL}" y1="${zeroY}" x2="${w - padR}" y2="${zeroY}" stroke="rgba(255,255,255,0.28)" stroke-dasharray="4 3" />`;
    }
    // Quadrant watermark labels
    grid += `<text x="${padL + 10}" y="${padT + 14}" font-size="8.5" fill="#00e5a0" opacity="0.65" font-weight="600">HIGH RETURN · LOW RISK</text>`;
    grid += `<text x="${w - padR - 6}" y="${padT + 14}" text-anchor="end" font-size="8.5" fill="#f5c56b" opacity="0.65" font-weight="600">AGGRESSIVE GROWTH</text>`;
    grid += `<text x="${padL + 10}" y="${padT + plotH - 6}" font-size="8" fill="#76889d" opacity="0.7" font-weight="600">CAPITAL PRESERVATION</text>`;
    grid += `<text x="${w - padR - 6}" y="${padT + plotH - 6}" text-anchor="end" font-size="8" fill="#ff6b7a" opacity="0.65" font-weight="600">DRAWDOWN ZONE</text>`;

    const dots = points.map((p) => {
      const x = padL + (p.volatility_pct / maxVol) * plotW;
      const y = padT + plotH - ((p.cagr_1y_pct - minRet) / (maxRet - minRet)) * plotH;
      const col = mktColors[p.market] || "#00e5a0";
      return `<circle class="scat-dot" data-name="${esc(p.name)}" data-vol="${p.volatility_pct}%" data-ret="${p.cagr_1y_pct}%" data-mkt="${esc((MARKET_LABELS[p.market] || [p.market])[0])}"
        cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="6" fill="${col}" fill-opacity="0.88" stroke="rgba(255,255,255,0.3)" stroke-width="1" style="cursor:pointer;transition:r 0.14s" />`;
    }).join("");

    const legend = Object.entries(mktColors).map(([k, c], i) => `<circle cx="${padL + i * 112}" cy="${h - 9}" r="4" fill="${c}" /><text x="${padL + i * 112 + 9}" y="${h - 6}" font-size="9.5" fill="#76889d">${(MARKET_LABELS[k] || [k])[0]}</text>`).join("");
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${grid}${dots}${legend}</svg>`;
  }

  async function loadAnalytics() {
    const an = await api("/api/analytics");
    $("#analyticsKpis").innerHTML = [
      ["Live Instruments", an.total_opportunities, `${an.unique_providers} providers`],
      ["USD / INR FX", an.usd_inr_rate ? `₹${an.usd_inr_rate}` : "—", "Live Yahoo Finance"],
      ["Avg 1Y CAGR*", fmtPct(an.avg_cagr_1y_pct, true), "Across tracked assets"],
      ["Avg Volatility", fmtPct(an.avg_volatility_pct), "Annualized 1Y"],
      ["Queries Logged", an.queries.total, `${an.queries.avg_latency_ms} ms avg`],
      ["Guardrail Hits", an.queries.guardrail_triggered, "Blocked safely"],
    ].map(([lbl, val, sub]) => `<div class="kpi-card"><div class="k-lbl">${lbl}</div><div class="k-val">${val}</div><div class="k-sub">${sub}</div></div>`).join("");

    $("#scatterChart").innerHTML = renderScatterSVG(an.risk_return_scatter || []);
    $$(".scat-dot").forEach((dot) => {
      dot.addEventListener("mousemove", (ev) => {
        dot.setAttribute("r", "9");
        showTip(ev, `<strong>${esc(dot.dataset.name)}</strong><br/>${esc(dot.dataset.mkt)} · Vol: <span class="mono">${dot.dataset.vol}</span> · 1Y: <span class="mono">${dot.dataset.ret}</span>`);
      });
      dot.addEventListener("mouseleave", () => { dot.setAttribute("r", "6"); hideTip(); });
    });

    const RISK_ORDER = ["Low", "Low to Moderate", "Moderate", "Moderate-High", "High"];
    const sortEntries = (obj, isRisk) => {
      const entries = Object.entries(obj || {});
      if (isRisk) entries.sort((a, b) => (RISK_ORDER.indexOf(a[0]) === -1 ? 99 : RISK_ORDER.indexOf(a[0])) - (RISK_ORDER.indexOf(b[0]) === -1 ? 99 : RISK_ORDER.indexOf(b[0])));
      return entries.slice(0, 6);
    };
    const labelOf = (k) => (MARKET_LABELS[k] ? MARKET_LABELS[k][0] : (SOURCE_LABELS[String(k || "").toLowerCase()] || k));
    const renderDist = (title, obj, total, isRisk = false) => `<div class="dist-group"><h4>${title}</h4>${sortEntries(obj, isRisk).map(([k, v]) => `<div class="dist-row"><span class="muted">${esc(labelOf(k))}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.round((v / Math.max(1, total)) * 100)}%"></div></div><strong>${v}</strong></div>`).join("")}</div>`;
    $("#catalogDistCharts").innerHTML = renderDist("By Market", an.distributions.market, an.total_opportunities) + renderDist("By Volatility Risk", an.distributions.risk, an.total_opportunities, true) + renderDist("By Data Source", an.distributions.data_source, an.total_opportunities);

    $("#topPerfBody").innerHTML = (an.top_performers || []).map((o) => `<tr><td><strong>${esc(o.name)}</strong></td><td>${marketBadge(o.market)}</td><td class="mono cagr-pos">${fmtPct(o.cagr_1y_pct, true)}</td><td class="mono">${fmtPct(o.volatility_pct)}</td></tr>`).join("");
    $("#lowVolBody").innerHTML = (an.lowest_volatility || []).map((o) => `<tr><td><strong>${esc(o.name)}</strong></td><td>${marketBadge(o.market)}</td><td class="mono">${fmtPct(o.volatility_pct)}</td><td class="mono">${fmtPct(o.cagr_1y_pct, true)}</td></tr>`).join("");

    const fb = an.feedback;
    $("#feedbackSummaryBox").innerHTML = `<span class="badge badge-blue">Logged: ${an.queries.total}</span><span class="badge badge-warn">Guardrails: ${an.queries.guardrail_triggered}</span><span class="badge badge-ok">👍 ${fb.positive}</span><span class="badge badge-danger">👎 ${fb.negative}</span>`;
    $("#recentQueriesList").innerHTML = an.queries.recent.length
      ? an.queries.recent.map((r) => `<div class="recent-item"><div style="display:flex;justify-content:space-between;gap:8px"><strong>"${esc(r.query_text)}"</strong><span class="badge ${r.guardrail_triggered ? "badge-warn" : "badge-ok"}">${r.mode.toUpperCase()} · ${r.result_count} ${r.result_count === 1 ? "hit" : "hits"}</span></div><div class="muted mono" style="font-size:0.71rem;margin-top:2px">${esc(r.created_at)} · ${r.latency_ms} ms</div></div>`).join("")
      : `<p class="muted small">No queries logged yet.</p>`;
  }

  // Register PWA Service Worker
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/static/sw.js").catch(() => {});
  }

  // Cursor-tracking glass spotlight sheen on instrument cards (delegated, zero layout thrash)
  document.addEventListener("pointermove", (e) => {
    const card = e.target.closest?.(".opp-card");
    if (!card) return;
    const r = card.getBoundingClientRect();
    card.style.setProperty("--mx", `${(e.clientX - r.left).toFixed(0)}px`);
    card.style.setProperty("--my", `${(e.clientY - r.top).toFixed(0)}px`);
  }, { passive: true });

  // Razor-thin top scroll progress bar
  const spBar = $("#scrollProgress");
  if (spBar) {
    const updateProgress = () => {
      const doc = document.documentElement;
      const max = Math.max(1, doc.scrollHeight - doc.clientHeight);
      const pct = Math.min(100, Math.max(0, (doc.scrollTop / max) * 100));
      spBar.style.width = `${pct.toFixed(1)}%`;
    };
    window.addEventListener("scroll", updateProgress, { passive: true });
    updateProgress();
  }

  // Power-user keyboard shortcuts: "/" focuses search, "Escape" closes overlays
  document.addEventListener("keydown", (e) => {
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    const typing = tag === "input" || tag === "textarea" || tag === "select";
    if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (state.view !== "search") switchView("search");
      requestAnimationFrame(() => {
        $("#queryInput")?.focus();
        $("#queryInput")?.select();
      });
    } else if (e.key === "Escape") {
      $("#docModal")?.classList.add("hidden");
      $("#authBackdrop")?.classList.add("hidden");
      $("#cmdBackdrop")?.classList.add("hidden");
      $("#copilotDrawer")?.classList.add("hidden");
    }
  });

  // Shortcut from Search view to search all 10,000+ AMFI mutual funds in Markets
  $("#jumpAmfiFinderBtn")?.addEventListener("click", () => {
    switchView("catalog");
    setTimeout(() => {
      $("#mfSearchInput")?.scrollIntoView({ behavior: "smooth", block: "center" });
      $("#mfSearchInput")?.focus();
    }, 150);
  });

  // Search clear (×) button listener
  $("#queryInput")?.addEventListener("input", syncSearchClear);
  $("#searchClearBtn")?.addEventListener("click", () => {
    const inp = $("#queryInput");
    if (!inp) return;
    inp.value = "";
    syncSearchClear();
    inp.focus();
  });

  // Search sparkline period toggle (1Y | 3Y | 5Y)
  $$("#sparkPeriodSelector .seg-btn").forEach((b) =>
    b.addEventListener("click", () => {
      state.sparkPeriod = b.dataset.sp;
      $$("#sparkPeriodSelector .seg-btn").forEach((x) => x.classList.toggle("active", x.dataset.sp === state.sparkPeriod));
      if (state.lastSearchResponse) renderSearchResults(state.lastSearchResponse);
    })
  );

  // Interactive Step-Up SIP Wealth Calculator (client-side, zero tokens)
  function renderStepUpSVG(flatPts, stepPts, w = 520, h = 150) {
    if (!stepPts || stepPts.length < 2) return "";
    const padL = 54, padR = 14, padT = 14, padB = 26;
    const plotW = w - padL - padR, plotH = h - padT - padB;
    const maxV = Math.max(...stepPts, ...flatPts, 1) * 1.08;
    const xOf = (i) => padL + (i / (stepPts.length - 1)) * plotW;
    const yOf = (v) => padT + plotH - (v / maxV) * plotH;
    const pathOf = (arr) => arr.map((v, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const sLine = pathOf(stepPts);
    const sArea = `${sLine} L${xOf(stepPts.length - 1).toFixed(1)},${padT + plotH} L${xOf(0).toFixed(1)},${padT + plotH} Z`;
    const fLine = pathOf(flatPts);
    let grid = "";
    for (let t = 0; t <= 3; t++) {
      const val = (maxV * t) / 3;
      const y = yOf(val);
      const lbl = fmtAxisCompact(val);
      grid += `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="currentColor" stroke-opacity="0.1" />`;
      grid += `<text x="${padL - 6}" y="${y + 3}" text-anchor="end" font-family="JetBrains Mono, monospace" font-size="8.5" fill="currentColor" opacity="0.65">${lbl}</text>`;
    }
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${grid}<path d="${sArea}" fill="rgba(16,185,129,0.16)" /><path d="${sLine}" fill="none" stroke="#10b981" stroke-width="2.2" /><path d="${fLine}" fill="none" stroke="#60a5fa" stroke-width="1.6" stroke-dasharray="4 3" /><text x="${padL}" y="${h - 6}" font-family="JetBrains Mono, monospace" font-size="8.5" fill="currentColor" opacity="0.65">Y0</text><text x="${w - padR}" y="${h - 6}" text-anchor="end" font-family="JetBrains Mono, monospace" font-size="8.5" fill="currentColor" opacity="0.65">Y${stepPts.length - 1}</text></svg>`;
  }

  function updateStepUpSip() {
    const out = $("#stepUpResult");
    if (!out) return;
    const baseSip = Math.max(100, getInputINR("#suMonthly") || 10000);
    const stepPct = Math.max(0, Math.min(25, Number($("#suStep")?.value) || 0));
    const annRate = Math.max(1, Math.min(30, Number($("#suRate")?.value) || 12));
    const years = Math.max(1, Math.min(35, Number($("#suYears")?.value) || 15));
    $("#suStepVal").textContent = `${stepPct}%`;
    $("#suRateVal").textContent = `${annRate.toFixed(1)}%`;
    $("#suYearsVal").textContent = `${years} yrs`;

    const r = annRate / 100 / 12;
    let flatBal = 0, flatInv = 0, stepBal = 0, stepInv = 0;
    const flatPts = [0], stepPts = [0];
    let curSip = baseSip;
    for (let y = 1; y <= years; y++) {
      for (let m = 0; m < 12; m++) {
        flatBal = (flatBal + baseSip) * (1 + r);
        flatInv += baseSip;
        stepBal = (stepBal + curSip) * (1 + r);
        stepInv += curSip;
      }
      flatPts.push(flatBal);
      stepPts.push(stepBal);
      curSip *= (1 + stepPct / 100);
    }
    const extra = Math.max(0, stepBal - flatBal);
    out.innerHTML = `
      <div class="scenario-grid" style="margin-bottom:0">
        <div class="scenario-card"><div class="sc-lbl">Flat SIP Corpus</div><div class="sc-sip">${fmtINR(flatBal)}</div><div class="sc-sub">Invested: ${fmtINR(flatInv)}</div></div>
        <div class="scenario-card base"><div class="sc-lbl">Step-Up (+${stepPct}%/yr)</div><div class="sc-sip cagr-pos">${fmtINR(stepBal)}</div><div class="sc-sub">Invested: ${fmtINR(stepInv)}</div></div>
        <div class="scenario-card"><div class="sc-lbl">Extra Wealth</div><div class="sc-sip cagr-pos">+${fmtINR(extra)}</div><div class="sc-sub">Final SIP: ${fmtINR(curSip / (1 + stepPct / 100))}/mo</div></div>
      </div>
      <div style="background:var(--surface-sub);border:1px solid var(--border);border-radius:12px;padding:12px">
        <div class="bt-legend" style="margin-bottom:6px">
          <span class="bt-leg-item"><span class="bt-swatch" style="background:#10b981"></span>Step-Up SIP</span>
          <span class="bt-leg-item"><span class="bt-swatch" style="background:#60a5fa"></span>Flat SIP</span>
        </div>
        ${renderStepUpSVG(flatPts, stepPts)}
      </div>`;
  }
  ["#suMonthly", "#suStep", "#suRate", "#suYears"].forEach((s) => $(s)?.addEventListener("input", updateStepUpSip));
  $$("[data-su-preset]").forEach((b) =>
    b.addEventListener("click", () => {
      $("#suStep").value = b.dataset.suPreset;
      updateStepUpSip();
    })
  );

  // Boot
  checkSession().then(() => {
    refreshHealth();
    loadSavedQueries();
  });
  loadTickerTape();
  const initialQ = "I have ₹1 lakh, moderate risk, around 2 to 3 years.";
  $("#queryInput").value = initialQ;
  syncSearchClear();
  runSearch(initialQ);
})();
