#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Concurrent dual-target ZVisor benchmark/test flow:

  1. [HW]   Acquires ONE free RK3588 board on minilab (minilab: radxa-rock-5b-plus-00 /
            radxa-rock-5b-00 / radxa-rock-5b-01) and runs benchmarks N times -> arithmetic mean.
  2. [QEMU] Simultaneously runs QEMU simulation on the remote build/compute server
            (remote-qemu-host inside zephyr-builder podman container), running benchmarks N times
            (reusing built images via --test-only on runs 2..N) -> arithmetic mean.

Merges both averaged result sets and prints a side-by-side HW vs QEMU summary
(and optionally generates a local static dashboard preview via build_pages.py).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import extract_benchmarks as eb  # noqa: E402
import run_rock5b_minilab as rrm  # noqa: E402


DEFAULT_MINILAB_HOST = ""
DEFAULT_MINILAB_DIR = "~/zvisor-cases-flow"
DEFAULT_QEMU_HOST = ""
DEFAULT_QEMU_WS = ""
DEFAULT_QEMU_IMAGE = ""

# Exact suite -> list of (sub_id, platform, target_dirs, extra_twister_args)
# aligned with .github/workflows/daily-pages.yml.
QEMU_SUITE_SPECS: dict[str, list[dict[str, Any]]] = {
    "smoke": [
        {
            "id": "smoke",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
            "target_dirs": ["zvisor_cases/cases/smoke/hello_world"],
            "extra_args": [],
        }
    ],
    "arm64_virt": [
        {
            "id": "arm64_virt",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
            "target_dirs": ["zvisor_cases/cases/arm64_virt"],
            "extra_args": [],
        }
    ],
    "multi_vm": [
        {
            "id": "multi_vm",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
            "target_dirs": ["zvisor_cases/cases/multi_vm"],
            "extra_args": [],
        }
    ],
    "all_cpus": [
        {
            "id": "all_cpus",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
            "target_dirs": ["zvisor_cases/cases/all_cpus"],
            "extra_args": [],
        }
    ],
    "arm64_el2": [
        {
            "id": "arm64_el2",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/el2",
            "target_dirs": [
                "zephyr/tests/arch/arm64/arm64_el2",
                "zephyr/tests/arch/arm64/arm64_isa_features",
                "zephyr/tests/arch/arm64/arm64_pacbti",
                "zephyr/tests/drivers/interrupt_controller/gic_v3_virt",
            ],
            "extra_args": [],
        }
    ],
    "el1_zvisor_bench": [
        {
            "id": "el1-zvisor-bench",
            "platform": "qemu_cortex_a53/qemu_cortex_a53",
            "target_dirs": [
                "zvisor_cases/benchmarks/suites/coremark/payload",
                "zvisor_cases/benchmarks/suites/coremark_pro/payload",
                "zvisor_cases/benchmarks/suites/thread_metric/payload",
                "zvisor_cases/benchmarks/suites/vmexit/payload",
                "zvisor_cases/benchmarks/suites/mem_io/payload",
                "zvisor_cases/benchmarks/suites/irq_latency/payload",
            ],
            "extra_args": ["--force-platform", "-x", "CONFIG_QEMU_ICOUNT=n"],
        },
        {
            "id": "el1-zvisor-bench-smp",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp",
            "target_dirs": ["zvisor_cases/benchmarks/suites/smp_guest/payload"],
            "extra_args": ["--force-platform", "-x", "CONFIG_QEMU_ICOUNT=n"],
        },
    ],
    "el2_zvisor_bench": [
        {
            "id": "el2-zvisor-bench",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/el2",
            "target_dirs": [
                "zvisor_cases/benchmarks/suites/coremark/payload",
                "zvisor_cases/benchmarks/suites/coremark_pro/payload",
                "zvisor_cases/benchmarks/suites/thread_metric/payload",
                "zvisor_cases/benchmarks/suites/vmexit/payload",
                "zvisor_cases/benchmarks/suites/mem_io/payload",
                "zvisor_cases/benchmarks/suites/irq_latency/payload",
            ],
            "extra_args": ["-x", "CONFIG_QEMU_ICOUNT=n"],
        },
        {
            "id": "el2-zvisor-bench-smp",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
            "target_dirs": ["zvisor_cases/benchmarks/suites/smp_guest/payload"],
            "extra_args": ["-x", "CONFIG_QEMU_ICOUNT=n"],
        },
    ],
    "zvisor_bench": [
        {
            "id": "zvisor-bench",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
            "target_dirs": [
                "zvisor_cases/cases/zvisor_bench",
                "zvisor_cases/benchmarks/suites/lifecycle_boot",
                "zvisor_cases/benchmarks/suites/ivshmem_ipc",
                "zvisor_cases/benchmarks/suites/multi_vm",
            ],
            "extra_args": [],
        }
    ],
    "el1_benchmarks": [
        {
            "id": "el1-benchmarks",
            "platform": "qemu_cortex_a53/qemu_cortex_a53",
            "target_dirs": ["zephyr/tests/benchmarks"],
            "extra_args": ["--force-platform", "-x", "CONFIG_QEMU_ICOUNT=n"],
        },
        {
            "id": "el1-benchmarks-smp",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp",
            "target_dirs": [
                "zephyr/tests/benchmarks/ipi_metric",
                "zephyr/tests/benchmarks/sched_cpu_mask",
            ],
            "extra_args": ["--force-platform", "-x", "CONFIG_QEMU_ICOUNT=n"],
        },
    ],
    "el2_benchmarks": [
        {
            "id": "el2-benchmarks",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/el2",
            "target_dirs": ["zephyr/tests/benchmarks"],
            "extra_args": ["-x", "CONFIG_QEMU_ICOUNT=n"],
        },
        {
            "id": "el2-benchmarks-smp",
            "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
            "target_dirs": [
                "zephyr/tests/benchmarks/ipi_metric",
                "zephyr/tests/benchmarks/sched_cpu_mask",
            ],
            "extra_args": ["-x", "CONFIG_QEMU_ICOUNT=n"],
        },
    ],
}

_PRINT_LOCK = threading.Lock()
_CHILD_LOCK = threading.Lock()
_CHILD_PROCS: list[subprocess.Popen] = []


def _log(prefix: str, msg: str) -> None:
    with _PRINT_LOCK:
        print(f"[{prefix}] {msg}", flush=True)


def _stream_cmd(prefix: str, cmd: list[str]) -> int:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    with _CHILD_LOCK:
        _CHILD_PROCS.append(proc)
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            _log(prefix, line.rstrip("\n"))
        return proc.wait()
    finally:
        with _CHILD_LOCK:
            if proc in _CHILD_PROCS:
                _CHILD_PROCS.remove(proc)


def resolve_qemu_specs(suites: list[str]) -> list[tuple[str, dict[str, Any]]]:
    """Expand suite names into (suite_name, twister_spec) pairs."""
    out: list[tuple[str, dict[str, Any]]] = []
    for s in suites:
        if s in QEMU_SUITE_SPECS:
            for spec in QEMU_SUITE_SPECS[s]:
                out.append((s, spec))
        else:
            out.append(
                (
                    s,
                    {
                        "id": s,
                        "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
                        "target_dirs": [f"zvisor_cases/suites/{s}"],
                        "extra_args": [],
                    },
                )
            )
    return out


def build_qemu_remote_script(
    *,
    suites: list[str],
    cases: list[str],
    bench_runs: int,
    out_rel: str,
    timeout_multiplier: float,
) -> str:
    """Build a self-contained Python runner script executed inside the remote podman container."""
    specs = resolve_qemu_specs(suites)
    payload = {
        "specs": specs,
        "cases": cases,
        "bench_runs": max(1, bench_runs),
        "out_rel": out_rel,
        "timeout_multiplier": timeout_multiplier,
    }
    cfg_json = json.dumps(payload)
    return f"""
import fnmatch, json, os, pathlib, re, shutil, subprocess, sys
sys.path.insert(0, "/ws/zvisor_cases/scripts")
import extract_benchmarks as eb

cfg = json.loads({cfg_json!r})
ws = pathlib.Path("/ws")
out_root = ws / cfg["out_rel"]
if out_root.exists():
    shutil.rmtree(out_root)
logs_dir = out_root / "logs"
logs_dir.mkdir(parents=True, exist_ok=True)

def sanitize(name):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)

def is_bench(name, suite):
    if suite in eb.BENCHMARK_SUITES or "bench" in suite or "zvisor_bench" in name:
        return True
    return name.startswith(("benchmark.", "el1.benchmark.", "el2.benchmark.", "zvisor.benchmark."))

def strip_role_prefix(pat):
    for pfx in ("el1.", "el2.", "zvisor."):
        if pat.startswith(pfx):
            return pat[len(pfx):]
    return pat

def collect_handler_logs(tw_out):
    out = {{}}
    tj = tw_out / "twister.json"
    if not tj.is_file():
        return None, out
    data = json.loads(tj.read_text(encoding="utf-8"))
    for ts in data.get("testsuites") or []:
        name = ts.get("name", "")
        plat = ts.get("platform", "")
        # Locate handler.log matching testsuite (exact parent dir first, then substring)
        exact = []
        cand = []
        for p in tw_out.rglob("handler.log"):
            if p.parent.name in (name, sanitize(name)):
                exact.append(p)
            elif name in str(p) or sanitize(name) in str(p):
                cand.append(p)
        picked = exact or cand
        if not picked and len(data.get("testsuites") or []) == 1:
            picked = list(tw_out.rglob("handler.log"))
        if picked:
            out[(name, plat)] = picked[0].read_text(encoding="utf-8", errors="replace")
    return data, out

all_testsuites = []
zephyr_sha = subprocess.check_output(
    ["git", "-c", "safe.directory=*", "-C", "/ws/zephyr", "rev-parse", "--short=12", "HEAD"],
    text=True,
).strip()

SCENARIO_RE = re.compile(r"^  ([A-Za-z0-9_.-]+):\\s*(?:\\{{\\}})?\\s*$")

def discover_scenarios_in_dirs(target_dirs):
    found = []
    for td in target_dirs:
        root = ws / td
        for fname in ("tests.yaml", "testcase.yaml", "sample.yaml"):
            for yp in sorted(root.rglob(fname)) if root.is_dir() else []:
                in_tests = False
                for ln in yp.read_text(encoding="utf-8", errors="replace").splitlines():
                    if ln.startswith("tests:"):
                        in_tests = True
                        continue
                    if in_tests and ln and not ln.startswith(" "):
                        in_tests = False
                    if in_tests:
                        m = SCENARIO_RE.match(ln)
                        if m:
                            found.append(m.group(1))
    return list(dict.fromkeys(found))

for suite_name, spec in cfg["specs"]:
    sub_id = spec["id"]
    platform = spec["platform"]
    target_dirs = spec["target_dirs"]
    extra_args = list(spec.get("extra_args") or [])
    suite_is_bench = is_bench("", suite_name)
    runs = cfg["bench_runs"] if suite_is_bench else 1

    # Match optional case filter (supporting globs & role prefixes) against actual scenarios in target_dirs
    s_args = []
    if cfg["cases"]:
        avail = discover_scenarios_in_dirs(target_dirs)
        matched = []
        for sc in avail:
            # Build role-prefixed alias matching el1./el2. suite convention
            prefixed = sc
            if suite_name in ("el1_zvisor_bench", "el1_benchmarks") and not sc.startswith("el1."):
                prefixed = f"el1.{{sc}}"
            elif suite_name in ("el2_zvisor_bench", "el2_benchmarks") and not sc.startswith("el2."):
                prefixed = f"el2.{{sc}}"
            for pat in cfg["cases"]:
                if (
                    sc == pat
                    or prefixed == pat
                    or fnmatch.fnmatchcase(sc, pat)
                    or fnmatch.fnmatchcase(prefixed, pat)
                ):
                    matched.append(sc)
                    break
        if not matched:
            continue
        for sc in matched:
            s_args.extend(["-s", sc])

    base_out = out_root / f"tw-{{sub_id}}"
    run_twisters = []
    run_logs = []

    if runs > 1:
        # Build once (--build-only), then execute N times cleanly via --test-only
        build_cmd = [
            sys.executable, "/ws/zephyr/scripts/twister",
            "-j", str(os.cpu_count() or 8),
            "--timeout-multiplier", str(cfg["timeout_multiplier"]),
            "-O", str(base_out),
            "-p", platform,
            "--no-detailed-test-id",
            "--build-only",
            "--clobber-output",
            *extra_args,
        ]
        for td in target_dirs:
            build_cmd.extend(["-T", td])
        if s_args:
            build_cmd.extend(s_args)
        print(f"QEMU [{{sub_id}}] build once for {{runs}}x runs ({{platform}})...", flush=True)
        subprocess.run(build_cmd, cwd="/ws", check=False)
        built_tj = base_out / "twister.json"
        if not built_tj.is_file():
            print(f"QEMU [{{sub_id}}]: build-only produced no twister.json", flush=True)
            continue
        built_snapshot = built_tj.read_text(encoding="utf-8")

        for r_idx in range(1, runs + 1):
            built_tj.write_text(built_snapshot, encoding="utf-8")
            for hlog in base_out.rglob("handler.log"):
                hlog.unlink(missing_ok=True)
            run_cmd = [
                sys.executable, "/ws/zephyr/scripts/twister",
                "-j", str(os.cpu_count() or 8),
                "--timeout-multiplier", str(cfg["timeout_multiplier"]),
                "-O", str(base_out),
                "-p", platform,
                "--no-detailed-test-id",
                "--test-only",
                *extra_args,
            ]
            for td in target_dirs:
                run_cmd.extend(["-T", td])
            if s_args:
                run_cmd.extend(s_args)
            print(f"QEMU [{{sub_id}}] run {{r_idx}}/{{runs}} ({{platform}})...", flush=True)
            subprocess.run(run_cmd, cwd="/ws", check=False)
            data, hlogs = collect_handler_logs(base_out)
            if data is None:
                print(f"QEMU [{{sub_id}}] run {{r_idx}}/{{runs}}: no twister.json produced", flush=True)
                break
            run_twisters.append(data)
            run_logs.append(hlogs)
    else:
        cmd = [
            sys.executable, "/ws/zephyr/scripts/twister",
            "-j", str(os.cpu_count() or 8),
            "--timeout-multiplier", str(cfg["timeout_multiplier"]),
            "-O", str(base_out),
            "-p", platform,
            "--no-detailed-test-id",
            "--clobber-output",
            *extra_args,
        ]
        for td in target_dirs:
            cmd.extend(["-T", td])
        if s_args:
            cmd.extend(s_args)
        print(f"QEMU [{{sub_id}}] run 1/1 ({{platform}})...", flush=True)
        subprocess.run(cmd, cwd="/ws", check=False)
        data, hlogs = collect_handler_logs(base_out)
        if data is not None:
            run_twisters.append(data)
            run_logs.append(hlogs)

    if not run_twisters:
        continue

    first_suites = run_twisters[0].get("testsuites") or []
    for ts in first_suites:
        orig_name = ts["name"]
        plat = ts.get("platform") or platform
        # Apply el1./el2. prefix for bare baseline suites matching extract_benchmarks conventions
        disp_name = orig_name
        if suite_name in ("el1_zvisor_bench", "el1_benchmarks") and not disp_name.startswith("el1."):
            disp_name = f"el1.{{disp_name}}"
        elif suite_name in ("el2_zvisor_bench", "el2_benchmarks") and not disp_name.startswith("el2."):
            disp_name = f"el2.{{disp_name}}"

        safe = sanitize(disp_name)
        case_is_bench = is_bench(disp_name, suite_name)
        n_actual = len(run_twisters) if case_is_bench else 1

        if n_actual > 1:
            parts = []
            per_run_metrics = []
            passed_runs = 0
            _, canon = eb.classify_role_and_canonical(disp_name, suite_name)
            for idx_r in range(n_actual):
                ts_r = next((x for x in (run_twisters[idx_r].get("testsuites") or []) if x["name"] == orig_name), ts)
                st_r = ts_r.get("status", "failed")
                txt_r = run_logs[idx_r].get((orig_name, plat), "")
                (logs_dir / f"{{safe}}.run{{idx_r + 1}}.log").write_text(txt_r, encoding="utf-8")
                parts.append(f"=== [BENCH RUN {{idx_r + 1}}/{{n_actual}}] (board=qemu_cortex_a53, status={{st_r}}) ===")
                parts.append(txt_r.rstrip())
                if st_r == "passed":
                    passed_runs += 1
                    parsed = eb.parse_log_metrics(txt_r, case_name=disp_name, canonical_case=canon, platform_group="qemu_cortex_a53")
                    if parsed:
                        per_run_metrics.append(parsed)
            avg = eb.average_metric_runs(per_run_metrics) if per_run_metrics else []
            parts.append(f"=== [BENCH AVG SUMMARY: {{passed_runs}}/{{n_actual}} PASSED, board=qemu_cortex_a53] ===")
            for m in avg:
                vals_s = ",".join(f"{{v:g}}" for v in m.get("run_values") or [])
                parts.append(f"AVG | {{m['metric']}} = {{m['value']:g}} {{m['unit']}} (runs={{m['runs']}}, min={{m['run_min']:g}}, max={{m['run_max']:g}}, stdev={{m['run_stdev']:g}}, samples=[{{vals_s}}])")
                print(f"  => [QEMU] {{disp_name}} | {{m['metric']}}={{m['value']:g}} {{m['unit']}} (avg/{{m['runs']}}x, σ={{m['run_stdev']:g}})", flush=True)
            combined = "\\n".join(parts) + "\\n"
            (logs_dir / f"{{safe}}.log").write_text(combined, encoding="utf-8")
            ts_out = dict(ts)
            ts_out["name"] = disp_name
            ts_out["suite"] = suite_name
            ts_out["path"] = suite_name
            ts_out["status"] = "passed" if passed_runs >= (n_actual + 1) // 2 else "failed"
            ts_out["bench_runs"] = n_actual
            ts_out["bench_runs_passed"] = passed_runs
            ts_out["log_file"] = f"{{safe}}.log"
            ts_out["bench_metrics_avg"] = {{
                m["metric"]: {{
                    "value": m["value"], "unit": m["unit"], "runs": m["runs"],
                    "min": m["run_min"], "max": m["run_max"], "stdev": m["run_stdev"],
                    "values": m["run_values"],
                }} for m in avg
            }}
            all_testsuites.append(ts_out)
        else:
            txt_r = run_logs[0].get((orig_name, plat), "")
            (logs_dir / f"{{safe}}.log").write_text(txt_r, encoding="utf-8")
            ts_out = dict(ts)
            ts_out["name"] = disp_name
            ts_out["suite"] = suite_name
            ts_out["path"] = suite_name
            ts_out["log_file"] = f"{{safe}}.log"
            all_testsuites.append(ts_out)

summary_payload = {{
    "environment": {{
        "board": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
        "bench_runs": cfg["bench_runs"],
        "zephyr_sha": zephyr_sha,
    }},
    "testsuites": all_testsuites,
}}
(out_root / "twister.json").write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")
print(f"QEMU done: {{len(all_testsuites)}} case(s) -> {{out_root / 'twister.json'}}", flush=True)
"""


def run_hw_leg(
    *,
    repo_dir: Path,
    minilab_host: str,
    minilab_dir: str,
    board_id: str,
    board_pattern: str,
    suites: list[str],
    cases: list[str],
    bench_runs: int,
    bundle_source: str,
    timeout_multiplier: float,
    out_dir: Path,
) -> dict[str, Any]:
    """Run the 1-free-board real-hardware leg on minilab host."""
    hw_out = out_dir / "hw"
    hw_out.mkdir(parents=True, exist_ok=True)
    remote_out = f"{minilab_dir}/rock5b-results"

    # Sync lightweight runner + benchmark parser scripts to minilab host
    _log("HW", f"Syncing runner scripts to {minilab_host}:{minilab_dir}...")
    rc = _stream_cmd(
        "HW",
        [
            "ssh",
            minilab_host,
            f"mkdir -p {minilab_dir}/scripts",
        ],
    )
    if rc != 0:
        raise RuntimeError(f"Failed to prepare remote directory on {minilab_host} (rc={rc})")

    for script_name in ("run_rock5b_minilab.py", "extract_benchmarks.py"):
        rc = _stream_cmd(
            "HW",
            [
                "scp",
                "-q",
                str(repo_dir / "scripts" / script_name),
                f"{minilab_host}:{minilab_dir}/scripts/{script_name}",
            ],
        )
        if rc != 0:
            raise RuntimeError(f"Failed to sync {script_name} to {minilab_host}")

    remote_args = [
        "python3",
        "scripts/run_rock5b_minilab.py",
        "--board-id",
        board_id,
        "--max-boards",
        "1",
        "--board-pattern",
        board_pattern,
        "--bench-runs",
        str(bench_runs),
        "--out-dir",
        "rock5b-results",
        "--work-dir",
        ".work-flow-run",
        "--timeout-multiplier",
        str(timeout_multiplier),
    ]
    if bundle_source == "release":
        remote_args.append("--from-release")
    elif bundle_source.endswith((".tar.gz", ".tgz")):
        remote_args.extend(["--bundle-tar", bundle_source])
    else:
        remote_args.extend(["--bundle-dir", bundle_source])
    if suites:
        remote_args.extend(["--suites", *suites])
    if cases:
        remote_args.extend(["--cases", *cases])

    cmd_str = f"cd {minilab_dir} && " + " ".join(shlex.quote(a) for a in remote_args)
    _log("HW", f"Starting 1-free-board execution on {minilab_host} (board={board_id}, bench_runs={bench_runs})...")
    rc = _stream_cmd("HW", ["ssh", "-tt", minilab_host, cmd_str])
    if rc != 0:
        raise RuntimeError(f"Minilab hardware run failed on {minilab_host} (rc={rc})")

    # Pull back results (twister.json, meta.json, logs/)
    tar_local = hw_out / "hw_results.tar.gz"
    pull = subprocess.run(
        ["ssh", minilab_host, f"tar -czf - -C {remote_out} ."],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if pull.returncode != 0:
        raise RuntimeError(f"Failed to fetch HW results from {minilab_host}: {pull.stderr.decode('utf-8', 'replace')}")
    tar_local.write_bytes(pull.stdout)
    with tarfile.open(tar_local, "r:gz") as tf:
        tf.extractall(hw_out)
    tar_local.unlink(missing_ok=True)
    _log("HW", f"Pulled real-hardware results -> {hw_out / 'twister.json'}")
    return json.loads((hw_out / "twister.json").read_text(encoding="utf-8"))


def run_qemu_leg(
    *,
    repo_dir: Path,
    qemu_host: str,
    qemu_ws: str,
    qemu_image: str,
    suites: list[str],
    cases: list[str],
    bench_runs: int,
    timeout_multiplier: float,
    out_dir: Path,
) -> dict[str, Any]:
    """Run the remote QEMU simulation leg on remote-qemu-host concurrently."""
    qemu_out = out_dir / "qemu"
    qemu_out.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    remote_out_rel = f"builds/flow_qemu_{ts_tag}"

    # Sync latest extract_benchmarks.py to remote workspace so multi-run averaging matches locally
    rc = _stream_cmd(
        "QEMU",
        [
            "scp",
            "-q",
            str(repo_dir / "scripts" / "extract_benchmarks.py"),
            f"{qemu_host}:{qemu_ws}/zvisor_cases/scripts/extract_benchmarks.py",
        ],
    )
    if rc != 0:
        raise RuntimeError(f"Failed to sync extract_benchmarks.py to {qemu_host}")

    remote_py = build_qemu_remote_script(
        suites=suites,
        cases=cases,
        bench_runs=bench_runs,
        out_rel=remote_out_rel,
        timeout_multiplier=timeout_multiplier,
    )
    remote_script_path = f"{qemu_ws}/builds/.flow_qemu_runner_{ts_tag}.py"
    upload = subprocess.run(
        ["ssh", qemu_host, f"mkdir -p {shlex.quote(qemu_ws)}/builds && cat > {shlex.quote(remote_script_path)}"],
        input=remote_py,
        text=True,
        capture_output=True,
        check=False,
    )
    if upload.returncode != 0:
        raise RuntimeError(f"Failed to upload QEMU runner script to {qemu_host}: {upload.stderr}")

    container_script = f"/ws/builds/.flow_qemu_runner_{ts_tag}.py"
    podman_cmd = (
        f"podman run --rm --user 0 --security-opt label=disable -v {shlex.quote(qemu_ws)}:/ws -w /ws "
        f"{shlex.quote(qemu_image)} python3 {shlex.quote(container_script)}"
    )
    _log("QEMU", f"Starting QEMU simulation on {qemu_host} (suites={suites}, bench_runs={bench_runs})...")
    rc = _stream_cmd("QEMU", ["ssh", qemu_host, podman_cmd])
    if rc != 0:
        raise RuntimeError(f"Remote QEMU run failed on {qemu_host} (rc={rc})")

    # Pull back twister.json and logs/
    tar_local = qemu_out / "qemu_results.tar.gz"
    remote_out_abs = f"{qemu_ws}/{remote_out_rel}"
    pull = subprocess.run(
        [
            "ssh",
            qemu_host,
            f"tar -czf - -C {shlex.quote(remote_out_abs)} twister.json logs && rm -f {shlex.quote(remote_script_path)}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if pull.returncode != 0:
        raise RuntimeError(f"Failed to fetch QEMU results from {qemu_host}: {pull.stderr.decode('utf-8', 'replace')}")
    tar_local.write_bytes(pull.stdout)
    with tarfile.open(tar_local, "r:gz") as tf:
        tf.extractall(qemu_out)
    tar_local.unlink(missing_ok=True)
    _log("QEMU", f"Pulled QEMU simulation results -> {qemu_out / 'twister.json'}")
    return json.loads((qemu_out / "twister.json").read_text(encoding="utf-8"))


def summarize_dual_results(
    hw_data: dict[str, Any] | None,
    qemu_data: dict[str, Any] | None,
    out_dir: Path,
) -> dict[str, Any]:
    """Extract and print side-by-side averaged benchmarks from HW and QEMU runs."""
    all_cases: list[dict[str, Any]] = []
    logs_map: dict[tuple[str, str], str] = {}

    for leg_name, data in (("hw", hw_data), ("qemu", qemu_data)):
        if not data:
            continue
        logs_dir = out_dir / leg_name / "logs"
        for ts in data.get("testsuites") or []:
            name = ts.get("name", "")
            plat = ts.get("platform", "")
            suite = ts.get("suite") or ts.get("path") or ""
            log_fname = ts.get("log_file") or f"{rrm.sanitize_filename(name)}.log"
            lf = logs_dir / log_fname
            if lf.is_file():
                logs_map[(name, plat)] = lf.read_text(encoding="utf-8", errors="replace")
            all_cases.append(
                {
                    "name": name,
                    "suite": suite,
                    "platform": plat,
                    "status": ts.get("status", "failed"),
                }
            )

    now_cst = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8)
    bench = eb.extract_benchmarks(
        all_cases,
        logs_dir=None,
        logs_map=logs_map,
        run_date=now_cst.strftime("%Y-%m-%d"),
        silicon_only=(qemu_data is None),
    )
    (out_dir / "benchmarks_flow.json").write_text(json.dumps(bench, indent=2), encoding="utf-8")

    print("\n" + "=" * 92)
    print("  ZVisor Dual-Target Averaged Benchmark Summary (1 Free HW Board + Remote QEMU)")
    print("=" * 92)
    for pgroup, pdata in (bench.get("platforms") or {}).items():
        kind = pdata.get("platform_kind", "")
        print(f"\n--- Platform: {pgroup} ({kind}) ---")
        for m in pdata.get("metrics") or []:
            z_stats = (m.get("stats") or {}).get("zvisor") or {}
            e1_stats = (m.get("stats") or {}).get("el1") or {}
            runs_str = f"{z_stats.get('runs') or e1_stats.get('runs') or 1}x"
            el1_s = f"{m['el1']:g}" if m.get("el1") is not None else "-"
            zv_s = f"{m['zvisor']:g}" if m.get("zvisor") is not None else "-"
            oh_s = f"{m['overhead_pct']:+.2f}%" if m.get("overhead_pct") is not None else "-"
            sig = z_stats.get("run_stdev")
            sig_s = f" σ={sig:g}" if sig is not None else ""
            print(
                f"  {m['metric']:<34} | {runs_str:<3} | EL1={el1_s:<10} | ZVisor={zv_s:<10} "
                f"{m['unit']:<8} | OH={oh_s:<8}{sig_s}"
            )
    print("=" * 92 + "\n", flush=True)
    return bench


def main() -> None:
    repo_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Run ZVisor benchmarks concurrently on 1 free minilab board (N-run avg) and remote QEMU server (N-run avg)."
    )
    parser.add_argument(
        "--suites",
        nargs="+",
        default=["el1_zvisor_bench", "el2_zvisor_bench", "zvisor_bench"],
        help="Suite names to run (default: el1_zvisor_bench el2_zvisor_bench zvisor_bench)",
    )
    parser.add_argument("--cases", nargs="*", default=[], help="Optional case names or globs")
    parser.add_argument(
        "--bench-runs",
        type=int,
        default=1,
        help="Number of repeated runs to average for benchmark cases (default: 1)",
    )
    parser.add_argument("--minilab-host", default=os.environ.get("ZVISOR_MINILAB_HOST", DEFAULT_MINILAB_HOST))
    parser.add_argument("--minilab-dir", default=os.environ.get("ZVISOR_MINILAB_DIR", DEFAULT_MINILAB_DIR))
    parser.add_argument(
        "--board-id",
        default=os.environ.get("ZVISOR_BOARD_ID", "auto"),
        help="Target minilab board ID, or 'auto' to pick 1 FREE RK3588 board (default: auto)",
    )
    parser.add_argument("--board-pattern", default=rrm.DEFAULT_BOARD_PATTERN)
    parser.add_argument(
        "--hw-bundle",
        default="release",
        help="Hardware image source on minilab: 'release' (default) or remote bundle dir/tar path",
    )
    parser.add_argument("--qemu-host", default=os.environ.get("ZVISOR_QEMU_HOST", DEFAULT_QEMU_HOST))
    parser.add_argument("--qemu-ws", default=os.environ.get("ZVISOR_QEMU_WS", DEFAULT_QEMU_WS))
    parser.add_argument("--qemu-image", default=os.environ.get("ZVISOR_QEMU_IMAGE", DEFAULT_QEMU_IMAGE))
    parser.add_argument("--timeout-multiplier", type=float, default=2.0)
    parser.add_argument("--out-dir", type=Path, default=repo_dir / ".work-bench-flow")
    parser.add_argument("--hw-only", action="store_true", help="Only run the 1-free-board hardware leg")
    parser.add_argument("--qemu-only", action="store_true", help="Only run the remote QEMU leg")
    parser.add_argument("--preview-dir", type=Path, default=None, help="Optional output dir to build merged Pages preview")
    args = parser.parse_args()

    if args.hw_only and args.qemu_only:
        parser.error("--hw-only and --qemu-only are mutually exclusive")
    if not args.qemu_only and not args.minilab_host:
        parser.error("Set ZVISOR_MINILAB_HOST or pass --minilab-host for hardware runs")
    if not args.hw_only and (not args.qemu_host or not args.qemu_ws or not args.qemu_image):
        parser.error(
            "Set ZVISOR_QEMU_HOST, ZVISOR_QEMU_WS and ZVISOR_QEMU_IMAGE (or pass --qemu-*) for remote QEMU runs"
        )

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bench_runs = max(1, int(args.bench_runs))

    def _on_sig(signum: int, _frame) -> None:
        with _CHILD_LOCK:
            procs = list(_CHILD_PROCS)
        for p in procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except OSError:
                    pass
        sys.exit(128 + signum)

    signal.signal(signal.SIGINT, _on_sig)
    signal.signal(signal.SIGTERM, _on_sig)

    t0 = time.monotonic()
    hw_data: dict[str, Any] | None = None
    qemu_data: dict[str, Any] | None = None
    errors: list[tuple[str, BaseException]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futs: dict[str, concurrent.futures.Future] = {}
        if not args.qemu_only:
            futs["hw"] = pool.submit(
                run_hw_leg,
                repo_dir=repo_dir,
                minilab_host=args.minilab_host,
                minilab_dir=args.minilab_dir,
                board_id=args.board_id,
                board_pattern=args.board_pattern,
                suites=args.suites,
                cases=args.cases,
                bench_runs=bench_runs,
                bundle_source=args.hw_bundle,
                timeout_multiplier=args.timeout_multiplier,
                out_dir=out_dir,
            )
        if not args.hw_only:
            futs["qemu"] = pool.submit(
                run_qemu_leg,
                repo_dir=repo_dir,
                qemu_host=args.qemu_host,
                qemu_ws=args.qemu_ws,
                qemu_image=args.qemu_image,
                suites=args.suites,
                cases=args.cases,
                bench_runs=bench_runs,
                timeout_multiplier=args.timeout_multiplier,
                out_dir=out_dir,
            )

        for leg, fut in futs.items():
            try:
                res = fut.result()
                if leg == "hw":
                    hw_data = res
                else:
                    qemu_data = res
            except BaseException as exc:
                errors.append((leg, exc))
                _log(leg.upper(), f"ERROR: {exc}")

    if hw_data or qemu_data:
        summarize_dual_results(hw_data, qemu_data, out_dir)

    if args.preview_dir is not None and (hw_data or qemu_data):
        preview_dir = args.preview_dir.resolve()
        cmd = [sys.executable, str(repo_dir / "scripts" / "build_pages.py"), "--out-dir", str(preview_dir)]
        if hw_data and (out_dir / "hw" / "twister.json").is_file():
            cmd.extend(["--hw-twister-json", str(out_dir / "hw" / "twister.json")])
            if (out_dir / "hw" / "meta.json").is_file():
                cmd.extend(["--hw-meta-json", str(out_dir / "hw" / "meta.json")])
        if qemu_data and (out_dir / "qemu" / "twister.json").is_file():
            q_logs_json = out_dir / "qemu" / "logs.json"
            q_logs_map: dict[str, str] = {}
            q_logs_dir = out_dir / "qemu" / "logs"
            for ts in qemu_data.get("testsuites") or []:
                nm = ts.get("name", "")
                pl = ts.get("platform", "")
                lf = q_logs_dir / (ts.get("log_file") or f"{rrm.sanitize_filename(nm)}.log")
                if nm and pl and lf.is_file():
                    q_logs_map[f"{pl}|{nm}"] = lf.read_text(encoding="utf-8", errors="replace")
            q_logs_json.write_text(json.dumps(q_logs_map), encoding="utf-8")
            cmd.extend(["--twister-jsons", str(out_dir / "qemu" / "twister.json"), "--logs-jsons", str(q_logs_json)])
        subprocess.run(cmd, check=True)
        print(f"Generated merged HW + QEMU preview dashboard -> {preview_dir}", flush=True)

    elapsed = time.monotonic() - t0
    print(f"Dual-target flow finished in {elapsed:.1f}s (out={out_dir})", flush=True)
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
