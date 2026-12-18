import argparse
import fnmatch
import json
import os
import pathlib
import subprocess
import sys
from typing import Any

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
BENCH_YAML = REPO_ROOT / "cases" / "zvisor_bench" / "tests.yaml"
HV_REFS_PATH = REPO_ROOT / "data" / "hypervisor_references.json"
BAO_ADAPTER_DIR = REPO_ROOT / "cases" / "hypervisor_bench" / "bao"

HYPERVISOR_PATHS = {
    "bao": WORKSPACE_ROOT / "modules" / "hypervisor" / "bao",
    "hvisor": WORKSPACE_ROOT / "modules" / "hypervisor" / "hvisor",
    "xen": WORKSPACE_ROOT / "modules" / "hypervisor" / "xen",
}

LOWER_IS_BETTER_PREFIXES = ("vmexit.", "irq.")


def is_lower_better(metric: str) -> bool:
    return metric.startswith(LOWER_IS_BETTER_PREFIXES)


def compute_relative_delta(zvisor_val: float, ref_val: float, lower_better: bool) -> float | None:
    if ref_val == 0:
        return None
    if lower_better:
        # Negative means ZVisor has lower latency (better/faster) than ref.
        return ((zvisor_val - ref_val) / ref_val) * 100.0
    # Positive means ZVisor has higher throughput (better/faster) than ref.
    return ((zvisor_val - ref_val) / ref_val) * 100.0


def classify_vs_ref(delta_pct: float | None, lower_better: bool) -> str:
    if delta_pct is None:
        return "n/a"
    if abs(delta_pct) <= 2.0:
        return "tie"
    if lower_better:
        return "better" if delta_pct < 0 else "worse"
    return "better" if delta_pct > 0 else "worse"


def load_shared_bench_cases(case_patterns: list[str] | None = None) -> list[dict[str, Any]]:
    doc = yaml.safe_load(BENCH_YAML.read_text(encoding="utf-8")) or {}
    tests = doc.get("tests") or {}
    cases = []
    for cid, spec in tests.items():
        if case_patterns and not any(fnmatch.fnmatch(cid, p) or p in cid for p in case_patterns):
            continue
        parsed_args = {}
        for item in (spec or {}).get("extra_args") or []:
            if "=" in item and not item.startswith("platform:"):
                k, v = item.split("=", 1)
                parsed_args[k] = v
        cases.append({
            "id": cid,
            "guest_path": parsed_args.get("ZVISOR_GUEST_PATH", ""),
            "profile": parsed_args.get("ZVISOR_GUEST_PROFILE", "1vcpu_16m"),
            "extra_configs": parsed_args.get("ZVISOR_GUEST_EXTRA_CONFIGS", ""),
            "timeout": int((spec or {}).get("timeout", 120)),
        })
    return cases


def resolve_guest_source(guest_path: str) -> pathlib.Path:
    if guest_path.startswith("zvisor_benchmark:"):
        rel = guest_path.split(":", 1)[1]
        return WORKSPACE_ROOT / "modules" / "benchmark" / "zvisor-benchmark" / rel
    return WORKSPACE_ROOT / "zephyr" / guest_path


def load_zvisor_metrics(benchmarks_json: pathlib.Path | None, platform: str) -> dict[str, dict[str, Any]]:
    if benchmarks_json is None or not benchmarks_json.is_file():
        return {}
    doc = json.loads(benchmarks_json.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    plats = doc.get("platforms") or {}
    if isinstance(plats, dict) and platform in plats:
        for m in plats[platform].get("metrics") or []:
            name = m.get("metric")
            if name:
                out[name] = m
    elif isinstance(doc.get("metrics"), list):
        for m in doc["metrics"]:
            name = m.get("metric")
            if name:
                out[name] = m
    return out


def build_comparison_rows(
    zvisor_metrics: dict[str, dict[str, Any]],
    hv_refs: dict[str, Any],
    platform: str,
) -> list[dict[str, Any]]:
    hvs = (hv_refs or {}).get("hypervisors") or {}
    ref_maps: dict[str, dict[str, float]] = {}
    for hv_key in ("bao", "hvisor", "xen"):
        plat_obj = ((hvs.get(hv_key) or {}).get("platforms") or {}).get(platform) or {}
        ref_maps[hv_key] = dict(plat_obj.get("metrics") or {})

    all_metrics = sorted(set(zvisor_metrics.keys()) | set().union(*(m.keys() for m in ref_maps.values())))
    rows = []
    for metric in all_metrics:
        zm = zvisor_metrics.get(metric) or {}
        zval = zm.get("zvisor")
        el1 = zm.get("el1")
        unit = zm.get("unit", "")
        lower = is_lower_better(metric)
        row: dict[str, Any] = {
            "metric": metric,
            "unit": unit,
            "lower_is_better": lower,
            "el1": el1,
            "zvisor": zval,
            "refs": {},
        }
        for hv_key in ("bao", "hvisor", "xen"):
            rval = ref_maps[hv_key].get(metric)
            delta = (
                compute_relative_delta(float(zval), float(rval), lower)
                if (zval is not None and rval is not None)
                else None
            )
            row["refs"][hv_key] = {
                "value": rval,
                "delta_pct": round(delta, 2) if delta is not None else None,
                "verdict": classify_vs_ref(delta, lower),
            }
        rows.append(row)
    return rows


def format_val(val: float | None) -> str:
    if val is None:
        return "-"
    if abs(val) >= 10000:
        return f"{val:,.0f}"
    if abs(val) >= 100:
        return f"{val:.2f}"
    return f"{val:.3f}"


def format_ref_cell(ref: dict[str, Any]) -> str:
    val = ref.get("value")
    if val is None:
        return "-"
    delta = ref.get("delta_pct")
    if delta is None:
        return format_val(val)
    sign = "+" if delta > 0 else ""
    tag = {"better": "WIN", "worse": "SLOW", "tie": "TIE"}.get(ref.get("verdict", ""), "")
    return f"{format_val(val)} ({sign}{delta:.1f}% {tag})"


def cmd_list(args: argparse.Namespace) -> int:
    cases = load_shared_bench_cases(args.cases)
    print(f"Shared benchmark cases ({len(cases)}) from {BENCH_YAML.relative_to(REPO_ROOT)}:")
    for c in cases:
        print(f"  - {c['id']:46s} profile={c['profile']:14s} guest={c['guest_path']}")
    print("\nWest-managed hypervisor repositories:")
    for name, path in HYPERVISOR_PATHS.items():
        status = "checked out" if path.is_dir() else "not fetched (run: west update)"
        print(f"  - {name:8s} {path} [{status}]")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    hv_refs = json.loads(HV_REFS_PATH.read_text(encoding="utf-8")) if HV_REFS_PATH.is_file() else {}
    zvisor_metrics = load_zvisor_metrics(args.benchmarks_json, args.platform)
    rows = build_comparison_rows(zvisor_metrics, hv_refs, args.platform)
    if args.cases:
        rows = [
            r for r in rows
            if any(fnmatch.fnmatch(r["metric"], p) or p in r["metric"] for p in args.cases)
        ]

    print(f"Platform: {args.platform}")
    header = f"{'Metric':40s} | {'EL1':>12s} | {'ZVisor':>12s} | {'Bao (ZVisor Δ%)':>26s} | {'hvisor (ZVisor Δ%)':>26s} | {'Xen (ZVisor Δ%)':>26s}"
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['metric']:40s} | {format_val(r['el1']):>12s} | {format_val(r['zvisor']):>12s} | "
            f"{format_ref_cell(r['refs']['bao']):>26s} | "
            f"{format_ref_cell(r['refs']['hvisor']):>26s} | "
            f"{format_ref_cell(r['refs']['xen']):>26s}"
        )

    for hv_key in ("bao", "hvisor", "xen"):
        wins = sum(1 for r in rows if r["refs"][hv_key]["verdict"] == "better")
        ties = sum(1 for r in rows if r["refs"][hv_key]["verdict"] == "tie")
        losses = sum(1 for r in rows if r["refs"][hv_key]["verdict"] == "worse")
        if wins + ties + losses > 0:
            print(f"Summary ZVisor vs {hv_key}: {wins} faster, {ties} within ±2%, {losses} slower")
    return 0


def cmd_build_bao(args: argparse.Namespace) -> int:
    bao_src = HYPERVISOR_PATHS["bao"]
    if not bao_src.is_dir():
        print(f"ERROR: {bao_src} not found. Run 'west update' first.", file=sys.stderr)
        return 1

    cases = load_shared_bench_cases(args.cases)
    out_dir = pathlib.Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cross_compile = os.environ.get("CROSS_COMPILE", "aarch64-zephyr-elf-")

    # Apply RK3588 patch if not already applied.
    patch_file = BAO_ADAPTER_DIR / "rk3588-rock5b.patch"
    check = subprocess.run(
        ["git", "-C", str(bao_src), "apply", "--reverse", "--check", str(patch_file)],
        capture_output=True,
    )
    if check.returncode != 0:
        subprocess.run(["git", "-C", str(bao_src), "apply", str(patch_file)], check=True)

    for c in cases:
        short = c["id"].replace("zvisor.zvisor_bench.", "").replace(".", "_")
        guest_dir = out_dir / "guests" / short
        guest_src = resolve_guest_source(c["guest_path"])
        is_smp = "smp" in c["profile"]
        cpus = 2 if is_smp else 1
        affinity = "0x6" if is_smp else "0x2"

        cmd = [
            "west", "build", "-p", "always",
            "-b", "zvisor_vm",
            "-d", str(guest_dir),
            str(guest_src),
            "--",
            f"-DEXTRA_CONF_FILE={REPO_ROOT / 'conf' / 'guest_rock5b.conf'}",
        ]
        if c["extra_configs"]:
            for cfg in c["extra_configs"].split("|"):
                if cfg:
                    cmd.append(f"-D{cfg}")
        subprocess.run(cmd, check=True)

        guest_bin = guest_dir / "zephyr" / "zephyr.bin"
        bao_cfg_dir = out_dir / "bao_configs" / short
        bao_cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_dst = bao_cfg_dir / f"{short}.c"
        cfg_dst.write_text((BAO_ADAPTER_DIR / "rk3588_zephyr_guest.c").read_text(encoding="utf-8"), encoding="utf-8")

        subprocess.run(
            [
                "make", "-C", str(bao_src),
                "PLATFORM=rk3588-ad-c58",
                f"CONFIG_REPO={bao_cfg_dir}",
                f"CONFIG={short}",
                f"CROSS_COMPILE={cross_compile}",
                f"CPPFLAGS=-DBAO_ARM64_IMAGE_HEADER -DBAO_GUEST_BIN={guest_bin} "
                f"-DBAO_GUEST_CPUS={cpus} -DBAO_GUEST_AFFINITY={affinity}",
                f"BUILD_DIR={out_dir / 'bao_build' / short}",
            ],
            check=True,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shared multi-hypervisor benchmark manager")
    parser.add_argument("--mode", choices=["list", "compare", "build"], default="compare")
    parser.add_argument("--hypervisor", choices=["bao", "hvisor", "xen"], default="bao")
    parser.add_argument("--platform", default="rock_5b_plus/rk3588/smp")
    parser.add_argument("--benchmarks-json", type=pathlib.Path, default=None)
    parser.add_argument("--cases", nargs="*", default=None)
    parser.add_argument("--out-dir", default="build-hypervisor-bench")
    args = parser.parse_args(argv)

    if args.mode == "list":
        return cmd_list(args)
    if args.mode == "compare":
        return cmd_compare(args)
    if args.mode == "build":
        if args.hypervisor == "bao":
            return cmd_build_bao(args)
        print(f"Build automation for '{args.hypervisor}' uses west module {HYPERVISOR_PATHS[args.hypervisor]}.", file=sys.stderr)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
