import argparse
import datetime
import json
from collections import Counter, defaultdict
from pathlib import Path


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>ZVisor Cases</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #f5f5f5;
    --card-bg: #ffffff;
    --th-bg: #fafafa;
    --btn-bg: #ffffff;
    --input-bg: #ffffff;
    --code-bg: #f6f8fa;
    --border: #cccccc;
    --border-light: #e6e6e6;
    --text: #24292f;
    --text-muted: #666666;
    --text-dim: #8c959f;
    --link: #0969da;
    --hover: #eaeef2;
    --selected: #dfe5ec;
    --status-passed: #22863a;
    --status-failed: #d73a49;
    --status-error: #d67f05;
    --status-skip: #6a737d;
    --bar-bg: #e6e6e6;
    --trend-area: rgba(34, 134, 58, 0.10);
    --select-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='11' height='11' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 4.25L6 7.75L9.5 4.25' stroke='%23666666' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0d1117;
      --card-bg: #161b22;
      --th-bg: #161b22;
      --btn-bg: #21262d;
      --input-bg: #0d1117;
      --code-bg: #161b22;
      --border: #30363d;
      --border-light: #21262d;
      --text: #c9d1d9;
      --text-muted: #8b949e;
      --text-dim: #6e7681;
      --link: #58a6ff;
      --hover: #21262d;
      --selected: #262c36;
      --status-passed: #3fb950;
      --status-failed: #f85149;
      --status-error: #d29922;
      --status-skip: #8b949e;
      --bar-bg: #21262d;
      --trend-area: rgba(63, 185, 80, 0.12);
      --select-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='11' height='11' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 4.25L6 7.75L9.5 4.25' stroke='%238b949e' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
    }
  }

  * { box-sizing: border-box; }
  body {
    position: relative;
    font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, "Noto Sans SC", monospace;
    font-size: 13px;
    line-height: 1.45;
    max-width: 1200px;
    margin: 0 auto;
    padding: 14px 16px 48px;
    background-color: var(--bg);
    color: var(--text);
  }
  a { color: var(--link); text-decoration: none; }
  a:hover { text-decoration: underline; }

  /* Sashiko-style top title bar */
  .title-bar {
    margin: 0 0 16px 0;
    padding-bottom: 10px;
    border-bottom: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
  .title-bar h1 {
    margin: 0;
    font-size: 1.75em;
    font-weight: 700;
    letter-spacing: -0.02em;
    cursor: pointer;
  }
  .title-actions {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-left: auto;
    font-size: 12px;
  }
  .title-links {
    display: flex;
    align-items: center;
    gap: 10px;
    color: var(--text-muted);
  }
  .title-links a { color: var(--text-muted); }
  .title-links a:hover { color: var(--link); }
  .lang-switch,
  .target-switch {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .lang-switch button,
  .target-switch button {
    background: transparent;
    border: 1px solid var(--border);
    border-radius: 3px;
    padding: 2px 8px;
    font-family: inherit;
    font-size: 11px;
    line-height: 1.4;
    cursor: pointer;
    color: var(--text-muted);
  }
  .lang-switch button:hover,
  .target-switch button:hover {
    background: var(--hover);
    color: var(--text);
  }
  .lang-switch button.active,
  .target-switch button.active {
    background: var(--selected);
    color: var(--text);
    font-weight: 700;
  }

  /* Compact Sashiko stat cards */
  .stat-card-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 10px;
    margin-bottom: 16px;
  }
  .stat-card {
    background: var(--card-bg);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 10px 12px;
  }
  .stat-card .label {
    font-size: 11px;
    text-transform: uppercase;
    color: var(--text-muted);
    letter-spacing: 0.4px;
    margin-bottom: 4px;
  }
  .stat-card .value {
    font-size: 1.45em;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    color: var(--text);
  }
  .c-passed { color: var(--status-passed) !important; }
  .c-failed { color: var(--status-failed) !important; }
  .c-error { color: var(--status-error) !important; }
  .c-skip { color: var(--status-skip) !important; }

  /* Sections */
  .section {
    margin-bottom: 18px;
  }
  .section-head {
    font-size: 1.05em;
    font-weight: 600;
    margin: 0 0 8px 0;
    padding-bottom: 4px;
    border-bottom: 1px solid var(--border-light);
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }
  .section-meta {
    font-size: 12px;
    font-weight: 400;
    color: var(--text-muted);
  }

  /* Trend chart */
  .chart-box {
    background: var(--card-bg);
    border: 1px solid var(--border-light);
    border-radius: 4px;
    padding: 8px 10px;
    overflow-x: auto;
  }
  .trend-svg {
    width: 100%;
    height: 150px;
    display: block;
  }

  /* Sashiko controls bar */
  .controls {
    display: flex;
    gap: 8px;
    margin-bottom: 8px;
    flex-wrap: wrap;
    align-items: center;
  }
  .controls input[type="search"],
  .controls input[type="text"] {
    flex: 1 1 220px;
    min-width: 180px;
    background: var(--input-bg);
    color: var(--text);
    padding: 4px 8px;
    font-family: inherit;
    font-size: inherit;
    border: 1px solid var(--border);
    border-radius: 3px;
  }
  .controls button,
  button,
  select {
    padding: 4px 10px;
    font-family: inherit;
    font-size: inherit;
    border: 1px solid var(--border);
    background: var(--btn-bg);
    color: var(--text);
    border-radius: 3px;
    cursor: pointer;
  }
  .controls select {
    appearance: none;
    -webkit-appearance: none;
    -moz-appearance: none;
    padding: 4px 28px 4px 8px;
    background-color: var(--btn-bg);
    background-image: var(--select-chevron);
    background-repeat: no-repeat;
    background-position: right 10px center;
    background-size: 11px 11px;
  }
  .controls button:hover,
  button:hover,
  select:hover {
    background-color: var(--hover);
  }
  button:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  /* Sashiko tables */
  .table-wrap {
    overflow-x: auto;
    background: var(--card-bg);
    border: 1px solid var(--border-light);
    border-radius: 4px;
  }
  table {
    width: 100%;
    border-collapse: collapse;
  }
  th, td {
    text-align: left;
    padding: 6px 8px;
    border-bottom: 1px solid var(--border-light);
    vertical-align: top;
  }
  th {
    font-weight: 600;
    background: var(--th-bg);
    color: var(--text-muted);
    white-space: nowrap;
  }
  tbody tr { cursor: pointer; }
  tbody tr:last-child td { border-bottom: none; }
  tbody tr:hover { background-color: var(--hover); }
  tbody tr.selected {
    background-color: var(--selected);
    outline: 1px solid var(--border);
  }
  .num {
    text-align: right;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .reason {
    color: var(--text-muted);
    max-width: 360px;
    word-break: break-word;
  }
  .case-name {
    word-break: break-word;
  }

  /* Horizontal distribution bar */
  .bar {
    height: 8px;
    border-radius: 3px;
    background: var(--bar-bg);
    overflow: hidden;
    display: flex;
    min-width: 120px;
    margin-top: 5px;
  }
  .bar-p { background: var(--status-passed); }
  .bar-f { background: var(--status-failed); }
  .bar-e { background: var(--status-error); }

  /* Sashiko status badge (# status, no heavy pill background) */
  .status-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-weight: 600;
    white-space: nowrap;
  }
  .status-badge::before {
    content: "#";
    color: currentColor;
  }
  .status-passed { color: var(--status-passed); }
  .status-failed { color: var(--status-failed); }
  .status-error { color: var(--status-error); }
  .status-not_run, .status-skipped { color: var(--status-skip); }

  /* Pagination */
  .pagination {
    display: flex;
    justify-content: center;
    align-items: center;
    gap: 8px;
    margin-top: 10px;
    font-size: 12px;
    color: var(--text-muted);
  }

  /* Case detail view (#/case/...) */
  .nav {
    margin-bottom: 14px;
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .detail-title {
    font-size: 1.35em;
    font-weight: 700;
    margin: 0 0 12px 0;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--border);
    word-break: break-word;
  }
  .kv {
    display: grid;
    grid-template-columns: 110px 1fr;
    gap: 6px 12px;
    margin-bottom: 14px;
  }
  .kv .label {
    font-weight: 600;
    color: var(--text-muted);
  }
  .code-block {
    background: var(--code-bg);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 8px 10px;
    font-size: 12px;
    overflow-x: auto;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
  }
  .log-block {
    background: var(--code-bg);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 10px 12px;
    font-size: 11.5px;
    line-height: 1.45;
    overflow-x: auto;
    max-height: 420px;
    white-space: pre;
    margin: 0;
  }
  .copy-btn {
    padding: 2px 7px;
    font-size: 11px;
    flex-shrink: 0;
  }

  /* Sashiko bottom stats bar */
  .stats-container {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    font-size: 12px;
    color: var(--text-muted);
    margin-top: 18px;
    padding-top: 10px;
    border-top: 1px solid var(--border);
  }
  .stats-sep {
    width: 1px;
    height: 13px;
    background: var(--border);
  }
  .status-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    display: inline-block;
    background: currentColor;
    margin-right: 4px;
  }

  /* Subtle keyboard hint */
  .kbd-hint {
    position: fixed;
    bottom: 10px;
    right: 10px;
    background: var(--text);
    color: var(--bg);
    padding: 4px 8px;
    border-radius: 3px;
    font-size: 11px;
    opacity: 0.55;
  }
  .kbd-hint:hover { opacity: 0.95; }
  kbd {
    background: rgba(127, 127, 127, 0.25);
    padding: 0 4px;
    border-radius: 2px;
    margin: 0 2px;
  }
  .empty {
    text-align: center;
    padding: 24px;
    color: var(--text-muted);
  }
  @media (max-width: 700px) {
    .title-links { display: none; }
    .kbd-hint { display: none; }
  }
</style>
</head>
<body>
  <div class="title-bar">
    <h1 id="site-title">ZVisor Cases</h1>
    <div class="title-actions">
      <div class="title-links" id="title-links"></div>
      <div class="target-switch" id="target-switch" role="group" aria-label="Target"></div>
      <div class="lang-switch" role="group" aria-label="Language">
        <button id="lang-en" type="button" data-lang="en">EN</button>
        <button id="lang-zh" type="button" data-lang="zh">中文</button>
      </div>
    </div>
  </div>

  <div id="app"></div>

  <div class="kbd-hint" id="kbd-hint"></div>

<script>
const PAGE_SIZE = 50;
const LANG_STORAGE_KEY = "zvisor_cases_lang";

const I18N = {
  en: {
    htmlLang: "en",
    docTitle: "ZVisor Cases",
    loading: "Loading...",
    loadError: err => `Failed to load data: ${err}`,
    linkActions: "Actions",
    linkRepo: "zvisor-cases",
    linkZephyr: "zephyr@zvisor",
    linkJson: "JSON",
    kpiTotal: "Total",
    kpiPassed: "Passed",
    kpiRate: "Pass Rate",
    kpiFailed: "Failed",
    kpiError: "Build Error",
    kpiSubtests: "Subtests",
    trendTitle: "30-Day Pass Rate",
    trendEmpty: "No history",
    suiteTitle: "Suites",
    casesTitle: "Cases",
    thSuite: "Suite",
    thTotal: "Total",
    thPassed: "Passed",
    thFailed: "Failed",
    thError: "Error",
    thNotRun: "Not Run",
    thRate: "Rate",
    thDist: "Distribution",
    allSuites: "All Suites",
    allStatuses: "All Status",
    allPlatforms: "All Platforms",
    searchPlaceholder: "Search case, suite, or reason...",
    clearBtn: "Clear",
    thCase: "Case",
    thPlatform: "Platform",
    thSubtests: "Subtests",
    thTime: "Time(s)",
    thStatus: "Status",
    thReason: "Reason",
    emptyCases: "No matching cases",
    first: "First",
    prev: "Prev",
    next: "Next",
    last: "Last",
    pageOf: (p, pages, total) => `Page ${p} of ${pages} (${total})`,
    backToList: "← Back",
    kvSuite: "Suite",
    kvPlatform: "Platform",
    kvStatus: "Status",
    kvSubtests: "Subtests",
    kvExecTime: "Exec Time",
    kvBuildTime: "Build Time",
    kvReason: "Reason",
    kvRepro: "Reproduce",
    kvLog: "Serial Output",
    kvBoard: "Hardware",
    kvRunner: "Runner",
    copy: "Copy",
    copied: "Copied",
    notFound: "Case not found",
    kbdSearch: "search",
    kbdNav: "nav",
    kbdOpen: "open",
    kbdBack: "back"
  },
  zh: {
    htmlLang: "zh-CN",
    docTitle: "ZVisor Cases",
    loading: "加载中...",
    loadError: err => `加载失败: ${err}`,
    linkActions: "Actions",
    linkRepo: "zvisor-cases",
    linkZephyr: "zephyr@zvisor",
    linkJson: "JSON",
    kpiTotal: "总数",
    kpiPassed: "通过",
    kpiRate: "通过率",
    kpiFailed: "失败",
    kpiError: "编译错误",
    kpiSubtests: "子用例",
    trendTitle: "近 30 日通过率",
    trendEmpty: "暂无历史",
    suiteTitle: "测试套",
    casesTitle: "用例",
    thSuite: "测试套",
    thTotal: "总数",
    thPassed: "通过",
    thFailed: "失败",
    thError: "错误",
    thNotRun: "未运行",
    thRate: "通过率",
    thDist: "分布",
    allSuites: "全部测试套",
    allStatuses: "全部状态",
    allPlatforms: "全部平台",
    searchPlaceholder: "搜索用例、测试套或原因...",
    clearBtn: "清空",
    thCase: "用例",
    thPlatform: "平台",
    thSubtests: "子项",
    thTime: "耗时(s)",
    thStatus: "状态",
    thReason: "原因",
    emptyCases: "无匹配用例",
    first: "首页",
    prev: "上一页",
    next: "下一页",
    last: "末页",
    pageOf: (p, pages, total) => `第 ${p} / ${pages} 页（${total}）`,
    backToList: "← 返回",
    kvSuite: "测试套",
    kvPlatform: "平台",
    kvStatus: "状态",
    kvSubtests: "子项",
    kvExecTime: "运行耗时",
    kvBuildTime: "编译耗时",
    kvReason: "原因",
    kvRepro: "复现命令",
    kvLog: "串口日志",
    kvBoard: "硬件板卡",
    kvRunner: "运行宿主机",
    copy: "复制",
    copied: "已复制",
    notFound: "未找到该用例",
    kbdSearch: "搜索",
    kbdNav: "上下",
    kbdOpen: "打开",
    kbdBack: "返回"
  }
};

function detectInitialLang() {
  try {
    const param = new URLSearchParams(window.location.search).get("lang");
    if (param === "zh" || param === "en") return param;
  } catch (_) {}
  try {
    const saved = localStorage.getItem(LANG_STORAGE_KEY);
    if (saved === "zh" || saved === "en") return saved;
  } catch (_) {}
  const nav = (navigator.language || "en").toLowerCase();
  return nav.startsWith("zh") ? "zh" : "en";
}

const state = {
  lang: detectInitialLang(),
  targets: [],
  activeTarget: "qemu",
  dataCache: {},
  latest: null,
  history: [],
  q: "",
  suite: "",
  status: "",
  platform: "",
  page: 1,
  selectedIdx: -1,
  filtered: []
};

function t() {
  return I18N[state.lang] || I18N.en;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"
  }[c]));
}

function renderTopBar() {
  const l = t();
  document.documentElement.lang = l.htmlLang;
  document.title = l.docTitle;
  document.getElementById("lang-en").classList.toggle("active", state.lang === "en");
  document.getElementById("lang-zh").classList.toggle("active", state.lang === "zh");
  document.getElementById("lang-en").setAttribute("aria-pressed", String(state.lang === "en"));
  document.getElementById("lang-zh").setAttribute("aria-pressed", String(state.lang === "zh"));

  const links = [];
  if (state.latest && state.latest.run_url) {
    links.push(`<a href="${esc(state.latest.run_url)}" target="_blank" rel="noopener">${l.linkActions}</a>`);
  }
  const activeMeta = state.targets.find(item => item.id === state.activeTarget);
  const jsonHref = activeMeta ? activeMeta.latest : "data/latest.json";
  links.push(`<a href="https://github.com/zevorn/zvisor-cases" target="_blank" rel="noopener">${l.linkRepo}</a>`);
  links.push(`<a href="https://github.com/zevorn/zephyr/tree/zvisor" target="_blank" rel="noopener">${l.linkZephyr}</a>`);
  links.push(`<a href="${esc(jsonHref)}" target="_blank" rel="noopener">${l.linkJson}</a>`);
  document.getElementById("title-links").innerHTML = links.join("");

  const tsEl = document.getElementById("target-switch");
  if (state.targets.length > 0) {
    tsEl.innerHTML = state.targets.map(item =>
      `<button type="button" data-target="${esc(item.id)}" class="${item.id === state.activeTarget ? "active" : ""}" aria-pressed="${String(item.id === state.activeTarget)}">${esc(item.label)}</button>`
    ).join("");
    tsEl.querySelectorAll("button").forEach(btn => {
      btn.addEventListener("click", () => switchTarget(btn.getAttribute("data-target")));
    });
  } else {
    tsEl.innerHTML = "";
  }

  document.getElementById("kbd-hint").innerHTML =
    `<kbd>/</kbd> ${l.kbdSearch} <kbd>j</kbd><kbd>k</kbd> ${l.kbdNav} <kbd>Enter</kbd> ${l.kbdOpen} <kbd>q</kbd> ${l.kbdBack}`;
}

async function loadTargetData(targetId) {
  if (state.dataCache[targetId]) {
    return state.dataCache[targetId];
  }
  const meta = state.targets.find(item => item.id === targetId);
  const latestUrl = meta ? meta.latest : "data/latest.json";
  const histUrl = meta ? meta.history : "data/history.json";
  const [latestRes, histRes] = await Promise.all([
    fetch(latestUrl),
    fetch(histUrl).catch(() => null)
  ]);
  const latest = await latestRes.json();
  const history = histRes && histRes.ok ? await histRes.json() : [];
  const bundle = { latest, history };
  state.dataCache[targetId] = bundle;
  return bundle;
}

async function switchTarget(nextTarget) {
  if (!nextTarget || nextTarget === state.activeTarget) return;
  if (!state.targets.some(item => item.id === nextTarget)) return;
  state.activeTarget = nextTarget;
  state.q = "";
  state.suite = "";
  state.status = "";
  state.platform = "";
  state.page = 1;
  state.selectedIdx = -1;
  try {
    const url = new URL(window.location.href);
    url.searchParams.set("target", state.activeTarget);
    window.history.replaceState(null, "", url.toString());
  } catch (_) {}
  if (window.location.hash.startsWith("#/case/")) {
    window.location.hash = "#/";
  }
  const bundle = await loadTargetData(state.activeTarget);
  state.latest = bundle.latest;
  state.history = bundle.history;
  renderTopBar();
  route();
}

function setLang(nextLang) {
  if (nextLang !== "zh" && nextLang !== "en") return;
  state.lang = nextLang;
  try { localStorage.setItem(LANG_STORAGE_KEY, state.lang); } catch (_) {}
  try {
    const url = new URL(window.location.href);
    url.searchParams.set("lang", state.lang);
    window.history.replaceState(null, "", url.toString());
  } catch (_) {}
  renderTopBar();
  route();
}

function buildTrendSvg(hist) {
  const l = t();
  const recent = hist.slice(-30);
  if (!recent.length) return `<div class="empty">${l.trendEmpty}</div>`;
  const W = 960, H = 150, PL = 42, PR = 16, PT = 14, PB = 26;
  const innerW = W - PL - PR, innerH = H - PT - PB;
  const n = recent.length;
  const xAt = i => n === 1 ? PL + innerW / 2 : PL + (i / (n - 1)) * innerW;
  const yAt = r => PT + innerH * (1 - Math.max(0, Math.min(100, r)) / 100);

  let grid = "";
  for (const pct of [0, 50, 100]) {
    const y = yAt(pct);
    grid += `<line x1="${PL}" y1="${y}" x2="${W - PR}" y2="${y}" stroke="var(--border-light)" stroke-dasharray="3 3" />`;
    grid += `<text x="${PL - 6}" y="${y + 4}" text-anchor="end" fill="var(--text-muted)" font-size="10">${pct}%</text>`;
  }
  const pts = recent.map((item, i) => [xAt(i), yAt(item.pass_rate), item]);
  const poly = pts.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const area = n > 1
    ? `${PL},${PT + innerH} ${poly} ${pts[n - 1][0].toFixed(1)},${PT + innerH}`
    : "";
  const dots = pts.map(([x, y, item], i) => {
    const showLabel = n <= 12 || i === 0 || i === n - 1 || i % Math.ceil(n / 8) === 0;
    const lbl = showLabel
      ? `<text x="${x.toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="var(--text-muted)" font-size="10">${esc(item.date.slice(5))}</text>`
      : "";
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="var(--status-passed)">
      <title>${esc(item.date)}: ${item.passed}/${item.total} (${item.pass_rate.toFixed(1)}%)</title>
    </circle>${lbl}`;
  }).join("");

  return `<svg class="trend-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    ${grid}
    ${area ? `<polygon points="${area}" fill="var(--trend-area)" />` : ""}
    ${n > 1 ? `<polyline fill="none" stroke="var(--status-passed)" stroke-width="2" points="${poly}" />` : ""}
    ${dots}
  </svg>`;
}

function buildFooterHtml(d) {
  const s = d.summary;
  const updated = state.lang === "en" ? (d.generated_at_utc || d.generated_at_cst) : (d.generated_at_cst || d.generated_at_utc);
  const hwExtra = d.board_id
    ? `<span class="stats-sep"></span><span>${esc(d.board_id)}${d.runner_host ? ` @ ${esc(d.runner_host)}` : ""}</span>`
    : "";
  return `<div class="stats-container">
    <span>${esc(updated)}</span>
    ${hwExtra}
    <span class="stats-sep"></span>
    <span>zephyr ${esc((d.zephyr_sha || "unknown").slice(0, 10))}</span>
    <span class="stats-sep"></span>
    <span>cases ${esc((d.repo_sha || "unknown").slice(0, 10))}</span>
    <span class="stats-sep"></span>
    <span class="c-passed"><span class="status-dot"></span>${s.passed}</span>
    <span class="c-failed"><span class="status-dot"></span>${s.failed}</span>
    <span class="c-error"><span class="status-dot"></span>${s.error}</span>
  </div>`;
}

function filterCases() {
  const q = state.q.trim().toLowerCase();
  state.filtered = state.latest.cases.filter(c => {
    if (state.suite && c.suite !== state.suite) return false;
    if (state.status && c.status !== state.status) return false;
    if (state.platform && c.platform !== state.platform) return false;
    if (q) {
      const hay = `${c.name} ${c.suite} ${c.reason || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderListView() {
  const l = t();
  const d = state.latest;
  const s = d.summary;
  const rate = s.total ? (100 * s.passed / s.total).toFixed(1) : "0.0";
  const suites = Object.entries(d.by_suite).sort((a, b) => a[0].localeCompare(b[0]));

  const kpiHtml = [
    { label: l.kpiTotal, val: s.total, cls: "" },
    { label: l.kpiPassed, val: s.passed, cls: "c-passed" },
    { label: l.kpiRate, val: `${rate}%`, cls: "c-passed" },
    { label: l.kpiFailed, val: s.failed, cls: "c-failed" },
    { label: l.kpiError, val: s.error, cls: "c-error" },
    { label: l.kpiSubtests, val: `${s.subtests_passed}/${s.subtests_total}`, cls: "" }
  ].map(c => `<div class="stat-card"><div class="label">${c.label}</div><div class="value ${c.cls}">${c.val}</div></div>`).join("");

  const suiteRows = suites.map(([name, st]) => {
    const sr = st.total ? (100 * st.passed / st.total).toFixed(1) : "0.0";
    const wp = st.total ? (100 * st.passed / st.total) : 0;
    const wf = st.total ? (100 * st.failed / st.total) : 0;
    const we = st.total ? (100 * st.error / st.total) : 0;
    const selCls = state.suite === name ? "selected" : "";
    return `<tr class="${selCls}" data-suite="${esc(name)}">
      <td>${esc(name)}</td>
      <td class="num">${st.total}</td>
      <td class="num c-passed">${st.passed}</td>
      <td class="num c-failed">${st.failed}</td>
      <td class="num c-error">${st.error}</td>
      <td class="num c-skip">${st.not_run}</td>
      <td class="num">${sr}%</td>
      <td><div class="bar"><div class="bar-p" style="width:${wp}%"></div><div class="bar-f" style="width:${wf}%"></div><div class="bar-e" style="width:${we}%"></div></div></td>
    </tr>`;
  }).join("");

  const suiteOpts = `<option value="">${esc(l.allSuites)}</option>` +
    suites.map(([k]) => `<option value="${esc(k)}"${state.suite === k ? " selected" : ""}>${esc(k)}</option>`).join("");
  const plats = Array.from(new Set(d.cases.map(c => c.platform).filter(Boolean))).sort();
  const platOpts = `<option value="">${esc(l.allPlatforms)}</option>` +
    plats.map(p => `<option value="${esc(p)}"${state.platform === p ? " selected" : ""}>${esc(p)}</option>`).join("");

  const app = document.getElementById("app");
  app.innerHTML = `
    <div class="stat-card-grid">${kpiHtml}</div>

    <div class="section">
      <div class="section-head"><span>${l.trendTitle}</span></div>
      <div class="chart-box">${buildTrendSvg(state.history)}</div>
    </div>

    <div class="section">
      <div class="section-head"><span>${l.suiteTitle}</span></div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${l.thSuite}</th>
              <th class="num">${l.thTotal}</th>
              <th class="num">${l.thPassed}</th>
              <th class="num">${l.thFailed}</th>
              <th class="num">${l.thError}</th>
              <th class="num">${l.thNotRun}</th>
              <th class="num">${l.thRate}</th>
              <th>${l.thDist}</th>
            </tr>
          </thead>
          <tbody id="suite-tbody">${suiteRows}</tbody>
        </table>
      </div>
    </div>

    <div class="section">
      <div class="section-head">
        <span>${l.casesTitle}</span>
        <span class="section-meta" id="case-count"></span>
      </div>
      <div class="controls">
        <select id="f-suite">${suiteOpts}</select>
        <select id="f-status">
          <option value="">${esc(l.allStatuses)}</option>
          <option value="passed"${state.status === "passed" ? " selected" : ""}>passed</option>
          <option value="failed"${state.status === "failed" ? " selected" : ""}>failed</option>
          <option value="error"${state.status === "error" ? " selected" : ""}>error</option>
          <option value="not run"${state.status === "not run" ? " selected" : ""}>not run</option>
        </select>
        <select id="f-plat">${platOpts}</select>
        <input id="q" type="search" placeholder="${esc(l.searchPlaceholder)}" value="${esc(state.q)}" />
        <button id="clear-btn" type="button">${l.clearBtn}</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${l.thCase}</th>
              <th>${l.thSuite}</th>
              <th>${l.thPlatform}</th>
              <th class="num">${l.thSubtests}</th>
              <th class="num">${l.thTime}</th>
              <th>${l.thStatus}</th>
              <th>${l.thReason}</th>
            </tr>
          </thead>
          <tbody id="case-tbody"></tbody>
        </table>
      </div>
      <div class="pagination" id="pagination"></div>
    </div>

    ${buildFooterHtml(d)}
  `;

  document.getElementById("suite-tbody").querySelectorAll("tr").forEach(tr => {
    tr.addEventListener("click", () => {
      const clicked = tr.getAttribute("data-suite");
      state.suite = state.suite === clicked ? "" : clicked;
      state.page = 1;
      state.selectedIdx = -1;
      document.getElementById("f-suite").value = state.suite;
      document.getElementById("suite-tbody").querySelectorAll("tr").forEach(r => {
        r.classList.toggle("selected", r.getAttribute("data-suite") === state.suite);
      });
      renderCaseRows();
    });
  });

  document.getElementById("f-suite").addEventListener("change", e => {
    state.suite = e.target.value;
    state.page = 1;
    state.selectedIdx = -1;
    document.getElementById("suite-tbody").querySelectorAll("tr").forEach(r => {
      r.classList.toggle("selected", r.getAttribute("data-suite") === state.suite);
    });
    renderCaseRows();
  });
  document.getElementById("f-status").addEventListener("change", e => {
    state.status = e.target.value;
    state.page = 1;
    state.selectedIdx = -1;
    renderCaseRows();
  });
  document.getElementById("f-plat").addEventListener("change", e => {
    state.platform = e.target.value;
    state.page = 1;
    state.selectedIdx = -1;
    renderCaseRows();
  });
  document.getElementById("q").addEventListener("input", e => {
    state.q = e.target.value;
    state.page = 1;
    state.selectedIdx = -1;
    renderCaseRows();
  });
  document.getElementById("clear-btn").addEventListener("click", () => {
    state.q = "";
    state.suite = "";
    state.status = "";
    state.platform = "";
    state.page = 1;
    state.selectedIdx = -1;
    renderListView();
  });

  renderCaseRows();
}

function renderCaseRows() {
  const l = t();
  filterCases();
  const total = state.filtered.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  state.page = Math.min(Math.max(1, state.page), pages);
  const start = (state.page - 1) * PAGE_SIZE;
  const slice = state.filtered.slice(start, start + PAGE_SIZE);

  document.getElementById("case-count").textContent = `${total} / ${state.latest.cases.length}`;

  const tbody = document.getElementById("case-tbody");
  if (!slice.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty">${l.emptyCases}</td></tr>`;
  } else {
    tbody.innerHTML = slice.map((c, idx) => {
      const scls = c.status.replace(/\s+/g, "_");
      const sub = c.subtests_total ? `${c.subtests_passed}/${c.subtests_total}` : "-";
      const dur = c.execution_time ? Number(c.execution_time).toFixed(2) : "-";
      const selCls = idx === state.selectedIdx ? "selected" : "";
      return `<tr class="${selCls}" data-idx="${idx}" data-plat="${esc(c.platform)}" data-name="${esc(c.name)}">
        <td class="case-name">${esc(c.name)}</td>
        <td>${esc(c.suite)}</td>
        <td>${esc(c.platform)}</td>
        <td class="num">${sub}</td>
        <td class="num">${dur}</td>
        <td><span class="status-badge status-${esc(scls)}">${esc(c.status)}</span></td>
        <td class="reason">${esc(c.reason || "")}</td>
      </tr>`;
    }).join("");

    tbody.querySelectorAll("tr").forEach(tr => {
      tr.addEventListener("click", () => {
        const plat = tr.getAttribute("data-plat");
        const name = tr.getAttribute("data-name");
        window.location.hash = `#/case/${encodeURIComponent(plat)}/${encodeURIComponent(name)}`;
      });
    });
  }

  const pag = document.getElementById("pagination");
  pag.innerHTML = `
    <button id="pg-first" type="button" ${state.page <= 1 ? "disabled" : ""}>${l.first}</button>
    <button id="pg-prev" type="button" ${state.page <= 1 ? "disabled" : ""}>${l.prev}</button>
    <span>${l.pageOf(state.page, pages, total)}</span>
    <button id="pg-next" type="button" ${state.page >= pages ? "disabled" : ""}>${l.next}</button>
    <button id="pg-last" type="button" ${state.page >= pages ? "disabled" : ""}>${l.last}</button>
  `;
  document.getElementById("pg-first").addEventListener("click", () => { state.page = 1; state.selectedIdx = -1; renderCaseRows(); });
  document.getElementById("pg-prev").addEventListener("click", () => { state.page--; state.selectedIdx = -1; renderCaseRows(); });
  document.getElementById("pg-next").addEventListener("click", () => { state.page++; state.selectedIdx = -1; renderCaseRows(); });
  document.getElementById("pg-last").addEventListener("click", () => { state.page = pages; state.selectedIdx = -1; renderCaseRows(); });
}

function renderCaseDetail(plat, name) {
  const l = t();
  const c = state.latest.cases.find(item => item.platform === plat && item.name === name);
  const app = document.getElementById("app");
  if (!c) {
    app.innerHTML = `
      <div class="nav"><a href="#/">${l.backToList}</a></div>
      <div class="empty">${l.notFound}</div>
    `;
    return;
  }
  const scls = c.status.replace(/\s+/g, "_");
  const sub = c.subtests_total ? `${c.subtests_passed}/${c.subtests_total}` : "-";
  const dur = c.execution_time ? `${Number(c.execution_time).toFixed(2)}s` : "-";
  const bdur = c.build_time ? `${Number(c.build_time).toFixed(2)}s` : "-";
  let repro = `west twister -p qemu_cortex_a53/qemu_cortex_a53/${c.platform} -T zvisor_cases/suites/${c.suite} -s ${c.name}`;
  if (state.latest.target_id === "rock5b" || c.platform.startsWith("rock_5b_plus")) {
    const appPath = c.suite === "smoke" ? "zvisor_cases/cases/smoke/hello_world" : `zvisor_cases/suites/${c.suite}`;
    const extraD = (c.extra_args || []).map(a => `-D${a}`).join(" ");
    const boardId = state.latest.board_id || "radxa-rock-5b-plus-00";
    const appName = appPath.split("/").pop();
    repro = `west build -b rock_5b_plus/rk3588/smp --sysbuild ${appPath}${extraD ? " -- " + extraD : ""} && board flash ${boardId} build/${appName}/zephyr/zephyr.bin`;
  }

  const rows = [
    [l.kvStatus, `<span class="status-badge status-${esc(scls)}">${esc(c.status)}</span>`],
    [l.kvSuite, esc(c.suite)],
    [l.kvPlatform, esc(c.platform)],
    [l.kvSubtests, esc(sub)],
    [l.kvExecTime, esc(dur)],
    [l.kvBuildTime, esc(bdur)]
  ];
  if (state.latest.board_id) rows.push([l.kvBoard, esc(state.latest.board_id)]);
  if (state.latest.runner_host) rows.push([l.kvRunner, esc(state.latest.runner_host)]);
  if (c.reason) rows.push([l.kvReason, esc(c.reason)]);

  const logSection = c.log_tail
    ? `<div class="section">
        <div class="section-head"><span>${l.kvLog}</span></div>
        <pre class="log-block">${esc(c.log_tail)}</pre>
      </div>`
    : "";

  app.innerHTML = `
    <div class="nav"><a href="#/" id="back-link">${l.backToList}</a></div>
    <div class="detail-title">${esc(c.name)}</div>
    <div class="kv">
      ${rows.map(([k, v]) => `<div class="label">${k}</div><div>${v}</div>`).join("")}
    </div>
    <div class="section">
      <div class="section-head"><span>${l.kvRepro}</span></div>
      <div class="code-block">
        <code>${esc(repro)}</code>
        <button id="copy-repro" class="copy-btn" type="button">${l.copy}</button>
      </div>
    </div>
    ${logSection}
    ${buildFooterHtml(state.latest)}
  `;

  document.getElementById("copy-repro").addEventListener("click", async () => {
    const btn = document.getElementById("copy-repro");
    try {
      await navigator.clipboard.writeText(repro);
      btn.textContent = l.copied;
      setTimeout(() => { btn.textContent = t().copy; }, 1200);
    } catch (_) {}
  });
}

function route() {
  if (!state.latest) return;
  const hash = window.location.hash || "";
  const m = hash.match(/^#\/case\/([^/]+)\/(.+)$/);
  if (m) {
    renderCaseDetail(decodeURIComponent(m[1]), decodeURIComponent(m[2]));
  } else {
    renderListView();
  }
}

document.addEventListener("keydown", e => {
  const tag = (e.target && e.target.tagName || "").toLowerCase();
  const inInput = tag === "input" || tag === "textarea" || tag === "select";

  if (e.key === "Escape") {
    if (inInput) {
      e.target.blur();
    } else if (window.location.hash.startsWith("#/case/")) {
      window.location.hash = "#/";
    }
    return;
  }
  if (inInput || e.metaKey || e.ctrlKey || e.altKey) return;

  if (e.key === "/") {
    const q = document.getElementById("q");
    if (q) {
      e.preventDefault();
      q.focus();
      q.select();
    }
    return;
  }
  if (e.key === "q" && window.location.hash.startsWith("#/case/")) {
    e.preventDefault();
    window.location.hash = "#/";
    return;
  }
  const tbody = document.getElementById("case-tbody");
  if (!tbody) return;
  const rows = Array.from(tbody.querySelectorAll("tr[data-idx]"));
  if (!rows.length) return;

  if (e.key === "j" || e.key === "ArrowDown") {
    e.preventDefault();
    state.selectedIdx = Math.min(rows.length - 1, state.selectedIdx + 1);
    rows.forEach((r, i) => r.classList.toggle("selected", i === state.selectedIdx));
    rows[state.selectedIdx].scrollIntoView({ block: "nearest" });
  } else if (e.key === "k" || e.key === "ArrowUp") {
    e.preventDefault();
    state.selectedIdx = Math.max(0, state.selectedIdx <= 0 ? 0 : state.selectedIdx - 1);
    rows.forEach((r, i) => r.classList.toggle("selected", i === state.selectedIdx));
    rows[state.selectedIdx].scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter" && state.selectedIdx >= 0 && rows[state.selectedIdx]) {
    e.preventDefault();
    rows[state.selectedIdx].click();
  }
});

async function init() {
  renderTopBar();
  document.getElementById("site-title").addEventListener("click", () => {
    window.location.hash = "#/";
    route();
  });
  document.getElementById("lang-en").addEventListener("click", () => setLang("en"));
  document.getElementById("lang-zh").addEventListener("click", () => setLang("zh"));
  document.getElementById("app").innerHTML = `<div class="empty">${t().loading}</div>`;

  const targetsRes = await fetch("data/targets.json").catch(() => null);
  if (targetsRes && targetsRes.ok) {
    const parsedTargets = await targetsRes.json();
    if (Array.isArray(parsedTargets) && parsedTargets.length) {
      state.targets = parsedTargets;
    }
  }
  if (!state.targets.length) {
    state.targets = [{ id: "qemu", label: "QEMU", latest: "data/latest.json", history: "data/history.json" }];
  }
  let initialTarget = state.targets[0].id;
  try {
    const paramTarget = new URLSearchParams(window.location.search).get("target");
    if (paramTarget && state.targets.some(item => item.id === paramTarget)) {
      initialTarget = paramTarget;
    }
  } catch (_) {}
  state.activeTarget = initialTarget;

  const bundle = await loadTargetData(state.activeTarget);
  state.latest = bundle.latest;
  state.history = bundle.history;

  renderTopBar();
  window.addEventListener("hashchange", route);
  route();
}

init().catch(err => {
  document.getElementById("app").innerHTML = `<div class="empty">${t().loadError(err)}</div>`;
});
</script>
</body>
</html>
"""


def load_twister_cases(json_paths: list[Path], full_platform: bool = False) -> list[dict]:
    dedup: dict[tuple[str, str], dict] = {}
    for jp in json_paths:
        if not jp.is_file():
            continue
        data = json.loads(jp.read_text(encoding="utf-8"))
        for ts in data.get("testsuites", []):
            status = ts.get("status", "")
            if status == "filtered":
                continue
            raw_path = ts.get("path", "")
            if raw_path.startswith("cases/smoke"):
                suite = "smoke"
            else:
                suite = Path(raw_path).name if raw_path else "unknown"
            raw_plat = ts.get("platform", "")
            plat = raw_plat if full_platform else raw_plat.split("/")[-1]
            name = ts.get("name", "")
            tcs = ts.get("testcases", []) or []
            sub_pass = sum(1 for t in tcs if t.get("status") == "passed")
            sub_tot = sum(1 for t in tcs if t.get("status") in ("passed", "failed", "error"))
            item = {
                "name": name,
                "suite": suite,
                "platform": plat,
                "status": status,
                "reason": ts.get("reason") or "",
                "execution_time": ts.get("execution_time") or "0.00",
                "build_time": ts.get("build_time") or "0.00",
                "subtests_passed": sub_pass,
                "subtests_total": sub_tot,
            }
            if ts.get("profile"):
                item["profile"] = ts["profile"]
            if ts.get("extra_args"):
                item["extra_args"] = ts["extra_args"]
            if ts.get("log_tail"):
                item["log_tail"] = ts["log_tail"]
            dedup[(name, plat)] = item
    return sorted(dedup.values(), key=lambda x: (x["suite"], x["status"] != "failed", x["status"] != "error", x["name"]))


def build_latest_payload(
    cases: list[dict],
    run_date: str,
    generated_at_utc: str,
    generated_at_cst: str,
    zephyr_sha: str,
    repo_sha: str,
    run_url: str,
    extra_meta: dict | None = None,
) -> dict:
    by_suite_cnt: dict[str, Counter] = defaultdict(Counter)
    totals: Counter = Counter()
    sub_pass_all = 0
    sub_tot_all = 0

    for c in cases:
        st = c["status"]
        by_suite_cnt[c["suite"]][st] += 1
        totals[st] += 1
        sub_pass_all += c["subtests_passed"]
        sub_tot_all += c["subtests_total"]

    by_suite = {}
    for suite, cnt in sorted(by_suite_cnt.items()):
        tot = sum(cnt.values())
        by_suite[suite] = {
            "total": tot,
            "passed": cnt["passed"],
            "failed": cnt["failed"],
            "error": cnt["error"],
            "not_run": cnt["not run"] + cnt["skipped"],
        }

    total_all = len(cases)
    summary = {
        "total": total_all,
        "passed": totals["passed"],
        "failed": totals["failed"],
        "error": totals["error"],
        "not_run": totals["not run"] + totals["skipped"],
        "pass_rate": round(100.0 * totals["passed"] / total_all, 2) if total_all else 0.0,
        "subtests_passed": sub_pass_all,
        "subtests_total": sub_tot_all,
    }

    payload = {
        "run_date": run_date,
        "generated_at_utc": generated_at_utc,
        "generated_at_cst": generated_at_cst,
        "zephyr_sha": zephyr_sha,
        "repo_sha": repo_sha,
        "run_url": run_url,
        "summary": summary,
        "by_suite": by_suite,
        "cases": cases,
    }
    if extra_meta:
        for key in ("target_id", "label", "board", "board_id", "runner_host"):
            if extra_meta.get(key):
                payload[key] = extra_meta[key]
    return payload


def update_history(history_in: Path | None, latest: dict) -> list[dict]:
    history: list[dict] = []
    if history_in and history_in.is_file():
        try:
            loaded = json.loads(history_in.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        except Exception:
            history = []

    run_date = latest.get("run_date", "")
    summary = latest.get("summary", {})
    hist_entry = {
        "date": run_date,
        "zephyr_sha": latest.get("zephyr_sha", "unknown"),
        "repo_sha": latest.get("repo_sha", "unknown"),
        "total": summary.get("total", 0),
        "passed": summary.get("passed", 0),
        "failed": summary.get("failed", 0),
        "error": summary.get("error", 0),
        "not_run": summary.get("not_run", 0),
        "pass_rate": summary.get("pass_rate", 0.0),
        "run_url": latest.get("run_url", ""),
    }
    history = [h for h in history if h.get("date") != run_date]
    history.append(hist_entry)
    return sorted(history, key=lambda h: h.get("date", ""))[-90:]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--twister-jsons", nargs="+", type=Path, default=None)
    parser.add_argument("--reuse-latest", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--history-in", type=Path, default=None)
    parser.add_argument("--zephyr-sha", default="unknown")
    parser.add_argument("--repo-sha", default="unknown")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--run-date", default="")
    parser.add_argument("--hw-twister-json", type=Path, default=None)
    parser.add_argument("--hw-meta-json", type=Path, default=None)
    parser.add_argument("--hw-history-in", type=Path, default=None)
    args = parser.parse_args()

    has_qemu = args.reuse_latest is not None or bool(args.twister_jsons)
    has_hw = args.hw_twister_json is not None and args.hw_twister_json.is_file()
    if not has_qemu and not has_hw:
        parser.error("Provide --twister-jsons, --reuse-latest, or --hw-twister-json")

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_cst = now_utc + datetime.timedelta(hours=8)
    default_date = args.run_date or now_cst.strftime("%Y-%m-%d")
    default_utc = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    default_cst = now_cst.strftime("%Y-%m-%d %H:%M UTC+8")

    data_dir = args.out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    targets: list[dict] = []

    qemu_latest: dict | None = None
    qemu_history: list[dict] = []
    if args.reuse_latest is not None and args.reuse_latest.is_file():
        qemu_latest = json.loads(args.reuse_latest.read_text(encoding="utf-8"))
        if args.history_in and args.history_in.is_file():
            loaded = json.loads(args.history_in.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                qemu_history = loaded
    elif args.twister_jsons:
        cases = load_twister_cases(args.twister_jsons, full_platform=False)
        qemu_latest = build_latest_payload(
            cases=cases,
            run_date=default_date,
            generated_at_utc=default_utc,
            generated_at_cst=default_cst,
            zephyr_sha=args.zephyr_sha,
            repo_sha=args.repo_sha,
            run_url=args.run_url,
            extra_meta={"target_id": "qemu", "label": "QEMU"},
        )
        qemu_history = update_history(args.history_in, qemu_latest)

    if qemu_latest is not None:
        (data_dir / "latest.json").write_text(json.dumps(qemu_latest, indent=2), encoding="utf-8")
        (data_dir / "history.json").write_text(json.dumps(qemu_history, indent=2), encoding="utf-8")
        targets.append(
            {
                "id": "qemu",
                "label": "QEMU",
                "latest": "data/latest.json",
                "history": "data/history.json",
            }
        )

    hw_latest: dict | None = None
    hw_history: list[dict] = []
    if has_hw and args.hw_twister_json is not None:
        hw_meta: dict = {}
        if args.hw_meta_json and args.hw_meta_json.is_file():
            hw_meta = json.loads(args.hw_meta_json.read_text(encoding="utf-8"))
        hw_cases = load_twister_cases([args.hw_twister_json], full_platform=True)
        hw_latest = build_latest_payload(
            cases=hw_cases,
            run_date=hw_meta.get("run_date") or default_date,
            generated_at_utc=hw_meta.get("generated_at_utc") or default_utc,
            generated_at_cst=hw_meta.get("generated_at_cst") or default_cst,
            zephyr_sha=hw_meta.get("zephyr_sha") or args.zephyr_sha,
            repo_sha=hw_meta.get("repo_sha") or args.repo_sha,
            run_url=hw_meta.get("run_url") or args.run_url,
            extra_meta={
                "target_id": hw_meta.get("target_id") or "rock5b",
                "label": hw_meta.get("label") or "ROCK 5B+ (HW)",
                "board": hw_meta.get("board") or "rock_5b_plus/rk3588/smp",
                "board_id": hw_meta.get("board_id") or "radxa-rock-5b-plus-00",
                "runner_host": hw_meta.get("runner_host") or "",
            },
        )
        hw_history = update_history(args.hw_history_in, hw_latest)
        (data_dir / "rock5b_latest.json").write_text(json.dumps(hw_latest, indent=2), encoding="utf-8")
        (data_dir / "rock5b_history.json").write_text(json.dumps(hw_history, indent=2), encoding="utf-8")
        if qemu_latest is None:
            (data_dir / "latest.json").write_text(json.dumps(hw_latest, indent=2), encoding="utf-8")
            (data_dir / "history.json").write_text(json.dumps(hw_history, indent=2), encoding="utf-8")
        targets.append(
            {
                "id": "rock5b",
                "label": hw_meta.get("label") or "ROCK 5B+ (HW)",
                "latest": "data/rock5b_latest.json",
                "history": "data/rock5b_history.json",
            }
        )

    (data_dir / "targets.json").write_text(json.dumps(targets, indent=2), encoding="utf-8")
    (args.out_dir / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    (args.out_dir / ".nojekyll").write_text("", encoding="utf-8")

    parts = []
    if qemu_latest is not None:
        qs = qemu_latest.get("summary", {})
        parts.append(f"QEMU {qs.get('passed', 0)}/{qs.get('total', 0)} ({qs.get('pass_rate', 0)}%)")
    if hw_latest is not None:
        hs = hw_latest.get("summary", {})
        parts.append(f"ROCK 5B+ {hs.get('passed', 0)}/{hs.get('total', 0)} ({hs.get('pass_rate', 0)}%)")
    print(f"Built static Pages site in {args.out_dir}: {', '.join(parts)}")


if __name__ == "__main__":
    main()
