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
  .wrap { max-width: 1280px; margin: 0 auto; padding: 24px 20px 64px; }
  header {
    display: flex; flex-wrap: wrap; justify-content: space-between;
    align-items: flex-end; gap: 16px; margin-bottom: 24px;
    padding-bottom: 16px; border-bottom: 1px solid var(--border);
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
  .panel h2 { margin: 0 0 14px; font-size: 16px; font-weight: 600; display: flex; justify-content: space-between; align-items: center; }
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
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 7px 10px; font-size: 13px; font-family: inherit;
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
<div class="wrap">
  <header>
    <div>
      <h1>ZVisor Cases · 每日回归看板</h1>
      <div class="meta" id="meta-line">加载中...</div>
    </div>
    <div class="meta" id="links-line"></div>
  </header>

  <section class="kpis" id="kpis"></section>

  <section class="panel">
    <h2><span>近 30 日通过率趋势</span><span class="meta" id="trend-caption"></span></h2>
    <div class="trend-box" id="trend-box"></div>
  </section>

  <section class="panel">
    <h2><span>分域测试套汇总（点击行筛选明细）</span><span class="meta" id="suite-caption"></span></h2>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th>测试套</th>
            <th class="num">总数</th>
            <th class="num">通过</th>
            <th class="num">失败</th>
            <th class="num">编译错误</th>
            <th class="num">未运行</th>
            <th class="num">通过率</th>
            <th>分布</th>
          </tr>
        </thead>
        <tbody id="suite-tbody"></tbody>
      </table>
    </div>
  </section>

  <section class="panel">
    <h2><span>用例明细</span><span class="meta" id="detail-count"></span></h2>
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
            <th>状态</th>
            <th>用例 ID</th>
            <th>测试套</th>
            <th>平台</th>
            <th class="num">子项</th>
            <th class="num">耗时(s)</th>
            <th>原因 / 备注</th>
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
let LATEST = null;
let HISTORY = [];
let FILTERED = [];
let PAGE = 1;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"
  }[c]));
}

function renderHeader(d) {
  const meta = document.getElementById("meta-line");
  const links = document.getElementById("links-line");
  meta.innerHTML = [
    `日期: <code>${esc(d.run_date)}</code>`,
    `更新时间: <code>${esc(d.generated_at_cst)}</code>`,
    `Zephyr (zvisor): <code>${esc((d.zephyr_sha || "unknown").slice(0, 11))}</code>`,
    `zvisor-cases: <code>${esc((d.repo_sha || "unknown").slice(0, 11))}</code>`
  ].join("");
  const items = [];
  if (d.run_url) items.push(`<a href="${esc(d.run_url)}" target="_blank" rel="noopener">GitHub Actions 日志</a>`);
  items.push(`<a href="https://github.com/zevorn/zvisor-cases" target="_blank" rel="noopener">zevorn/zvisor-cases</a>`);
  items.push(`<a href="https://github.com/zevorn/zephyr/tree/zvisor" target="_blank" rel="noopener">zevorn/zephyr@zvisor</a>`);
  items.push(`<a href="data/latest.json" target="_blank" rel="noopener">latest.json</a>`);
  links.innerHTML = items.join("");
}

function renderKpis(d) {
  const s = d.summary;
  const rate = s.total ? (100 * s.passed / s.total).toFixed(1) : "0.0";
  const execTotal = s.passed + s.failed;
  const execRate = execTotal ? (100 * s.passed / execTotal).toFixed(1) : "0.0";
  const cards = [
    { label: "配置总数", val: s.total, sub: `${Object.keys(d.by_suite).length} 个测试套`, cls: "" },
    { label: "通过配置", val: s.passed, sub: `总通过率 ${rate}%`, cls: "c-pass" },
    { label: "QEMU 运行通过率", val: `${execRate}%`, sub: `${s.passed} / ${execTotal} 运行项`, cls: "c-pass" },
    { label: "运行失败 / 超时", val: s.failed, sub: "QEMU 运行阶段失败", cls: "c-fail" },
    { label: "编译错误", val: s.error, sub: "CMake / 编译失败", cls: "c-err" },
    { label: "单个子用例通过", val: s.subtests_passed, sub: `共 ${s.subtests_total} 个 ZTest 子项`, cls: "" }
  ];
  document.getElementById("kpis").innerHTML = cards.map(c =>
    `<div class="kpi"><div class="label">${c.label}</div><div class="val ${c.cls}">${c.val}</div><div class="sub">${c.sub}</div></div>`
  ).join("");
}

function renderTrend(hist) {
  const box = document.getElementById("trend-box");
  const cap = document.getElementById("trend-caption");
  const recent = hist.slice(-30);
  if (!recent.length) {
    box.innerHTML = `<div class="empty">暂无历史记录</div>`;
    return;
  }
  cap.textContent = `已记录 ${recent.length} 天`;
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

function renderSuites(d) {
  const suites = Object.entries(d.by_suite).sort((a, b) => a[0].localeCompare(b[0]));
  const tbody = document.getElementById("suite-tbody");
  const sel = document.getElementById("f-suite");
  sel.innerHTML = `<option value="">全部测试套</option>` + suites.map(([k]) => `<option value="${esc(k)}">${esc(k)}</option>`).join("");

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
  const tbody = document.getElementById("detail-tbody");
  const total = FILTERED.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  PAGE = Math.min(Math.max(1, PAGE), pages);
  const start = (PAGE - 1) * PAGE_SIZE;
  const slice = FILTERED.slice(start, start + PAGE_SIZE);

  document.getElementById("detail-count").textContent = `匹配 ${total} / ${LATEST.cases.length} 项`;
  document.getElementById("page-info").textContent = `第 ${PAGE} / ${pages} 页（共 ${total} 项）`;
  document.getElementById("prev-btn").disabled = PAGE <= 1;
  document.getElementById("next-btn").disabled = PAGE >= pages;

  if (!slice.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty">无匹配用例</td></tr>`;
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
  document.getElementById("meta-line").textContent = "加载数据失败: " + err;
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
    parser.add_argument("--twister-jsons", nargs="+", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--history-in", type=Path, default=None)
    parser.add_argument("--zephyr-sha", default="unknown")
    parser.add_argument("--repo-sha", default="unknown")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--run-date", default="")
    args = parser.parse_args()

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
