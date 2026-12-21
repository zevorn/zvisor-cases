import argparse
import html
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

CARD_WIDTH = 840
PAD_X = 24
CONTENT_WIDTH = CARD_WIDTH - (PAD_X * 2)

FONT_SANS = (
    '-apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", '
    "Helvetica, Arial, sans-serif"
)
FONT_MONO = (
    'ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, '
    '"Liberation Mono", monospace'
)

THEMES = {
    "light": {
        "bg": "#ffffff",
        "surface": "#f6f8fa",
        "border": "#d0d7de",
        "border_subtle": "#e5e9ee",
        "text": "#1f2328",
        "text_muted": "#59636e",
        "green": "#1a7f37",
        "green_bg": "#dafbe1",
        "red": "#cf222e",
        "red_bg": "#ffebe9",
        "amber": "#9a6700",
        "amber_bg": "#fff8c5",
        "blue": "#0969da",
        "blue_bg": "#ddf4ff",
        "purple": "#8250df",
        "purple_bg": "#fbefff",
        "track": "#eaeef2",
        "grid": "#d8dee4",
    },
    "dark": {
        "bg": "#0d1117",
        "surface": "#161b22",
        "border": "#30363d",
        "border_subtle": "#21262d",
        "text": "#e6edf3",
        "text_muted": "#8b949e",
        "green": "#3fb950",
        "green_bg": "#12261e",
        "red": "#f85149",
        "red_bg": "#321618",
        "amber": "#d29922",
        "amber_bg": "#2d2210",
        "blue": "#58a6ff",
        "blue_bg": "#122236",
        "purple": "#bc8cff",
        "purple_bg": "#241938",
        "track": "#21262d",
        "grid": "#30363d",
    },
}

PLATFORM_ORDER = {
    "qemu_cortex_a53/el2": 0,
    "qemu_cortex_a53/smp_el2": 1,
    "rock_5b_plus/rk3588/smp": 2,
}

BENCH_SCORECARD_METRICS = (
    ("coremark.iterations_per_sec", "CoreMark", "iter/s", "higher"),
    ("thread_metric.preemptive", "Thread-Metric", "ops", "higher"),
    ("irq.vtimer_e2e_wakeup", "vTimer Wakeup", "ns", "lower"),
    ("mem.stream_copy_2m", "Mem Copy 2M", "MiB/s", "higher"),
    ("smp.alu_2vcpu", "SMP 2-vCPU", "ops/s", "higher"),
    ("vmexit.hvc.psci_version", "HVC Trap", "ns", "lower"),
)


def _esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _fmt_int(value: int) -> str:
    return f"{int(value):,}"


def _rate_color(rate: float, palette: dict[str, str]) -> str:
    if rate >= 90.0:
        return palette["green"]
    if rate >= 70.0:
        return palette["amber"]
    return palette["red"]


def _rate_bg(rate: float, palette: dict[str, str]) -> str:
    if rate >= 90.0:
        return palette["green_bg"]
    if rate >= 70.0:
        return palette["amber_bg"]
    return palette["red_bg"]


def _is_qemu_platform(platform: str) -> bool:
    return "qemu" in platform.lower()


def _extract_platforms(latest: dict, targets: dict | list | None = None) -> list[dict]:
    if isinstance(targets, list) and targets:
        rows = []
        for entry in targets:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("platform") or entry.get("name") or "").strip()
            if not name:
                continue
            total = int(entry.get("total", 0))
            passed = int(entry.get("passed", 0))
            failed = int(entry.get("failed", 0))
            error = int(entry.get("error", 0))
            not_run = int(entry.get("not_run", max(0, total - passed - failed - error)))
            rows.append(
                {
                    "platform": name,
                    "total": total,
                    "passed": passed,
                    "failed": failed,
                    "error": error,
                    "not_run": not_run,
                    "rate": (100.0 * passed / total) if total else 0.0,
                }
            )
        if rows:
            return sorted(
                rows,
                key=lambda r: (
                    PLATFORM_ORDER.get(r["platform"], 10 if _is_qemu_platform(r["platform"]) else 20),
                    r["platform"],
                ),
            )

    if isinstance(targets, dict) and targets:
        source = targets.get("targets") if isinstance(targets.get("targets"), dict) else targets
        rows = []
        for name, entry in source.items():
            if not isinstance(entry, dict):
                continue
            total = int(entry.get("total", 0))
            passed = int(entry.get("passed", 0))
            failed = int(entry.get("failed", 0))
            error = int(entry.get("error", 0))
            not_run = int(entry.get("not_run", max(0, total - passed - failed - error)))
            rows.append(
                {
                    "platform": str(name),
                    "total": total,
                    "passed": passed,
                    "failed": failed,
                    "error": error,
                    "not_run": not_run,
                    "rate": (100.0 * passed / total) if total else 0.0,
                }
            )
        if rows:
            return sorted(
                rows,
                key=lambda r: (
                    PLATFORM_ORDER.get(r["platform"], 10 if _is_qemu_platform(r["platform"]) else 20),
                    r["platform"],
                ),
            )

    by_plat: dict[str, Counter] = defaultdict(Counter)
    for case in latest.get("cases") or []:
        plat = str(case.get("platform") or "").strip()
        if not plat:
            continue
        status = str(case.get("status") or "").strip()
        by_plat[plat][status] += 1

    rows = []
    for plat, cnt in by_plat.items():
        total = sum(cnt.values())
        passed = cnt["passed"]
        failed = cnt["failed"]
        error = cnt["error"]
        not_run = cnt["not run"] + cnt["skipped"]
        rows.append(
            {
                "platform": plat,
                "total": total,
                "passed": passed,
                "failed": failed,
                "error": error,
                "not_run": not_run,
                "rate": (100.0 * passed / total) if total else 0.0,
            }
        )

    return sorted(
        rows,
        key=lambda r: (
            PLATFORM_ORDER.get(r["platform"], 10 if _is_qemu_platform(r["platform"]) else 20),
            r["platform"],
        ),
    )


def _extract_suites(latest: dict, limit: int = 10) -> tuple[list[dict], int]:
    raw_suites = latest.get("by_suite")
    rows: list[dict] = []
    if isinstance(raw_suites, dict) and raw_suites:
        for name, st in raw_suites.items():
            if not isinstance(st, dict):
                continue
            total = int(st.get("total", 0))
            passed = int(st.get("passed", 0))
            failed = int(st.get("failed", 0))
            error = int(st.get("error", 0))
            not_run = int(st.get("not_run", 0))
            rows.append(
                {
                    "suite": str(name),
                    "total": total,
                    "passed": passed,
                    "failed": failed,
                    "error": error,
                    "not_run": not_run,
                    "rate": (100.0 * passed / total) if total else 0.0,
                }
            )
    else:
        by_suite: dict[str, Counter] = defaultdict(Counter)
        for case in latest.get("cases") or []:
            suite = str(case.get("suite") or "unknown")
            by_suite[suite][str(case.get("status") or "")] += 1
        for name, cnt in by_suite.items():
            total = sum(cnt.values())
            passed = cnt["passed"]
            failed = cnt["failed"]
            error = cnt["error"]
            not_run = cnt["not run"] + cnt["skipped"]
            rows.append(
                {
                    "suite": name,
                    "total": total,
                    "passed": passed,
                    "failed": failed,
                    "error": error,
                    "not_run": not_run,
                    "rate": (100.0 * passed / total) if total else 0.0,
                }
            )

    rows.sort(key=lambda r: (-r["total"], r["suite"]))
    total_count = len(rows)
    return rows[:limit], total_count


def _extract_trend(history: list[dict], latest: dict) -> list[dict]:
    points: list[dict] = []
    for item in history[-30:]:
        if not isinstance(item, dict):
            continue
        date = str(item.get("date") or "").strip()
        try:
            rate = float(item.get("pass_rate", 0.0))
        except (TypeError, ValueError):
            continue
        points.append(
            {
                "date": date or "N/A",
                "pass_rate": max(0.0, min(100.0, rate)),
                "passed": int(item.get("passed", 0)),
                "total": int(item.get("total", 0)),
            }
        )
    if not points:
        summary = latest.get("summary") or {}
        total = int(summary.get("total", 0))
        passed = int(summary.get("passed", 0))
        rate = float(summary.get("pass_rate", (100.0 * passed / total) if total else 0.0))
        points.append(
            {
                "date": str(latest.get("run_date") or "N/A"),
                "pass_rate": max(0.0, min(100.0, rate)),
                "passed": passed,
                "total": total,
            }
        )
    return points


def _render_stacked_bar(
    x: float,
    y: float,
    width: float,
    height: float,
    passed: int,
    failed: int,
    error: int,
    total: int,
    palette: dict[str, str],
    clip_id: str,
) -> list[str]:
    rx = height / 2.0
    parts = [
        f'<clipPath id="{clip_id}"><rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" '
        f'height="{height:.1f}" rx="{rx:.1f}"/></clipPath>',
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" '
        f'rx="{rx:.1f}" fill="{palette["track"]}"/>',
    ]
    if total <= 0:
        return parts

    wp = (passed / total) * width
    wf = (failed / total) * width
    we = (error / total) * width

    segs: list[str] = []
    cursor = x
    if wp > 0:
        segs.append(
            f'<rect x="{cursor:.2f}" y="{y:.1f}" width="{wp:.2f}" '
            f'height="{height:.1f}" fill="{palette["green"]}"/>'
        )
        cursor += wp
    if wf > 0:
        segs.append(
            f'<rect x="{cursor:.2f}" y="{y:.1f}" width="{wf:.2f}" '
            f'height="{height:.1f}" fill="{palette["red"]}"/>'
        )
        cursor += wf
    if we > 0:
        segs.append(
            f'<rect x="{cursor:.2f}" y="{y:.1f}" width="{we:.2f}" '
            f'height="{height:.1f}" fill="{palette["amber"]}"/>'
        )

    if segs:
        parts.append(f'<g clip-path="url(#{clip_id})">{"".join(segs)}</g>')
    return parts


def _render_sparkline(
    x: float,
    y: float,
    width: float,
    height: float,
    points: list[dict],
    palette: dict[str, str],
) -> list[str]:
    pad_l = 36.0
    pad_r = 12.0
    pad_t = 12.0
    pad_b = 22.0
    inner_w = max(40.0, width - pad_l - pad_r)
    inner_h = max(30.0, height - pad_t - pad_b)

    rates = [p["pass_rate"] for p in points]
    min_rate = min(rates)
    y_min = max(0.0, math.floor((min_rate - 8.0) / 10.0) * 10.0)
    if y_min >= 90.0:
        y_min = 80.0
    y_max = 100.0
    span = max(10.0, y_max - y_min)
    y_mid = y_min + span / 2.0

    def x_at(idx: int) -> float:
        if len(points) == 1:
            return x + pad_l + inner_w / 2.0
        return x + pad_l + (idx / (len(points) - 1)) * inner_w

    def y_at(rate: float) -> float:
        clamped = max(y_min, min(y_max, rate))
        return y + pad_t + inner_h * (1.0 - (clamped - y_min) / span)

    parts: list[str] = []
    for tick in (y_min, y_mid, y_max):
        ty = y_at(tick)
        parts.append(
            f'<line x1="{x + pad_l:.1f}" y1="{ty:.1f}" x2="{x + width - pad_r:.1f}" '
            f'y2="{ty:.1f}" stroke="{palette["grid"]}" stroke-width="1" stroke-dasharray="3 3"/>'
        )
        parts.append(
            f'<text x="{x + pad_l - 6:.1f}" y="{ty + 3.5:.1f}" text-anchor="end" '
            f'fill="{palette["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="9.5">'
            f"{int(round(tick))}%</text>"
        )

    coords = [(x_at(i), y_at(p["pass_rate"]), p) for i, p in enumerate(points)]
    latest_rate = points[-1]["pass_rate"]
    line_color = _rate_color(latest_rate, palette)

    if len(coords) > 1:
        poly_pts = " ".join(f"{cx:.1f},{cy:.1f}" for cx, cy, _ in coords)
        base_y = y + pad_t + inner_h
        area_pts = f"{coords[0][0]:.1f},{base_y:.1f} {poly_pts} {coords[-1][0]:.1f},{base_y:.1f}"
        parts.append(f'<polygon points="{area_pts}" fill="{line_color}" fill-opacity="0.14"/>')
        parts.append(
            f'<polyline fill="none" stroke="{line_color}" stroke-width="2.2" '
            f'stroke-linecap="round" stroke-linejoin="round" points="{poly_pts}"/>'
        )
        step = max(1, len(coords) // 10)
        for idx, (cx, cy, _) in enumerate(coords):
            if idx == 0 or idx == len(coords) - 1 or idx % step == 0:
                r = 3.6 if idx == len(coords) - 1 else 2.6
                parts.append(
                    f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{line_color}" '
                    f'stroke="{palette["surface"]}" stroke-width="1.4"/>'
                )
        first_lbl = points[0]["date"][5:] if len(points[0]["date"]) >= 10 else points[0]["date"]
        last_lbl = points[-1]["date"][5:] if len(points[-1]["date"]) >= 10 else points[-1]["date"]
        parts.append(
            f'<text x="{coords[0][0]:.1f}" y="{y + height - 4:.1f}" text-anchor="start" '
            f'fill="{palette["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="9.5">'
            f"{_esc(first_lbl)}</text>"
        )
        parts.append(
            f'<text x="{coords[-1][0]:.1f}" y="{y + height - 4:.1f}" text-anchor="end" '
            f'fill="{palette["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="9.5">'
            f"{_esc(last_lbl)}</text>"
        )
    else:
        cx, cy, pt = coords[0]
        parts.append(
            f'<line x1="{x + pad_l:.1f}" y1="{cy:.1f}" x2="{x + width - pad_r:.1f}" '
            f'y2="{cy:.1f}" stroke="{line_color}" stroke-width="1.5" stroke-opacity="0.45"/>'
        )
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" fill="{line_color}" '
            f'stroke="{palette["surface"]}" stroke-width="1.8"/>'
        )
        lbl = pt["date"][5:] if len(pt["date"]) >= 10 else pt["date"]
        parts.append(
            f'<text x="{cx:.1f}" y="{y + height - 4:.1f}" text-anchor="middle" '
            f'fill="{palette["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="9.5">'
            f"{_esc(lbl)}</text>"
        )

    return parts


def _fmt_bar_val(value: float, unit: str) -> str:
    if unit in ("ops", "ops/s"):
        if value >= 100_000_000:
            return f"{value / 1_000_000:.0f}M"
        if value >= 1_000_000:
            return f"{value / 1_000_000:.2f}M"
        if value >= 10_000:
            return f"{value / 1_000:.0f}k"
        return f"{value:.0f}"
    if unit == "ns":
        return f"{value:.1f}" if value < 10.0 else f"{value:.0f}"
    if unit in ("MiB/s", "iter/s"):
        return f"{value:.0f}" if value >= 100.0 else f"{value:.1f}"
    return f"{value:.1f}"


def _fmt_bench_num(value: float, unit: str, include_unit: bool = True) -> str:
    if unit in ("ops", "ops/s"):
        if value >= 100_000_000:
            num = f"{value / 1_000_000:.1f}M"
        elif value >= 1_000_000:
            num = f"{value / 1_000_000:.2f}M"
        elif value >= 10_000:
            num = f"{value / 1_000:.1f}k"
        else:
            num = f"{value:,.0f}"
        return f"{num} {unit}" if include_unit else num
    if unit == "ns":
        num = f"{value:.1f}" if value < 10.0 else f"{value:,.0f}"
        return f"{num} ns" if include_unit else f"{num} ns"
    if unit in ("MiB/s", "iter/s"):
        num = f"{value:,.0f}" if value >= 100.0 else f"{value:.1f}"
        return f"{num} {unit}" if include_unit else num
    num = f"{value:,.1f}"
    return f"{num} {unit}".strip() if include_unit else num


def _bench_delta(
    zvisor: float,
    ref: float | None,
    better: str,
    palette: dict[str, str],
) -> tuple[str, str] | None:
    if ref is None or ref == 0:
        return None
    pct = (zvisor - ref) / ref * 100.0
    if better == "lower" and (zvisor / ref) >= 1.5:
        ratio = zvisor / ref
        color = palette["red"] if ratio >= 4.0 else palette["amber"]
        return f"{ratio:.1f}x", color
    if abs(pct) < 0.05:
        label = "0.0%"
    else:
        label = f"{pct:+.1f}%"
    if better == "lower":
        if pct <= 2.0:
            color = palette["green"]
        elif pct <= 15.0:
            color = palette["amber"]
        else:
            color = palette["red"]
    else:
        if pct >= -2.0:
            color = palette["green"]
        elif pct >= -10.0:
            color = palette["amber"]
        else:
            color = palette["red"]
    return label, color


def _extract_benchmarks(benchmarks: dict | None) -> dict | None:
    if not isinstance(benchmarks, dict):
        return None
    platforms = benchmarks.get("platforms")
    if not isinstance(platforms, dict) or not platforms:
        return None

    plat_name = None
    plat_data = None
    if "rock_5b_plus/rk3588/smp" in platforms and isinstance(
        platforms["rock_5b_plus/rk3588/smp"], dict
    ):
        plat_name = "rock_5b_plus/rk3588/smp"
        plat_data = platforms[plat_name]
    else:
        for name, entry in platforms.items():
            if isinstance(entry, dict) and entry.get("metrics"):
                plat_name = str(name)
                plat_data = entry
                break

    if not plat_data:
        return None

    by_metric: dict[str, dict] = {}
    for entry in plat_data.get("metrics") or []:
        if isinstance(entry, dict) and entry.get("metric"):
            by_metric[str(entry["metric"])] = entry

    items: list[dict] = []
    for metric_id, label, unit, default_better in BENCH_SCORECARD_METRICS:
        entry = by_metric.get(metric_id)
        if not entry or entry.get("zvisor") is None:
            continue
        items.append(
            {
                "metric": metric_id,
                "label": label,
                "unit": unit,
                "better": str(entry.get("better") or default_better),
                "zvisor": float(entry["zvisor"]),
                "el1": float(entry["el1"]) if entry.get("el1") is not None else None,
                "bao": float(entry["bao"]) if entry.get("bao") is not None else None,
            }
        )

    if not items:
        return None

    kpis = plat_data.get("kpis") if isinstance(plat_data.get("kpis"), dict) else {}
    median_oh = kpis.get("median_overhead_pct")
    hv_refs = plat_data.get("hypervisor_refs")
    bao_commit = ""
    if isinstance(hv_refs, dict):
        hvs = hv_refs.get("hypervisors")
        if isinstance(hvs, dict) and isinstance(hvs.get("bao"), dict):
            meta = hvs["bao"].get("metadata")
            if isinstance(meta, dict):
                bao_commit = str(meta.get("short_commit") or "").strip()

    return {
        "platform": plat_name,
        "median_overhead_pct": float(median_oh) if median_oh is not None else None,
        "bao_commit": bao_commit,
        "items": items,
    }


def render_scorecard_svg(
    latest: dict,
    history: list[dict],
    theme: str = "light",
    targets: dict | list | None = None,
    benchmarks: dict | None = None,
) -> str:
    if theme not in THEMES:
        raise ValueError(f"Unsupported theme: {theme}")
    p = THEMES[theme]

    summary = latest.get("summary") or {}
    total = int(summary.get("total", 0))
    passed = int(summary.get("passed", 0))
    failed = int(summary.get("failed", 0))
    error = int(summary.get("error", 0))
    not_run = int(summary.get("not_run", 0))
    pass_rate = float(summary.get("pass_rate", (100.0 * passed / total) if total else 0.0))
    sub_passed = int(summary.get("subtests_passed", 0))
    sub_total = int(summary.get("subtests_total", 0))
    sub_rate = (100.0 * sub_passed / sub_total) if sub_total else 0.0

    zephyr_branch = str(latest.get("zephyr_branch") or "zvisor").strip() or "zvisor"
    zephyr_sha = str(latest.get("zephyr_sha") or "").strip()
    repo_sha = str(latest.get("repo_sha") or "").strip()
    run_date = str(latest.get("run_date") or "").strip()
    gen_utc = str(latest.get("generated_at_utc") or "").strip()

    meta_items = [f"zephyr@{zephyr_branch}"]
    if zephyr_sha and zephyr_sha.lower() != "unknown":
        meta_items[0] = f"zephyr@{zephyr_branch} ({zephyr_sha[:8]})"
    elif repo_sha and repo_sha.lower() != "unknown":
        meta_items.append(f"cases {repo_sha[:8]}")
    if gen_utc:
        meta_items.append(gen_utc)
    elif run_date:
        meta_items.append(run_date)

    platforms = _extract_platforms(latest, targets=targets)
    suites, total_suites = _extract_suites(latest, limit=10)
    trend = _extract_trend(history, latest)
    bench = _extract_benchmarks(benchmarks)

    # Vertical layout coordinates
    header_divider_y = 92
    kpi_y = 106
    kpi_h = 62
    mid_y = kpi_y + kpi_h + 14

    plat_row_h = 40
    plat_panel_h = max(164, 38 + max(1, len(platforms)) * plat_row_h + 10)
    suites_y = mid_y + plat_panel_h + 14

    suite_rows = max(1, math.ceil(len(suites) / 2)) if suites else 1
    suite_row_h = 30
    suites_panel_h = 38 + suite_rows * suite_row_h + 12

    bench_y = suites_y + suites_panel_h + 14
    bench_card_h = 158
    if bench:
        bench_panel_h = 46 + bench_card_h + 14
        footer_y = bench_y + bench_panel_h + 22
    else:
        bench_panel_h = 0
        footer_y = suites_y + suites_panel_h + 22
    total_h = footer_y + 14

    rate_col = _rate_color(pass_rate, p)
    rate_bg = _rate_bg(pass_rate, p)

    elems: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CARD_WIDTH}" height="{total_h}" '
        f'viewBox="0 0 {CARD_WIDTH} {total_h}" role="img" aria-label="ZVisor Validation Scorecard">',
        f"<title>ZVisor Validation Scorecard ({pass_rate:.1f}% pass rate)</title>",
        # Card background frame
        f'<rect x="0.5" y="0.5" width="{CARD_WIDTH - 1}" height="{total_h - 1}" rx="12" '
        f'fill="{p["bg"]}" stroke="{p["border"]}" stroke-width="1"/>',
    ]

    # Header icon + title + metadata
    elems.append(
        f'<g transform="translate({PAD_X}, 24)">'
        f'<rect x="0" y="0" width="22" height="22" rx="6" fill="{rate_bg}"/>'
        f'<path d="M6.5 11.4 L9.6 14.5 L15.8 7.8" fill="none" stroke="{rate_col}" '
        f'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        f"</g>"
    )
    elems.append(
        f'<text x="{PAD_X + 32}" y="41" fill="{p["text"]}" font-family="{_esc(FONT_SANS)}" '
        f'font-size="18" font-weight="700" letter-spacing="-0.2">ZVisor Validation Scorecard</text>'
    )
    meta_str = " · ".join(meta_items)
    elems.append(
        f'<text x="{PAD_X}" y="68" fill="{p["text_muted"]}" font-family="{_esc(FONT_MONO)}" '
        f'font-size="11.5">{_esc(meta_str)}</text>'
    )

    # Header score ring + summary callout on right
    ring_cx = CARD_WIDTH - PAD_X - 32
    ring_cy = 48
    ring_r = 26
    circ = 2.0 * math.pi * ring_r
    dash = circ * max(0.0, min(100.0, pass_rate)) / 100.0
    elems.extend(
        [
            f'<circle cx="{ring_cx}" cy="{ring_cy}" r="{ring_r}" fill="none" '
            f'stroke="{p["track"]}" stroke-width="5.5"/>',
            f'<circle cx="{ring_cx}" cy="{ring_cy}" r="{ring_r}" fill="none" '
            f'stroke="{rate_col}" stroke-width="5.5" stroke-linecap="round" '
            f'stroke-dasharray="{dash:.2f} {circ:.2f}" '
            f'transform="rotate(-90 {ring_cx} {ring_cy})"/>',
            f'<text x="{ring_cx}" y="{ring_cy + 4.5}" text-anchor="middle" fill="{p["text"]}" '
            f'font-family="{_esc(FONT_MONO)}" font-size="11.5" font-weight="700">'
            f"{pass_rate:.1f}%</text>",
            f'<text x="{ring_cx - 42}" y="41" text-anchor="end" fill="{p["text_muted"]}" '
            f'font-family="{_esc(FONT_SANS)}" font-size="10" font-weight="600" '
            f'letter-spacing="0.5">OVERALL PASS RATE</text>',
            f'<text x="{ring_cx - 42}" y="61" text-anchor="end" fill="{p["text"]}" '
            f'font-family="{_esc(FONT_MONO)}" font-size="13" font-weight="700">'
            f"{_fmt_int(passed)} / {_fmt_int(total)} cases</text>",
        ]
    )

    elems.append(
        f'<line x1="{PAD_X}" y1="{header_divider_y}" x2="{CARD_WIDTH - PAD_X}" '
        f'y2="{header_divider_y}" stroke="{p["border_subtle"]}" stroke-width="1"/>'
    )

    # KPI summary strip (4 tiles)
    kpi_gap = 12
    kpi_w = (CONTENT_WIDTH - kpi_gap * 3) / 4.0
    sub_val = f"{_fmt_int(sub_passed)}/{_fmt_int(sub_total)}"
    kpis = [
        {
            "label": "TOTAL CASES",
            "value": _fmt_int(total),
            "sub": f"{total_suites} suites · {len(platforms)} targets",
            "color": p["text"],
        },
        {
            "label": "PASSED CASES",
            "value": _fmt_int(passed),
            "sub": f"{pass_rate:.2f}% pass rate",
            "color": p["green"],
        },
        {
            "label": "FAILED / SKIPPED",
            "value": f"{_fmt_int(failed)} / {_fmt_int(not_run)}",
            "sub": f"{error} build error" if error == 1 else f"{error} build errors",
            "color": p["red"] if failed > 0 else p["text_muted"],
            "split": (
                _fmt_int(failed),
                p["red"] if failed > 0 else p["text_muted"],
                _fmt_int(not_run),
                p["text_muted"],
            ),
        },
        {
            "label": "SUBTESTS PASSED",
            "value": sub_val,
            "sub": f"{sub_rate:.2f}% subtest pass rate" if sub_total else "no subtests",
            "color": p["text"],
        },
    ]

    for idx, kpi in enumerate(kpis):
        kx = PAD_X + idx * (kpi_w + kpi_gap)
        val_font = 17.5 if len(kpi["value"]) <= 11 else 14.0
        if "split" in kpi:
            v1, c1, v2, c2 = kpi["split"]
            val_el = (
                f'<text x="{kx + 12:.1f}" y="{kpi_y + 40}" font-family="{_esc(FONT_MONO)}" '
                f'font-size="{val_font:.1f}" font-weight="700">'
                f'<tspan fill="{c1}">{_esc(v1)}</tspan>'
                f'<tspan dx="5" fill="{c2}">/</tspan>'
                f'<tspan dx="5" fill="{c2}">{_esc(v2)}</tspan></text>'
            )
        else:
            val_el = (
                f'<text x="{kx + 12:.1f}" y="{kpi_y + 40}" fill="{kpi["color"]}" '
                f'font-family="{_esc(FONT_MONO)}" font-size="{val_font:.1f}" font-weight="700">'
                f'{_esc(kpi["value"])}</text>'
            )
        elems.extend(
            [
                f'<rect x="{kx:.1f}" y="{kpi_y}" width="{kpi_w:.1f}" height="{kpi_h}" rx="8" '
                f'fill="{p["surface"]}" stroke="{p["border_subtle"]}" stroke-width="1"/>',
                f'<text x="{kx + 12:.1f}" y="{kpi_y + 18}" fill="{p["text_muted"]}" '
                f'font-family="{_esc(FONT_SANS)}" font-size="9.5" font-weight="600" '
                f'letter-spacing="0.5">{_esc(kpi["label"])}</text>',
                val_el,
                f'<text x="{kx + 12:.1f}" y="{kpi_y + 54}" fill="{p["text_muted"]}" '
                f'font-family="{_esc(FONT_SANS)}" font-size="10">{_esc(kpi["sub"])}</text>',
            ]
        )

    # Middle row: Left = Targets breakdown, Right = Pass-rate trend sparkline
    mid_gap = 14
    left_w = 468
    right_w = CONTENT_WIDTH - left_w - mid_gap
    left_x = PAD_X
    right_x = PAD_X + left_w + mid_gap

    # Left panel: Target / Platform Breakdown
    elems.extend(
        [
            f'<rect x="{left_x}" y="{mid_y}" width="{left_w}" height="{plat_panel_h}" rx="8" '
            f'fill="{p["surface"]}" stroke="{p["border_subtle"]}" stroke-width="1"/>',
            f'<text x="{left_x + 14}" y="{mid_y + 22}" fill="{p["text"]}" '
            f'font-family="{_esc(FONT_SANS)}" font-size="11.5" font-weight="700" '
            f'letter-spacing="0.3">TARGETS &amp; PLATFORMS</text>',
            f'<text x="{left_x + left_w - 14}" y="{mid_y + 22}" text-anchor="end" '
            f'fill="{p["text_muted"]}" font-family="{_esc(FONT_SANS)}" font-size="10.5">'
            f"QEMU · Hardware</text>",
        ]
    )

    if platforms:
        bar_w = left_w - 28
        for idx, plat in enumerate(platforms):
            ry = mid_y + 38 + idx * plat_row_h
            is_qemu = _is_qemu_platform(plat["platform"])
            tag_label = "QEMU" if is_qemu else "HW"
            tag_bg = p["blue_bg"] if is_qemu else p["purple_bg"]
            tag_fg = p["blue"] if is_qemu else p["purple"]
            tag_w = 40
            prate = plat["rate"]
            prate_col = _rate_color(prate, p)

            elems.extend(
                [
                    f'<rect x="{left_x + 14}" y="{ry + 2}" width="{tag_w}" height="15" rx="4" '
                    f'fill="{tag_bg}"/>',
                    f'<text x="{left_x + 14 + tag_w / 2:.1f}" y="{ry + 12.5:.1f}" '
                    f'text-anchor="middle" fill="{tag_fg}" font-family="{_esc(FONT_MONO)}" '
                    f'font-size="9" font-weight="700">{tag_label}</text>',
                    f'<text x="{left_x + 14 + tag_w + 8}" y="{ry + 13}" fill="{p["text"]}" '
                    f'font-family="{_esc(FONT_MONO)}" font-size="11.5" font-weight="600">'
                    f'{_esc(plat["platform"])}</text>',
                    f'<text x="{left_x + left_w - 64}" y="{ry + 13}" text-anchor="end" '
                    f'fill="{p["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="11">'
                    f'{_fmt_int(plat["passed"])}/{_fmt_int(plat["total"])}</text>',
                    f'<text x="{left_x + left_w - 14}" y="{ry + 13}" text-anchor="end" '
                    f'fill="{prate_col}" font-family="{_esc(FONT_MONO)}" font-size="11.5" '
                    f'font-weight="700">{prate:.1f}%</text>',
                ]
            )
            elems.extend(
                _render_stacked_bar(
                    x=left_x + 14,
                    y=ry + 22,
                    width=bar_w,
                    height=7,
                    passed=plat["passed"],
                    failed=plat["failed"],
                    error=plat["error"],
                    total=plat["total"],
                    palette=p,
                    clip_id=f"plat-bar-{theme}-{idx}",
                )
            )
    else:
        elems.append(
            f'<text x="{left_x + left_w / 2:.1f}" y="{mid_y + plat_panel_h / 2:.1f}" '
            f'text-anchor="middle" fill="{p["text_muted"]}" font-family="{_esc(FONT_SANS)}" '
            f'font-size="11.5">No platform results available</text>'
        )

    # Right panel: Pass-Rate Trend Sparkline
    trend_latest = trend[-1]["pass_rate"]
    trend_label = f"{len(trend)} run" if len(trend) == 1 else f"Last {len(trend)} runs"
    elems.extend(
        [
            f'<rect x="{right_x}" y="{mid_y}" width="{right_w}" height="{plat_panel_h}" rx="8" '
            f'fill="{p["surface"]}" stroke="{p["border_subtle"]}" stroke-width="1"/>',
            f'<text x="{right_x + 14}" y="{mid_y + 22}" fill="{p["text"]}" '
            f'font-family="{_esc(FONT_SANS)}" font-size="11.5" font-weight="700" '
            f'letter-spacing="0.3">PASS RATE TREND</text>',
            f'<text x="{right_x + right_w - 14}" y="{mid_y + 22}" text-anchor="end" '
            f'fill="{p["text_muted"]}" font-family="{_esc(FONT_SANS)}" font-size="10.5">'
            f"{_esc(trend_label)}</text>",
        ]
    )

    if len(trend) >= 2:
        delta = trend[-1]["pass_rate"] - trend[0]["pass_rate"]
        delta_str = f"{delta:+.1f}%"
        delta_col = p["green"] if delta >= 0 else p["red"]
        elems.append(
            f'<text x="{right_x + 14}" y="{mid_y + 40}" fill="{p["text_muted"]}" '
            f'font-family="{_esc(FONT_MONO)}" font-size="10.5">'
            f'Latest {trend_latest:.1f}% '
            f'<tspan fill="{delta_col}" font-weight="700">({delta_str})</tspan></text>'
        )
    else:
        elems.append(
            f'<text x="{right_x + 14}" y="{mid_y + 40}" fill="{p["text_muted"]}" '
            f'font-family="{_esc(FONT_MONO)}" font-size="10.5">'
            f"Latest {trend_latest:.1f}% ({_esc(trend[0]['date'])})</text>"
        )

    elems.extend(
        _render_sparkline(
            x=right_x + 8,
            y=mid_y + 48,
            width=right_w - 16,
            height=plat_panel_h - 56,
            points=trend,
            palette=p,
        )
    )

    # Bottom panel: Per-Suite Pass-Rate Progress Bars (2-column grid)
    suite_meta = (
        f"Top {len(suites)} of {total_suites} suites"
        if total_suites > len(suites)
        else f"{total_suites} suites"
    )
    elems.extend(
        [
            f'<rect x="{PAD_X}" y="{suites_y}" width="{CONTENT_WIDTH}" height="{suites_panel_h}" '
            f'rx="8" fill="{p["surface"]}" stroke="{p["border_subtle"]}" stroke-width="1"/>',
            f'<text x="{PAD_X + 14}" y="{suites_y + 22}" fill="{p["text"]}" '
            f'font-family="{_esc(FONT_SANS)}" font-size="11.5" font-weight="700" '
            f'letter-spacing="0.3">SUITES BREAKDOWN</text>',
            f'<text x="{PAD_X + CONTENT_WIDTH - 14}" y="{suites_y + 22}" text-anchor="end" '
            f'fill="{p["text_muted"]}" font-family="{_esc(FONT_SANS)}" font-size="10.5">'
            f"{_esc(suite_meta)}</text>",
        ]
    )

    if suites:
        col_gap = 24
        col_w = (CONTENT_WIDTH - 28 - col_gap) / 2.0
        for idx, st in enumerate(suites):
            col = idx % 2
            row = idx // 2
            sx = PAD_X + 14 + col * (col_w + col_gap)
            sy = suites_y + 38 + row * suite_row_h
            srate = st["rate"]
            srate_col = _rate_color(srate, p)
            elems.extend(
                [
                    f'<text x="{sx:.1f}" y="{sy + 11:.1f}" fill="{p["text"]}" '
                    f'font-family="{_esc(FONT_MONO)}" font-size="11" font-weight="600">'
                    f'{_esc(st["suite"])}</text>',
                    f'<text x="{sx + col_w - 50:.1f}" y="{sy + 11:.1f}" text-anchor="end" '
                    f'fill="{p["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="10.5">'
                    f'{_fmt_int(st["passed"])}/{_fmt_int(st["total"])}</text>',
                    f'<text x="{sx + col_w:.1f}" y="{sy + 11:.1f}" text-anchor="end" '
                    f'fill="{srate_col}" font-family="{_esc(FONT_MONO)}" font-size="10.5" '
                    f'font-weight="700">{srate:.1f}%</text>',
                ]
            )
            elems.extend(
                _render_stacked_bar(
                    x=sx,
                    y=sy + 17,
                    width=col_w,
                    height=6,
                    passed=st["passed"],
                    failed=st["failed"],
                    error=st["error"],
                    total=st["total"],
                    palette=p,
                    clip_id=f"suite-bar-{theme}-{idx}",
                )
            )
    else:
        elems.append(
            f'<text x="{CARD_WIDTH / 2:.1f}" y="{suites_y + suites_panel_h / 2 + 8:.1f}" '
            f'text-anchor="middle" fill="{p["text_muted"]}" font-family="{_esc(FONT_SANS)}" '
            f'font-size="11.5">No suite data available</text>'
        )

    # Optional hardware benchmarks panel (vertical grouped bar charts: Bare EL1 vs ZVisor vs Bao)
    if bench:
        bench_title = (
            "RK3588 BENCHMARKS"
            if "rk3588" in str(bench["platform"]).lower()
            else f"{str(bench['platform']).upper()} BENCHMARKS"
        )
        bar_el1_col = "#8c959f" if theme == "light" else "#6e7681"
        bar_zv_col = p["green"]
        bar_bao_col = p["blue"]

        bao_lbl = f"Bao ({bench['bao_commit']})" if bench["bao_commit"] else "Bao"
        oh_badge = ""
        if bench["median_overhead_pct"] is not None:
            oh = bench["median_overhead_pct"]
            oh_str = "0.0%" if abs(oh) < 0.05 else f"{oh:+.2f}%"
            oh_badge = f"Median vs Bare EL1: {oh_str}"

        elems.extend(
            [
                f'<rect x="{PAD_X}" y="{bench_y}" width="{CONTENT_WIDTH}" height="{bench_panel_h}" '
                f'rx="8" fill="{p["surface"]}" stroke="{p["border_subtle"]}" stroke-width="1"/>',
                f'<rect x="{PAD_X + 14}" y="{bench_y + 11}" width="32" height="15" rx="4" '
                f'fill="{p["purple_bg"]}"/>',
                f'<text x="{PAD_X + 30:.1f}" y="{bench_y + 21.5:.1f}" text-anchor="middle" '
                f'fill="{p["purple"]}" font-family="{_esc(FONT_MONO)}" font-size="9" '
                f'font-weight="700">HW</text>',
                f'<text x="{PAD_X + 54}" y="{bench_y + 22}" fill="{p["text"]}" '
                f'font-family="{_esc(FONT_SANS)}" font-size="11.5" font-weight="700" '
                f'letter-spacing="0.3">{_esc(bench_title)}</text>',
            ]
        )
        if oh_badge:
            elems.append(
                f'<text x="{PAD_X + 206}" y="{bench_y + 22}" fill="{p["text_muted"]}" '
                f'font-family="{_esc(FONT_MONO)}" font-size="10">{_esc(oh_badge)}</text>'
            )

        # Series legend aligned right in the header
        leg_y = bench_y + 18
        leg_right = PAD_X + CONTENT_WIDTH - 14
        bao_w = len(bao_lbl) * 6.0 + 16
        zv_w = 56
        el1_w = 68
        bao_x = leg_right - bao_w
        zv_x = bao_x - zv_w - 10
        el1_x = zv_x - el1_w - 10
        for lx, lcol, ltxt in (
            (el1_x, bar_el1_col, "Bare EL1"),
            (zv_x, bar_zv_col, "ZVisor"),
            (bao_x, bar_bao_col, bao_lbl),
        ):
            elems.extend(
                [
                    f'<rect x="{lx:.1f}" y="{leg_y - 4.5:.1f}" width="9" height="9" rx="2" '
                    f'fill="{lcol}"/>',
                    f'<text x="{lx + 13:.1f}" y="{leg_y + 3.5:.1f}" fill="{p["text_muted"]}" '
                    f'font-family="{_esc(FONT_MONO)}" font-size="9.5" font-weight="600">'
                    f"{_esc(ltxt)}</text>",
                ]
            )

        items = bench["items"]
        n_cards = len(items)
        card_gap = 8.0
        card_w = (CONTENT_WIDTH - 28.0 - card_gap * max(0, n_cards - 1)) / max(1, n_cards)
        card_y = bench_y + 38.0
        plot_top = card_y + 44.0
        plot_h = 62.0
        plot_bottom = plot_top + plot_h

        for idx, item in enumerate(items):
            cx = PAD_X + 14.0 + idx * (card_w + card_gap)
            center_x = cx + card_w / 2.0
            dir_hint = "lower ↓" if item["better"] == "lower" else "higher ↑"
            sub_meta = f"{item['unit']} · {dir_hint}"

            elems.extend(
                [
                    f'<rect x="{cx:.1f}" y="{card_y:.1f}" width="{card_w:.1f}" '
                    f'height="{bench_card_h}" rx="7" fill="{p["bg"]}" '
                    f'stroke="{p["border_subtle"]}" stroke-width="1"/>',
                    f'<text x="{center_x:.1f}" y="{card_y + 16:.1f}" text-anchor="middle" '
                    f'fill="{p["text"]}" font-family="{_esc(FONT_SANS)}" font-size="10.5" '
                    f'font-weight="700">{_esc(item["label"])}</text>',
                    f'<text x="{center_x:.1f}" y="{card_y + 29:.1f}" text-anchor="middle" '
                    f'fill="{p["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="8.5">'
                    f"{_esc(sub_meta)}</text>",
                    f'<line x1="{cx + 8:.1f}" y1="{plot_bottom:.1f}" '
                    f'x2="{cx + card_w - 8:.1f}" y2="{plot_bottom:.1f}" '
                    f'stroke="{p["grid"]}" stroke-width="1"/>',
                    f'<line x1="{cx + 8:.1f}" y1="{plot_top + 12:.1f}" '
                    f'x2="{cx + card_w - 8:.1f}" y2="{plot_top + 12:.1f}" '
                    f'stroke="{p["grid"]}" stroke-width="0.8" stroke-dasharray="2 3" '
                    f'stroke-opacity="0.7"/>',
                ]
            )

            series: list[tuple[str, float, str]] = []
            if item["el1"] is not None:
                series.append(("EL1", item["el1"], bar_el1_col))
            series.append(("ZV", item["zvisor"], bar_zv_col))
            if item["bao"] is not None:
                series.append(("Bao", item["bao"], bar_bao_col))

            max_val = max((v for _, v, _ in series), default=1.0) or 1.0
            max_bar_h = plot_h - 14.0
            bar_w = 21.0 if len(series) == 3 else 26.0
            bar_gap = 9.0 if len(series) == 3 else 14.0
            group_w = len(series) * bar_w + max(0, len(series) - 1) * bar_gap
            start_bx = center_x - group_w / 2.0

            for s_idx, (sname, sval, scol) in enumerate(series):
                bx = start_bx + s_idx * (bar_w + bar_gap)
                bh = max(4.0, (sval / max_val) * max_bar_h)
                by = plot_bottom - bh
                btxt = _fmt_bar_val(sval, item["unit"])
                val_fill = p["text"] if sname == "ZV" else p["text_muted"]
                val_weight = "700" if sname == "ZV" else "600"
                elems.extend(
                    [
                        f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" '
                        f'height="{bh:.1f}" rx="3" fill="{scol}"/>',
                        f'<text x="{bx + bar_w / 2.0:.1f}" y="{by - 3.5:.1f}" '
                        f'text-anchor="middle" fill="{val_fill}" '
                        f'font-family="{_esc(FONT_MONO)}" font-size="8.2" '
                        f'font-weight="{val_weight}">{_esc(btxt)}</text>',
                    ]
                )

            zv_str = _fmt_bench_num(item["zvisor"], item["unit"], include_unit=True)
            elems.append(
                f'<text x="{center_x:.1f}" y="{plot_bottom + 18:.1f}" text-anchor="middle" '
                f'fill="{p["text"]}" font-family="{_esc(FONT_MONO)}" font-size="10.5" '
                f'font-weight="700">{_esc(zv_str)}</text>'
            )

            bao_delta = _bench_delta(item["zvisor"], item["bao"], item["better"], p)
            if bao_delta is not None:
                d_txt, d_col = bao_delta
                elems.append(
                    f'<text x="{center_x:.1f}" y="{plot_bottom + 33:.1f}" text-anchor="middle" '
                    f'fill="{p["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="9">'
                    f'vs Bao <tspan fill="{d_col}" font-weight="700">{_esc(d_txt)}</tspan></text>'
                )
            else:
                el1_delta = _bench_delta(item["zvisor"], item["el1"], item["better"], p)
                if el1_delta is not None:
                    d_txt, d_col = el1_delta
                    elems.append(
                        f'<text x="{center_x:.1f}" y="{plot_bottom + 33:.1f}" text-anchor="middle" '
                        f'fill="{p["text_muted"]}" font-family="{_esc(FONT_MONO)}" font-size="9">'
                        f'vs EL1 <tspan fill="{d_col}" font-weight="700">{_esc(d_txt)}</tspan></text>'
                    )

    # Compact footer
    elems.extend(
        [
            f'<text x="{PAD_X}" y="{footer_y}" fill="{p["text_muted"]}" '
            f'font-family="{_esc(FONT_MONO)}" font-size="10">'
            f"zevorn/zvisor-cases · run date {_esc(run_date or 'N/A')}</text>",
            f'<text x="{CARD_WIDTH - PAD_X}" y="{footer_y}" text-anchor="end" '
            f'fill="{p["text_muted"]}" font-family="{_esc(FONT_SANS)}" font-size="10">'
            f"Click scorecard to open interactive dashboard</text>",
            "</svg>",
        ]
    )

    return "\n".join(elems) + "\n"


def write_scorecards(
    latest: dict,
    history: list[dict],
    out_dir: Path,
    targets: dict | list | None = None,
    benchmarks: dict | None = None,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    light_path = out_dir / "card-light.svg"
    dark_path = out_dir / "card-dark.svg"
    light_path.write_text(
        render_scorecard_svg(
            latest, history, theme="light", targets=targets, benchmarks=benchmarks
        ),
        encoding="utf-8",
    )
    dark_path.write_text(
        render_scorecard_svg(
            latest, history, theme="dark", targets=targets, benchmarks=benchmarks
        ),
        encoding="utf-8",
    )
    return light_path, dark_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render static ZVisor SVG scorecards")
    parser.add_argument("--latest-json", type=Path, required=True)
    parser.add_argument("--history-json", type=Path, default=None)
    parser.add_argument("--targets-json", type=Path, default=None)
    parser.add_argument("--benchmarks-json", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()

    latest = json.loads(args.latest_json.read_text(encoding="utf-8"))
    history: list[dict] = []
    if args.history_json and args.history_json.is_file():
        loaded = json.loads(args.history_json.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            history = loaded
    targets = None
    if args.targets_json and args.targets_json.is_file():
        targets = json.loads(args.targets_json.read_text(encoding="utf-8"))
    benchmarks = None
    if args.benchmarks_json and args.benchmarks_json.is_file():
        benchmarks = json.loads(args.benchmarks_json.read_text(encoding="utf-8"))

    light_path, dark_path = write_scorecards(
        latest, history, args.out_dir, targets=targets, benchmarks=benchmarks
    )
    print(f"Wrote {light_path} and {dark_path}")


if __name__ == "__main__":
    main()
