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

try:
    from extract_benchmarks import (
        extract_benchmarks,
        is_benchmark_case,
        load_optional_json,
        update_benchmarks_history,
    )
except ImportError:
    from scripts.extract_benchmarks import (
        extract_benchmarks,
        is_benchmark_case,
        load_optional_json,
        update_benchmarks_history,
    )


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
  .title-left {
    display: flex;
    align-items: center;
    gap: 14px;
    flex-wrap: wrap;
  }
  .nav-tabs {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .nav-tabs a {
    padding: 3px 10px;
    border: 1px solid var(--border);
    border-radius: 3px;
    font-size: 12px;
    color: var(--text-muted);
    background: transparent;
    text-decoration: none;
  }
  .nav-tabs a:hover {
    background: var(--hover);
    color: var(--text);
    text-decoration: none;
  }
  .nav-tabs a.active {
    background: var(--selected);
    color: var(--text);
    font-weight: 700;
    border-color: var(--text-dim);
  }
  .hbar-list {
    display: flex;
    flex-direction: column;
  }
  .hbar-row {
    display: grid;
    grid-template-columns: 185px minmax(180px, 1fr) 92px 92px 74px 76px;
    align-items: center;
    gap: 10px;
    padding: 7px 10px;
    border-bottom: 1px solid var(--border-light);
    font-size: 12px;
  }
  .hbar-row:last-child { border-bottom: none; }
  .hbar-row[data-name] { cursor: pointer; }
  .hbar-row[data-name]:hover { background: var(--hover); }
  .hbar-head {
    font-size: 11px;
    font-weight: 600;
    color: var(--text-muted);
    background: var(--card-bg);
    border-bottom: 1px solid var(--border);
  }
  .hbar-name {
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .hbar-tracks {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .hbar-ref {
    position: absolute;
    left: 55%;
    top: -3px;
    bottom: -3px;
    width: 0;
    border-left: 1px dashed var(--text-dim);
    opacity: 0.45;
    pointer-events: none;
    z-index: 1;
  }
  .hbar-track {
    width: 100%;
    height: 7px;
    background: transparent;
    border-radius: 2px;
    overflow: hidden;
  }
  .hbar-fill-today,
  .hbar-fill-better,
  .hbar-fill-warn,
  .hbar-fill-regress {
    height: 100%;
    border-radius: 2px;
  }
  .hbar-fill-today { background: var(--link); }
  .hbar-fill-better { background: var(--status-passed); }
  .hbar-fill-warn { background: var(--status-error); }
  .hbar-fill-regress { background: var(--status-failed); }
  .hbar-fill-yest {
    height: 100%;
    background: var(--text-dim);
    border-radius: 2px;
  }
  .hbar-legend {
    display: inline-flex;
    align-items: center;
    gap: 12px;
    font-size: 12px;
    font-weight: 400;
    color: var(--text-muted);
  }
  .hbar-dot {
    display: inline-block;
    width: 10px;
    height: 7px;
    border-radius: 2px;
    margin-right: 4px;
    vertical-align: middle;
  }
  .delta-ok, .delta-pass { color: var(--status-passed); font-weight: 600; }
  .delta-warn { color: var(--status-error); font-weight: 600; }
  .delta-regress, .delta-fail { color: var(--status-failed); font-weight: 700; }
  .delta-info, .delta-unpaired { color: var(--text-muted); }
  .hv-delta {
    font-size: 11px;
    margin-left: 4px;
    white-space: nowrap;
  }
  .hv-summary-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 16px;
    margin-bottom: 8px;
    padding: 6px 10px;
    border: 1px solid var(--border);
    border-radius: 4px;
    background: var(--bg-subtle);
    font-size: 12px;
    color: var(--text-muted);
  }
  .hv-summary-item strong { color: var(--text); }
  .matrix-head-right {
    display: inline-flex;
    align-items: center;
    gap: 10px;
  }
  .matrix-view-toggle {
    display: inline-flex;
    border: 1px solid var(--border);
    border-radius: 4px;
    overflow: hidden;
  }
  .matrix-view-btn {
    border: none;
    background: transparent;
    color: var(--text-muted);
    padding: 2px 9px;
    font-size: 11px;
    cursor: pointer;
    font-family: inherit;
  }
  .matrix-view-btn.active {
    background: var(--selected);
    color: var(--text);
    font-weight: 600;
  }
  .matrix-legend {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    margin-bottom: 10px;
    font-size: 11.5px;
    color: var(--text-muted);
  }
  .matrix-legend-item {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .matrix-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    display: inline-block;
  }
  .matrix-bar-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 10px;
  }
  .matrix-card {
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--bg-subtle);
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }
  .matrix-card[data-name] { cursor: pointer; }
  .matrix-card[data-name]:hover { border-color: var(--text-muted); }
  .matrix-card-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
  }
  .matrix-card-title {
    font-size: 12.5px;
    font-weight: 600;
    color: var(--text);
  }
  .matrix-card-unit {
    font-size: 11px;
    color: var(--text-muted);
    margin-left: 5px;
    font-weight: 400;
    display: inline-block;
    white-space: nowrap;
  }
  .matrix-card-badges {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 4px;
    justify-content: flex-end;
    font-size: 11px;
  }
  .matrix-badge {
    padding: 1px 5px;
    border-radius: 3px;
    background: var(--bar-bg);
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .mbar-rows {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .mbar-row {
    display: grid;
    grid-template-columns: 62px 1fr 92px;
    align-items: center;
    gap: 8px;
    font-size: 11px;
  }
  .mbar-lbl {
    color: var(--text-muted);
    white-space: nowrap;
  }
  .mbar-track {
    height: 8px;
    border-radius: 4px;
    background: var(--bar-bg);
    overflow: hidden;
  }
  .mbar-fill {
    height: 100%;
    border-radius: 4px;
  }
  .mbar-el1 { background: #64748b; }
  .mbar-el2 { background: #818cf8; }
  .mbar-zvisor { background: #3b82f6; }
  .mbar-bao { background: #10b981; }
  .mbar-xen { background: #f59e0b; }
  .mbar-val {
    text-align: right;
    font-variant-numeric: tabular-nums;
    color: var(--text);
    white-space: nowrap;
  }
  .ref-footnote {
    margin-top: 8px;
    font-size: 11.5px;
    color: var(--text-muted);
    line-height: 1.5;
  }
  .ref-footnote code {
    font-size: 11px;
    background: var(--code-bg);
    padding: 0 4px;
    border-radius: 2px;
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
    max-width: 340px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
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
  .el2-banner {
    background: var(--card-bg);
    border: 1px solid var(--border);
    border-left: 3px solid #818cf8;
    border-radius: 4px;
    padding: 10px 12px;
    margin-bottom: 14px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 8px 14px;
    font-size: 12px;
  }
  .el2-banner-text {
    color: var(--text);
    line-height: 1.5;
  }
  .el2-banner-text strong { color: var(--text); }
  .el2-banner-tags {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .el2-tag {
    background: var(--code-bg);
    border: 1px solid var(--border-light);
    border-radius: 3px;
    padding: 2px 6px;
    font-size: 11px;
    color: var(--text-muted);
    white-space: nowrap;
  }
  .el2-note {
    margin-top: 8px;
    padding: 7px 10px;
    background: var(--code-bg);
    border: 1px solid var(--border-light);
    border-radius: 4px;
    font-size: 11.5px;
    color: var(--text-muted);
    line-height: 1.5;
  }
  .el2-note code {
    font-size: 11px;
    background: var(--card-bg);
    padding: 0 4px;
    border-radius: 2px;
  }
  .el2-toggle-lbl {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11.5px;
    font-weight: 400;
    color: var(--text-muted);
    cursor: pointer;
    user-select: none;
  }
  .bench-crosslink {
    margin-bottom: 12px;
    padding: 7px 11px;
    background: var(--card-bg);
    border: 1px solid var(--border-light);
    border-radius: 4px;
    font-size: 12px;
    color: var(--text-muted);
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 6px 12px;
  }
  .bench-crosslink a {
    font-weight: 600;
    white-space: nowrap;
  }
  @media (max-width: 700px) {
    .title-links { display: none; }
    .kbd-hint { display: none; }
  }
</style>
</head>
<body>
  <div class="title-bar">
    <div class="title-left">
      <h1 id="site-title">ZVisor Cases</h1>
      <nav class="nav-tabs" aria-label="View">
        <a id="tab-tests" href="#/">Tests</a>
        <a id="tab-el2" href="#/el2">ARM64 EL2</a>
        <a id="tab-bench" href="#/benchmarks">Benchmarks</a>
      </nav>
    </div>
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
    kbdBack: "back",
    tabTests: "Tests",
    tabEl2: "ARM64 EL2",
    tabBench: "Benchmarks",
    linkBenchJson: "Bench JSON",
    benchCrosslinkText: "This page tracks ZVisor virtualization overhead (Guest EL1 vs Bare EL1/EL2 & Bao). For standalone ARM64 EL2 kernel results with ZVisor disabled:",
    benchCrosslinkCta: "View Decoupled ARM64 EL2 Dashboard →",
    el2BannerTitle: "Standalone ARM64 non-VHE EL2 Scope (Decoupled from ZVisor)",
    el2BannerDesc: "All functional checks and performance metrics on this page run pure Zephyr at EL2 with virtualization disabled (no Stage-2, vGIC, vCPU, or VMExit). EL2/EL1 Δ% compares Bare EL2 directly against Bare EL1; positive Δ% means EL2 is slower, negative means faster.",
    el2KpiFunc: "EL2 Functional",
    el2KpiBenchCases: "EL2 Bench Cases",
    el2KpiMedian: "EL2/EL1 Median Δ%",
    el2KpiWithin2: "EL2 Within <=2%",
    el2KpiCoreMark: "CoreMark (EL2)",
    el2KpiZeroReg: "Upstream EL1 Zero-Reg",
    el2FuncTitle: "Standalone EL2 Functional Tests (arm64_el2)",
    el2FuncPlatTitle: "By Platform",
    el2HostRegTitle: "Upstream EL1 Zero-Regression Baseline (host_regression)",
    el2HostRegShowZvisor: "Compare ZVisor Host EL2 (ZVISOR=y)",
    el2HostRegEmpty: "No host_regression baseline data available.",
    el2HostRegThMetric: "Kernel Path",
    el2HostRegThVanilla: "Vanilla EL1",
    el2HostRegThOffEl1: "Patchset EL1 (ZVisor=n)",
    el2HostRegThOffEl2: "Standalone EL2 (ZVisor=n)",
    el2HostRegThHostEl2: "ZVisor Host EL2 (ZVisor=y)",
    el2PerfTitle: "Standalone EL2 vs Native EL1 Benchmarks (CONFIG_ZVISOR=n)",
    el2BenchCasesTitle: "Bare-Metal EL2 / EL1 Benchmark Cases",
    el2ScopeKey: "Key EL2 Metrics",
    el2ScopeAll: "All EL2 vs EL1",
    el2ScopeOk: "Within <=2%",
    el2ScopeWarn: "Slower (2%-5%)",
    el2ScopeSlow: "Slower (>5%)",
    el2ScopeFaster: "EL2 Faster (<-2%)",
    el2RuntimeMissingNote: "Note: Current CI data contains upstream Zephyr arm64_el2 suites. The 5 extended standalone runtime profiles (zvisor_cases.arm64.el2_runtime, .split_eoi, .fpu_sharing, .smp, .fpu_sharing_smp) on branch feat/arm64-el2-coverage will appear here automatically once merged.",
    el2TimerQuantNote: "Note: RK3588 generic counter ticks at 24 MHz (41.67 ns resolution); sub-tick ISR latency (e.g. irq.vtimer_isr_latency EL2 p50 = 0 ns, mean = 35.4 ns) reflects timer quantization rather than zero hardware latency.",
    benchEmpty: "No structured benchmark metrics extracted yet.",
    benchPlatSilicon: "Silicon (Ground Truth)",
    benchPlatQemu: "QEMU TCG (CI Regression)",
    benchQemuNote: "QEMU TCG software emulation amplifies VMExit and Stage-2 latency (e.g. 10x-20x). Use this view for functional regression & commit trend tracking; switch to ROCK 5B+ silicon for real hardware performance.",
    benchSiliconNote: "Measured on physical RK3588 silicon (Radxa ROCK 5B+). Overhead Δ% compares ZVisor Guest against native Bare EL1 (or Bare EL2 fallback); positive Δ% means slower/higher cost.",
    benchKpiMetrics: "Metrics (Paired)",
    benchKpiMedOh: "Median Overhead",
    benchKpiRtosOh: "RTOS Median Δ%",
    benchKpiCoreMark: "CoreMark 1.0",
    benchKpiVmexit: "HVC VMExit p50",
    benchKpiVtimer: "vTimer E2E p99",
    benchKpiIvshmem: "ivshmem 16K BW",
    benchKpiBoot: "VM Cold Boot",
    benchKpiRegress: "Regressions (>5%)",
    benchKpiOk: "Within <=2%",
    benchTrendTitle: "Benchmark History Trend",
    benchTableTitle: "Bare vs ZVisor Performance Matrix",
    benchSearchPlaceholder: "Search metric, suite, or description...",
    benchPairedOnly: "Paired only",
    benchThMetric: "Metric",
    benchThSuite: "Suite",
    benchThUnit: "Unit",
    benchThEl1: "Bare EL1",
    benchThEl2: "Bare EL2",
    benchThZvisor: "ZVisor Guest",
    benchThBao: "Bao Ref",
    benchThXen: "Xen Ref",
    benchThDelta: "Overhead Δ%",
    benchThHostDelta: "EL2/EL1 Δ%",
    benchThBuild: "Build",
    benchThStatus: "Status",
    benchMatrixTitle: "Bare vs ZVisor & Hypervisor Reference Matrix",
    benchHvSummary: (lbl, faster, tied, slower) =>
      `ZVisor vs ${lbl}: ${faster} faster · ${tied} tied · ${slower} slower`,
    benchRefExcluded: "Excluded",
    catAll: "All",
    catCpu: "CPU & FP",
    catRtos: "RTOS & Kernel",
    catVmexit: "VMExit & IRQ",
    catMem: "Memory & I/O",
    catMulti: "Multi-VM & SMP",
    catLife: "Lifecycle & Size",
    catCrypto: "Crypto"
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
    kbdBack: "返回",
    tabTests: "测试总览",
    tabEl2: "ARM64 EL2 专项",
    tabBench: "性能看板",
    linkBenchJson: "性能 JSON",
    benchCrosslinkText: "本页展示 ZVisor 虚拟化开销（Guest EL1 对比原生 EL1/EL2 及 Bao）。查看与 ZVisor 彻底解耦的纯 ARM64 EL2 内核结果：",
    benchCrosslinkCta: "前往 ARM64 EL2 解耦专项看板 →",
    el2BannerTitle: "独立 ARM64 non-VHE EL2 专项看板（与 ZVisor 彻底解耦）",
    el2BannerDesc: "本页全部功能测试与性能指标均在关闭 ZVisor（无 Stage-2、无 vGIC、无 vCPU、无 VMExit）的纯 EL2 内核下测得。EL2/EL1 Δ% 仅对比 Bare EL2 与 Bare EL1：正值表示 EL2 偏慢，负值表示 EL2 更快。",
    el2KpiFunc: "EL2 功能通过",
    el2KpiBenchCases: "EL2 性能用例",
    el2KpiMedian: "EL2/EL1 中位数 Δ%",
    el2KpiWithin2: "EL2 达标 (<=2%)",
    el2KpiCoreMark: "CoreMark (EL2)",
    el2KpiZeroReg: "上游 EL1 零回归",
    el2FuncTitle: "独立 EL2 功能性测试（arm64_el2）",
    el2FuncPlatTitle: "按平台汇总",
    el2HostRegTitle: "上游 EL1 零回归对照（host_regression）",
    el2HostRegShowZvisor: "附加显示 ZVisor Host EL2 对照（ZVISOR=y）",
    el2HostRegEmpty: "暂无 host_regression 零回归基线数据。",
    el2HostRegThMetric: "内核关键路径",
    el2HostRegThVanilla: "上游 Vanilla EL1",
    el2HostRegThOffEl1: "补丁集 EL1 (ZVisor=n)",
    el2HostRegThOffEl2: "独立 EL2 (ZVisor=n)",
    el2HostRegThHostEl2: "ZVisor Host EL2 (ZVisor=y)",
    el2PerfTitle: "独立 EL2 vs 原生 EL1 全量性能对照（CONFIG_ZVISOR=n）",
    el2BenchCasesTitle: "裸机 EL2 / EL1 性能用例明细",
    el2ScopeKey: "核心 EL2 指标",
    el2ScopeAll: "全部 EL2 vs EL1",
    el2ScopeOk: "达标 (<=2%)",
    el2ScopeWarn: "轻微偏慢 (2%–5%)",
    el2ScopeSlow: "偏慢 (>5%)",
    el2ScopeFaster: "EL2 更快 (<-2%)",
    el2RuntimeMissingNote: "提示：当前 CI 汇总包含上游 Zephyr arm64_el2 套件；本地分支 feat/arm64-el2-coverage 新增的 5 组独立运行时套件（zvisor_cases.arm64.el2_runtime、.split_eoi、.fpu_sharing、.smp、.fpu_sharing_smp）合入 CI 后将自动在此展示。",
    el2TimerQuantNote: "注：RK3588 通用计时器频率为 24 MHz（单步 41.67 ns），小于 1 tick 的 ISR 延迟（如 irq.vtimer_isr_latency 的 EL2 中位 0 ns、均值 35.4 ns）属于计时分辨率量化现象。",
    benchEmpty: "暂无提取的性能基准指标。",
    benchPlatSilicon: "真机实测 (真实性能)",
    benchPlatQemu: "QEMU TCG (CI 回归)",
    benchQemuNote: "QEMU TCG 软件仿真会显著放大 VMExit 与 Stage-2 访存延迟（通常 10x–20x），本视图用于每日功能回归与提交趋势监控；真实硬件性能请切换至 ROCK 5B+ 真机视图。",
    benchSiliconNote: "基于物理 RK3588（Radxa ROCK 5B+）真机实测。开销 Δ% 表示 ZVisor Guest 相对原生 Bare EL1（缺省回退 Bare EL2）的差异；正值表示更慢/开销更高，负值表示更快。",
    benchKpiMetrics: "指标数 (已配对)",
    benchKpiMedOh: "综合开销中位数",
    benchKpiRtosOh: "RTOS 调度中位数",
    benchKpiCoreMark: "CoreMark 1.0",
    benchKpiVmexit: "HVC VMExit p50",
    benchKpiVtimer: "vTimer 端到端 p99",
    benchKpiIvshmem: "ivshmem 16K 带宽",
    benchKpiBoot: "VM 冷启动耗时",
    benchKpiRegress: "退化项 (>5%)",
    benchKpiOk: "达标项 (<=2%)",
    benchTrendTitle: "历史性能趋势",
    benchTableTitle: "Bare vs ZVisor 性能对比矩阵",
    benchSearchPlaceholder: "搜索指标名、套件或说明...",
    benchPairedOnly: "仅看已配对项",
    benchThMetric: "指标",
    benchThSuite: "套件",
    benchThUnit: "单位",
    benchThEl1: "Bare EL1",
    benchThEl2: "Bare EL2",
    benchThZvisor: "ZVisor Guest",
    benchThBao: "Bao 参考",
    benchThXen: "Xen 参考",
    benchThDelta: "虚拟化开销 Δ%",
    benchThHostDelta: "EL2/EL1 Δ%",
    benchThBuild: "编译版本",
    benchThStatus: "状态",
    benchMatrixTitle: "Bare / ZVisor 与其他 Hypervisor 性能对比矩阵",
    benchHvSummary: (lbl, faster, tied, slower) =>
      `ZVisor 对比 ${lbl}：${faster} 项更快 · ${tied} 项持平 · ${slower} 项较慢`,
    benchRefExcluded: "未纳入",
    catAll: "全部",
    catCpu: "CPU 与浮点",
    catRtos: "RTOS 与内核",
    catVmexit: "VMExit 与中断",
    catMem: "内存与 I/O",
    catMulti: "多核与多 VM",
    catLife: "生命周期与体积",
    catCrypto: "加解密"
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
  bench: null,
  benchHistory: [],
  q: "",
  suite: "",
  status: "",
  platform: "",
  benchPlat: "",
  benchCat: "",
  benchSuiteGroup: "",
  benchQ: "",
  benchScope: "key",
  benchMatrixView: "bars",
  benchTrendKey: "median_overhead_pct",
  benchCaseSuite: "",
  benchCaseStatus: "",
  benchCaseQ: "",
  benchCasePage: 1,
  lastListHash: "#/",
  el2FuncPlat: "",
  el2FuncStatus: "",
  el2FuncQ: "",
  el2BenchPlat: "",
  el2BenchCat: "",
  el2BenchSg: "",
  el2BenchScope: "key",
  el2BenchQ: "",
  el2BenchView: "bars",
  el2ShowZvisorHost: false,
  el2CaseSuite: "el2_all",
  el2CaseStatus: "",
  el2CaseQ: "",
  el2CasePage: 1,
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

function platformMatches(plat, filter) {
  if (!filter) return true;
  if (!plat) return false;
  if (plat === filter) return true;
  const f = filter.toLowerCase();
  const p = plat.toLowerCase();
  if (f === "qemu") return p.startsWith("qemu");
  if (f === "rock5b" || f === "rock_5b_plus" || f === "rk3588") return p.startsWith("rock_5b_plus");
  return false;
}

function formatReason(raw) {
  if (!raw) return "";
  const lines = String(raw).split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  if (!lines.length) return "";
  let picked = "";
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].includes("CMake Error") || lines[i].includes("sysbuild_extensions.cmake")) {
      for (let j = i + 1; j < lines.length; j++) {
        if (lines[j].startsWith("Call Stack") || lines[j].startsWith("-- ")) break;
        if (lines[j]) { picked = lines[j]; break; }
      }
      if (picked) break;
    }
  }
  if (!picked) {
    picked = lines.find(ln => /error:|fatal error:|failed/i.test(ln) && !ln.startsWith("Call Stack")) || lines[0];
  }
  picked = picked.replace(/\s+/g, " ").trim();
  return picked.length > 120 ? picked.slice(0, 117) + "..." : picked;
}

function renderTopBar() {
  const l = t();
  document.documentElement.lang = l.htmlLang;
  document.title = l.docTitle;
  document.getElementById("lang-en").classList.toggle("active", state.lang === "en");
  document.getElementById("lang-zh").classList.toggle("active", state.lang === "zh");
  document.getElementById("lang-en").setAttribute("aria-pressed", String(state.lang === "en"));
  document.getElementById("lang-zh").setAttribute("aria-pressed", String(state.lang === "zh"));

  const hash = window.location.hash || "";
  const isBench = hash.startsWith("#/benchmarks");
  const isEl2 = hash.startsWith("#/el2");
  const tabTests = document.getElementById("tab-tests");
  const tabEl2 = document.getElementById("tab-el2");
  const tabBench = document.getElementById("tab-bench");
  if (tabTests) {
    tabTests.textContent = l.tabTests;
    tabTests.classList.toggle("active", !isBench && !isEl2);
  }
  if (tabEl2) {
    tabEl2.textContent = l.tabEl2;
    tabEl2.classList.toggle("active", isEl2);
  }
  if (tabBench) {
    tabBench.textContent = l.tabBench;
    tabBench.classList.toggle("active", isBench);
  }

  const links = [];
  if (state.latest && state.latest.run_url) {
    links.push(`<a href="${esc(state.latest.run_url)}" target="_blank" rel="noopener">${l.linkActions}</a>`);
  }
  links.push(`<a href="https://github.com/zevorn/zvisor-cases" target="_blank" rel="noopener">${l.linkRepo}</a>`);
  links.push(`<a href="https://github.com/processmission/zephyr/tree/zvisor" target="_blank" rel="noopener">${l.linkZephyr}</a>`);
  links.push(`<a href="data/latest.json" target="_blank" rel="noopener">${l.linkJson}</a>`);
  if (state.bench) {
    links.push(`<a href="data/benchmarks_latest.json" target="_blank" rel="noopener">${l.linkBenchJson}</a>`);
  }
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
    if (state.platform && !platformMatches(c.platform, state.platform)) return false;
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
  state.lastListHash = "#/";
  const l = t();
  const d = state.latest;
  const scopedCases = state.platform
    ? d.cases.filter(c => platformMatches(c.platform, state.platform))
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
  const extraGroupOpts = [];
  if (plats.some(p => p.startsWith("qemu"))) {
    extraGroupOpts.push(`<option value="qemu"${state.platform === "qemu" ? " selected" : ""}>qemu (all)</option>`);
  }
  const platOpts = `<option value="">${esc(l.allPlatforms)}</option>` +
    extraGroupOpts.join("") +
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
        <td class="reason" title="${esc(c.reason || "")}">${esc(formatReason(c.reason))}</td>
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
  let c = state.latest.cases.find(item => item.platform === plat && item.name === name);
  let fromBench = false;
  if (!c && state.bench && Array.isArray(state.bench.cases)) {
    c = state.bench.cases.find(item => item.platform === plat && item.name === name);
    if (c) fromBench = true;
  }
  const backHash = state.lastListHash || (fromBench ? "#/benchmarks" : "#/");
  const app = document.getElementById("app");
  if (!c) {
    app.innerHTML = `
      <div class="nav"><a href="${backHash}">${l.backToList}</a></div>
      <div class="empty">${l.notFound}</div>
    `;
    return;
  }
  const scls = c.status.replace(/\s+/g, "_");
  const sub = c.subtests_total ? `${c.subtests_passed}/${c.subtests_total}` : "-";
  const dur = c.execution_time ? `${Number(c.execution_time).toFixed(2)}s` : "-";
  const bdur = c.build_time ? `${Number(c.build_time).toFixed(2)}s` : "-";
  let repro = "";
  let targetDir = `zvisor_cases/suites/${c.suite}`;
  if (c.suite === "smoke") {
    targetDir = "zvisor_cases/cases/smoke/hello_world";
  } else if (c.suite === "arm64_el2" && !c.name.includes("zvisor_cases.")) {
    targetDir = c.name.includes("gic_v3_virt")
      ? "zephyr/tests/drivers/interrupt_controller/gic_v3_virt"
      : "zephyr/tests/arch/arm64";
  } else if (["arm64_el2", "arm64_virt", "multi_vm", "all_cpus", "zvisor_bench"].includes(c.suite)) {
    targetDir = `zvisor_cases/cases/${c.suite}`;
  } else if (c.suite === "el1_zvisor_bench" || c.suite === "el2_zvisor_bench") {
    targetDir = "zvisor_cases/benchmarks/suites";
  } else if (c.suite === "el1_benchmarks" || c.suite === "el2_benchmarks") {
    targetDir = "zephyr/tests/benchmarks";
  }
  if (c.platform.startsWith("rock_5b_plus")) {
    const extraD = (c.extra_args || []).map(a => `-D${a}`).join(" ");
    const boardId = c.board_id || "radxa-rock-5b-plus-00";
    if (["arm64_el2", "arm64_virt", "el1_benchmarks", "el2_benchmarks", "el1_zvisor_bench", "el2_zvisor_bench"].includes(c.suite)) {
      // Reuse the manifest loader for board overrides, per-image Kconfig and CPU overlays.
      repro = `python3 zvisor_cases/scripts/build_rock5b_bundle.py --zephyr-dir zephyr --module-dir zvisor_cases --suites ${c.suite} --cases ${c.name} --out-dir build/rock5b && board flash ${boardId} build/rock5b/bins/${c.name}.bin`;
    } else {
      const appName = targetDir.split("/").pop();
      repro = `west build -b rock_5b_plus/rk3588/smp --sysbuild ${targetDir}${extraD ? " -- " + extraD : ""} && board flash ${boardId} build/${appName}/zephyr/zephyr.bin`;
    }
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
    <div class="nav"><a href="${backHash}" id="back-link">${l.backToList}</a></div>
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

function fmtBenchVal(val, unit) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const n = Number(val);
  if (Math.abs(n) >= 100000) return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
  if (Math.abs(n) >= 1000) return n.toLocaleString(undefined, { maximumFractionDigits: 1 });
  if (Math.abs(n) >= 10 || unit === "ns" || unit === "cycles") return n.toFixed(1).replace(/\.0$/, "");
  return n.toFixed(2);
}

function fmtDelta(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const n = Number(val);
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
}

function buildBenchTrendSvg(hist, pgroup, metricKey) {
  const l = t();
  const ptsRaw = (hist || [])
    .map(h => {
      const p = h.platforms && h.platforms[pgroup];
      const v = p && p.kpis ? p.kpis[metricKey] : null;
      return (v !== null && v !== undefined && Number.isFinite(Number(v)))
        ? {
            date: h.date,
            val: Number(v),
            sha: h.zephyr_sha || "unknown",
            repoSha: h.repo_sha || "",
            runUrl: h.run_url || "",
            kpis: (p && p.kpis) || {}
          }
        : null;
    })
    .filter(Boolean)
    .slice(-30);

  if (!ptsRaw.length) return `<div class="empty">${l.trendEmpty}</div>`;

  const W = 960, H = 166, PL = 56, PR = 24, PT = 14, PB = 40;
  const innerW = W - PL - PR, innerH = H - PT - PB;
  const vals = ptsRaw.map(p => p.val);
  let vmin = Math.min(...vals), vmax = Math.max(...vals);
  if (vmin === vmax) {
    vmin = vmin - Math.max(1, Math.abs(vmin) * 0.2);
    vmax = vmax + Math.max(1, Math.abs(vmax) * 0.2);
  } else {
    const pad = (vmax - vmin) * 0.12;
    vmin -= pad;
    vmax += pad;
  }
  const n = ptsRaw.length;
  const xAt = i => n === 1 ? PL + innerW / 2 : PL + (i / (n - 1)) * innerW;
  const yAt = v => PT + innerH * (1 - (v - vmin) / (vmax - vmin));

  let grid = "";
  for (const frac of [0, 0.5, 1]) {
    const gv = vmin + (vmax - vmin) * frac;
    const y = yAt(gv);
    grid += `<line x1="${PL}" y1="${y.toFixed(1)}" x2="${W - PR}" y2="${y.toFixed(1)}" stroke="var(--border-light)" stroke-dasharray="3 3" />`;
    grid += `<text x="${PL - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="var(--text-muted)" font-size="10">${fmtBenchVal(gv, "")}</text>`;
  }

  const pts = ptsRaw.map((item, i) => [xAt(i), yAt(item.val), item]);
  const poly = pts.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const dots = pts.map(([x, y, item], i) => {
    const showLabel = n <= 12 || i === 0 || i === n - 1 || i % Math.ceil(n / 8) === 0;
    const shortSha = (item.sha && item.sha !== "unknown") ? item.sha.slice(0, 8) : "";
    const lbl = showLabel
      ? `<text x="${x.toFixed(1)}" y="${H - 20}" text-anchor="middle" fill="var(--text-muted)" font-size="10">${esc(item.date.slice(5))}</text>` +
        (shortSha ? `<text x="${x.toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="var(--text-muted)" font-size="9" font-family="monospace">${esc(shortSha)}</text>` : "")
      : "";
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="var(--link)">
      <title>${esc(item.date)}${shortSha ? ` (${esc(shortSha)})` : ""}: ${fmtBenchVal(item.val, "")}</title>
    </circle>${lbl}`;
  }).join("");

  return `<svg class="trend-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    ${grid}
    ${n > 1 ? `<polyline fill="none" stroke="var(--link)" stroke-width="2" points="${poly}" />` : ""}
    ${dots}
  </svg>`;
}

const BENCH_SHORT_LABELS = {
  "vmexit.hvc.psci_version": { zh: "HVC VMExit", en: "HVC VMExit" },
  "vmexit.mmio.gicd_typer_read": { zh: "GICD MMIO 陷入", en: "GICD MMIO Trap" },
  "irq.vtimer_e2e_wakeup": { zh: "vTimer 端到端唤醒", en: "vTimer E2E Wakeup" },
  "mem.stream_copy_2m": { zh: "STREAM 带宽 2M", en: "STREAM Copy 2M" },
  "mem.tlb_page_walk_8m": { zh: "Stage-2 TLB 遍历 8M", en: "Stage-2 TLB Walk 8M" },
  "mmu.tlbi_refill_32p": { zh: "TLBI 32页重填", en: "TLBI 32-Page Refill" },
  "thread_metric.preemptive": { zh: "RTOS 抢占调度", en: "RTOS Preemptive" },
  "thread_metric.interrupt_preemption": { zh: "RTOS 中断抢占", en: "RTOS Int-Preempt" },
  "smp.cross_cpu_ipi_pingpong": { zh: "跨核 IPI 乒乓", en: "Cross-vCPU IPI" },
  "ipc.copy_16k": { zh: "ivshmem 16K 带宽", en: "ivshmem 16K BW" },
  "lifecycle.cold_boot_to_main": { zh: "VM 冷启动", en: "VM Cold Boot" },
  "coremark.iterations_per_sec": { zh: "CoreMark 1.0", en: "CoreMark 1.0" }
};

function fmtCompactBench(val, unit) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
  const n = Number(val);
  if (unit === "ns") {
    if (n >= 1e6) return `${(n / 1e6).toFixed(2)} ms`;
    if (n >= 1e3) return `${(n / 1e3).toFixed(2)} µs`;
    return `${n.toFixed(0)} ns`;
  }
  if (unit === "us") {
    if (n >= 1e3) return `${(n / 1e3).toFixed(2)} ms`;
    return `${n.toFixed(1)} µs`;
  }
  if (unit === "ops/s" || unit === "ops/period") {
    if (n >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
    if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
    return `${n.toFixed(0)}`;
  }
  if (unit === "MiB/s") return `${n.toFixed(1)} MiB/s`;
  if (unit === "iter/s") return `${Math.round(n).toLocaleString()}`;
  return `${fmtBenchVal(n, unit)}${unit ? ` ${unit}` : ""}`;
}

function getYesterdaySnap(pgroup) {
  const hist = (state.benchHistory || []).filter(h => h && h.platforms && h.platforms[pgroup]);
  if (hist.length < 2) return null;
  const prev = hist[hist.length - 2];
  const pp = prev.platforms[pgroup] || {};
  return {
    date: prev.date || "",
    sha: prev.zephyr_sha || "",
    kpis: pp.kpis || {},
    key_metrics: pp.key_metrics || {}
  };
}

function renderBenchmarksView() {
  state.lastListHash = "#/benchmarks";
  const l = t();
  const app = document.getElementById("app");
  const b = state.bench;
  if (!b || !b.platforms || !Object.keys(b.platforms).length) {
    app.innerHTML = `<div class="empty">${l.benchEmpty}</div>${buildFooterHtml(state.latest)}`;
    return;
  }

  const platKeys = Object.keys(b.platforms);
  if (!state.benchPlat) {
    const hashQ = (window.location.hash || "").split("?")[1] || "";
    const hp = hashQ ? new URLSearchParams(hashQ).get("plat") : "";
    if (hp && b.platforms[hp]) state.benchPlat = hp;
  }
  if (!state.benchPlat || !b.platforms[state.benchPlat]) {
    state.benchPlat = platKeys[0];
  }
  const pdata = b.platforms[state.benchPlat];
  const k = pdata.kpis || {};
  const ohCls = v => v === null || v === undefined ? "" : (v <= 2 ? "c-passed" : (v <= 5 ? "c-error" : "c-failed"));

  // Strictly 6 concise KPI cards on ONE single row (matching Tests view).
  const cards = [
    { label: l.benchKpiMedOh, val: fmtDelta(k.median_overhead_pct), cls: ohCls(k.median_overhead_pct) },
    { label: l.benchKpiRtosOh, val: fmtDelta(k.rtos_median_overhead_pct), cls: ohCls(k.rtos_median_overhead_pct) },
    k.coremark_zvisor != null
      ? { label: "CoreMark", val: `${Math.round(k.coremark_zvisor).toLocaleString()}`, cls: ohCls(k.coremark_overhead_pct) }
      : { label: l.benchKpiOk, val: `${k.ok_count || 0}/${k.paired_metrics || 0}`, cls: "c-passed" },
    k.vmexit_hvc_p50_ns != null
      ? { label: "HVC VMExit", val: fmtCompactBench(k.vmexit_hvc_p50_ns, "ns"), cls: "" }
      : { label: l.benchKpiRegress, val: `${k.regress_count || 0}`, cls: (k.regress_count || 0) > 0 ? "c-failed" : "c-passed" },
    k.vtimer_e2e_p99_ns != null
      ? { label: "vTimer P99", val: fmtCompactBench(k.vtimer_e2e_p99_ns, "ns"), cls: "" }
      : { label: l.benchKpiMetrics, val: `${k.paired_metrics || 0}`, cls: "" },
    k.ivshmem_bw_mibs != null
      ? { label: "ivshmem 16K", val: `${Number(k.ivshmem_bw_mibs).toFixed(1)} MiB/s`, cls: "" }
      : (k.cold_boot_us != null
          ? { label: l.benchKpiBoot, val: fmtCompactBench(k.cold_boot_us, "us"), cls: "" }
          : { label: l.benchKpiMetrics, val: `${k.total_metrics || 0}`, cls: "" })
  ];
  const kpiHtml = cards.map(c =>
    `<div class="stat-card"><div class="label">${esc(c.label)}</div><div class="value ${c.cls}">${esc(c.val)}</div></div>`
  ).join("");

  const trendChoices = [
    ["median_overhead_pct", `${l.benchKpiMedOh} (%)`],
    ["rtos_median_overhead_pct", `${l.benchKpiRtosOh} (%)`],
    ["vmexit_hvc_p50_ns", "HVC VMExit (ns)"],
    ["vtimer_e2e_p99_ns", "vTimer P99 (ns)"],
    ["coremark_zvisor", "CoreMark (iter/s)"],
    ["ivshmem_bw_mibs", "ivshmem 16K (MiB/s)"]
  ];
  const trendOpts = trendChoices.map(([tk, tlbl]) =>
    `<option value="${esc(tk)}"${state.benchTrendKey === tk ? " selected" : ""}>${esc(tlbl)}</option>`
  ).join("");

  const platOpts = platKeys.map(pk =>
    `<option value="${esc(pk)}"${state.benchPlat === pk ? " selected" : ""}>${esc(pk)}</option>`
  ).join("");

  const catMeta = [
    ["", l.catAll],
    ["vmexit_irq", l.catVmexit],
    ["mem_io", l.catMem],
    ["rtos", l.catRtos],
    ["multi_vm_smp", l.catMulti],
    ["lifecycle_footprint", l.catLife],
    ["cpu", l.catCpu],
    ["crypto", l.catCrypto]
  ];
  const allMetrics = pdata.metrics || [];
  const catCounts = {};
  const sgCounts = {};
  for (const m of allMetrics) {
    catCounts[m.category] = (catCounts[m.category] || 0) + 1;
    if (m.suite_group) sgCounts[m.suite_group] = (sgCounts[m.suite_group] || 0) + 1;
  }
  const catOpts = catMeta
    .filter(([cid]) => cid === "" || (catCounts[cid] || 0) > 0)
    .map(([cid, clbl]) => `<option value="${esc(cid)}"${state.benchCat === cid ? " selected" : ""}>${esc(clbl)}</option>`)
    .join("");
  const sgOpts = `<option value="">${esc(l.allSuites)}</option>` +
    Object.keys(sgCounts).sort().map(sg =>
      `<option value="${esc(sg)}"${state.benchSuiteGroup === sg ? " selected" : ""}>${esc(sg)} (${sgCounts[sg]})</option>`
    ).join("");

  const scopeOpts = [
    ["key", state.lang === "zh" ? "关键指标" : "Key Metrics"],
    ["all", state.lang === "zh" ? "全部指标" : "All Metrics"],
    ["ok", "ok"],
    ["warn", "warn"],
    ["regress", "regress"]
  ].map(([sv, sl]) => `<option value="${esc(sv)}"${state.benchScope === sv ? " selected" : ""}>${esc(sl)}</option>`).join("");

  const benchCasesAll = (Array.isArray(b.cases) ? b.cases : []).filter(
    c => !state.benchPlat || c.platform === state.benchPlat
  );
  const bcStats = computeViewStats(benchCasesAll);
  const bcSuites = Object.entries(bcStats.bySuite).sort((a, b2) => a[0].localeCompare(b2[0]));
  const bcSuiteRows = bcSuites.map(([sname, st]) => {
    const sr = st.total ? (100 * st.passed / st.total).toFixed(1) : "0.0";
    const wp = st.total ? (100 * st.passed / st.total) : 0;
    const wf = st.total ? (100 * st.failed / st.total) : 0;
    const we = st.total ? (100 * st.error / st.total) : 0;
    const selCls = state.benchCaseSuite === sname ? "selected" : "";
    return `<tr class="${selCls}" data-bc-suite="${esc(sname)}">
      <td>${esc(sname)}</td>
      <td class="num">${st.total}</td>
      <td class="num c-passed">${st.passed}</td>
      <td class="num c-failed">${st.failed}</td>
      <td class="num c-error">${st.error}</td>
      <td class="num c-skip">${st.not_run}</td>
      <td class="num">${sr}%</td>
      <td><div class="bar"><div class="bar-p" style="width:${wp}%"></div><div class="bar-f" style="width:${wf}%"></div><div class="bar-e" style="width:${we}%"></div></div></td>
    </tr>`;
  }).join("");
  const bcSuiteOpts = `<option value="">${esc(l.allSuites)}</option>` +
    bcSuites.map(([sk]) => `<option value="${esc(sk)}"${state.benchCaseSuite === sk ? " selected" : ""}>${esc(sk)}</option>`).join("");
  const benchCasesSectionHtml = benchCasesAll.length ? `
    <div class="section">
      <div class="section-head">
        <span>${state.lang === "zh" ? "实机性能测试套" : "Hardware Benchmark Suites"}</span>
        <span class="section-meta">${bcStats.summary.passed}/${bcStats.summary.total}</span>
      </div>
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
          <tbody id="bc-suite-tbody">${bcSuiteRows}</tbody>
        </table>
      </div>
    </div>

    <div class="section">
      <div class="section-head">
        <span>${state.lang === "zh" ? "实机性能用例" : "Hardware Benchmark Cases"}</span>
        <span class="section-meta" id="bc-case-count"></span>
      </div>
      <div class="controls">
        <select id="bc-suite">${bcSuiteOpts}</select>
        <select id="bc-status">
          <option value="">${esc(l.allStatuses)}</option>
          <option value="passed"${state.benchCaseStatus === "passed" ? " selected" : ""}>passed</option>
          <option value="failed"${state.benchCaseStatus === "failed" ? " selected" : ""}>failed</option>
          <option value="error"${state.benchCaseStatus === "error" ? " selected" : ""}>error</option>
        </select>
        <input id="bc-q" type="search" placeholder="${esc(l.searchPlaceholder)}" value="${esc(state.benchCaseQ)}" />
        <button id="bc-clear" type="button">${l.clearBtn}</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${l.thCase}</th>
              <th>${l.thSuite}</th>
              <th>${l.thPlatform}</th>
              <th class="num">${l.thTime}</th>
              <th>${l.thStatus}</th>
              <th>${l.thReason}</th>
            </tr>
          </thead>
          <tbody id="bc-case-tbody"></tbody>
        </table>
      </div>
      <div class="pagination" id="bc-pagination"></div>
    </div>
  ` : "";

  const todayDate = (b.run_date || "").slice(5) || (state.lang === "zh" ? "今日" : "Today");
  const yest = getYesterdaySnap(state.benchPlat);
  const yestDate = yest && yest.date ? yest.date.slice(5) : (state.lang === "zh" ? "昨日" : "Yesterday");
  const legendHtml = `<span class="hbar-legend">
    <span><i class="hbar-dot" style="background:var(--link)"></i>${esc(state.lang === "zh" ? `今日 (${todayDate})` : `Today (${todayDate})`)}</span>
    <span><i class="hbar-dot" style="background:var(--text-dim)"></i>${esc(state.lang === "zh" ? `昨日 (${yestDate})` : `Prev (${yestDate})`)}</span>
    <span><i class="hbar-dot" style="background:var(--status-passed)"></i>${state.lang === "zh" ? "变好" : "Better"}</span>
    <span><i class="hbar-dot" style="background:var(--status-failed)"></i>${state.lang === "zh" ? "退化" : "Regress"}</span>
  </span>`;

  app.innerHTML = `
    <div class="bench-crosslink">
      <span>${esc(l.benchCrosslinkText)}</span>
      <a href="#/el2">${esc(l.benchCrosslinkCta)}</a>
    </div>
    <div class="stat-card-grid">${kpiHtml}</div>

    <div class="section">
      <div class="section-head">
        <span>${l.benchTrendTitle}</span>
        <select id="bench-trend-sel">${trendOpts}</select>
      </div>
      <div class="chart-box" id="bench-trend-box">${buildBenchTrendSvg(state.benchHistory, state.benchPlat, state.benchTrendKey)}</div>
    </div>

    <div class="section">
      <div class="section-head">
        <span>${state.lang === "zh" ? "性能对比" : "Performance Comparison"}</span>
        ${legendHtml}
      </div>
      <div class="controls">
        <input id="bench-q" type="search" placeholder="${esc(l.searchPlaceholder)}" value="${esc(state.benchQ)}" />
        <select id="bench-plat">${platOpts}</select>
        <select id="bench-cat">${catOpts}</select>
        <select id="bench-suite">${sgOpts}</select>
        <select id="bench-scope">${scopeOpts}</select>
        <button id="bench-clear" type="button">${l.clearBtn}</button>
      </div>
      <div class="hbar-list" id="bench-bars"></div>
    </div>

    <div class="section" id="bench-matrix-section">
      <div class="section-head">
        <span>${l.benchMatrixTitle}</span>
        <span class="matrix-head-right">
          <span class="matrix-view-toggle" id="bench-matrix-toggle">
            <button type="button" class="matrix-view-btn${state.benchMatrixView !== "table" ? " active" : ""}" data-view="bars">${state.lang === "zh" ? "柱状图" : "Bars"}</button>
            <button type="button" class="matrix-view-btn${state.benchMatrixView === "table" ? " active" : ""}" data-view="table">${state.lang === "zh" ? "表格" : "Table"}</button>
          </span>
          <span class="section-meta" id="bench-matrix-count"></span>
        </span>
      </div>
      <div class="hv-summary-bar" id="bench-hv-summary" hidden></div>
      <div class="table-wrap" id="bench-matrix-wrap"></div>
      <div class="ref-footnote" id="bench-ref-footnote"></div>
    </div>

    ${benchCasesSectionHtml}

    ${buildFooterHtml(b.summary ? b : state.latest)}
  `;

  document.getElementById("bench-trend-sel").addEventListener("change", e => {
    state.benchTrendKey = e.target.value;
    document.getElementById("bench-trend-box").innerHTML =
      buildBenchTrendSvg(state.benchHistory, state.benchPlat, state.benchTrendKey);
  });
  document.getElementById("bench-plat").addEventListener("change", e => {
    state.benchPlat = e.target.value;
    state.benchCat = "";
    state.benchSuiteGroup = "";
    renderBenchmarksView();
  });
  document.getElementById("bench-cat").addEventListener("change", e => {
    state.benchCat = e.target.value;
    renderBenchRows();
  });
  document.getElementById("bench-suite").addEventListener("change", e => {
    state.benchSuiteGroup = e.target.value;
    if (state.benchSuiteGroup && state.benchScope === "key") {
      state.benchScope = "all";
      document.getElementById("bench-scope").value = "all";
    }
    renderBenchRows();
  });
  document.getElementById("bench-scope").addEventListener("change", e => {
    state.benchScope = e.target.value;
    renderBenchRows();
  });
  document.querySelectorAll("#bench-matrix-toggle .matrix-view-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      state.benchMatrixView = btn.getAttribute("data-view") || "bars";
      document.querySelectorAll("#bench-matrix-toggle .matrix-view-btn").forEach(b => {
        b.classList.toggle("active", b.getAttribute("data-view") === state.benchMatrixView);
      });
      renderBenchRows();
    });
  });
  document.getElementById("bench-q").addEventListener("input", e => {
    state.benchQ = e.target.value;
    renderBenchRows();
  });
  document.getElementById("bench-clear").addEventListener("click", () => {
    state.benchCat = "";
    state.benchSuiteGroup = "";
    state.benchQ = "";
    state.benchScope = "key";
    renderBenchmarksView();
  });

  if (benchCasesAll.length) {
    document.getElementById("bc-suite-tbody").querySelectorAll("tr").forEach(tr => {
      tr.addEventListener("click", () => {
        const clicked = tr.getAttribute("data-bc-suite");
        state.benchCaseSuite = state.benchCaseSuite === clicked ? "" : clicked;
        state.benchCasePage = 1;
        document.getElementById("bc-suite").value = state.benchCaseSuite;
        document.getElementById("bc-suite-tbody").querySelectorAll("tr").forEach(r => {
          r.classList.toggle("selected", r.getAttribute("data-bc-suite") === state.benchCaseSuite);
        });
        renderBenchCaseRows();
      });
    });
    document.getElementById("bc-suite").addEventListener("change", e => {
      state.benchCaseSuite = e.target.value;
      state.benchCasePage = 1;
      document.getElementById("bc-suite-tbody").querySelectorAll("tr").forEach(r => {
        r.classList.toggle("selected", r.getAttribute("data-bc-suite") === state.benchCaseSuite);
      });
      renderBenchCaseRows();
    });
    document.getElementById("bc-status").addEventListener("change", e => {
      state.benchCaseStatus = e.target.value;
      state.benchCasePage = 1;
      renderBenchCaseRows();
    });
    document.getElementById("bc-q").addEventListener("input", e => {
      state.benchCaseQ = e.target.value;
      state.benchCasePage = 1;
      renderBenchCaseRows();
    });
    document.getElementById("bc-clear").addEventListener("click", () => {
      state.benchCaseSuite = "";
      state.benchCaseStatus = "";
      state.benchCaseQ = "";
      state.benchCasePage = 1;
      document.getElementById("bc-suite").value = "";
      document.getElementById("bc-status").value = "";
      document.getElementById("bc-q").value = "";
      document.getElementById("bc-suite-tbody").querySelectorAll("tr").forEach(r => r.classList.remove("selected"));
      renderBenchCaseRows();
    });
    renderBenchCaseRows();
  }

  renderBenchRows();
}

function renderBenchCaseRows() {
  const l = t();
  const b = state.bench;
  const all = (b && Array.isArray(b.cases) ? b.cases : []).filter(
    c => !state.benchPlat || c.platform === state.benchPlat
  );
  const q = state.benchCaseQ.trim().toLowerCase();
  const filtered = all.filter(c => {
    if (state.benchCaseSuite && c.suite !== state.benchCaseSuite) return false;
    if (state.benchCaseStatus && c.status !== state.benchCaseStatus) return false;
    if (q) {
      const hay = `${c.name} ${c.suite} ${c.reason || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const total = filtered.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  state.benchCasePage = Math.min(Math.max(1, state.benchCasePage), pages);
  const start = (state.benchCasePage - 1) * PAGE_SIZE;
  const slice = filtered.slice(start, start + PAGE_SIZE);

  const cntEl = document.getElementById("bc-case-count");
  if (cntEl) cntEl.textContent = `${total} / ${all.length}`;

  const tbody = document.getElementById("bc-case-tbody");
  if (!tbody) return;
  if (!slice.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">${l.emptyCases}</td></tr>`;
  } else {
    tbody.innerHTML = slice.map(c => {
      const scls = c.status.replace(/\s+/g, "_");
      const dur = c.execution_time ? Number(c.execution_time).toFixed(2) : "-";
      return `<tr data-plat="${esc(c.platform)}" data-name="${esc(c.name)}">
        <td class="case-name">${esc(c.name)}</td>
        <td>${esc(c.suite)}</td>
        <td>${esc(c.platform)}</td>
        <td class="num">${dur}</td>
        <td><span class="status-badge status-${esc(scls)}">${esc(c.status)}</span></td>
        <td class="reason" title="${esc(c.reason || "")}">${esc(formatReason(c.reason))}</td>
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

  const pag = document.getElementById("bc-pagination");
  if (pag) {
    pag.innerHTML = `
      <button id="bc-pg-first" type="button" ${state.benchCasePage <= 1 ? "disabled" : ""}>${l.first}</button>
      <button id="bc-pg-prev" type="button" ${state.benchCasePage <= 1 ? "disabled" : ""}>${l.prev}</button>
      <span>${l.pageOf(state.benchCasePage, pages, total)}</span>
      <button id="bc-pg-next" type="button" ${state.benchCasePage >= pages ? "disabled" : ""}>${l.next}</button>
      <button id="bc-pg-last" type="button" ${state.benchCasePage >= pages ? "disabled" : ""}>${l.last}</button>
    `;
    document.getElementById("bc-pg-first").addEventListener("click", () => { state.benchCasePage = 1; renderBenchCaseRows(); });
    document.getElementById("bc-pg-prev").addEventListener("click", () => { state.benchCasePage--; renderBenchCaseRows(); });
    document.getElementById("bc-pg-next").addEventListener("click", () => { state.benchCasePage++; renderBenchCaseRows(); });
    document.getElementById("bc-pg-last").addEventListener("click", () => { state.benchCasePage = pages; renderBenchCaseRows(); });
  }
}

function renderBenchRows() {
  const l = t();
  const b = state.bench;
  const pdata = b && b.platforms && b.platforms[state.benchPlat];
  const all = pdata ? (pdata.metrics || []) : [];
  const yest = getYesterdaySnap(state.benchPlat);
  const yestMap = (yest && yest.key_metrics) || {};
  const yestKpis = (yest && yest.kpis) || {};
  const q = state.benchQ.trim().toLowerCase();

  let filtered = all.filter(m => {
    if (m.zvisor === null || m.zvisor === undefined) return false;
    if (state.benchScope === "key" && !m.is_key) return false;
    if (["ok", "warn", "regress"].includes(state.benchScope) && m.status !== state.benchScope) return false;
    if (state.benchCat && m.category !== state.benchCat) return false;
    if (state.benchSuiteGroup && m.suite_group !== state.benchSuiteGroup) return false;
    if (q) {
      const sl = BENCH_SHORT_LABELS[m.metric];
      const hay = `${m.metric} ${m.label} ${sl ? sl.zh + " " + sl.en : ""} ${m.suite_group}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  // Fallback to top paired metrics if a platform has no curated key metrics in current filter
  if (!filtered.length && state.benchScope === "key" && !q) {
    filtered = all.filter(m => m.zvisor !== null && m.zvisor !== undefined && (!state.benchCat || m.category === state.benchCat)).slice(0, 12);
  }

  const host = document.getElementById("bench-bars");
  if (!filtered.length) {
    host.innerHTML = `<div class="empty">${l.emptyCases}</div>`;
    renderBenchMatrix(all, filtered, pdata);
    return;
  }

  const fallbackPrev = m => {
    if (yestMap[m.metric] !== undefined) return Number(yestMap[m.metric]);
    if (m.metric === "coremark.iterations_per_sec" && yestKpis.coremark_zvisor != null) return Number(yestKpis.coremark_zvisor);
    if (m.metric === "vmexit.hvc.psci_version" && yestKpis.vmexit_hvc_p50_ns != null) return Number(yestKpis.vmexit_hvc_p50_ns);
    if (m.metric === "ipc.copy_16k" && yestKpis.ivshmem_bw_mibs != null) return Number(yestKpis.ivshmem_bw_mibs);
    if (m.metric === "lifecycle.cold_boot_to_main" && yestKpis.cold_boot_us != null) return Number(yestKpis.cold_boot_us);
    return null;
  };

  // Anchor yesterday baseline left-of-center (55%) with right headroom and
  // amplified delta scaling so day-over-day regressions/improvements stand out.
  const BASE_PCT = 55;
  const MAX_DELTA_SPAN = 35;
  const rowMetrics = filtered.map(m => {
    const todayVal = Number(m.zvisor);
    const prevVal = fallbackPrev(m);
    let rawPct = null;
    let dayDelta = null;
    if (prevVal != null && prevVal !== 0) {
      rawPct = ((todayVal - prevVal) / Math.abs(prevVal)) * 100;
      // Positive = slower/worse, negative = faster/better
      dayDelta = m.better === "higher" ? -rawPct : rawPct;
      if (Math.abs(dayDelta) < 0.005) dayDelta = 0;
      if (Math.abs(rawPct) < 0.005) rawPct = 0;
    }
    return { m, todayVal, prevVal, rawPct, dayDelta };
  });

  const maxAbsPct = rowMetrics.reduce(
    (acc, r) => (r.rawPct != null ? Math.max(acc, Math.abs(r.rawPct)) : acc),
    0
  );
  const scaleMax = Math.max(15, Math.min(50, Math.ceil((maxAbsPct * 1.25) / 5) * 5));

  const headHtml = `<div class="hbar-row hbar-head">
    <div>${state.lang === "zh" ? "指标" : "Metric"}</div>
    <div>${state.lang === "zh" ? "今日 vs 昨日" : "Today vs Prev"}</div>
    <div class="num">${state.lang === "zh" ? "今日" : "Today"}</div>
    <div class="num">${state.lang === "zh" ? "昨日" : "Prev"}</div>
    <div class="num">${state.lang === "zh" ? "日变化" : "Day Δ%"}</div>
    <div class="num">${state.lang === "zh" ? "开销" : "OH Δ%"}</div>
  </div>`;

  const rowsHtml = rowMetrics.map(({ m, todayVal, prevVal, rawPct, dayDelta }) => {
    let wToday = BASE_PCT;
    let wPrev = 0;
    if (prevVal != null) {
      if (prevVal === 0) {
        wPrev = todayVal === 0 ? BASE_PCT : 8;
        wToday = todayVal === 0 ? BASE_PCT : BASE_PCT + MAX_DELTA_SPAN;
      } else {
        wPrev = BASE_PCT;
        const deltaSpan = (rawPct / scaleMax) * MAX_DELTA_SPAN;
        wToday = Math.max(8, Math.min(96, BASE_PCT + deltaSpan));
      }
    }

    const barCls = dayDelta === null ? "hbar-fill-today"
      : (dayDelta < -2 ? "hbar-fill-better"
        : (dayDelta <= 2 ? "hbar-fill-today"
          : (dayDelta <= 5 ? "hbar-fill-warn" : "hbar-fill-regress")));
    const dayCls = dayDelta === null ? "delta-info"
      : (dayDelta <= 2 ? "delta-ok" : (dayDelta <= 5 ? "delta-warn" : "delta-regress"));
    const ohCls = `delta-${m.status || "info"}`;
    const shortObj = BENCH_SHORT_LABELS[m.metric];
    const dispName = shortObj ? (state.lang === "zh" ? shortObj.zh : shortObj.en) : m.metric;
    const linkCase = (m.cases && (m.cases.zvisor || m.cases.el2 || m.cases.el1)) || null;
    const dataAttrs = linkCase
      ? `data-plat="${esc(linkCase.platform)}" data-name="${esc(linkCase.name)}"`
      : "";

    return `<div class="hbar-row" ${dataAttrs} title="${esc(m.metric)}">
      <div class="hbar-name">${esc(dispName)}</div>
      <div class="hbar-tracks">
        <div class="hbar-ref" aria-hidden="true"></div>
        <div class="hbar-track"><div class="${barCls}" style="width:${wToday.toFixed(1)}%"></div></div>
        <div class="hbar-track"><div class="hbar-fill-yest" style="width:${wPrev.toFixed(1)}%"></div></div>
      </div>
      <div class="num"><strong>${esc(fmtCompactBench(todayVal, m.unit))}</strong></div>
      <div class="num muted">${prevVal != null ? esc(fmtCompactBench(prevVal, m.unit)) : "-"}</div>
      <div class="num ${dayCls}">${dayDelta != null ? fmtDelta(dayDelta) : "-"}</div>
      <div class="num ${ohCls}">${(m.overhead_pct != null && m.status !== "info") ? fmtDelta(m.overhead_pct) : "-"}</div>
    </div>`;
  }).join("");

  host.innerHTML = headHtml + rowsHtml;

  host.querySelectorAll(".hbar-row[data-name]").forEach(row => {
    row.addEventListener("click", () => {
      const plat = row.getAttribute("data-plat");
      const name = row.getAttribute("data-name");
      window.location.hash = `#/case/${encodeURIComponent(plat)}/${encodeURIComponent(name)}`;
    });
  });

  renderBenchMatrix(all, filtered, pdata);
}

function renderBenchMatrix(all, filtered, pdata) {
  const l = t();
  const wrap = document.getElementById("bench-matrix-wrap");
  const cntEl = document.getElementById("bench-matrix-count");
  const hvSummary = document.getElementById("bench-hv-summary");
  const foot = document.getElementById("bench-ref-footnote");
  if (!wrap) return;

  if (cntEl) cntEl.textContent = `${filtered.length} / ${all.length}`;
  if (!filtered.length) {
    wrap.innerHTML = `<div class="empty">${l.emptyCases}</div>`;
    if (hvSummary) {
      hvSummary.innerHTML = "";
      hvSummary.hidden = true;
    }
    if (foot) foot.innerHTML = "";
    return;
  }

  const hasEl1 = all.some(m => m.el1 !== null && m.el1 !== undefined);
  const hasEl2 = all.some(m => m.el2 !== null && m.el2 !== undefined);
  const hasBao = all.some(m => m.bao !== null && m.bao !== undefined);
  const hasXen = all.some(m => m.xen !== null && m.xen !== undefined);

  const fmtCell = (val, unit) =>
    (val === null || val === undefined || Number.isNaN(Number(val)))
      ? "—"
      : fmtBenchVal(val, unit);

  const isLowerBetterMetric = m => {
    if (m.direction === "lower_is_better" || m.better === "lower") return true;
    if (m.direction === "higher_is_better" || m.better === "higher") return false;
    const name = m.metric || "";
    return name.startsWith("vmexit.") || name.startsWith("irq.");
  };

  const computeHvDelta = (m, refVal) => {
    if (m.zvisor === null || m.zvisor === undefined || refVal === null || refVal === undefined) {
      return null;
    }
    const z = Number(m.zvisor);
    const r = Number(refVal);
    if (!Number.isFinite(z) || !Number.isFinite(r) || r === 0) return null;
    const pct = ((z - r) / Math.abs(r)) * 100.0;
    const lower = isLowerBetterMetric(m);
    if (Math.abs(pct) <= 2.0) {
      return { pct, verdict: "tie", cls: "delta-info" };
    }
    const better = lower ? (pct < 0) : (pct > 0);
    return { pct, verdict: better ? "better" : "worse", cls: better ? "delta-pass" : "delta-fail" };
  };

  const fmtRefCell = (m, refVal, hvLabel) => {
    if (refVal === null || refVal === undefined || Number.isNaN(Number(refVal))) {
      return "—";
    }
    const base = esc(fmtBenchVal(refVal, m.unit));
    const d = computeHvDelta(m, refVal);
    if (!d) return base;
    const sign = d.pct > 0 ? "+" : "";
    const pctTxt = `${sign}${d.pct.toFixed(1)}%`;
    const title = esc(`ZVisor vs ${hvLabel}: ${pctTxt}`);
    return `${base} <span class="hv-delta ${d.cls}" title="${title}">(${esc(pctTxt)})</span>`;
  };

  if (hvSummary) {
    const hvDefs = [
      ["bao", "Bao", hasBao],
      ["xen", "Xen", hasXen]
    ];
    const items = [];
    for (const [key, label, present] of hvDefs) {
      if (!present) continue;
      let faster = 0, tied = 0, slower = 0;
      for (const m of filtered) {
        const d = computeHvDelta(m, m[key]);
        if (!d) continue;
        if (d.verdict === "better") faster += 1;
        else if (d.verdict === "worse") slower += 1;
        else tied += 1;
      }
      if (faster + tied + slower > 0) {
        items.push(`<span class="hv-summary-item">${esc(l.benchHvSummary(label, faster, tied, slower))}</span>`);
      }
    }
    if (items.length) {
      hvSummary.innerHTML = items.join("");
      hvSummary.hidden = false;
    } else {
      hvSummary.innerHTML = "";
      hvSummary.hidden = true;
    }
  }

  if (state.benchMatrixView !== "table") {
    const legendItems = [
      hasEl1 ? `<span class="matrix-legend-item"><i class="matrix-dot mbar-el1"></i>${esc(l.benchThEl1)}</span>` : "",
      hasEl2 ? `<span class="matrix-legend-item"><i class="matrix-dot mbar-el2"></i>${esc(l.benchThEl2)}</span>` : "",
      `<span class="matrix-legend-item"><i class="matrix-dot mbar-zvisor"></i>${esc(l.benchThZvisor)}</span>`,
      hasBao ? `<span class="matrix-legend-item"><i class="matrix-dot mbar-bao"></i>${esc(l.benchThBao)}</span>` : "",
      hasXen ? `<span class="matrix-legend-item"><i class="matrix-dot mbar-xen"></i>${esc(l.benchThXen)}</span>` : ""
    ].filter(Boolean).join("");

    const cards = filtered.map(m => {
      const shortObj = BENCH_SHORT_LABELS[m.metric];
      const dispName = shortObj ? (state.lang === "zh" ? shortObj.zh : shortObj.en) : m.metric;
      const lower = isLowerBetterMetric(m);
      const dirHint = lower
        ? (state.lang === "zh" ? "↓ 越低越好" : "↓ lower")
        : (state.lang === "zh" ? "↑ 越高越好" : "↑ higher");
      const series = [
        hasEl1 && m.el1 != null ? { lbl: "Bare EL1", val: Number(m.el1), cls: "mbar-el1" } : null,
        hasEl2 && m.el2 != null ? { lbl: "Bare EL2", val: Number(m.el2), cls: "mbar-el2" } : null,
        m.zvisor != null ? { lbl: "ZVisor", val: Number(m.zvisor), cls: "mbar-zvisor" } : null,
        hasBao && m.bao != null ? { lbl: "Bao", val: Number(m.bao), cls: "mbar-bao" } : null,
        hasXen && m.xen != null ? { lbl: "Xen", val: Number(m.xen), cls: "mbar-xen" } : null
      ].filter(it => it && Number.isFinite(it.val));
      const maxVal = series.reduce((mx, it) => Math.max(mx, Math.abs(it.val)), 0);

      const badges = [];
      if (m.overhead_pct != null && m.status !== "info") {
        badges.push(`<span class="matrix-badge delta-${esc(m.status || "info")}" title="ZVisor vs Bare">OH ${esc(fmtDelta(m.overhead_pct))}</span>`);
      }
      const dBao = computeHvDelta(m, m.bao);
      if (dBao) {
        const sgn = dBao.pct > 0 ? "+" : "";
        badges.push(`<span class="matrix-badge ${dBao.cls}" title="ZVisor vs Bao">Bao ${esc(sgn + dBao.pct.toFixed(1) + "%")}</span>`);
      }
      const dXen = computeHvDelta(m, m.xen);
      if (dXen) {
        const sgn = dXen.pct > 0 ? "+" : "";
        badges.push(`<span class="matrix-badge ${dXen.cls}" title="ZVisor vs Xen">Xen ${esc(sgn + dXen.pct.toFixed(1) + "%")}</span>`);
      }

      const barRows = series.map(it => {
        const pct = maxVal > 0 ? Math.max(3, Math.min(100, (Math.abs(it.val) / maxVal) * 100)) : 0;
        const valTxt = fmtBenchVal(it.val, m.unit);
        return `<div class="mbar-row">
          <span class="mbar-lbl">${esc(it.lbl)}</span>
          <div class="mbar-track"><div class="mbar-fill ${it.cls}" style="width:${pct.toFixed(1)}%"></div></div>
          <span class="mbar-val">${esc(valTxt)}</span>
        </div>`;
      }).join("");

      const linkCase = (m.cases && (m.cases.zvisor || m.cases.el2 || m.cases.el1)) || null;
      const dataAttrs = linkCase
        ? `data-plat="${esc(linkCase.platform)}" data-name="${esc(linkCase.name)}"`
        : "";

      return `<div class="matrix-card" ${dataAttrs} title="${esc(m.metric)}">
        <div class="matrix-card-head">
          <div class="matrix-card-title">${esc(dispName)}<span class="matrix-card-unit">${esc(m.unit || "")} · ${esc(dirHint)}</span></div>
          <div class="matrix-card-badges">${badges.join("")}</div>
        </div>
        <div class="mbar-rows">${barRows}</div>
      </div>`;
    }).join("");

    wrap.innerHTML = `<div class="matrix-legend">${legendItems}</div><div class="matrix-bar-grid">${cards}</div>`;
    wrap.querySelectorAll(".matrix-card[data-name]").forEach(card => {
      card.addEventListener("click", () => {
        const plat = card.getAttribute("data-plat");
        const name = card.getAttribute("data-name");
        window.location.hash = `#/case/${encodeURIComponent(plat)}/${encodeURIComponent(name)}`;
      });
    });
  } else {
    const ths = [
      `<th>${esc(l.benchThMetric)}</th>`,
      `<th>${esc(l.benchThUnit)}</th>`,
      hasEl1 ? `<th class="num">${esc(l.benchThEl1)}</th>` : "",
      hasEl2 ? `<th class="num">${esc(l.benchThEl2)}</th>` : "",
      `<th class="num">${esc(l.benchThZvisor)}</th>`,
      `<th class="num">${esc(l.benchThDelta)}</th>`,
      hasBao ? `<th class="num">${esc(l.benchThBao)}</th>` : "",
      hasXen ? `<th class="num">${esc(l.benchThXen)}</th>` : ""
    ].filter(Boolean).join("");

    const trs = filtered.map(m => {
      const shortObj = BENCH_SHORT_LABELS[m.metric];
      const dispName = shortObj ? (state.lang === "zh" ? shortObj.zh : shortObj.en) : m.metric;
      const ohCls = `delta-${m.status || "info"}`;
      const ohTxt = (m.overhead_pct != null && m.status !== "info") ? fmtDelta(m.overhead_pct) : "—";
      const linkCase = (m.cases && (m.cases.zvisor || m.cases.el2 || m.cases.el1)) || null;
      const dataAttrs = linkCase
        ? `data-plat="${esc(linkCase.platform)}" data-name="${esc(linkCase.name)}"`
        : "";
      const tds = [
        `<td title="${esc(m.metric)}"><strong>${esc(dispName)}</strong></td>`,
        `<td class="muted">${esc(m.unit || "")}</td>`,
        hasEl1 ? `<td class="num">${esc(fmtCell(m.el1, m.unit))}</td>` : "",
        hasEl2 ? `<td class="num">${esc(fmtCell(m.el2, m.unit))}</td>` : "",
        `<td class="num"><strong>${esc(fmtCell(m.zvisor, m.unit))}</strong></td>`,
        `<td class="num ${ohCls}">${esc(ohTxt)}</td>`,
        hasBao ? `<td class="num">${fmtRefCell(m, m.bao, "Bao")}</td>` : "",
        hasXen ? `<td class="num">${fmtRefCell(m, m.xen, "Xen")}</td>` : ""
      ].filter(Boolean).join("");
      return `<tr ${dataAttrs}>${tds}</tr>`;
    }).join("");

    wrap.innerHTML = `<table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`;
    wrap.querySelectorAll("tbody tr[data-name]").forEach(tr => {
      tr.addEventListener("click", () => {
        const plat = tr.getAttribute("data-plat");
        const name = tr.getAttribute("data-name");
        window.location.hash = `#/case/${encodeURIComponent(plat)}/${encodeURIComponent(name)}`;
      });
    });
  }

  if (foot) {
    const hvRefs = pdata && pdata.hypervisor_refs;
    const parts = [];
    if (hvRefs && hvRefs.hypervisors) {
      for (const [key, info] of Object.entries(hvRefs.hypervisors)) {
        const md = (info && info.metadata) || {};
        const lbl = (info && info.label) || key;
        const details = [
          md.short_commit ? `<code>${esc(md.short_commit)}</code>` : "",
          md.board ? esc(md.board) : "",
          md.date ? esc(md.date) : ""
        ].filter(Boolean).join(" · ");
        parts.push(`<span><strong>${esc(lbl)}</strong>${details ? `: ${details}` : ""}</span>`);
      }
    }
    if (hvRefs && hvRefs.excluded && Object.keys(hvRefs.excluded).length) {
      const exList = Object.values(hvRefs.excluded).map(ex => {
        const nm = ex && ex.name ? ex.name : "";
        const rs = ex && ex.reason ? ex.reason : "";
        return `<strong>${esc(nm)}</strong> (${esc(rs)})`;
      }).join("; ");
      parts.push(`<span>${esc(l.benchRefExcluded)}: ${exList}</span>`);
    }
    foot.innerHTML = parts.join(" &nbsp;|&nbsp; ");
  }
}

const EL2_KEY_METRICS = new Set([
  "coremark.iterations_per_sec",
  "coremark_pro.linear_alg-mid-100x100-sp",
  "coremark_pro.nnet_test",
  "coremark_pro.radix2-big-64k",
  "thread_metric.preemptive",
  "thread_metric.cooperative",
  "thread_metric.interrupt_preemption",
  "thread_metric.synchronization",
  "mem.stream_copy_2m",
  "mem.tlb_page_walk_8m",
  "mmu.tlbi_refill_32p",
  "irq.vtimer_e2e_wakeup",
  "irq.vtimer_isr_to_thread",
  "smp.alu_2vcpu",
  "smp.mem_copy_2vcpu",
  "smp.cross_cpu_ipi_pingpong",
  "smp.spinlock_2cpu",
  "ipi.primitive.directed.ipis_issued",
  "psa.sha256",
  "psa.aes_256_ecb"
]);

const EL2_SHORT_LABELS = {
  "coremark.iterations_per_sec": { zh: "CoreMark 1.0 (整型)", en: "CoreMark 1.0 (Int)" },
  "coremark_pro.linear_alg-mid-100x100-sp": { zh: "CoreMark-PRO LinearAlg (FP)", en: "CoreMark-PRO LinearAlg (FP)" },
  "coremark_pro.nnet_test": { zh: "CoreMark-PRO NNet (FP/SIMD)", en: "CoreMark-PRO NNet (FP/SIMD)" },
  "coremark_pro.radix2-big-64k": { zh: "CoreMark-PRO Radix2 FFT", en: "CoreMark-PRO Radix2 FFT" },
  "thread_metric.preemptive": { zh: "Thread-Metric 抢占调度", en: "Thread-Metric Preemptive" },
  "thread_metric.cooperative": { zh: "Thread-Metric 协作调度", en: "Thread-Metric Cooperative" },
  "thread_metric.interrupt_preemption": { zh: "Thread-Metric 中断抢占", en: "Thread-Metric Int-Preempt" },
  "thread_metric.synchronization": { zh: "Thread-Metric 信号量同步", en: "Thread-Metric Sync" },
  "mem.stream_copy_2m": { zh: "STREAM 内存拷贝 2M", en: "STREAM Copy 2M" },
  "mem.tlb_page_walk_8m": { zh: "Stage-1 TLB 遍历 8M", en: "Stage-1 TLB Walk 8M" },
  "mmu.tlbi_refill_32p": { zh: "Stage-1 TLBI 32 页重填", en: "Stage-1 TLBI 32-Page Refill" },
  "irq.vtimer_e2e_wakeup": { zh: "物理定时器端到端唤醒", en: "Arch Timer E2E Wakeup" },
  "irq.vtimer_isr_to_thread": { zh: "定时器 ISR 到线程切换", en: "Timer ISR to Thread" },
  "irq.vtimer_isr_latency": { zh: "定时器 ISR 进入延迟", en: "Timer ISR Entry Latency" },
  "smp.alu_2vcpu": { zh: "SMP 2 核 ALU 吞吐", en: "SMP 2-Core ALU" },
  "smp.mem_copy_2vcpu": { zh: "SMP 2 核内存带宽", en: "SMP 2-Core Mem Copy" },
  "smp.cross_cpu_ipi_pingpong": { zh: "跨核 IPI 乒乓", en: "Cross-CPU IPI Ping-Pong" },
  "smp.spinlock_2cpu": { zh: "SMP 2 核自旋锁", en: "SMP 2-Core Spinlock" },
  "ipi.primitive.directed.ipis_issued": { zh: "定向 IPI 发送吞吐", en: "Directed IPI Throughput" },
  "psa.sha256": { zh: "PSA Crypto SHA-256", en: "PSA Crypto SHA-256" },
  "psa.aes_256_ecb": { zh: "PSA Crypto AES-256-ECB", en: "PSA Crypto AES-256-ECB" }
};

function getEl2DeltaPct(m) {
  if (m.host_delta_pct !== null && m.host_delta_pct !== undefined && Number.isFinite(Number(m.host_delta_pct))) {
    return Number(m.host_delta_pct);
  }
  if (m.el1 === null || m.el1 === undefined || m.el2 === null || m.el2 === undefined) return null;
  const e1 = Number(m.el1);
  const e2 = Number(m.el2);
  if (!Number.isFinite(e1) || !Number.isFinite(e2) || e1 === 0) return null;
  const raw = ((e2 - e1) / Math.abs(e1)) * 100.0;
  return m.better === "higher" ? -raw : raw;
}

function el2DeltaStatus(delta) {
  if (delta === null || delta === undefined || !Number.isFinite(delta)) return "info";
  if (delta <= 2.0) return "ok";
  if (delta <= 5.0) return "warn";
  return "regress";
}

function computeMedian(nums) {
  if (!nums.length) return null;
  const sorted = [...nums].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function renderEl2View() {
  state.lastListHash = "#/el2";
  const l = t();
  const app = document.getElementById("app");
  const d = state.latest || { cases: [] };
  const b = state.bench;

  // 1. Standalone EL2 functional cases (suite === "arm64_el2")
  const el2FuncAll = (d.cases || []).filter(c => c.suite === "arm64_el2");
  const funcStats = computeViewStats(el2FuncAll);
  const fs = funcStats.summary;
  const funcRate = fs.total ? (100 * fs.passed / fs.total).toFixed(1) : "0.0";
  const hasEl2Runtime = el2FuncAll.some(c => c.name.includes("el2_runtime"));

  // Platform breakdown for functional tests
  const funcByPlat = {};
  for (const c of el2FuncAll) {
    if (!funcByPlat[c.platform]) {
      funcByPlat[c.platform] = { total: 0, passed: 0, failed: 0, error: 0, not_run: 0, subPass: 0, subTot: 0 };
    }
    const st = funcByPlat[c.platform];
    st.total += 1;
    if (c.status === "passed") st.passed += 1;
    else if (c.status === "failed") st.failed += 1;
    else if (c.status === "error") st.error += 1;
    else st.not_run += 1;
    st.subPass += Number(c.subtests_passed || 0);
    st.subTot += Number(c.subtests_total || 0);
  }
  const funcPlatList = Object.keys(funcByPlat).sort();

  // 2. Standalone EL2 vs EL1 benchmark data (strictly CONFIG_ZVISOR=n)
  const platKeys = (b && b.platforms) ? Object.keys(b.platforms) : [];
  if (!state.el2BenchPlat || !platKeys.includes(state.el2BenchPlat)) {
    state.el2BenchPlat = platKeys[0] || "";
  }
  const pdata = (b && b.platforms && state.el2BenchPlat) ? b.platforms[state.el2BenchPlat] : null;
  const pairedEl2Metrics = pdata
    ? (pdata.metrics || []).filter(m => m.el1 !== null && m.el1 !== undefined && m.el2 !== null && m.el2 !== undefined)
    : [];
  const deltas = pairedEl2Metrics.map(getEl2DeltaPct).filter(v => v !== null);
  const medDelta = computeMedian(deltas);
  const okCount = deltas.filter(v => v <= 2.0).length;
  const cmMetric = pairedEl2Metrics.find(m => m.metric === "coremark.iterations_per_sec");
  const cmVal = cmMetric ? Number(cmMetric.el2) : null;
  const cmDelta = cmMetric ? getEl2DeltaPct(cmMetric) : null;

  const bareEl2BenchCases = (b && Array.isArray(b.cases))
    ? b.cases.filter(c => c.suite === "el2_benchmarks" || c.suite === "el2_zvisor_bench")
    : [];
  const bareEl2BenchPass = bareEl2BenchCases.filter(c => c.status === "passed").length;

  // 3. Upstream EL1 zero-regression baseline (host_regression)
  const hr = pdata && pdata.host_regression && Array.isArray(pdata.host_regression.rows)
    ? pdata.host_regression
    : null;
  const hrEl2Deltas = hr
    ? hr.rows.map(r => Number(r.el2_vs_vanilla_pct)).filter(v => Number.isFinite(v))
    : [];
  const hrMed = computeMedian(hrEl2Deltas);
  const hrMaxPos = hrEl2Deltas.length ? Math.max(...hrEl2Deltas) : null;

  const deltaCls = v => v === null || v === undefined ? "" : (v <= 2.0 ? "c-passed" : (v <= 5.0 ? "c-error" : "c-failed"));

  // Strictly 6 concise KPI cards on ONE row (matching Tests & Benchmarks)
  const kpiCards = [
    {
      label: l.el2KpiFunc,
      val: `${fs.passed}/${fs.total} (${funcRate}%)`,
      cls: fs.failed === 0 && fs.error === 0 && fs.total > 0 ? "c-passed" : "c-failed"
    },
    {
      label: l.el2KpiBenchCases,
      val: bareEl2BenchCases.length ? `${bareEl2BenchPass}/${bareEl2BenchCases.length}` : "-",
      cls: bareEl2BenchCases.length && bareEl2BenchPass === bareEl2BenchCases.length ? "c-passed" : ""
    },
    {
      label: l.el2KpiMedian,
      val: medDelta !== null ? fmtDelta(medDelta) : "-",
      cls: deltaCls(medDelta)
    },
    {
      label: l.el2KpiWithin2,
      val: deltas.length ? `${okCount}/${deltas.length}` : "-",
      cls: deltas.length && okCount / deltas.length >= 0.9 ? "c-passed" : ""
    },
    {
      label: l.el2KpiCoreMark,
      val: cmVal !== null ? `${Math.round(cmVal).toLocaleString()} (${fmtDelta(cmDelta)})` : "-",
      cls: deltaCls(cmDelta),
      title: cmVal !== null ? `Bare EL2: ${cmVal.toFixed(2)} vs Bare EL1: ${Number(cmMetric.el1).toFixed(2)}` : ""
    },
    {
      label: l.el2KpiZeroReg,
      val: hrMed !== null ? fmtDelta(hrMed) : "-",
      cls: deltaCls(hrMaxPos),
      title: hrMed !== null && hrMaxPos !== null ? `Median ${fmtDelta(hrMed)} · Max +${hrMaxPos.toFixed(2)}%` : ""
    }
  ];
  const kpiHtml = kpiCards.map(c =>
    `<div class="stat-card"${c.title ? ` title="${esc(c.title)}"` : ""}><div class="label">${esc(c.label)}</div><div class="value ${c.cls}">${esc(c.val)}</div></div>`
  ).join("");

  // Platform summary rows for EL2 functional tests
  const funcPlatRows = funcPlatList.map(p => {
    const st = funcByPlat[p];
    const pr = st.total ? (100 * st.passed / st.total).toFixed(1) : "0.0";
    const wp = st.total ? (100 * st.passed / st.total) : 0;
    const wf = st.total ? (100 * st.failed / st.total) : 0;
    const we = st.total ? (100 * st.error / st.total) : 0;
    const selCls = state.el2FuncPlat === p ? "selected" : "";
    return `<tr class="${selCls}" data-el2-fplat="${esc(p)}">
      <td><strong>${esc(p)}</strong></td>
      <td class="num">${st.total}</td>
      <td class="num c-passed">${st.passed}</td>
      <td class="num ${st.failed ? "c-failed" : ""}">${st.failed}</td>
      <td class="num">${st.subPass}/${st.subTot}</td>
      <td class="num">${pr}%</td>
      <td><div class="bar"><div class="bar-p" style="width:${wp}%"></div><div class="bar-f" style="width:${wf}%"></div><div class="bar-e" style="width:${we}%"></div></div></td>
    </tr>`;
  }).join("");

  const funcPlatOpts = `<option value="">${esc(l.allPlatforms)}</option>` +
    funcPlatList.map(p => `<option value="${esc(p)}"${state.el2FuncPlat === p ? " selected" : ""}>${esc(p)}</option>`).join("");

  // Category & Suite Group selectors for EL2 vs EL1 benchmarks
  const catMeta = [
    ["", l.catAll],
    ["cpu", l.catCpu],
    ["rtos", l.catRtos],
    ["mem_io", l.catMem],
    ["multi_vm_smp", l.catMulti],
    ["vmexit_irq", state.lang === "zh" ? "中断与定时器" : "IRQ & Timer"],
    ["crypto", l.catCrypto]
  ];
  const catCounts = {};
  const sgCounts = {};
  for (const m of pairedEl2Metrics) {
    catCounts[m.category] = (catCounts[m.category] || 0) + 1;
    if (m.suite_group) sgCounts[m.suite_group] = (sgCounts[m.suite_group] || 0) + 1;
  }
  const el2PlatOpts = platKeys.map(pk =>
    `<option value="${esc(pk)}"${state.el2BenchPlat === pk ? " selected" : ""}>${esc(pk)}</option>`
  ).join("");
  const el2CatOpts = catMeta
    .filter(([cid]) => cid === "" || (catCounts[cid] || 0) > 0)
    .map(([cid, clbl]) => `<option value="${esc(cid)}"${state.el2BenchCat === cid ? " selected" : ""}>${esc(clbl)}${cid ? ` (${catCounts[cid]})` : ""}</option>`)
    .join("");
  const el2SgOpts = `<option value="">${esc(l.allSuites)}</option>` +
    Object.keys(sgCounts).sort().map(sg =>
      `<option value="${esc(sg)}"${state.el2BenchSg === sg ? " selected" : ""}>${esc(sg)} (${sgCounts[sg]})</option>`
    ).join("");
  const el2ScopeOpts = [
    ["key", l.el2ScopeKey],
    ["all", `${l.el2ScopeAll} (${pairedEl2Metrics.length})`],
    ["ok", l.el2ScopeOk],
    ["warn", l.el2ScopeWarn],
    ["slow", l.el2ScopeSlow],
    ["faster", l.el2ScopeFaster]
  ].map(([sv, sl]) => `<option value="${esc(sv)}"${state.el2BenchScope === sv ? " selected" : ""}>${esc(sl)}</option>`).join("");

  // Bare-metal benchmark suite summary (el2_benchmarks, el2_zvisor_bench, el1_benchmarks, el1_zvisor_bench)
  const bareBenchAll = (b && Array.isArray(b.cases))
    ? b.cases.filter(c => ["el2_benchmarks", "el2_zvisor_bench", "el1_benchmarks", "el1_zvisor_bench"].includes(c.suite))
    : [];
  const bareBenchSuiteOpts = [
    ["el2_all", state.lang === "zh" ? `仅 EL2 性能套件 (${bareEl2BenchCases.length})` : `EL2 Bench Suites Only (${bareEl2BenchCases.length})`],
    ["el2_benchmarks", "el2_benchmarks"],
    ["el2_zvisor_bench", "el2_zvisor_bench"],
    ["all", state.lang === "zh" ? `全部裸机 EL2 + EL1 (${bareBenchAll.length})` : `All Bare EL2 + EL1 (${bareBenchAll.length})`],
    ["el1_benchmarks", "el1_benchmarks"],
    ["el1_zvisor_bench", "el1_zvisor_bench"]
  ].map(([sv, sl]) => `<option value="${esc(sv)}"${state.el2CaseSuite === sv ? " selected" : ""}>${esc(sl)}</option>`).join("");

  const hrMetaParts = hr ? [
    hr.vanilla_sha ? `vanilla <code>${esc(hr.vanilla_sha)}</code>` : "",
    hr.zvisor_sha ? `branch <code>${esc(hr.zvisor_sha)}</code>` : "",
    hr.board_id ? esc(hr.board_id) : "",
    hr.date ? esc(hr.date) : ""
  ].filter(Boolean).join(" · ") : "";

  app.innerHTML = `
    <div class="el2-banner">
      <div class="el2-banner-text">
        <strong>${esc(l.el2BannerTitle)}</strong><br/>
        <span>${esc(l.el2BannerDesc)}</span>
      </div>
      <div class="el2-banner-tags">
        <span class="el2-tag">CONFIG_ARM64_KERNEL_EL2=y</span>
        <span class="el2-tag">CONFIG_ZVISOR=n</span>
        <span class="el2-tag">HCR_EL2.E2H=0 · VM=0</span>
      </div>
    </div>

    <div class="stat-card-grid">${kpiHtml}</div>

    <div class="section">
      <div class="section-head">
        <span>${esc(l.el2FuncTitle)}</span>
        <span class="section-meta" id="el2-func-count"></span>
      </div>
      ${funcPlatList.length ? `
      <div class="table-wrap" style="margin-bottom:10px">
        <table>
          <thead>
            <tr>
              <th>${l.thPlatform}</th>
              <th class="num">${l.thTotal}</th>
              <th class="num">${l.thPassed}</th>
              <th class="num">${l.thFailed}</th>
              <th class="num">${l.thSubtests}</th>
              <th class="num">${l.thRate}</th>
              <th>${l.thDist}</th>
            </tr>
          </thead>
          <tbody id="el2-fplat-tbody">${funcPlatRows}</tbody>
        </table>
      </div>` : ""}
      <div class="controls">
        <select id="el2-f-plat">${funcPlatOpts}</select>
        <select id="el2-f-status">
          <option value="">${esc(l.allStatuses)}</option>
          <option value="passed"${state.el2FuncStatus === "passed" ? " selected" : ""}>passed</option>
          <option value="failed"${state.el2FuncStatus === "failed" ? " selected" : ""}>failed</option>
          <option value="error"${state.el2FuncStatus === "error" ? " selected" : ""}>error</option>
          <option value="not run"${state.el2FuncStatus === "not run" ? " selected" : ""}>not run</option>
        </select>
        <input id="el2-f-q" type="search" placeholder="${esc(l.searchPlaceholder)}" value="${esc(state.el2FuncQ)}" />
        <button id="el2-f-clear" type="button">${l.clearBtn}</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${l.thCase}</th>
              <th>${l.thPlatform}</th>
              <th class="num">${l.thSubtests}</th>
              <th class="num">${l.thTime}</th>
              <th>${l.thStatus}</th>
              <th>${l.thReason}</th>
            </tr>
          </thead>
          <tbody id="el2-func-tbody"></tbody>
        </table>
      </div>
      ${!hasEl2Runtime ? `<div class="el2-note">${esc(l.el2RuntimeMissingNote)}</div>` : ""}
    </div>

    <div class="section">
      <div class="section-head">
        <span>${esc(l.el2HostRegTitle)}</span>
        <span class="matrix-head-right">
          ${hr ? `<label class="el2-toggle-lbl"><input id="el2-hr-zvisor" type="checkbox"${state.el2ShowZvisorHost ? " checked" : ""} />${esc(l.el2HostRegShowZvisor)}</label>` : ""}
          ${hrMetaParts ? `<span class="section-meta">${hrMetaParts}</span>` : ""}
        </span>
      </div>
      <div class="table-wrap" id="el2-hr-wrap"></div>
      ${hr && hr.notes ? `<div class="el2-note">${esc(hr.notes)}</div>` : ""}
    </div>

    <div class="section">
      <div class="section-head">
        <span>${esc(l.el2PerfTitle)}</span>
        <span class="matrix-head-right">
          <span class="matrix-view-toggle" id="el2-bench-toggle">
            <button type="button" class="matrix-view-btn${state.el2BenchView !== "table" ? " active" : ""}" data-view="bars">${state.lang === "zh" ? "柱状图" : "Bars"}</button>
            <button type="button" class="matrix-view-btn${state.el2BenchView === "table" ? " active" : ""}" data-view="table">${state.lang === "zh" ? "表格" : "Table"}</button>
          </span>
          <span class="section-meta" id="el2-bench-count"></span>
        </span>
      </div>
      <div class="controls">
        <input id="el2-b-q" type="search" placeholder="${esc(l.benchSearchPlaceholder)}" value="${esc(state.el2BenchQ)}" />
        ${platKeys.length > 1 ? `<select id="el2-b-plat">${el2PlatOpts}</select>` : ""}
        <select id="el2-b-cat">${el2CatOpts}</select>
        <select id="el2-b-sg">${el2SgOpts}</select>
        <select id="el2-b-scope">${el2ScopeOpts}</select>
        <button id="el2-b-clear" type="button">${l.clearBtn}</button>
      </div>
      <div class="table-wrap" id="el2-bench-wrap"></div>
      <div class="el2-note">${esc(l.el2TimerQuantNote)}</div>
    </div>

    ${bareBenchAll.length ? `
    <div class="section">
      <div class="section-head">
        <span>${esc(l.el2BenchCasesTitle)}</span>
        <span class="section-meta" id="el2-bc-count"></span>
      </div>
      <div class="controls">
        <select id="el2-bc-suite">${bareBenchSuiteOpts}</select>
        <select id="el2-bc-status">
          <option value="">${esc(l.allStatuses)}</option>
          <option value="passed"${state.el2CaseStatus === "passed" ? " selected" : ""}>passed</option>
          <option value="failed"${state.el2CaseStatus === "failed" ? " selected" : ""}>failed</option>
          <option value="error"${state.el2CaseStatus === "error" ? " selected" : ""}>error</option>
        </select>
        <input id="el2-bc-q" type="search" placeholder="${esc(l.searchPlaceholder)}" value="${esc(state.el2CaseQ)}" />
        <button id="el2-bc-clear" type="button">${l.clearBtn}</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${l.thCase}</th>
              <th>${l.thSuite}</th>
              <th>${l.thPlatform}</th>
              <th class="num">${l.thTime}</th>
              <th>${l.thStatus}</th>
              <th>${l.thReason}</th>
            </tr>
          </thead>
          <tbody id="el2-bc-tbody"></tbody>
        </table>
      </div>
      <div class="pagination" id="el2-bc-pag"></div>
    </div>` : ""}

    ${buildFooterHtml(state.latest)}
  `;

  // Wire functional filters
  const fplatTbody = document.getElementById("el2-fplat-tbody");
  if (fplatTbody) {
    fplatTbody.querySelectorAll("tr").forEach(tr => {
      tr.addEventListener("click", () => {
        const clicked = tr.getAttribute("data-el2-fplat");
        state.el2FuncPlat = state.el2FuncPlat === clicked ? "" : clicked;
        document.getElementById("el2-f-plat").value = state.el2FuncPlat;
        fplatTbody.querySelectorAll("tr").forEach(r => {
          r.classList.toggle("selected", r.getAttribute("data-el2-fplat") === state.el2FuncPlat);
        });
        renderEl2FuncRows(el2FuncAll);
      });
    });
  }
  document.getElementById("el2-f-plat").addEventListener("change", e => {
    state.el2FuncPlat = e.target.value;
    if (fplatTbody) {
      fplatTbody.querySelectorAll("tr").forEach(r => {
        r.classList.toggle("selected", r.getAttribute("data-el2-fplat") === state.el2FuncPlat);
      });
    }
    renderEl2FuncRows(el2FuncAll);
  });
  document.getElementById("el2-f-status").addEventListener("change", e => {
    state.el2FuncStatus = e.target.value;
    renderEl2FuncRows(el2FuncAll);
  });
  document.getElementById("el2-f-q").addEventListener("input", e => {
    state.el2FuncQ = e.target.value;
    renderEl2FuncRows(el2FuncAll);
  });
  document.getElementById("el2-f-clear").addEventListener("click", () => {
    state.el2FuncPlat = "";
    state.el2FuncStatus = "";
    state.el2FuncQ = "";
    document.getElementById("el2-f-plat").value = "";
    document.getElementById("el2-f-status").value = "";
    document.getElementById("el2-f-q").value = "";
    if (fplatTbody) fplatTbody.querySelectorAll("tr").forEach(r => r.classList.remove("selected"));
    renderEl2FuncRows(el2FuncAll);
  });

  // Wire host_regression toggle
  const hrChk = document.getElementById("el2-hr-zvisor");
  if (hrChk) {
    hrChk.addEventListener("change", e => {
      state.el2ShowZvisorHost = e.target.checked;
      renderEl2HostRegTable(hr);
    });
  }

  // Wire EL2 vs EL1 benchmark filters
  const bPlatEl = document.getElementById("el2-b-plat");
  if (bPlatEl) {
    bPlatEl.addEventListener("change", e => {
      state.el2BenchPlat = e.target.value;
      state.el2BenchCat = "";
      state.el2BenchSg = "";
      renderEl2View();
    });
  }
  document.getElementById("el2-b-cat").addEventListener("change", e => {
    state.el2BenchCat = e.target.value;
    if (state.el2BenchCat && state.el2BenchScope === "key") {
      state.el2BenchScope = "all";
      document.getElementById("el2-b-scope").value = "all";
    }
    renderEl2BenchRows(pairedEl2Metrics);
  });
  document.getElementById("el2-b-sg").addEventListener("change", e => {
    state.el2BenchSg = e.target.value;
    if (state.el2BenchSg && state.el2BenchScope === "key") {
      state.el2BenchScope = "all";
      document.getElementById("el2-b-scope").value = "all";
    }
    renderEl2BenchRows(pairedEl2Metrics);
  });
  document.getElementById("el2-b-scope").addEventListener("change", e => {
    state.el2BenchScope = e.target.value;
    renderEl2BenchRows(pairedEl2Metrics);
  });
  document.getElementById("el2-b-q").addEventListener("input", e => {
    state.el2BenchQ = e.target.value;
    renderEl2BenchRows(pairedEl2Metrics);
  });
  document.getElementById("el2-b-clear").addEventListener("click", () => {
    state.el2BenchCat = "";
    state.el2BenchSg = "";
    state.el2BenchScope = "key";
    state.el2BenchQ = "";
    document.getElementById("el2-b-cat").value = "";
    document.getElementById("el2-b-sg").value = "";
    document.getElementById("el2-b-scope").value = "key";
    document.getElementById("el2-b-q").value = "";
    renderEl2BenchRows(pairedEl2Metrics);
  });
  document.querySelectorAll("#el2-bench-toggle .matrix-view-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      state.el2BenchView = btn.getAttribute("data-view") || "bars";
      document.querySelectorAll("#el2-bench-toggle .matrix-view-btn").forEach(b2 => {
        b2.classList.toggle("active", b2.getAttribute("data-view") === state.el2BenchView);
      });
      renderEl2BenchRows(pairedEl2Metrics);
    });
  });

  // Wire bare benchmark cases
  if (bareBenchAll.length) {
    document.getElementById("el2-bc-suite").addEventListener("change", e => {
      state.el2CaseSuite = e.target.value;
      state.el2CasePage = 1;
      renderEl2BenchCaseRows(bareBenchAll);
    });
    document.getElementById("el2-bc-status").addEventListener("change", e => {
      state.el2CaseStatus = e.target.value;
      state.el2CasePage = 1;
      renderEl2BenchCaseRows(bareBenchAll);
    });
    document.getElementById("el2-bc-q").addEventListener("input", e => {
      state.el2CaseQ = e.target.value;
      state.el2CasePage = 1;
      renderEl2BenchCaseRows(bareBenchAll);
    });
    document.getElementById("el2-bc-clear").addEventListener("click", () => {
      state.el2CaseSuite = "el2_all";
      state.el2CaseStatus = "";
      state.el2CaseQ = "";
      state.el2CasePage = 1;
      document.getElementById("el2-bc-suite").value = "el2_all";
      document.getElementById("el2-bc-status").value = "";
      document.getElementById("el2-bc-q").value = "";
      renderEl2BenchCaseRows(bareBenchAll);
    });
    renderEl2BenchCaseRows(bareBenchAll);
  }

  renderEl2FuncRows(el2FuncAll);
  renderEl2HostRegTable(hr);
  renderEl2BenchRows(pairedEl2Metrics);
}

function renderEl2FuncRows(all) {
  const l = t();
  const q = state.el2FuncQ.trim().toLowerCase();
  const filtered = all.filter(c => {
    if (state.el2FuncPlat && c.platform !== state.el2FuncPlat) return false;
    if (state.el2FuncStatus && c.status !== state.el2FuncStatus) return false;
    if (q && !`${c.name} ${c.platform} ${c.reason || ""}`.toLowerCase().includes(q)) return false;
    return true;
  });
  const cntEl = document.getElementById("el2-func-count");
  if (cntEl) cntEl.textContent = `${filtered.length} / ${all.length}`;
  const tbody = document.getElementById("el2-func-tbody");
  if (!tbody) return;
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">${l.emptyCases}</td></tr>`;
    return;
  }
  tbody.innerHTML = filtered.map(c => {
    const scls = c.status.replace(/\s+/g, "_");
    const sub = c.subtests_total ? `${c.subtests_passed}/${c.subtests_total}` : "-";
    const dur = c.execution_time ? Number(c.execution_time).toFixed(2) : "-";
    return `<tr data-plat="${esc(c.platform)}" data-name="${esc(c.name)}">
      <td class="case-name">${esc(c.name)}</td>
      <td>${esc(c.platform)}</td>
      <td class="num">${sub}</td>
      <td class="num">${dur}</td>
      <td><span class="status-badge status-${esc(scls)}">${esc(c.status)}</span></td>
      <td class="reason" title="${esc(c.reason || "")}">${esc(formatReason(c.reason))}</td>
    </tr>`;
  }).join("");
  tbody.querySelectorAll("tr").forEach(tr => {
    tr.addEventListener("click", () => {
      window.location.hash = `#/case/${encodeURIComponent(tr.getAttribute("data-plat"))}/${encodeURIComponent(tr.getAttribute("data-name"))}`;
    });
  });
}

function renderEl2HostRegTable(hr) {
  const l = t();
  const wrap = document.getElementById("el2-hr-wrap");
  if (!wrap) return;
  if (!hr || !Array.isArray(hr.rows) || !hr.rows.length) {
    wrap.innerHTML = `<div class="empty">${esc(l.el2HostRegEmpty)}</div>`;
    return;
  }
  const showZv = Boolean(state.el2ShowZvisorHost);
  const fmtPctSpan = raw => {
    const v = Number(raw);
    if (!Number.isFinite(v)) return "-";
    const cls = `delta-${el2DeltaStatus(v)}`;
    return `<span class="${cls}">${esc(fmtDelta(v))}</span>`;
  };
  const ths = [
    `<th>${esc(l.el2HostRegThMetric)}</th>`,
    `<th class="num">${esc(l.el2HostRegThVanilla)} (ns)</th>`,
    `<th class="num">${esc(l.el2HostRegThOffEl1)} (ns)</th>`,
    `<th class="num">EL1 Δ%</th>`,
    `<th class="num">${esc(l.el2HostRegThOffEl2)} (ns)</th>`,
    `<th class="num">EL2 Δ%</th>`,
    showZv ? `<th class="num">${esc(l.el2HostRegThHostEl2)} (ns)</th>` : "",
    showZv ? `<th class="num">Host Δ%</th>` : ""
  ].filter(Boolean).join("");
  const trs = hr.rows.map(r => {
    const tds = [
      `<td><strong>${esc(r.metric)}</strong></td>`,
      `<td class="num">${esc(fmtBenchVal(r.vanilla_el1_ns, "ns"))}</td>`,
      `<td class="num">${esc(fmtBenchVal(r.zvisor_off_el1_ns, "ns"))}</td>`,
      `<td class="num">${fmtPctSpan(r.zvisor_off_vs_vanilla_pct)}</td>`,
      `<td class="num"><strong>${esc(fmtBenchVal(r.zvisor_off_el2_ns, "ns"))}</strong></td>`,
      `<td class="num">${fmtPctSpan(r.el2_vs_vanilla_pct)}</td>`,
      showZv ? `<td class="num muted">${esc(fmtBenchVal(r.zvisor_host_el2_ns, "ns"))}</td>` : "",
      showZv ? `<td class="num">${fmtPctSpan(r.host_vs_vanilla_pct)}</td>` : ""
    ].filter(Boolean).join("");
    return `<tr style="cursor:default">${tds}</tr>`;
  }).join("");
  wrap.innerHTML = `<table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`;
}

function renderEl2BenchRows(all) {
  const l = t();
  const wrap = document.getElementById("el2-bench-wrap");
  const cntEl = document.getElementById("el2-bench-count");
  if (!wrap) return;
  const q = state.el2BenchQ.trim().toLowerCase();

  let filtered = all.filter(m => {
    const d = getEl2DeltaPct(m);
    if (state.el2BenchScope === "key" && !EL2_KEY_METRICS.has(m.metric)) return false;
    if (state.el2BenchScope === "ok" && (d === null || d > 2.0)) return false;
    if (state.el2BenchScope === "warn" && (d === null || d <= 2.0 || d > 5.0)) return false;
    if (state.el2BenchScope === "slow" && (d === null || d <= 5.0)) return false;
    if (state.el2BenchScope === "faster" && (d === null || d >= -2.0)) return false;
    if (state.el2BenchCat && m.category !== state.el2BenchCat) return false;
    if (state.el2BenchSg && m.suite_group !== state.el2BenchSg) return false;
    if (q) {
      const sl = EL2_SHORT_LABELS[m.metric] || BENCH_SHORT_LABELS[m.metric];
      const hay = `${m.metric} ${m.label || ""} ${sl ? sl.zh + " " + sl.en : ""} ${m.suite_group || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (!filtered.length && state.el2BenchScope === "key" && !q) {
    filtered = all.slice(0, 16);
  }
  if (cntEl) cntEl.textContent = `${filtered.length} / ${all.length}`;
  if (!filtered.length) {
    wrap.innerHTML = `<div class="empty">${l.emptyCases}</div>`;
    return;
  }

  const getDisp = m => {
    const obj = EL2_SHORT_LABELS[m.metric] || BENCH_SHORT_LABELS[m.metric];
    return obj ? (state.lang === "zh" ? obj.zh : obj.en) : m.metric;
  };
  const getLink = m => (m.cases && (m.cases.el2 || m.cases.el1)) || null;

  if (state.el2BenchView !== "table") {
    const legend = `<div class="matrix-legend">
      <span class="matrix-legend-item"><i class="matrix-dot mbar-el1"></i>${esc(l.benchThEl1)}</span>
      <span class="matrix-legend-item"><i class="matrix-dot mbar-el2"></i>${esc(l.benchThEl2)}</span>
    </div>`;
    const cards = filtered.map(m => {
      const e1 = Number(m.el1);
      const e2 = Number(m.el2);
      const maxVal = Math.max(e1, e2, 1e-9);
      const w1 = e1 === 0 ? 4 : Math.max(4, Math.min(100, (e1 / maxVal) * 100));
      const w2 = e2 === 0 ? 4 : Math.max(4, Math.min(100, (e2 / maxVal) * 100));
      const d = getEl2DeltaPct(m);
      const dCls = `delta-${el2DeltaStatus(d)}`;
      const dirHint = m.better === "lower"
        ? (state.lang === "zh" ? "↓ 越低越好" : "↓ lower")
        : (state.lang === "zh" ? "↑ 越高越好" : "↑ higher");
      const lc = getLink(m);
      const attrs = lc ? `data-plat="${esc(lc.platform)}" data-name="${esc(lc.name)}"` : "";
      const bv = m.build_version && m.build_version.zephyr_sha ? m.build_version.zephyr_sha.slice(0, 8) : "";
      return `<div class="matrix-card" ${attrs} title="${esc(m.metric)}${bv ? ` (${bv})` : ""}">
        <div class="matrix-card-head">
          <div class="matrix-card-title">${esc(getDisp(m))}<span class="matrix-card-unit">${esc(m.unit || "")} · ${esc(dirHint)}</span></div>
          <div class="matrix-card-badges">
            <span class="matrix-badge ${dCls}">${d !== null ? esc(fmtDelta(d)) : "-"}</span>
          </div>
        </div>
        <div class="mbar-rows">
          <div class="mbar-row">
            <span class="mbar-lbl">Bare EL1</span>
            <div class="mbar-track"><div class="mbar-fill mbar-el1" style="width:${w1.toFixed(1)}%"></div></div>
            <span class="mbar-val">${esc(fmtBenchVal(e1, m.unit))}</span>
          </div>
          <div class="mbar-row">
            <span class="mbar-lbl">Bare EL2</span>
            <div class="mbar-track"><div class="mbar-fill mbar-el2" style="width:${w2.toFixed(1)}%"></div></div>
            <span class="mbar-val"><strong>${esc(fmtBenchVal(e2, m.unit))}</strong></span>
          </div>
        </div>
      </div>`;
    }).join("");
    wrap.innerHTML = `<div style="padding:10px">${legend}<div class="matrix-bar-grid">${cards}</div></div>`;
    wrap.querySelectorAll(".matrix-card[data-name]").forEach(card => {
      card.addEventListener("click", () => {
        window.location.hash = `#/case/${encodeURIComponent(card.getAttribute("data-plat"))}/${encodeURIComponent(card.getAttribute("data-name"))}`;
      });
    });
  } else {
    const ths = [
      `<th>${esc(l.benchThMetric)}</th>`,
      `<th>${esc(l.benchThSuite)}</th>`,
      `<th>${esc(l.benchThUnit)}</th>`,
      `<th class="num">${esc(l.benchThEl1)}</th>`,
      `<th class="num">${esc(l.benchThEl2)}</th>`,
      `<th class="num">${esc(l.benchThHostDelta)}</th>`,
      `<th>${esc(l.benchThBuild)}</th>`
    ].join("");
    const trs = filtered.map(m => {
      const d = getEl2DeltaPct(m);
      const dCls = `delta-${el2DeltaStatus(d)}`;
      const lc = getLink(m);
      const attrs = lc ? `data-plat="${esc(lc.platform)}" data-name="${esc(lc.name)}"` : "";
      const bv = m.build_version && m.build_version.zephyr_sha
        ? `${m.build_version.zephyr_sha.slice(0, 8)} (${(m.build_version.date || "").slice(5)})`
        : "-";
      return `<tr ${attrs} title="${esc(m.metric)}">
        <td><strong>${esc(getDisp(m))}</strong></td>
        <td class="muted">${esc(m.suite_group || "")}</td>
        <td class="muted">${esc(m.unit || "")}</td>
        <td class="num">${esc(fmtBenchVal(m.el1, m.unit))}</td>
        <td class="num"><strong>${esc(fmtBenchVal(m.el2, m.unit))}</strong></td>
        <td class="num ${dCls}">${d !== null ? esc(fmtDelta(d)) : "-"}</td>
        <td class="muted">${esc(bv)}</td>
      </tr>`;
    }).join("");
    wrap.innerHTML = `<table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`;
    wrap.querySelectorAll("tbody tr[data-name]").forEach(tr => {
      tr.addEventListener("click", () => {
        window.location.hash = `#/case/${encodeURIComponent(tr.getAttribute("data-plat"))}/${encodeURIComponent(tr.getAttribute("data-name"))}`;
      });
    });
  }
}

function renderEl2BenchCaseRows(all) {
  const l = t();
  const q = state.el2CaseQ.trim().toLowerCase();
  const filtered = all.filter(c => {
    if (state.el2CaseSuite === "el2_all" && !["el2_benchmarks", "el2_zvisor_bench"].includes(c.suite)) return false;
    if (state.el2CaseSuite && !["el2_all", "all"].includes(state.el2CaseSuite) && c.suite !== state.el2CaseSuite) return false;
    if (state.el2CaseStatus && c.status !== state.el2CaseStatus) return false;
    if (q && !`${c.name} ${c.suite} ${c.reason || ""}`.toLowerCase().includes(q)) return false;
    return true;
  });
  const total = filtered.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  state.el2CasePage = Math.min(Math.max(1, state.el2CasePage), pages);
  const start = (state.el2CasePage - 1) * PAGE_SIZE;
  const slice = filtered.slice(start, start + PAGE_SIZE);

  const cntEl = document.getElementById("el2-bc-count");
  if (cntEl) cntEl.textContent = `${total} / ${all.length}`;
  const tbody = document.getElementById("el2-bc-tbody");
  if (!tbody) return;
  if (!slice.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">${l.emptyCases}</td></tr>`;
  } else {
    tbody.innerHTML = slice.map(c => {
      const scls = c.status.replace(/\s+/g, "_");
      const dur = c.execution_time ? Number(c.execution_time).toFixed(2) : "-";
      return `<tr data-plat="${esc(c.platform)}" data-name="${esc(c.name)}">
        <td class="case-name">${esc(c.name)}</td>
        <td>${esc(c.suite)}</td>
        <td>${esc(c.platform)}</td>
        <td class="num">${dur}</td>
        <td><span class="status-badge status-${esc(scls)}">${esc(c.status)}</span></td>
        <td class="reason" title="${esc(c.reason || "")}">${esc(formatReason(c.reason))}</td>
      </tr>`;
    }).join("");
    tbody.querySelectorAll("tr").forEach(tr => {
      tr.addEventListener("click", () => {
        window.location.hash = `#/case/${encodeURIComponent(tr.getAttribute("data-plat"))}/${encodeURIComponent(tr.getAttribute("data-name"))}`;
      });
    });
  }
  const pag = document.getElementById("el2-bc-pag");
  if (pag) {
    pag.innerHTML = `
      <button id="el2-pg-first" type="button" ${state.el2CasePage <= 1 ? "disabled" : ""}>${l.first}</button>
      <button id="el2-pg-prev" type="button" ${state.el2CasePage <= 1 ? "disabled" : ""}>${l.prev}</button>
      <span>${l.pageOf(state.el2CasePage, pages, total)}</span>
      <button id="el2-pg-next" type="button" ${state.el2CasePage >= pages ? "disabled" : ""}>${l.next}</button>
      <button id="el2-pg-last" type="button" ${state.el2CasePage >= pages ? "disabled" : ""}>${l.last}</button>
    `;
    document.getElementById("el2-pg-first").addEventListener("click", () => { state.el2CasePage = 1; renderEl2BenchCaseRows(all); });
    document.getElementById("el2-pg-prev").addEventListener("click", () => { state.el2CasePage--; renderEl2BenchCaseRows(all); });
    document.getElementById("el2-pg-next").addEventListener("click", () => { state.el2CasePage++; renderEl2BenchCaseRows(all); });
    document.getElementById("el2-pg-last").addEventListener("click", () => { state.el2CasePage = pages; renderEl2BenchCaseRows(all); });
  }
}

function route() {
  if (!state.latest) return;
  renderTopBar();
  const hash = window.location.hash || "";
  const m = hash.match(/^#\/case\/([^/]+)\/(.+)$/);
  if (m) {
    renderCaseDetail(decodeURIComponent(m[1]), decodeURIComponent(m[2]));
  } else if (hash.startsWith("#/el2")) {
    renderEl2View();
  } else if (hash.startsWith("#/benchmarks")) {
    renderBenchmarksView();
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
      const back = document.getElementById("back-link");
      window.location.hash = (back && back.getAttribute("href")) || "#/";
    }
    return;
  }
  if (inInput || e.metaKey || e.ctrlKey || e.altKey) return;

  if (e.key === "/") {
    const q = document.getElementById("q") || document.getElementById("el2-b-q") || document.getElementById("bench-q");
    if (q) {
      e.preventDefault();
      q.focus();
      q.select();
    }
    return;
  }
  if (e.key === "q" && window.location.hash.startsWith("#/case/")) {
    e.preventDefault();
    const back = document.getElementById("back-link");
    window.location.hash = (back && back.getAttribute("href")) || "#/";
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

  const [latestRes, histRes, benchRes, benchHistRes] = await Promise.all([
    fetch("data/latest.json", { cache: "no-store" }),
    fetch("data/history.json", { cache: "no-store" }).catch(() => null),
    fetch("data/benchmarks_latest.json", { cache: "no-store" }).catch(() => null),
    fetch("data/benchmarks_history.json", { cache: "no-store" }).catch(() => null)
  ]);
  state.latest = await latestRes.json();
  state.history = histRes && histRes.ok ? await histRes.json() : [];
  state.bench = benchRes && benchRes.ok ? await benchRes.json() : null;
  state.benchHistory = benchHistRes && benchHistRes.ok ? await benchHistRes.json() : [];

  let hasInitialCaseFilter = false;
  try {
    const params = new URLSearchParams(window.location.search);
    const paramPlat = (params.get("platform") || params.get("target") || "").trim();
    if (paramPlat && state.latest.cases.some(c => platformMatches(c.platform, paramPlat))) {
      state.platform = paramPlat.toLowerCase() === "rock5b" ? "rock_5b_plus/rk3588/smp" : paramPlat;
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


def is_qemu_platform(plat: str) -> bool:
    return "qemu" in (plat or "").lower()


def summarize_reason(raw: str, max_len: int = 160) -> str:
    """Collapse multi-line CMake/build error traces into a concise single sentence."""
    if not raw:
        return ""
    lines = [ln.strip() for ln in str(raw).splitlines() if ln.strip()]
    if not lines:
        return ""
    picked = ""
    for idx, ln in enumerate(lines):
        if "CMake Error" in ln or "sysbuild_extensions.cmake" in ln:
            for nxt in lines[idx + 1 :]:
                if nxt.startswith("Call Stack") or nxt.startswith("-- "):
                    break
                if nxt:
                    picked = nxt
                    break
            if picked:
                break
    if not picked:
        for ln in lines:
            low = ln.lower()
            if any(tok in low for tok in ("error:", "fatal error:", "failed")) and not ln.startswith("Call Stack"):
                picked = ln
                break
    if not picked:
        picked = lines[0]
    picked = " ".join(picked.split())
    return picked if len(picked) <= max_len else picked[: max_len - 3] + "..."


def normalize_case_record(case: dict) -> dict:
    norm = dict(case)
    norm["platform"] = normalize_platform(norm.get("platform", ""))
    if norm.get("reason"):
        norm["reason"] = summarize_reason(norm["reason"])
    name = norm.get("name", "")
    suite = norm.get("suite", "")
    if name.startswith("el1.benchmark.") and suite == "el2_benchmarks":
        norm["suite"] = "el1_benchmarks"
    elif name.startswith("el1.zvisor_bench.") and suite == "el2_zvisor_bench":
        norm["suite"] = "el1_zvisor_bench"
    return norm


def split_functional_and_benchmark_cases(cases: list[dict]) -> tuple[list[dict], list[dict]]:
    functional: list[dict] = []
    benchmarks: list[dict] = []
    for raw in cases:
        c = normalize_case_record(raw)
        if is_benchmark_case(c.get("suite", ""), c.get("name", "")):
            # Benchmarks are strictly hardware-only; drop any QEMU benchmark entries.
            if is_qemu_platform(c.get("platform", "")):
                continue
            benchmarks.append(c)
        else:
            functional.append(c)
    return functional, benchmarks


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
            raw_name = ts.get("name", "")
            explicit_suite = ts.get("suite")
            if explicit_suite:
                suite = explicit_suite
            elif raw_path.startswith("cases/smoke"):
                suite = "smoke"
            elif raw_path.startswith("cases/arm64_el2"):
                suite = "arm64_el2"
            elif raw_path.startswith("cases/arm64_virt"):
                suite = "arm64_virt"
            elif raw_path.startswith("cases/multi_vm"):
                suite = "multi_vm"
            elif raw_path.startswith("cases/all_cpus"):
                suite = "all_cpus"
            elif raw_path.startswith("cases/zvisor_bench") or raw_name.startswith("zvisor.zvisor_bench."):
                suite = "zvisor_bench"
            elif "zvisor-benchmark" in raw_path or "benchmarks/suites" in raw_path or raw_name.startswith(("zvisor_bench.", "el1.zvisor_bench.", "el2.zvisor_bench.")):
                suite = "el1_zvisor_bench" if raw_name.startswith("el1.") else "el2_zvisor_bench"
            elif raw_path.startswith("tests/benchmarks/"):
                suite = "el1_benchmarks" if raw_name.startswith("el1.") else "el2_benchmarks"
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
                "reason": summarize_reason(ts.get("reason") or ""),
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
    incoming_norm = [normalize_case_record(c) for c in incoming_cases]
    incoming_plats = {c["platform"] for c in incoming_norm}
    dedup: dict[tuple[str, str], dict] = {}
    for c in base_cases:
        norm = normalize_case_record(c)
        if replace_incoming_platforms and norm["platform"] in incoming_plats:
            continue
        dedup[(norm["name"], norm["platform"])] = norm
    for c in incoming_norm:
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


def load_hw_logs_dir(hw_logs_dir: Path | None, cases: list[dict]) -> dict[tuple[str, str], str]:
    loaded: dict[tuple[str, str], str] = {}
    if hw_logs_dir is None or not hw_logs_dir.is_dir():
        return loaded
    for c in cases:
        name = c.get("name", "")
        plat = normalize_platform(c.get("platform", ""))
        if not name or not plat:
            continue
        raw_slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        candidates = [hw_logs_dir / f"{raw_slug}.log"]
        alt_slug = sanitize_slug(name)
        if alt_slug != raw_slug:
            candidates.append(hw_logs_dir / f"{alt_slug}.log")
        for cand in candidates:
            if cand.is_file():
                try:
                    text = cand.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if text.strip():
                    loaded[(name, plat)] = text
                    break
    return loaded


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
        tail = c.pop("log_tail", None)
        text = logs_map.get(key) or tail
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
    parser.add_argument("--reuse-benchmarks-latest", type=Path, default=None)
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
    parser.add_argument("--hw-logs-dir", type=Path, default=None)
    parser.add_argument("--hw-meta-json", type=Path, default=None)
    parser.add_argument("--hw-history-in", type=Path, default=None)
    parser.add_argument("--bench-history-in", type=Path, default=None)
    parser.add_argument("--xen-ref", type=Path, default=None)
    parser.add_argument("--hypervisor-refs", type=Path, default=None)
    parser.add_argument("--footprint-json", type=Path, default=None)
    parser.add_argument("--host-regression-json", type=Path, default=None)
    parser.add_argument("--el2-breakdown-json", type=Path, default=None)
    parser.add_argument("--build-provenance-json", type=Path, default=None)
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

    prev_bench_cases: list[dict] = []
    if args.reuse_benchmarks_latest and args.reuse_benchmarks_latest.is_file():
        try:
            prev_bdoc = json.loads(args.reuse_benchmarks_latest.read_text(encoding="utf-8"))
            _, prev_bench_cases = split_functional_and_benchmark_cases(prev_bdoc.get("cases") or [])
        except Exception:
            prev_bench_cases = []

    if has_reuse and args.reuse_latest is not None:
        prev = json.loads(args.reuse_latest.read_text(encoding="utf-8"))
        base_func, migrated_bench = split_functional_and_benchmark_cases(prev.get("cases") or [])
        base_bench = merge_cases(migrated_bench, prev_bench_cases, replace_incoming_platforms=False)
        raw_incoming = load_twister_cases(merge_paths, extra_case_meta=hw_meta) if merge_paths else []
        inc_func, inc_bench = split_functional_and_benchmark_cases(raw_incoming)
        functional_cases = (
            merge_cases(base_func, inc_func, replace_incoming_platforms=not args.merge_cases)
            if inc_func
            else base_func
        )
        benchmark_cases = (
            merge_cases(base_bench, inc_bench, replace_incoming_platforms=not args.merge_cases)
            if inc_bench
            else base_bench
        )
        has_fresh_func = bool(inc_func)
        has_fresh_bench = bool(inc_bench)
        latest = build_latest_payload(
            cases=functional_cases,
            run_date=hw_meta.get("run_date") if (has_fresh_func and hw_meta.get("run_date")) else (default_date if has_fresh_func else prev.get("run_date")) or default_date,
            generated_at_utc=hw_meta.get("generated_at_utc") if (has_fresh_func and hw_meta.get("generated_at_utc")) else (default_utc if has_fresh_func else prev.get("generated_at_utc")) or default_utc,
            generated_at_cst=hw_meta.get("generated_at_cst") if (has_fresh_func and hw_meta.get("generated_at_cst")) else (default_cst if has_fresh_func else prev.get("generated_at_cst")) or default_cst,
            zephyr_sha=(hw_meta.get("zephyr_sha") if has_fresh_func else None) or prev.get("zephyr_sha") or args.zephyr_sha,
            repo_sha=(hw_meta.get("repo_sha") if has_fresh_func else None) or prev.get("repo_sha") or args.repo_sha,
            run_url=(hw_meta.get("run_url") if has_fresh_func else None) or prev.get("run_url") or args.run_url,
        )
        bench_meta = {
            "run_date": (hw_meta.get("run_date") if has_fresh_bench else None) or (default_date if has_fresh_bench else latest.get("run_date")) or default_date,
            "generated_at_utc": (hw_meta.get("generated_at_utc") if has_fresh_bench else None) or (default_utc if has_fresh_bench else latest.get("generated_at_utc")) or default_utc,
            "generated_at_cst": (hw_meta.get("generated_at_cst") if has_fresh_bench else None) or (default_cst if has_fresh_bench else latest.get("generated_at_cst")) or default_cst,
            "zephyr_sha": (hw_meta.get("zephyr_sha") if has_fresh_bench else None) or latest.get("zephyr_sha") or args.zephyr_sha,
            "repo_sha": (hw_meta.get("repo_sha") if has_fresh_bench else None) or latest.get("repo_sha") or args.repo_sha,
            "run_url": (hw_meta.get("run_url") if has_fresh_bench else None) or latest.get("run_url") or args.run_url,
        }
        history: list[dict] = []
        if args.history_in and args.history_in.is_file():
            try:
                loaded = json.loads(args.history_in.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    history = loaded
            except Exception:
                history = []
    else:
        raw_base = load_twister_cases(args.twister_jsons or [])
        base_func, base_bench = split_functional_and_benchmark_cases(raw_base)
        migrated_bench: list[dict] = []
        if args.preserve_other_platforms and args.preserve_other_platforms.is_file():
            try:
                prev_doc = json.loads(args.preserve_other_platforms.read_text(encoding="utf-8"))
                prev_func, migrated_bench = split_functional_and_benchmark_cases(prev_doc.get("cases") or [])
                base_plats = {c["platform"] for c in base_func}
                base_has_qemu = any(is_qemu_platform(p) for p in base_plats)
                preserved = []
                for norm in prev_func:
                    if norm["platform"] in base_plats:
                        continue
                    if base_has_qemu and is_qemu_platform(norm["platform"]):
                        continue
                    preserved.append(norm)
                base_func = preserved + base_func
            except Exception:
                pass
        base_bench = merge_cases(migrated_bench, merge_cases(prev_bench_cases, base_bench, replace_incoming_platforms=False), replace_incoming_platforms=False)
        raw_incoming = load_twister_cases(merge_paths, extra_case_meta=hw_meta) if merge_paths else []
        inc_func, inc_bench = split_functional_and_benchmark_cases(raw_incoming)
        functional_cases = (
            merge_cases(base_func, inc_func, replace_incoming_platforms=not args.merge_cases)
            if inc_func
            else base_func
        )
        benchmark_cases = (
            merge_cases(base_bench, inc_bench, replace_incoming_platforms=not args.merge_cases)
            if inc_bench
            else base_bench
        )
        latest = build_latest_payload(
            cases=functional_cases,
            run_date=hw_meta.get("run_date") if (not base_func and hw_meta.get("run_date")) else default_date,
            generated_at_utc=hw_meta.get("generated_at_utc") if (not base_func and hw_meta.get("generated_at_utc")) else default_utc,
            generated_at_cst=hw_meta.get("generated_at_cst") if (not base_func and hw_meta.get("generated_at_cst")) else default_cst,
            zephyr_sha=hw_meta.get("zephyr_sha") if (not base_func and hw_meta.get("zephyr_sha")) else args.zephyr_sha,
            repo_sha=hw_meta.get("repo_sha") if (not base_func and hw_meta.get("repo_sha")) else args.repo_sha,
            run_url=hw_meta.get("run_url") if (not base_func and hw_meta.get("run_url")) else args.run_url,
        )
        bench_meta = {
            "run_date": hw_meta.get("run_date") or latest.get("run_date") or default_date,
            "generated_at_utc": hw_meta.get("generated_at_utc") or latest.get("generated_at_utc") or default_utc,
            "generated_at_cst": hw_meta.get("generated_at_cst") or latest.get("generated_at_cst") or default_cst,
            "zephyr_sha": hw_meta.get("zephyr_sha") or latest.get("zephyr_sha") or args.zephyr_sha,
            "repo_sha": hw_meta.get("repo_sha") or latest.get("repo_sha") or args.repo_sha,
            "run_url": hw_meta.get("run_url") or latest.get("run_url") or args.run_url,
        }
        hist_src = args.history_in or args.hw_history_in
        history = update_history(hist_src, latest)

    data_dir = args.out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    logs_map = load_logs_maps(args.logs_jsons or [])
    hw_log_dirs: list[Path] = []
    if args.hw_logs_dir and args.hw_logs_dir.is_dir():
        hw_log_dirs.append(args.hw_logs_dir)
    for mp in merge_paths:
        auto_logs = mp.parent / "logs"
        if auto_logs.is_dir() and auto_logs not in hw_log_dirs:
            hw_log_dirs.append(auto_logs)
    for hdir in hw_log_dirs:
        logs_map.update(load_hw_logs_dir(hdir, raw_incoming))
    all_cases_for_logs = functional_cases + benchmark_cases
    logs_count = materialize_case_logs(all_cases_for_logs, args.out_dir, logs_map, args.reuse_logs_tar)

    default_xen_ref = Path(__file__).resolve().parent.parent / "data" / "xen_reference.json"
    xen_ref_path = args.xen_ref if args.xen_ref is not None else (default_xen_ref if default_xen_ref.is_file() else None)
    xen_ref = load_optional_json(xen_ref_path)
    default_hv_refs = Path(__file__).resolve().parent.parent / "data" / "hypervisor_references.json"
    hv_refs_path = (
        args.hypervisor_refs
        if args.hypervisor_refs is not None
        else (default_hv_refs if default_hv_refs.is_file() else None)
    )
    hv_refs = load_optional_json(hv_refs_path)
    fp_data = load_optional_json(args.footprint_json)
    default_hr = Path(__file__).resolve().parent.parent / "data" / "host_regression.json"
    hr_path = args.host_regression_json if args.host_regression_json is not None else (default_hr if default_hr.is_file() else None)
    hr_data = load_optional_json(hr_path)
    default_bd = Path(__file__).resolve().parent.parent / "data" / "el2_breakdown.json"
    bd_path = args.el2_breakdown_json if args.el2_breakdown_json is not None else (default_bd if default_bd.is_file() else None)
    bd_data = load_optional_json(bd_path)
    default_prov = Path(__file__).resolve().parent.parent / "data" / "build_provenance.json"
    prov_path = args.build_provenance_json if args.build_provenance_json is not None else (default_prov if default_prov.is_file() else None)
    prov_data = load_optional_json(prov_path)

    bench_latest = extract_benchmarks(
        benchmark_cases,
        logs_dir=args.out_dir,
        logs_map=logs_map,
        run_date=bench_meta["run_date"],
        generated_at_utc=bench_meta["generated_at_utc"],
        generated_at_cst=bench_meta["generated_at_cst"],
        zephyr_sha=bench_meta["zephyr_sha"],
        repo_sha=bench_meta["repo_sha"],
        run_url=bench_meta["run_url"],
        xen_ref=xen_ref,
        hypervisor_refs=hv_refs if isinstance(hv_refs, dict) else None,
        footprint_data=fp_data if isinstance(fp_data, list) else None,
        host_regression_data=hr_data if isinstance(hr_data, dict) else None,
        el2_breakdown_data=bd_data if isinstance(bd_data, dict) else None,
        build_provenance_data=prov_data if isinstance(prov_data, dict) else None,
        silicon_only=True,
    )
    bench_cases_payload = build_latest_payload(
        cases=benchmark_cases,
        run_date=bench_meta["run_date"],
        generated_at_utc=bench_meta["generated_at_utc"],
        generated_at_cst=bench_meta["generated_at_cst"],
        zephyr_sha=bench_meta["zephyr_sha"],
        repo_sha=bench_meta["repo_sha"],
        run_url=bench_meta["run_url"],
    )
    bench_latest["summary"] = bench_cases_payload["summary"]
    bench_latest["by_suite"] = bench_cases_payload["by_suite"]
    bench_latest["cases"] = benchmark_cases
    bench_history = update_benchmarks_history(args.bench_history_in, bench_latest)

    (data_dir / "latest.json").write_text(json.dumps(latest, indent=2), encoding="utf-8")
    (data_dir / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
    (data_dir / "benchmarks_latest.json").write_text(json.dumps(bench_latest, indent=2), encoding="utf-8")
    (data_dir / "benchmarks_history.json").write_text(json.dumps(bench_history, indent=2), encoding="utf-8")
    (args.out_dir / "index.html").write_text(HTML_TEMPLATE, encoding="utf-8")
    (args.out_dir / ".nojekyll").write_text("", encoding="utf-8")
    write_scorecards(latest, history, args.out_dir)

    s = latest["summary"]
    bs = bench_latest["summary"]
    plats = sorted({c["platform"] for c in functional_cases})
    b_total = sum((p.get("kpis") or {}).get("total_metrics", 0) for p in (bench_latest.get("platforms") or {}).values())
    print(
        f"Built unified static Pages site in {args.out_dir}: "
        f"tests={s['passed']}/{s['total']} ({s['pass_rate']}%), "
        f"hw_benchmarks={bs['passed']}/{bs['total']} ({b_total} metrics), "
        f"platforms={plats}, logs={logs_count}, history entries={len(history)}"
    )


if __name__ == "__main__":
    main()
