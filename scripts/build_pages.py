import argparse
import datetime
import json
from collections import Counter, defaultdict
from pathlib import Path


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>ZVisor Cases · Daily Regression Dashboard</title>
<style>
  :root {
    --bg: #0d1117;
    --card: #161b22;
    --card-hover: #1c222b;
    --border: #30363d;
    --text: #e6edf3;
    --muted: #8b949e;
    --accent: #58a6ff;
    --pass: #3fb950;
    --pass-bg: rgba(63, 185, 80, 0.14);
    --fail: #f85149;
    --fail-bg: rgba(248, 81, 73, 0.14);
    --err: #d29922;
    --err-bg: rgba(210, 153, 34, 0.14);
    --skip: #8b949e;
    --skip-bg: rgba(139, 148, 158, 0.14);
    --select-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 4.25L6 7.75L9.5 4.25' stroke='%238b949e' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans SC", Helvetica, Arial, sans-serif;
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f6f8fa;
      --card: #ffffff;
      --card-hover: #f3f4f6;
      --border: #d0d7de;
      --text: #1f2328;
      --muted: #656d76;
      --accent: #0969da;
      --pass: #1a7f37;
      --pass-bg: rgba(26, 127, 55, 0.12);
      --fail: #cf222e;
      --fail-bg: rgba(207, 34, 46, 0.12);
      --err: #9a6700;
      --err-bg: rgba(154, 103, 0, 0.12);
      --skip: #57606a;
      --skip-bg: rgba(87, 96, 106, 0.12);
      --select-chevron: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 4.25L6 7.75L9.5 4.25' stroke='%23656d76' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    font-size: 14px;
    line-height: 1.5;
  }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  .topbar {
    position: sticky;
    top: 0;
    z-index: 20;
    background: var(--card);
    border-bottom: 1px solid var(--border);
  }
  .topbar-inner {
    max-width: 1280px;
    margin: 0 auto;
    padding: 0 20px;
    min-height: 52px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
  }
  .brand {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-weight: 600;
    font-size: 14px;
    color: var(--text);
    white-space: nowrap;
  }
  .brand-tag {
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 500;
    color: var(--muted);
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 1px 8px;
  }
  .topbar-right {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-left: auto;
    flex-shrink: 0;
  }
  .nav-links {
    display: flex;
    align-items: center;
    gap: 14px;
    font-size: 13px;
    color: var(--muted);
    flex-wrap: wrap;
    justify-content: flex-end;
  }
  .nav-divider {
    width: 1px;
    height: 16px;
    background: var(--border);
    flex-shrink: 0;
  }
  .lang-switch {
    display: inline-flex;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
    flex-shrink: 0;
  }
  .lang-switch button {
    background: transparent;
    color: var(--muted);
    border: 0;
    padding: 5px 11px;
    font-size: 12px;
    font-weight: 600;
    font-family: inherit;
    cursor: pointer;
    line-height: 1.3;
  }
  .lang-switch button + button {
    border-left: 1px solid var(--border);
  }
  .lang-switch button.active {
    background: var(--accent);
    color: #ffffff;
  }
  .lang-switch button:not(.active):hover {
    color: var(--text);
    background: var(--card-hover);
  }
  @media (max-width: 760px) {
    .nav-links, .nav-divider { display: none; }
  }
  .wrap { max-width: 1280px; margin: 0 auto; padding: 24px 20px 64px; }
  header {
    margin-bottom: 24px;
    padding-bottom: 16px;
    border-bottom: 1px solid var(--border);
  }
  h1 { margin: 0 0 6px; font-size: 24px; font-weight: 600; letter-spacing: -0.02em; }
  .meta { color: var(--muted); font-size: 13px; display: flex; flex-wrap: wrap; gap: 14px; }
  .meta code { font-family: var(--mono); background: var(--card); padding: 2px 6px; border-radius: 4px; border: 1px solid var(--border); color: var(--text); }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin-bottom: 24px; }
  .kpi {
    background: var(--card); border: 1px solid var(--border); border-radius: 10px;
    padding: 16px;
  }
  .kpi .label { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; }
  .kpi .val { font-size: 28px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }
  .kpi .sub { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .c-pass { color: var(--pass); }
  .c-fail { color: var(--fail); }
  .c-err { color: var(--err); }
  .c-skip { color: var(--skip); }
  .panel {
    background: var(--card); border: 1px solid var(--border); border-radius: 10px;
    padding: 18px 20px; margin-bottom: 20px;
  }
  .panel h2 { margin: 0 0 14px; font-size: 16px; font-weight: 600; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
  .trend-box { width: 100%; overflow-x: auto; }
  .trend-svg { width: 100%; height: 190px; display: block; }
  table { width: 100%; border-collapse: collapse; }
  th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: 0.03em; }
  tr.clickable { cursor: pointer; }
  tr.clickable:hover td { background: var(--card-hover); }
  .num { text-align: right; font-variant-numeric: tabular-nums; font-family: var(--mono); font-size: 13px; }
  .bar {
    height: 10px; border-radius: 5px; background: var(--skip-bg); overflow: hidden;
    display: flex; min-width: 120px;
  }
  .bar-p { background: var(--pass); }
  .bar-f { background: var(--fail); }
  .bar-e { background: var(--err); }
  .controls {
    display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; align-items: center;
  }
  .controls input, .controls select {
    background-color: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 7px 12px; font-size: 13px; font-family: inherit;
  }
  .controls select {
    appearance: none;
    -webkit-appearance: none;
    -moz-appearance: none;
    padding: 7px 36px 7px 12px;
    background-image: var(--select-chevron);
    background-repeat: no-repeat;
    background-position: right 14px center;
    background-size: 12px 12px;
    cursor: pointer;
  }
  .controls input { flex: 1 1 260px; min-width: 200px; }
  .pill {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px;
    font-weight: 600; text-transform: uppercase; font-family: var(--mono);
  }
  .pill.passed { color: var(--pass); background: var(--pass-bg); }
  .pill.failed { color: var(--fail); background: var(--fail-bg); }
  .pill.error { color: var(--err); background: var(--err-bg); }
  .pill.not_run, .pill.skipped { color: var(--skip); background: var(--skip-bg); }
  .mono { font-family: var(--mono); font-size: 12.5px; word-break: break-word; }
  .reason { color: var(--muted); font-family: var(--mono); font-size: 12px; max-width: 440px; word-break: break-word; }
  .pager { display: flex; justify-content: space-between; align-items: center; margin-top: 12px; color: var(--muted); font-size: 13px; }
  .pager button {
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 5px 12px; cursor: pointer; font-size: 13px;
  }
  .pager button:disabled { opacity: 0.4; cursor: default; }
  .empty { text-align: center; padding: 28px; color: var(--muted); }
</style>
</head>
<body>
<nav class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <span>ZVisor Cases</span>
      <span class="brand-tag">AArch64 EL2</span>
    </div>
    <div class="topbar-right">
      <div class="nav-links" id="links-line"></div>
      <span class="nav-divider" aria-hidden="true"></span>
      <div class="lang-switch" role="group" aria-label="Language">
        <button id="lang-zh" type="button" data-lang="zh">中文</button>
        <button id="lang-en" type="button" data-lang="en">EN</button>
      </div>
    </div>
  </div>
</nav>
<div class="wrap">
  <header>
    <h1 id="page-title">ZVisor Cases · 每日回归看板</h1>
    <div class="meta" id="meta-line">加载中...</div>
  </header>

  <section class="kpis" id="kpis"></section>

  <section class="panel">
    <h2><span id="trend-title">近 30 日通过率趋势</span><span class="meta" id="trend-caption"></span></h2>
    <div class="trend-box" id="trend-box"></div>
  </section>

  <section class="panel">
    <h2><span id="suite-title">分域测试套汇总（点击行筛选明细）</span><span class="meta" id="suite-caption"></span></h2>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th id="th-s-suite">测试套</th>
            <th id="th-s-total" class="num">总数</th>
            <th id="th-s-passed" class="num">通过</th>
            <th id="th-s-failed" class="num">失败</th>
            <th id="th-s-error" class="num">编译错误</th>
            <th id="th-s-notrun" class="num">未运行</th>
            <th id="th-s-rate" class="num">通过率</th>
            <th id="th-s-dist">分布</th>
          </tr>
        </thead>
        <tbody id="suite-tbody"></tbody>
      </table>
    </div>
  </section>

  <section class="panel">
    <h2><span id="detail-title">用例明细</span><span class="meta" id="detail-count"></span></h2>
    <div class="controls">
      <input id="q" type="search" placeholder="搜索用例名、上游路径或错误原因..." />
      <select id="f-suite"><option value="">全部测试套</option></select>
      <select id="f-status">
        <option value="">全部状态</option>
        <option value="passed">passed</option>
        <option value="failed">failed</option>
        <option value="error">error</option>
        <option value="not run">not run</option>
      </select>
      <select id="f-plat">
        <option value="">全部平台</option>
        <option value="el2">el2 (1 vCPU)</option>
        <option value="smp_el2">smp_el2 (SMP)</option>
      </select>
    </div>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th id="th-d-status">状态</th>
            <th id="th-d-id">用例 ID</th>
            <th id="th-d-suite">测试套</th>
            <th id="th-d-plat">平台</th>
            <th id="th-d-sub" class="num">子项</th>
            <th id="th-d-dur" class="num">耗时(s)</th>
            <th id="th-d-reason">原因 / 备注</th>
          </tr>
        </thead>
        <tbody id="detail-tbody"></tbody>
      </table>
    </div>
    <div class="pager">
      <span id="page-info"></span>
      <div style="display:flex;gap:8px">
        <button id="prev-btn">上一页</button>
        <button id="next-btn">下一页</button>
      </div>
    </div>
  </section>
</div>

<script>
const PAGE_SIZE = 50;
const LANG_STORAGE_KEY = "zvisor_cases_lang";

const I18N = {
  zh: {
    htmlLang: "zh-CN",
    docTitle: "ZVisor Cases · 每日回归看板",
    pageTitle: "ZVisor Cases · 每日回归看板",
    loading: "加载中...",
    loadError: err => `加载数据失败: ${err}`,
    dateLabel: "日期",
    updatedLabel: "更新时间",
    ghLogs: "GitHub Actions 日志",
    kpiTotal: "配置总数",
    kpiTotalSub: n => `${n} 个测试套`,
    kpiPassed: "通过配置",
    kpiPassedSub: rate => `总通过率 ${rate}%`,
    kpiExecRate: "QEMU 运行通过率",
    kpiExecRateSub: (p, t) => `${p} / ${t} 运行项`,
    kpiFailed: "运行失败 / 超时",
    kpiFailedSub: "QEMU 运行阶段失败",
    kpiError: "编译错误",
    kpiErrorSub: "CMake / 编译失败",
    kpiSubtests: "单个子用例通过",
    kpiSubtestsSub: total => `共 ${total} 个 ZTest 子项`,
    trendTitle: "近 30 日通过率趋势",
    trendEmpty: "暂无历史记录",
    trendDays: n => `已记录 ${n} 天`,
    suiteTitle: "分域测试套汇总（点击行筛选明细）",
    thSuite: "测试套",
    thTotal: "总数",
    thPassed: "通过",
    thFailed: "失败",
    thError: "编译错误",
    thNotRun: "未运行",
    thRate: "通过率",
    thDist: "分布",
    detailTitle: "用例明细",
    searchPlaceholder: "搜索用例名、测试套或错误原因...",
    allSuites: "全部测试套",
    allStatuses: "全部状态",
    allPlatforms: "全部平台",
    thStatus: "状态",
    thCaseId: "用例 ID",
    thPlatform: "平台",
    thSubtests: "子项",
    thDuration: "耗时(s)",
    thReason: "原因 / 备注",
    matchedCount: (n, all) => `匹配 ${n} / ${all} 项`,
    pageInfo: (p, pages, total) => `第 ${p} / ${pages} 页（共 ${total} 项）`,
    prevPage: "上一页",
    nextPage: "下一页",
    emptyCases: "无匹配用例"
  },
  en: {
    htmlLang: "en",
    docTitle: "ZVisor Cases · Daily Regression Dashboard",
    pageTitle: "ZVisor Cases · Daily Regression Dashboard",
    loading: "Loading...",
    loadError: err => `Failed to load data: ${err}`,
    dateLabel: "Date",
    updatedLabel: "Updated",
    ghLogs: "GitHub Actions Logs",
    kpiTotal: "Total Configs",
    kpiTotalSub: n => `${n} test suites`,
    kpiPassed: "Passed",
    kpiPassedSub: rate => `Overall pass rate ${rate}%`,
    kpiExecRate: "QEMU Pass Rate",
    kpiExecRateSub: (p, t) => `${p} / ${t} executed`,
    kpiFailed: "Failed / Timeout",
    kpiFailedSub: "QEMU runtime failures",
    kpiError: "Build Errors",
    kpiErrorSub: "CMake / build failures",
    kpiSubtests: "Subtests Passed",
    kpiSubtestsSub: total => `${total} ZTest subtests total`,
    trendTitle: "30-Day Pass Rate Trend",
    trendEmpty: "No history recorded yet",
    trendDays: n => `${n} day${n === 1 ? "" : "s"} recorded`,
    suiteTitle: "Suite Breakdown (click a row to filter details)",
    thSuite: "Suite",
    thTotal: "Total",
    thPassed: "Passed",
    thFailed: "Failed",
    thError: "Build Error",
    thNotRun: "Not Run",
    thRate: "Pass Rate",
    thDist: "Distribution",
    detailTitle: "Test Case Details",
    searchPlaceholder: "Search test case ID, suite, or failure reason...",
    allSuites: "All Suites",
    allStatuses: "All Statuses",
    allPlatforms: "All Platforms",
    thStatus: "Status",
    thCaseId: "Test Case ID",
    thPlatform: "Platform",
    thSubtests: "Subtests",
    thDuration: "Duration (s)",
    thReason: "Reason / Notes",
    matchedCount: (n, all) => `Matched ${n} / ${all}`,
    pageInfo: (p, pages, total) => `Page ${p} / ${pages} (${total} items)`,
    prevPage: "Previous",
    nextPage: "Next",
    emptyCases: "No matching test cases"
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
  const nav = (navigator.language || "zh").toLowerCase();
  return nav.startsWith("zh") ? "zh" : "en";
}

let LANG = detectInitialLang();
let LATEST = null;
let HISTORY = [];
let FILTERED = [];
let PAGE = 1;

function t() {
  return I18N[LANG] || I18N.zh;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"
  }[c]));
}

function applyStaticLabels() {
  const s = t();
  document.documentElement.lang = s.htmlLang;
  document.title = s.docTitle;
  document.getElementById("page-title").textContent = s.pageTitle;
  document.getElementById("trend-title").textContent = s.trendTitle;
  document.getElementById("suite-title").textContent = s.suiteTitle;
  document.getElementById("th-s-suite").textContent = s.thSuite;
  document.getElementById("th-s-total").textContent = s.thTotal;
  document.getElementById("th-s-passed").textContent = s.thPassed;
  document.getElementById("th-s-failed").textContent = s.thFailed;
  document.getElementById("th-s-error").textContent = s.thError;
  document.getElementById("th-s-notrun").textContent = s.thNotRun;
  document.getElementById("th-s-rate").textContent = s.thRate;
  document.getElementById("th-s-dist").textContent = s.thDist;
  document.getElementById("detail-title").textContent = s.detailTitle;
  document.getElementById("q").placeholder = s.searchPlaceholder;
  document.getElementById("f-status").options[0].textContent = s.allStatuses;
  document.getElementById("f-plat").options[0].textContent = s.allPlatforms;
  const suiteOpt0 = document.getElementById("f-suite").options[0];
  if (suiteOpt0) suiteOpt0.textContent = s.allSuites;
  document.getElementById("th-d-status").textContent = s.thStatus;
  document.getElementById("th-d-id").textContent = s.thCaseId;
  document.getElementById("th-d-suite").textContent = s.thSuite;
  document.getElementById("th-d-plat").textContent = s.thPlatform;
  document.getElementById("th-d-sub").textContent = s.thSubtests;
  document.getElementById("th-d-dur").textContent = s.thDuration;
  document.getElementById("th-d-reason").textContent = s.thReason;
  document.getElementById("prev-btn").textContent = s.prevPage;
  document.getElementById("next-btn").textContent = s.nextPage;
  document.getElementById("lang-zh").classList.toggle("active", LANG === "zh");
  document.getElementById("lang-en").classList.toggle("active", LANG === "en");
  document.getElementById("lang-zh").setAttribute("aria-pressed", String(LANG === "zh"));
  document.getElementById("lang-en").setAttribute("aria-pressed", String(LANG === "en"));
}

function setLang(nextLang) {
  if (nextLang !== "zh" && nextLang !== "en") return;
  LANG = nextLang;
  try { localStorage.setItem(LANG_STORAGE_KEY, LANG); } catch (_) {}
  try {
    const url = new URL(window.location.href);
    url.searchParams.set("lang", LANG);
    window.history.replaceState(null, "", url.toString());
  } catch (_) {}
  applyStaticLabels();
  if (LATEST) {
    renderHeader(LATEST);
    renderKpis(LATEST);
    renderTrend(HISTORY);
    renderSuites(LATEST, true);
    renderTable();
  } else {
    document.getElementById("meta-line").textContent = t().loading;
  }
}

function renderHeader(d) {
  const s = t();
  const meta = document.getElementById("meta-line");
  const links = document.getElementById("links-line");
  const updatedVal = LANG === "en" ? (d.generated_at_utc || d.generated_at_cst) : (d.generated_at_cst || d.generated_at_utc);
  meta.innerHTML = [
    `${s.dateLabel}: <code>${esc(d.run_date)}</code>`,
    `${s.updatedLabel}: <code>${esc(updatedVal)}</code>`,
    `Zephyr (zvisor): <code>${esc((d.zephyr_sha || "unknown").slice(0, 11))}</code>`,
    `zvisor-cases: <code>${esc((d.repo_sha || "unknown").slice(0, 11))}</code>`
  ].join("");
  const items = [];
  if (d.run_url) items.push(`<a href="${esc(d.run_url)}" target="_blank" rel="noopener">${s.ghLogs}</a>`);
  items.push(`<a href="https://github.com/zevorn/zvisor-cases" target="_blank" rel="noopener">zevorn/zvisor-cases</a>`);
  items.push(`<a href="https://github.com/zevorn/zephyr/tree/zvisor" target="_blank" rel="noopener">zevorn/zephyr@zvisor</a>`);
  items.push(`<a href="data/latest.json" target="_blank" rel="noopener">latest.json</a>`);
  links.innerHTML = items.join("");
}

function renderKpis(d) {
  const l = t();
  const s = d.summary;
  const rate = s.total ? (100 * s.passed / s.total).toFixed(1) : "0.0";
  const execTotal = s.passed + s.failed;
  const execRate = execTotal ? (100 * s.passed / execTotal).toFixed(1) : "0.0";
  const cards = [
    { label: l.kpiTotal, val: s.total, sub: l.kpiTotalSub(Object.keys(d.by_suite).length), cls: "" },
    { label: l.kpiPassed, val: s.passed, sub: l.kpiPassedSub(rate), cls: "c-pass" },
    { label: l.kpiExecRate, val: `${execRate}%`, sub: l.kpiExecRateSub(s.passed, execTotal), cls: "c-pass" },
    { label: l.kpiFailed, val: s.failed, sub: l.kpiFailedSub, cls: "c-fail" },
    { label: l.kpiError, val: s.error, sub: l.kpiErrorSub, cls: "c-err" },
    { label: l.kpiSubtests, val: s.subtests_passed, sub: l.kpiSubtestsSub(s.subtests_total), cls: "" }
  ];
  document.getElementById("kpis").innerHTML = cards.map(c =>
    `<div class="kpi"><div class="label">${c.label}</div><div class="val ${c.cls}">${c.val}</div><div class="sub">${c.sub}</div></div>`
  ).join("");
}

function renderTrend(hist) {
  const l = t();
  const box = document.getElementById("trend-box");
  const cap = document.getElementById("trend-caption");
  const recent = hist.slice(-30);
  if (!recent.length) {
    cap.textContent = "";
    box.innerHTML = `<div class="empty">${l.trendEmpty}</div>`;
    return;
  }
  cap.textContent = l.trendDays(recent.length);
  const W = 900, H = 185, PL = 46, PR = 20, PT = 16, PB = 30;
  const innerW = W - PL - PR, innerH = H - PT - PB;
  const n = recent.length;
  const xAt = i => n === 1 ? PL + innerW / 2 : PL + (i / (n - 1)) * innerW;
  const yAt = r => PT + innerH * (1 - Math.max(0, Math.min(100, r)) / 100);

  let grid = "";
  for (const pct of [0, 25, 50, 75, 100]) {
    const y = yAt(pct);
    grid += `<line x1="${PL}" y1="${y}" x2="${W - PR}" y2="${y}" stroke="var(--border)" stroke-dasharray="3 3" />`;
    grid += `<text x="${PL - 8}" y="${y + 4}" text-anchor="end" fill="var(--muted)" font-size="11">${pct}%</text>`;
  }
  const pts = recent.map((item, i) => [xAt(i), yAt(item.pass_rate), item]);
  const poly = pts.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const area = n > 1
    ? `${PL},${PT + innerH} ${poly} ${pts[n - 1][0].toFixed(1)},${PT + innerH}`
    : "";
  const dots = pts.map(([x, y, item], i) => {
    const showLabel = n <= 12 || i === 0 || i === n - 1 || i % Math.ceil(n / 8) === 0;
    const lbl = showLabel
      ? `<text x="${x.toFixed(1)}" y="${H - 8}" text-anchor="middle" fill="var(--muted)" font-size="10">${esc(item.date.slice(5))}</text>`
      : "";
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4" fill="var(--pass)">
      <title>${esc(item.date)}: ${item.passed}/${item.total} (${item.pass_rate.toFixed(1)}%) | zephyr ${(item.zephyr_sha || "").slice(0,8)}</title>
    </circle>${lbl}`;
  }).join("");

  box.innerHTML = `<svg class="trend-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    ${grid}
    ${area ? `<polygon points="${area}" fill="var(--pass-bg)" />` : ""}
    ${n > 1 ? `<polyline fill="none" stroke="var(--pass)" stroke-width="2.5" points="${poly}" />` : ""}
    ${dots}
  </svg>`;
}

function renderSuites(d, preserveSelection = false) {
  const suites = Object.entries(d.by_suite).sort((a, b) => a[0].localeCompare(b[0]));
  const tbody = document.getElementById("suite-tbody");
  const sel = document.getElementById("f-suite");
  const prevSuite = preserveSelection ? sel.value : "";
  sel.innerHTML = `<option value="">${esc(t().allSuites)}</option>` + suites.map(([k]) => `<option value="${esc(k)}">${esc(k)}</option>`).join("");
  if (preserveSelection && prevSuite) sel.value = prevSuite;

  tbody.innerHTML = suites.map(([name, s]) => {
    const rate = s.total ? (100 * s.passed / s.total).toFixed(1) : "0.0";
    const wp = s.total ? (100 * s.passed / s.total) : 0;
    const wf = s.total ? (100 * s.failed / s.total) : 0;
    const we = s.total ? (100 * s.error / s.total) : 0;
    return `<tr class="clickable" data-suite="${esc(name)}">
      <td class="mono"><strong>${esc(name)}</strong></td>
      <td class="num">${s.total}</td>
      <td class="num c-pass">${s.passed}</td>
      <td class="num c-fail">${s.failed}</td>
      <td class="num c-err">${s.error}</td>
      <td class="num c-skip">${s.not_run}</td>
      <td class="num">${rate}%</td>
      <td><div class="bar"><div class="bar-p" style="width:${wp}%"></div><div class="bar-f" style="width:${wf}%"></div><div class="bar-e" style="width:${we}%"></div></div></td>
    </tr>`;
  }).join("");

  tbody.querySelectorAll("tr").forEach(tr => {
    tr.addEventListener("click", () => {
      const s = tr.getAttribute("data-suite");
      sel.value = sel.value === s ? "" : s;
      applyFilters();
    });
  });
}

function applyFilters() {
  const q = document.getElementById("q").value.trim().toLowerCase();
  const fs = document.getElementById("f-suite").value;
  const fst = document.getElementById("f-status").value;
  const fp = document.getElementById("f-plat").value;

  FILTERED = LATEST.cases.filter(c => {
    if (fs && c.suite !== fs) return false;
    if (fst && c.status !== fst) return false;
    if (fp && c.platform !== fp) return false;
    if (q) {
      const hay = `${c.name} ${c.suite} ${c.reason || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  PAGE = 1;
  renderTable();
}

function renderTable() {
  const l = t();
  const tbody = document.getElementById("detail-tbody");
  const total = FILTERED.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  PAGE = Math.min(Math.max(1, PAGE), pages);
  const start = (PAGE - 1) * PAGE_SIZE;
  const slice = FILTERED.slice(start, start + PAGE_SIZE);

  document.getElementById("detail-count").textContent = l.matchedCount(total, LATEST.cases.length);
  document.getElementById("page-info").textContent = l.pageInfo(PAGE, pages, total);
  document.getElementById("prev-btn").disabled = PAGE <= 1;
  document.getElementById("next-btn").disabled = PAGE >= pages;

  if (!slice.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty">${l.emptyCases}</td></tr>`;
    return;
  }
  tbody.innerHTML = slice.map(c => {
    const pcls = c.status.replace(/\s+/g, "_");
    const sub = c.subtests_total ? `${c.subtests_passed}/${c.subtests_total}` : "-";
    const dur = c.execution_time ? Number(c.execution_time).toFixed(2) : "-";
    return `<tr>
      <td><span class="pill ${esc(pcls)}">${esc(c.status)}</span></td>
      <td class="mono">${esc(c.name)}</td>
      <td class="mono">${esc(c.suite)}</td>
      <td class="mono">${esc(c.platform)}</td>
      <td class="num">${sub}</td>
      <td class="num">${dur}</td>
      <td class="reason">${esc(c.reason || "")}</td>
    </tr>`;
  }).join("");
}

async function init() {
  applyStaticLabels();
  document.getElementById("meta-line").textContent = t().loading;
  document.getElementById("lang-zh").addEventListener("click", () => setLang("zh"));
  document.getElementById("lang-en").addEventListener("click", () => setLang("en"));

  const [latestRes, histRes] = await Promise.all([
    fetch("data/latest.json"),
    fetch("data/history.json").catch(() => null)
  ]);
  LATEST = await latestRes.json();
  HISTORY = histRes && histRes.ok ? await histRes.json() : [];

  renderHeader(LATEST);
  renderKpis(LATEST);
  renderTrend(HISTORY);
  renderSuites(LATEST);

  ["q", "f-suite", "f-status", "f-plat"].forEach(id => {
    document.getElementById(id).addEventListener("input", applyFilters);
    document.getElementById(id).addEventListener("change", applyFilters);
  });
  document.getElementById("prev-btn").addEventListener("click", () => { PAGE--; renderTable(); });
  document.getElementById("next-btn").addEventListener("click", () => { PAGE++; renderTable(); });

  applyFilters();
}

init().catch(err => {
  document.getElementById("meta-line").textContent = t().loadError(err);
});
</script>
</body>
</html>
"""


def load_twister_cases(json_paths: list[Path]) -> list[dict]:
    dedup: dict[tuple[str, str], dict] = {}
    for jp in json_paths:
        if not jp.is_file():
            continue
        data = json.loads(jp.read_text(encoding="utf-8"))
        for ts in data.get("testsuites", []):
            status = ts.get("status", "")
            if status == "filtered":
                continue
            suite = Path(ts.get("path", "")).name
            plat = ts.get("platform", "").split("/")[-1]
            name = ts.get("name", "")
            tcs = ts.get("testcases", []) or []
            sub_pass = sum(1 for t in tcs if t.get("status") == "passed")
            sub_tot = sum(1 for t in tcs if t.get("status") in ("passed", "failed", "error"))
            dedup[(name, plat)] = {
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
    return sorted(dedup.values(), key=lambda x: (x["suite"], x["status"] != "failed", x["status"] != "error", x["name"]))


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
    args = parser.parse_args()

    if args.reuse_latest is not None:
        latest = json.loads(args.reuse_latest.read_text(encoding="utf-8"))
        history: list[dict] = []
        if args.history_in and args.history_in.is_file():
            loaded = json.loads(args.history_in.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        data_dir = args.out_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "latest.json").write_text(json.dumps(latest, indent=2), encoding="utf-8")
        (data_dir / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
        (args.out_dir / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
        (args.out_dir / ".nojekyll").write_text("", encoding="utf-8")
        s = latest.get("summary", {})
        print(
            f"Rebuilt static Pages UI in {args.out_dir} reusing {args.reuse_latest}: "
            f"{s.get('passed', 0)}/{s.get('total', 0)} passed ({s.get('pass_rate', 0)}%), "
            f"history entries={len(history)}"
        )
        return

    if not args.twister_jsons:
        parser.error("Either --twister-jsons or --reuse-latest is required")

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_cst = now_utc + datetime.timedelta(hours=8)
    run_date = args.run_date or now_cst.strftime("%Y-%m-%d")

    cases = load_twister_cases(args.twister_jsons)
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

    latest = {
        "run_date": run_date,
        "generated_at_utc": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "generated_at_cst": now_cst.strftime("%Y-%m-%d %H:%M UTC+8"),
        "zephyr_sha": args.zephyr_sha,
        "repo_sha": args.repo_sha,
        "run_url": args.run_url,
        "summary": summary,
        "by_suite": by_suite,
        "cases": cases,
    }

    history: list[dict] = []
    if args.history_in and args.history_in.is_file():
        try:
            loaded = json.loads(args.history_in.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        except Exception:
            history = []

    hist_entry = {
        "date": run_date,
        "zephyr_sha": args.zephyr_sha,
        "repo_sha": args.repo_sha,
        "total": summary["total"],
        "passed": summary["passed"],
        "failed": summary["failed"],
        "error": summary["error"],
        "not_run": summary["not_run"],
        "pass_rate": summary["pass_rate"],
        "run_url": args.run_url,
    }
    history = [h for h in history if h.get("date") != run_date]
    history.append(hist_entry)
    history = sorted(history, key=lambda h: h.get("date", ""))[-90:]

    data_dir = args.out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "latest.json").write_text(json.dumps(latest, indent=2), encoding="utf-8")
    (data_dir / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
    (args.out_dir / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    (args.out_dir / ".nojekyll").write_text("", encoding="utf-8")

    print(
        f"Built static Pages site in {args.out_dir}: "
        f"{summary['passed']}/{summary['total']} passed ({summary['pass_rate']}%), "
        f"history entries={len(history)}"
    )


if __name__ == "__main__":
    main()
