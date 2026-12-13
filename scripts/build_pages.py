import argparse
import datetime
import json
import re
import tarfile
from collections import Counter, defaultdict
from pathlib import Path

try:
    from render_scorecard import write_scorecards
except ImportError:
    from scripts.render_scorecard import write_scorecards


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
  .lang-switch {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .lang-switch button {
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
  .lang-switch button:hover {
    background: var(--hover);
    color: var(--text);
  }
  .lang-switch button.active {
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
  button.stat-card-btn {
    display: block;
    width: 100%;
    text-align: left;
    background: var(--card-bg);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 10px 12px;
    cursor: pointer;
    transition: background-color 0.12s ease, border-color 0.12s ease;
  }
  button.stat-card-btn:hover {
    background: var(--hover);
    border-color: var(--text-muted);
  }
  button.stat-card-btn.active {
    background: var(--selected);
    border-color: var(--link);
  }
  button.stat-card-btn.active[data-status="passed"] {
    border-color: var(--status-passed);
  }
  button.stat-card-btn.active[data-status="failed"] {
    border-color: var(--status-failed);
  }
  button.stat-card-btn.active[data-status="error"] {
    border-color: var(--status-error);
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
    kvLog: "Execution Output",
    kvBoard: "Hardware",
    kvRunner: "Runner",
    logEmpty: "No output captured",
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
    kvLog: "执行输出",
    kvBoard: "硬件板卡",
    kvRunner: "运行宿主机",
    logEmpty: "暂无捕获输出",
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
  links.push(`<a href="https://github.com/zevorn/zvisor-cases" target="_blank" rel="noopener">${l.linkRepo}</a>`);
  links.push(`<a href="https://github.com/processmission/zephyr/tree/zvisor" target="_blank" rel="noopener">${l.linkZephyr}</a>`);
  links.push(`<a href="data/latest.json" target="_blank" rel="noopener">${l.linkJson}</a>`);
  document.getElementById("title-links").innerHTML = links.join("");

  document.getElementById("kbd-hint").innerHTML =
    `<kbd>/</kbd> ${l.kbdSearch} <kbd>j</kbd><kbd>k</kbd> ${l.kbdNav} <kbd>Enter</kbd> ${l.kbdOpen} <kbd>q</kbd> ${l.kbdBack}`;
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
  return `<div class="stats-container">
    <span>${esc(updated)}</span>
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

function computeViewStats(cases) {
  const summary = {
    total: 0,
    passed: 0,
    failed: 0,
    error: 0,
    not_run: 0,
    subtests_passed: 0,
    subtests_total: 0
  };
  const bySuite = {};
  for (const c of cases) {
    summary.total += 1;
    if (c.status === "passed") summary.passed += 1;
    else if (c.status === "failed") summary.failed += 1;
    else if (c.status === "error") summary.error += 1;
    else summary.not_run += 1;
    summary.subtests_passed += Number(c.subtests_passed || 0);
    summary.subtests_total += Number(c.subtests_total || 0);

    if (!bySuite[c.suite]) {
      bySuite[c.suite] = { total: 0, passed: 0, failed: 0, error: 0, not_run: 0 };
    }
    const st = bySuite[c.suite];
    st.total += 1;
    if (c.status === "passed") st.passed += 1;
    else if (c.status === "failed") st.failed += 1;
    else if (c.status === "error") st.error += 1;
    else st.not_run += 1;
  }
  return { summary, bySuite };
}

function syncUrlFilters() {
  try {
    const url = new URL(window.location.href);
    const pairs = [
      ["suite", state.suite],
      ["status", state.status],
      ["platform", state.platform],
      ["q", state.q.trim()]
    ];
    for (const [k, v] of pairs) {
      if (v) url.searchParams.set(k, v);
      else url.searchParams.delete(k);
    }
    window.history.replaceState(null, "", url.toString());
  } catch (_) {}
}

function updateStatCardStates() {
  document.querySelectorAll(".stat-card-btn").forEach(btn => {
    const targetStatus = btn.getAttribute("data-status") || "";
    const active = targetStatus !== "" && state.status === targetStatus;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

function renderListView() {
  const l = t();
  const d = state.latest;
  const scopedCases = state.platform
    ? d.cases.filter(c => c.platform === state.platform)
    : d.cases;
  const stats = computeViewStats(scopedCases);
  const s = stats.summary;
  const rate = s.total ? (100 * s.passed / s.total).toFixed(1) : "0.0";
  const suites = Object.entries(stats.bySuite).sort((a, b) => a[0].localeCompare(b[0]));

  const kpiHtml = [
    { label: l.kpiTotal, val: s.total, cls: "", filterStatus: "" },
    { label: l.kpiPassed, val: s.passed, cls: "c-passed", filterStatus: "passed" },
    { label: l.kpiRate, val: `${rate}%`, cls: "c-passed", filterStatus: null },
    { label: l.kpiFailed, val: s.failed, cls: "c-failed", filterStatus: "failed" },
    { label: l.kpiError, val: s.error, cls: "c-error", filterStatus: "error" },
    { label: l.kpiSubtests, val: `${s.subtests_passed}/${s.subtests_total}`, cls: "", filterStatus: null }
  ].map(c => {
    if (c.filterStatus === null) {
      return `<div class="stat-card"><div class="label">${c.label}</div><div class="value ${c.cls}">${c.val}</div></div>`;
    }
    const active = c.filterStatus !== "" && state.status === c.filterStatus;
    return `<button type="button" class="stat-card stat-card-btn${active ? " active" : ""}" data-status="${esc(c.filterStatus)}" aria-pressed="${active}"><div class="label">${c.label}</div><div class="value ${c.cls}">${c.val}</div></button>`;
  }).join("");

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

    <div class="section" id="cases-section">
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

  document.querySelectorAll(".stat-card-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      const clicked = btn.getAttribute("data-status") || "";
      state.status = clicked && state.status === clicked ? "" : clicked;
      state.suite = "";
      state.q = "";
      state.page = 1;
      state.selectedIdx = -1;
      document.getElementById("f-status").value = state.status;
      document.getElementById("f-suite").value = "";
      document.getElementById("q").value = "";
      document.getElementById("suite-tbody").querySelectorAll("tr").forEach(r => {
        r.classList.remove("selected");
      });
      updateStatCardStates();
      syncUrlFilters();
      renderCaseRows();
      const casesSec = document.getElementById("cases-section");
      if (casesSec) casesSec.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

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
      syncUrlFilters();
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
    syncUrlFilters();
    renderCaseRows();
  });
  document.getElementById("f-status").addEventListener("change", e => {
    state.status = e.target.value;
    state.page = 1;
    state.selectedIdx = -1;
    updateStatCardStates();
    syncUrlFilters();
    renderCaseRows();
  });
  document.getElementById("f-plat").addEventListener("change", e => {
    state.platform = e.target.value;
    state.page = 1;
    state.selectedIdx = -1;
    syncUrlFilters();
    renderListView();
  });
  document.getElementById("q").addEventListener("input", e => {
    state.q = e.target.value;
    state.page = 1;
    state.selectedIdx = -1;
    syncUrlFilters();
    renderCaseRows();
  });
  document.getElementById("clear-btn").addEventListener("click", () => {
    state.q = "";
    state.suite = "";
    state.status = "";
    state.platform = "";
    state.page = 1;
    state.selectedIdx = -1;
    syncUrlFilters();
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
  let repro = "";
  const targetDir = c.suite === "smoke"
    ? "zvisor_cases/cases/smoke/hello_world"
    : c.suite === "arm64_virt"
      ? "zvisor_cases/cases/arm64_virt"
      : c.suite === "multi_vm"
        ? "zvisor_cases/cases/multi_vm"
        : c.suite === "all_cpus"
          ? "zvisor_cases/cases/all_cpus"
          : `zvisor_cases/suites/${c.suite}`;
  if (c.platform.startsWith("rock_5b_plus")) {
    const extraD = (c.extra_args || []).map(a => `-D${a}`).join(" ");
    const boardId = c.board_id || "radxa-rock-5b-plus-00";
    const appName = targetDir.split("/").pop();
    repro = `west build -b rock_5b_plus/rk3588/smp --sysbuild ${targetDir}${extraD ? " -- " + extraD : ""} && board flash ${boardId} build/${appName}/zephyr/zephyr.bin`;
  } else {
    const fullQemuPlat = c.platform.startsWith("qemu_cortex_a53/")
      ? `qemu_cortex_a53/${c.platform}`
      : `qemu_cortex_a53/qemu_cortex_a53/${c.platform}`;
    repro = `west twister -p ${fullQemuPlat} -T ${targetDir} -s ${c.name}`;
  }

  const rows = [
    [l.kvStatus, `<span class="status-badge status-${esc(scls)}">${esc(c.status)}</span>`],
    [l.kvSuite, esc(c.suite)],
    [l.kvPlatform, esc(c.platform)],
    [l.kvSubtests, esc(sub)],
    [l.kvExecTime, esc(dur)],
    [l.kvBuildTime, esc(bdur)]
  ];
  if (c.board_id) rows.push([l.kvBoard, esc(c.board_id)]);
  if (c.runner_host) rows.push([l.kvRunner, esc(c.runner_host)]);
  if (c.reason) rows.push([l.kvReason, esc(c.reason)]);

  const hasLog = Boolean(c.log_file || c.log_tail);
  const logSection = hasLog
    ? `<div class="section">
        <div class="section-head">
          <span>${l.kvLog}</span>
          <button id="copy-log" class="copy-btn" type="button">${l.copy}</button>
        </div>
        <pre id="case-log" class="log-block">${c.log_tail ? esc(c.log_tail) : esc(l.loading)}</pre>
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

  if (hasLog) {
    const logEl = document.getElementById("case-log");
    const copyLogBtn = document.getElementById("copy-log");
    if (c.log_file && !c.log_tail) {
      fetch(c.log_file)
        .then(res => (res.ok ? res.text() : Promise.reject(res.status)))
        .then(txt => {
          if (document.getElementById("case-log") === logEl) {
            logEl.textContent = txt || t().logEmpty;
          }
        })
        .catch(() => {
          if (document.getElementById("case-log") === logEl) {
            logEl.textContent = t().logEmpty;
          }
        });
    }
    copyLogBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(logEl.textContent || "");
        copyLogBtn.textContent = t().copied;
        setTimeout(() => { copyLogBtn.textContent = t().copy; }, 1200);
      } catch (_) {}
    });
  }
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

  const [latestRes, histRes] = await Promise.all([
    fetch("data/latest.json"),
    fetch("data/history.json").catch(() => null)
  ]);
  state.latest = await latestRes.json();
  state.history = histRes && histRes.ok ? await histRes.json() : [];

  let hasInitialCaseFilter = false;
  try {
    const params = new URLSearchParams(window.location.search);
    const paramPlat = params.get("platform");
    if (paramPlat && state.latest.cases.some(c => c.platform === paramPlat)) {
      state.platform = paramPlat;
    }
    const paramSuite = params.get("suite");
    if (paramSuite && state.latest.cases.some(c => c.suite === paramSuite)) {
      state.suite = paramSuite;
      hasInitialCaseFilter = true;
    }
    const rawStatus = (params.get("status") || "").trim().toLowerCase();
    const normStatus = rawStatus === "not_run" ? "not run" : rawStatus;
    if (["passed", "failed", "error", "not run"].includes(normStatus)) {
      state.status = normStatus;
      hasInitialCaseFilter = true;
    }
    const paramQ = params.get("q");
    if (paramQ) {
      state.q = paramQ;
      hasInitialCaseFilter = true;
    }
  } catch (_) {}

  renderTopBar();
  window.addEventListener("hashchange", route);
  route();
  if (hasInitialCaseFilter && !window.location.hash.startsWith("#/case/")) {
    const casesSec = document.getElementById("cases-section");
    if (casesSec) casesSec.scrollIntoView({ behavior: "auto", block: "start" });
  }
}

init().catch(err => {
  document.getElementById("app").innerHTML = `<div class="empty">${t().loadError(err)}</div>`;
});
</script>
</body>
</html>
"""


def sanitize_slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "item"


def load_logs_maps(log_json_paths: list[Path]) -> dict[tuple[str, str], str]:
    merged: dict[tuple[str, str], str] = {}
    for lp in log_json_paths:
        if not lp.is_file():
            continue
        try:
            raw = json.loads(lp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue
        for key, text in raw.items():
            if not isinstance(text, str) or not text.strip():
                continue
            if "|" in key:
                raw_plat, name = key.split("|", 1)
                merged[(name, normalize_platform(raw_plat))] = text
    return merged


def normalize_platform(raw_plat: str) -> str:
    raw = (raw_plat or "").strip()
    if raw in ("el2", "smp_el2"):
        return f"qemu_cortex_a53/{raw}"
    if raw.startswith("qemu_cortex_a53/qemu_cortex_a53/"):
        return f"qemu_cortex_a53/{raw.split('/')[-1]}"
    return raw


def load_twister_cases(json_paths: list[Path], extra_case_meta: dict | None = None) -> list[dict]:
    dedup: dict[tuple[str, str], dict] = {}
    for jp in json_paths:
        if not jp.is_file():
            continue
        data = json.loads(jp.read_text(encoding="utf-8"))
        env = data.get("environment") or {}
        for ts in data.get("testsuites", []):
            status = ts.get("status", "")
            if status == "filtered":
                continue
            raw_path = ts.get("path", "")
            if raw_path.startswith("cases/smoke"):
                suite = "smoke"
            elif raw_path.startswith("cases/arm64_virt"):
                suite = "arm64_virt"
            elif raw_path.startswith("cases/multi_vm"):
                suite = "multi_vm"
            elif raw_path.startswith("cases/all_cpus"):
                suite = "all_cpus"
            elif raw_path.startswith("tests/benchmarks/"):
                suite = "el2_benchmarks"
            elif raw_path.startswith(("tests/arch/", "tests/drivers/interrupt_controller/gic_v3_virt")):
                suite = "arm64_el2"
            else:
                suite = Path(raw_path).name if raw_path else "unknown"
            plat = normalize_platform(ts.get("platform", ""))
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
            elif ts.get("log"):
                item["log_tail"] = str(ts["log"])
            board_id = ts.get("board_id") or env.get("board_id") or (extra_case_meta or {}).get("board_id")
            runner_host = ts.get("runner_host") or env.get("host") or (extra_case_meta or {}).get("runner_host")
            if board_id:
                item["board_id"] = board_id
            if runner_host:
                item["runner_host"] = runner_host
            dedup[(name, plat)] = item
    return sorted(
        dedup.values(),
        key=lambda x: (x["suite"], x["status"] != "failed", x["status"] != "error", x["name"], x["platform"]),
    )


def merge_cases(
    base_cases: list[dict],
    incoming_cases: list[dict],
    replace_incoming_platforms: bool = True,
) -> list[dict]:
    incoming_plats = {c["platform"] for c in incoming_cases}
    dedup: dict[tuple[str, str], dict] = {}
    for c in base_cases:
        norm = dict(c)
        norm["platform"] = normalize_platform(norm.get("platform", ""))
        if replace_incoming_platforms and norm["platform"] in incoming_plats:
            continue
        dedup[(norm["name"], norm["platform"])] = norm
    for c in incoming_cases:
        dedup[(c["name"], c["platform"])] = c
    return sorted(
        dedup.values(),
        key=lambda x: (x["suite"], x["status"] != "failed", x["status"] != "error", x["name"], x["platform"]),
    )


def build_latest_payload(
    cases: list[dict],
    run_date: str,
    generated_at_utc: str,
    generated_at_cst: str,
    zephyr_sha: str,
    repo_sha: str,
    run_url: str,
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

    return {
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


def materialize_case_logs(
    cases: list[dict],
    out_dir: Path,
    logs_map: dict[tuple[str, str], str],
    reuse_logs_tar: Path | None,
) -> int:
    logs_root = out_dir / "data" / "logs"
    logs_root.mkdir(parents=True, exist_ok=True)

    if reuse_logs_tar and reuse_logs_tar.is_file():
        try:
            with tarfile.open(reuse_logs_tar, "r:*") as tf:
                tf.extractall(out_dir / "data")
        except Exception:
            pass

    written = 0
    for c in cases:
        key = (c["name"], c["platform"])
        text = logs_map.get(key) or c.pop("log_tail", None)
        rel_path = f"data/logs/{sanitize_slug(c['platform'])}/{sanitize_slug(c['name'])}.log"
        dst = out_dir / rel_path
        if isinstance(text, str) and text.strip():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(text, encoding="utf-8")
            c["log_file"] = rel_path
            written += 1
        elif dst.is_file():
            c["log_file"] = rel_path
            written += 1
        elif c.get("log_file") and (out_dir / c["log_file"]).is_file():
            written += 1
        else:
            c.pop("log_file", None)

    if written > 0:
        tar_dst = out_dir / "data" / "logs.tar.gz"
        with tarfile.open(tar_dst, "w:gz") as tf:
            tf.add(logs_root, arcname="logs")
    return written


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--twister-jsons", nargs="+", type=Path, default=None)
    parser.add_argument("--reuse-latest", type=Path, default=None)
    parser.add_argument("--merge-twister-jsons", nargs="+", type=Path, default=None)
    parser.add_argument("--logs-jsons", nargs="+", type=Path, default=None)
    parser.add_argument("--reuse-logs-tar", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--history-in", type=Path, default=None)
    parser.add_argument("--zephyr-sha", default="unknown")
    parser.add_argument("--repo-sha", default="unknown")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--run-date", default="")
    parser.add_argument("--hw-twister-json", type=Path, default=None)
    parser.add_argument("--hw-meta-json", type=Path, default=None)
    parser.add_argument("--hw-history-in", type=Path, default=None)
    parser.add_argument(
        "--merge-cases",
        action="store_true",
        help="Merge incoming cases by (name, platform) without dropping existing cases of the same platform",
    )
    parser.add_argument(
        "--preserve-other-platforms",
        type=Path,
        default=None,
        help="Optional published latest.json whose non-overlapping platforms are preserved when rebuilding",
    )
    args = parser.parse_args()

    merge_paths: list[Path] = []
    if args.merge_twister_jsons:
        merge_paths.extend(p for p in args.merge_twister_jsons if p.is_file())
    if args.hw_twister_json and args.hw_twister_json.is_file():
        merge_paths.append(args.hw_twister_json)

    hw_meta: dict = {}
    if args.hw_meta_json and args.hw_meta_json.is_file():
        hw_meta = json.loads(args.hw_meta_json.read_text(encoding="utf-8"))

    has_reuse = args.reuse_latest is not None and args.reuse_latest.is_file()
    has_twister = bool(args.twister_jsons)
    if not has_reuse and not has_twister and not merge_paths:
        parser.error("Provide --twister-jsons, --reuse-latest, or --merge-twister-jsons / --hw-twister-json")

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_cst = now_utc + datetime.timedelta(hours=8)
    default_date = args.run_date or now_cst.strftime("%Y-%m-%d")
    default_utc = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    default_cst = now_cst.strftime("%Y-%m-%d %H:%M UTC+8")

    if has_reuse and args.reuse_latest is not None:
        prev = json.loads(args.reuse_latest.read_text(encoding="utf-8"))
        base_cases = prev.get("cases") or []
        incoming_cases = load_twister_cases(merge_paths, extra_case_meta=hw_meta) if merge_paths else []
        cases = merge_cases(
            base_cases,
            incoming_cases,
            replace_incoming_platforms=not args.merge_cases,
        )
        latest = build_latest_payload(
            cases=cases,
            run_date=prev.get("run_date") or hw_meta.get("run_date") or default_date,
            generated_at_utc=hw_meta.get("generated_at_utc") or prev.get("generated_at_utc") or default_utc,
            generated_at_cst=hw_meta.get("generated_at_cst") or prev.get("generated_at_cst") or default_cst,
            zephyr_sha=prev.get("zephyr_sha") or hw_meta.get("zephyr_sha") or args.zephyr_sha,
            repo_sha=prev.get("repo_sha") or hw_meta.get("repo_sha") or args.repo_sha,
            run_url=prev.get("run_url") or hw_meta.get("run_url") or args.run_url,
        )
        history: list[dict] = []
        if args.history_in and args.history_in.is_file():
            try:
                loaded = json.loads(args.history_in.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    history = loaded
            except Exception:
                history = []
    else:
        base_cases = load_twister_cases(args.twister_jsons or [])
        if args.preserve_other_platforms and args.preserve_other_platforms.is_file():
            try:
                prev_doc = json.loads(args.preserve_other_platforms.read_text(encoding="utf-8"))
                base_plats = {c["platform"] for c in base_cases}
                base_has_qemu = any("qemu" in p.lower() for p in base_plats)
                preserved = []
                for c in prev_doc.get("cases") or []:
                    norm = dict(c)
                    norm["platform"] = normalize_platform(norm.get("platform", ""))
                    if norm["platform"] in base_plats:
                        continue
                    if base_has_qemu and "qemu" in norm["platform"].lower():
                        continue
                    preserved.append(norm)
                base_cases = preserved + base_cases
            except Exception:
                pass
        incoming_cases = load_twister_cases(merge_paths, extra_case_meta=hw_meta) if merge_paths else []
        cases = merge_cases(
            base_cases,
            incoming_cases,
            replace_incoming_platforms=not args.merge_cases,
        )
        latest = build_latest_payload(
            cases=cases,
            run_date=hw_meta.get("run_date") if (not base_cases and hw_meta.get("run_date")) else default_date,
            generated_at_utc=hw_meta.get("generated_at_utc") if (not base_cases and hw_meta.get("generated_at_utc")) else default_utc,
            generated_at_cst=hw_meta.get("generated_at_cst") if (not base_cases and hw_meta.get("generated_at_cst")) else default_cst,
            zephyr_sha=hw_meta.get("zephyr_sha") if (not base_cases and hw_meta.get("zephyr_sha")) else args.zephyr_sha,
            repo_sha=hw_meta.get("repo_sha") if (not base_cases and hw_meta.get("repo_sha")) else args.repo_sha,
            run_url=hw_meta.get("run_url") if (not base_cases and hw_meta.get("run_url")) else args.run_url,
        )
        hist_src = args.history_in or args.hw_history_in
        history = update_history(hist_src, latest)

    data_dir = args.out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    logs_map = load_logs_maps(args.logs_jsons or [])
    logs_count = materialize_case_logs(cases, args.out_dir, logs_map, args.reuse_logs_tar)
    (data_dir / "latest.json").write_text(json.dumps(latest, indent=2), encoding="utf-8")
    (data_dir / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
    (args.out_dir / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    (args.out_dir / ".nojekyll").write_text("", encoding="utf-8")
    write_scorecards(latest, history, args.out_dir)

    s = latest["summary"]
    plats = sorted({c["platform"] for c in cases})
    print(
        f"Built unified static Pages site in {args.out_dir}: "
        f"{s['passed']}/{s['total']} passed ({s['pass_rate']}%), "
        f"platforms={plats}, logs={logs_count}, history entries={len(history)}"
    )


if __name__ == "__main__":
    main()
