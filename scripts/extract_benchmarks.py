#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extract structured performance metrics from ZVisor/Zephyr benchmark logs.

Parses both:
  1. Upstream Zephyr benchmarks already executed by zvisor-cases
     (latency_measure, crypto.psa, ipi_metric, kernel.scheduler,
      kernel.application, thread_metric, etc.)
  2. Decoupled zvisor-benchmark west module suites
     (coremark, coremark_pro, thread_metric, vmexit, mem_io, irq_latency,
      lifecycle_boot, ivshmem_ipc, smp_guest, multi_vm, footprint)

Pairs Bare EL1 vs Bare EL2 vs ZVisor Guest (plus optional Xen reference
baselines) on the same platform group, computes normalized overhead percentages,
and produces:
  - data/benchmarks_latest.json
  - data/benchmarks_history.json (rolling 90-day KPI trend)
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

BENCHMARK_SUITES = frozenset(
    {
        "benchmarks",
        "el1_benchmarks",
        "el2_benchmarks",
        "zvisor_bench",
        "el1_zvisor_bench",
        "el2_zvisor_bench",
    }
)

# Thresholds for overhead_pct (positive = slower / higher virtualization cost).
OK_THRESHOLD_PCT = 2.0
WARN_THRESHOLD_PCT = 5.0

CATEGORY_ORDER = {
    "vmexit_irq": 0,
    "mem_io": 1,
    "rtos": 2,
    "multi_vm_smp": 3,
    "lifecycle_footprint": 4,
    "cpu": 5,
    "crypto": 6,
}

KEY_METRICS = (
    "vmexit.hvc.psci_version",
    "vmexit.mmio.gicd_typer_read",
    "irq.vtimer_e2e_wakeup",
    "intrf.active_host.vtimer_e2e_wakeup",
    "intrf.active_host.cpu_steal_ppm",
    "mem.stream_copy_2m",
    "mem.tlb_page_walk_8m",
    "mmu.tlbi_refill_32p",
    "thread_metric.preemptive",
    "thread_metric.interrupt_preemption",
    "smp.cross_cpu_ipi_pingpong",
    "ipc.copy_16k",
    "lifecycle.cold_boot_to_main",
    "coremark.iterations_per_sec",
)
KEY_METRIC_SET = frozenset(KEY_METRICS)

# Zephyr upstream latency_measure line:
#   thread.yield.preemptive.ctx.k_to_k - Context switch via k_yield : 3 cycles , 159 ns :
LATENCY_MEASURE_RE = re.compile(
    r"^\s*([A-Za-z0-9_.+-]+)\s+-\s+(.+?)\s*:\s*([0-9]+)\s+cycles\s*,\s*([0-9]+)\s+ns\s*:",
)

# PSA crypto section header + Ops/Sec
PSA_SECTION_RE = re.compile(r"^\s*([A-Za-z0-9_/-]+)\s*={5,}")
PSA_OPS_RE = re.compile(r"^\s*Ops/Sec:\s*([0-9.]+)")

# IPI-metric lines
IPI_AVG_RE = re.compile(r"Average Wake Latency Cycles:\s*([0-9.]+)")
IPI_MAX_RE = re.compile(r"Maximum Wake Latency Cycles:\s*([0-9.]+)")
IPI_TRIPS_RE = re.compile(r"Wake Round Trips:\s*([0-9]+)")
IPI_PREEMPT_TOTAL_RE = re.compile(r"Preemptive Counter Total:\s*([0-9]+)")
IPI_ISSUED_RE = re.compile(r"Schedule IPIs Issued:\s*([0-9]+)")
IPI_TOTAL_WORK_RE = re.compile(r"Total Work:\s*([0-9]+)")

# kernel.scheduler lines:
#   unpend 7 ready 14 switch 7 pend 14 tot 42 (avg 42)
SCHED_AVG_RE = re.compile(
    r"unpend\s+\d+\s+ready\s+\d+\s+switch\s+\d+\s+pend\s+\d+\s+tot\s+\d+\s+\(avg\s+(\d+)\)"
)
# kernel.scheduler_userspace lines:
#   Swapping  2 threads: 23274489 cyc & 1000000 rounds ->    969 ns per ctx
SCHED_USER_SWAP_RE = re.compile(
    r"Swapping\s+(\d+)\s+threads:\s+\d+\s+cyc\s+&\s+\d+\s+rounds\s+->\s+([0-9.]+)\s+ns\s+per\s+ctx"
)
# sched_queues / wait_queues REC lines:
#   REC: sched.add.thread.ReadyQ_tail.avg - Add threads..., avg. : 12 cycles , 500 ns :
QUEUE_REC_RE = re.compile(
    r"^\s*REC:\s*([A-Za-z0-9_.+-]+)\s+-\s+(.+?)\s*:\s*([0-9]+)\s+cycles\s*,\s*([0-9]+)\s+ns\s*:"
)
# timeout_mgmt lines
TIMEOUT_STAT_RE = re.compile(
    r"^\s*(Minimum|Maximum|Average)\s*:\s*[0-9]+\s+cycles\s*\(\s*([0-9]+)\s+nsec\)"
)
# posix.threads CSV lines:
#   k_thread, ALL, 5, 2215656, 1, 443131
POSIX_THREAD_RATE_RE = re.compile(
    r"^\s*(k_thread|pthread)\s*,\s*ALL\s*,\s*[0-9.]+\s*,\s*[0-9]+\s*,\s*[0-9]+\s*,\s*([0-9.]+)\s*$"
)
# memory_allocators sections
MEM_ALLOC_HDR_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\s+#{10,}")
MEM_ALLOC_OP_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\s+={10,}")
MEM_ALLOC_MEAN_RE = re.compile(r"^\s*Mean\(u\):\s*([0-9.]+)")
# sys_kernel (kernel.core)
SYS_KERNEL_CASE_RE = re.compile(r"^\s*TEST CASE:\s*(.+?)\s*$")
SYS_KERNEL_AVG_RE = re.compile(r"^\s*DETAILS:\s*Average time for 1 iteration:\s*([0-9.]+)\s*nSec")
# app_kernel (kernel.application)
APP_KERNEL_MSG_OH_RE = re.compile(r"message overhead:\s*([0-9.]+)\s+nsec/packet")
APP_KERNEL_PIPE_2048_RE = re.compile(
    r"^\|\s*2048\|\s*2048\|\s*([0-9.]+)\|\s*([0-9.]+)\|\s*([0-9.]+)\|\s*([0-9.]+)\|\s*([0-9.]+)\|\s*([0-9.]+)\|"
)


def is_benchmark_case(suite: str, name: str = "") -> bool:
    s = (suite or "").strip()
    n = (name or "").strip()
    return (
        s in BENCHMARK_SUITES
        or "bench" in s
        or "zvisor_bench" in n
        or n.startswith(("benchmark.", "el1.benchmark.", "el2.benchmark.", "zvisor.benchmark."))
    )


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")

# CoreMark
COREMARK_SCORE_RE = re.compile(r"Iterations/Sec\s*:\s*([0-9.]+)")
COREMARK_TICKS_RE = re.compile(r"Total ticks\s*:\s*(\d+)")
COREMARK_ITERS_RE = re.compile(r"Iterations\s*:\s*(\d+)")

# CoreMark-PRO PERF line:
#   -- linear_alg-mid-100x100-sp:workloads/sec= 2.50039
CMPRO_PERF_RE = re.compile(r"^--\s*([A-Za-z0-9_.-]+):workloads/sec=\s*([0-9.]+)")

# Thread-Metric
TM_TOTAL_RE = re.compile(r"Time Period Total:\s*(\d+)")

# Generic structured key=value record line (future-proof):
#   BENCH_METRIC|suite=...|metric=...|unit=...|value=...|better=lower|p50=...|p99=...|max=...
BENCH_METRIC_PREFIX = "BENCH_METRIC|"

# Multi-run benchmark log delimiters emitted by run_rock5b_minilab.py (--bench-runs N)
BENCH_RUN_HEADER_RE = re.compile(r"^===\s*\[BENCH RUN\s+\d+/\d+[^\]]*\].*?===\s*$", re.M)
BENCH_AVG_SUMMARY_RE = re.compile(r"^===\s*\[BENCH AVG SUMMARY[^\]]*\].*?===\s*$", re.M)


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def platform_group_for(platform: str) -> tuple[str, str]:
    """Map a Twister platform identifier to (platform_group, platform_kind)."""
    p = (platform or "").strip()
    low = p.lower()
    if "qemu" in low:
        return "qemu_cortex_a53", "qemu_tcg"
    if "rock_5b_plus" in low:
        return "rock_5b_plus/rk3588/smp", "silicon"
    if "rock_5b" in low:
        return "rock_5b/rk3588/smp", "silicon"
    return p or "unknown", "silicon"


def classify_role_and_canonical(case_name: str, suite: str) -> tuple[str, str]:
    """Return (role, canonical_case_id) where role in {'el1', 'el2', 'zvisor'}."""
    name = (case_name or "").strip()
    s = (suite or "").strip()

    if s in ("el1_benchmarks", "el1_zvisor_bench") or name.startswith("el1."):
        role = "el1"
    elif s in ("el2_benchmarks", "el2_zvisor_bench") or name.startswith("el2."):
        role = "el2"
    elif s in ("benchmarks", "zvisor_bench") or name.startswith("zvisor."):
        role = "zvisor"
    else:
        role = "zvisor"

    canon = name
    for prefix in ("zvisor.", "el1.", "el2."):
        if canon.startswith(prefix):
            canon = canon[len(prefix) :]
            break
    return role, canon


def parse_bench_metadata(clean: str) -> dict[str, int] | None:
    for raw in clean.splitlines():
        line = raw.strip()
        if line.startswith("B,"):
            parts = line.split(",")
            if len(parts) == 8:
                try:
                    return {
                        "version": int(parts[1]),
                        "counter_hz": int(parts[2]),
                        "mpidr": int(parts[3]),
                        "el": int(parts[4]),
                        "param0": int(parts[5]),
                        "param1": int(parts[6]),
                        "cpus": int(parts[7]),
                    }
                except ValueError:
                    continue
    return None


def _metric_rec(
    *,
    category: str,
    suite_group: str,
    metric: str,
    label: str,
    unit: str,
    better: str,
    value: float,
    p50: float | None = None,
    p99: float | None = None,
    max_val: float | None = None,
    min_val: float | None = None,
    mean_val: float | None = None,
    paired_expected: bool = True,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "category": category,
        "suite_group": suite_group,
        "metric": metric,
        "label": label,
        "unit": unit,
        "better": better,
        "value": round(float(value), 4),
        "paired_expected": paired_expected,
    }
    if p50 is not None:
        rec["p50"] = round(float(p50), 4)
    if p99 is not None:
        rec["p99"] = round(float(p99), 4)
    if max_val is not None:
        rec["max"] = round(float(max_val), 4)
    if min_val is not None:
        rec["min"] = round(float(min_val), 4)
    if mean_val is not None:
        rec["mean"] = round(float(mean_val), 4)
    return rec


def average_metric_runs(per_run_metrics: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Aggregate repeated benchmark run metrics using arithmetic mean."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    order: list[tuple[str, str]] = []
    for run_list in per_run_metrics:
        for rec in run_list:
            key = (rec["suite_group"], rec["metric"])
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(rec)

    averaged: list[dict[str, Any]] = []
    for key in order:
        recs = grouped[key]
        base = dict(recs[0])
        vals = [float(r["value"]) for r in recs]
        base["value"] = round(statistics.mean(vals), 4)
        base["runs"] = len(vals)
        base["run_values"] = [round(v, 4) for v in vals]
        base["run_min"] = round(min(vals), 4)
        base["run_max"] = round(max(vals), 4)
        base["run_stdev"] = round(statistics.stdev(vals), 4) if len(vals) > 1 else 0.0

        for stat_k in ("p50", "p99", "mean"):
            svals = [float(r[stat_k]) for r in recs if stat_k in r and r[stat_k] is not None]
            if svals:
                base[stat_k] = round(statistics.mean(svals), 4)
        mins = [float(r["min"]) for r in recs if "min" in r and r["min"] is not None]
        if mins:
            base["min"] = round(min(mins), 4)
        maxs = [float(r["max"]) for r in recs if "max" in r and r["max"] is not None]
        if maxs:
            base["max"] = round(max(maxs), 4)
        averaged.append(base)
    return averaged


def parse_log_metrics(
    text: str,
    *,
    case_name: str,
    canonical_case: str,
    platform_group: str,
) -> list[dict[str, Any]]:
    """Extract all recognized benchmark metrics from a case log (auto-averaging multi-run logs)."""
    if not text or not text.strip():
        return []

    clean = strip_ansi(text)
    matches = list(BENCH_RUN_HEADER_RE.finditer(clean))
    if matches:
        summary_m = BENCH_AVG_SUMMARY_RE.search(clean)
        body_end = summary_m.start() if summary_m else len(clean)
        per_run: list[list[dict[str, Any]]] = []
        for idx, m in enumerate(matches):
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else body_end
            chunk = clean[start:end].strip()
            if not chunk:
                continue
            parsed = _parse_single_log_metrics(
                chunk,
                case_name=case_name,
                canonical_case=canonical_case,
                platform_group=platform_group,
            )
            if parsed:
                per_run.append(parsed)
        if per_run:
            return average_metric_runs(per_run)

    return _parse_single_log_metrics(
        clean,
        case_name=case_name,
        canonical_case=canonical_case,
        platform_group=platform_group,
    )


def _parse_single_log_metrics(
    clean: str,
    *,
    case_name: str,
    canonical_case: str,
    platform_group: str,
) -> list[dict[str, Any]]:
    """Extract all recognized benchmark metrics from a single run's normalized log text."""
    if not clean or not clean.strip():
        return []

    meta = parse_bench_metadata(clean)
    default_hz = 24_000_000 if "rock_5b" in platform_group else 62_500_000
    freq_hz = meta["counter_hz"] if (meta and meta.get("counter_hz", 0) > 0) else default_hz
    ns_per_tick = 1e9 / float(freq_hz)
    us_per_tick = 1e6 / float(freq_hz)

    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def add(rec: dict[str, Any]) -> None:
        k = f"{rec['suite_group']}::{rec['metric']}"
        if k in seen_keys:
            # Keep the last occurrence (e.g. steady-state sample)
            out[:] = [x for x in out if f"{x['suite_group']}::{x['metric']}" != k]
        seen_keys.add(k)
        out.append(rec)

    lines = clean.splitlines()

    # 0. Generic BENCH_METRIC|k=v|... lines
    for raw in lines:
        line = raw.strip()
        if not line.startswith(BENCH_METRIC_PREFIX):
            continue
        kv: dict[str, str] = {}
        for tok in line[len(BENCH_METRIC_PREFIX) :].split("|"):
            if "=" in tok:
                k, v = tok.split("=", 1)
                kv[k.strip()] = v.strip()
        if "metric" in kv and ("value" in kv or "p50" in kv):
            try:
                val = float(kv.get("value") or kv["p50"])
                m_suite = kv.get("suite", canonical_case)
                m_name = kv["metric"]
                # Namespace host_interference scenarios (idle_host / active_host / cpu0_guest)
                # so all RFC #129322 scenarios coexist cleanly without metric collisions.
                if m_suite == "host_interference" and m_name.startswith("intrf."):
                    scenario = canonical_case.split(".")[-1] if "." in canonical_case else ""
                    if scenario and scenario != "host_interference" and not m_name.startswith(f"intrf.{scenario}."):
                        m_name = f"intrf.{scenario}.{m_name[len('intrf.'):]}"
                add(
                    _metric_rec(
                        category=kv.get("category", "rtos"),
                        suite_group=m_suite,
                        metric=m_name,
                        label=kv.get("label", m_name),
                        unit=kv.get("unit", "ns"),
                        better=kv.get("better", "lower"),
                        value=val,
                        p50=float(kv["p50"]) if "p50" in kv else None,
                        p99=float(kv["p99"]) if "p99" in kv else None,
                        max_val=float(kv["max"]) if "max" in kv else None,
                        paired_expected=kv.get("paired", "1") not in ("0", "false", "False"),
                    )
                )
            except ValueError:
                pass

    # 0b. Batched host_regression lines: HR,<metric>,<samples>,<batch>,<min>,<p50>,<mean>,<p99>,<max>
    if "HOST_REGRESSION BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("HR,"):
                p = line.split(",")
                if len(p) == 9:
                    try:
                        mname = p[1].strip()
                        add(
                            _metric_rec(
                                category="rtos",
                                suite_group="host_regression",
                                metric=mname,
                                label=f"Host Regression {mname}",
                                unit="ns",
                                better="lower",
                                value=float(p[5]),
                                min_val=float(p[4]),
                                p50=float(p[5]),
                                mean_val=float(p[6]),
                                p99=float(p[7]),
                                max_val=float(p[8]),
                                paired_expected=True,
                            )
                        )
                    except ValueError:
                        pass

    # 1. CoreMark 1.0
    if "Correct operation validated." in clean:
        m_score = COREMARK_SCORE_RE.search(clean)
        if m_score:
            m_ticks = COREMARK_TICKS_RE.search(clean)
            m_iters = COREMARK_ITERS_RE.search(clean)
            score = float(m_score.group(1))
            if m_ticks and m_iters and meta and int(m_ticks.group(1)) > 0:
                score = int(m_iters.group(1)) * float(meta["counter_hz"]) / int(m_ticks.group(1))
            add(
                _metric_rec(
                    category="cpu",
                    suite_group="coremark",
                    metric="coremark.iterations_per_sec",
                    label="CoreMark 1.0 (Int)",
                    unit="iter/s",
                    better="higher",
                    value=score,
                )
            )

    # 2. CoreMark-PRO
    if "COREMARK_PRO BENCHMARK COMPLETE" in clean:
        phase = None
        for raw in lines:
            line = raw.strip()
            if line.startswith("CMPRO_PHASE,"):
                phase = line.split(",", 1)[1].strip()
            elif phase == "PERF":
                m = CMPRO_PERF_RE.match(line)
                if m:
                    wld = m.group(1)
                    val = float(m.group(2))
                    add(
                        _metric_rec(
                            category="cpu",
                            suite_group="coremark_pro",
                            metric=f"coremark_pro.{wld}",
                            label=f"CoreMark-PRO {wld}",
                            unit="workloads/s",
                            better="higher",
                            value=val,
                        )
                    )

    # 3. Thread-Metric
    if "Time Period Total:" in clean:
        totals = [int(m.group(1)) for m in TM_TOTAL_RE.finditer(clean)]
        if totals:
            sub = canonical_case.split(".")[-1] if "." in canonical_case else "score"
            add(
                _metric_rec(
                    category="rtos",
                    suite_group="thread_metric",
                    metric=f"thread_metric.{sub}",
                    label=f"Thread-Metric {sub}",
                    unit="ops/period",
                    better="higher",
                    value=float(statistics.median(totals)),
                    mean_val=float(statistics.mean(totals)),
                    min_val=float(min(totals)),
                    max_val=float(max(totals)),
                )
            )

    # 4. VMExit micro-benchmark (V,name,samples,min,p50,mean,p99,max)
    if "VMEXIT BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("V,"):
                p = line.split(",")
                if len(p) == 8:
                    try:
                        mname = p[1]
                        # Trap-inducing VMExit micro-benchmarks measure absolute EL2 trap cost
                        # rather than apples-to-apples overhead against bare-metal (0-trap) reads.
                        is_trap_probe = (
                            mname.startswith(("hvc.", "mmio.", "irq."))
                            or mname in (
                                "sysreg.id_aa64pfr0_read",
                                "sysreg.id_aa64mmfr0_read",
                                "sysreg.icc_sgi1r_noop",
                            )
                        )
                        add(
                            _metric_rec(
                                category="vmexit_irq",
                                suite_group="vmexit",
                                metric=f"vmexit.{mname}",
                                label=f"VMExit {mname}",
                                unit="ns",
                                better="lower",
                                value=float(p[4]) * ns_per_tick,
                                min_val=float(p[3]) * ns_per_tick,
                                p50=float(p[4]) * ns_per_tick,
                                mean_val=float(p[5]) * ns_per_tick,
                                p99=float(p[6]) * ns_per_tick,
                                max_val=float(p[7]) * ns_per_tick,
                                paired_expected=not is_trap_probe,
                            )
                        )
                    except ValueError:
                        pass

    # 5. IRQ Latency / Hard-RT vTimer WCET (IRQ,name,samples,min,p50,mean,p99,max)
    if "IRQ_LATENCY BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("IRQ,"):
                p = line.split(",")
                if len(p) == 8:
                    try:
                        mname = p[1]
                        add(
                            _metric_rec(
                                category="vmexit_irq",
                                suite_group="irq_latency",
                                metric=mname,
                                label=f"IRQ {mname}",
                                unit="ns",
                                better="lower",
                                value=float(p[4]) * ns_per_tick,
                                min_val=float(p[3]) * ns_per_tick,
                                p50=float(p[4]) * ns_per_tick,
                                mean_val=float(p[5]) * ns_per_tick,
                                p99=float(p[6]) * ns_per_tick,
                                max_val=float(p[7]) * ns_per_tick,
                            )
                        )
                    except ValueError:
                        pass

    # 6. Memory & I/O (M,name,unit,ticks,work)
    if "MEM_IO BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("M,"):
                p = line.split(",")
                if len(p) == 5:
                    try:
                        mname, raw_unit, ticks, work = p[1], p[2], int(p[3]), int(p[4])
                        secs = ticks / float(freq_hz) if ticks > 0 else 1e-9
                        if raw_unit == "bytes":
                            val = (work / (1024.0 * 1024.0)) / secs
                            unit = "MiB/s"
                        else:
                            val = work / secs
                            unit = "ops/s"
                        add(
                            _metric_rec(
                                category="mem_io",
                                suite_group="mem_io",
                                metric=mname,
                                label=mname,
                                unit=unit,
                                better="higher",
                                value=val,
                                paired_expected=not mname.startswith("io.emulated_"),
                            )
                        )
                    except ValueError:
                        pass

    # 7. VM Lifecycle & Boot time (L,name,samples,min,p50,mean,p99,max -> us)
    if "LIFECYCLE_BOOT BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("L,"):
                p = line.split(",")
                if len(p) == 8:
                    try:
                        mname = p[1]
                        add(
                            _metric_rec(
                                category="lifecycle_footprint",
                                suite_group="lifecycle_boot",
                                metric=mname,
                                label=mname,
                                unit="us",
                                better="lower",
                                value=float(p[4]) * us_per_tick,
                                min_val=float(p[3]) * us_per_tick,
                                p50=float(p[4]) * us_per_tick,
                                mean_val=float(p[5]) * us_per_tick,
                                p99=float(p[6]) * us_per_tick,
                                max_val=float(p[7]) * us_per_tick,
                                paired_expected=False,
                            )
                        )
                    except ValueError:
                        pass

    # 8. Inter-VM ivshmem IPC (IPC_L,... -> ns, IPC_T,... -> MiB/s)
    if "IVSHMEM_IPC BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("IPC_L,"):
                p = line.split(",")
                if len(p) == 8:
                    try:
                        mname = p[1]
                        add(
                            _metric_rec(
                                category="mem_io",
                                suite_group="ivshmem_ipc",
                                metric=mname,
                                label=f"ivshmem {mname}",
                                unit="ns",
                                better="lower",
                                value=float(p[4]) * ns_per_tick,
                                min_val=float(p[3]) * ns_per_tick,
                                p50=float(p[4]) * ns_per_tick,
                                mean_val=float(p[5]) * ns_per_tick,
                                p99=float(p[6]) * ns_per_tick,
                                max_val=float(p[7]) * ns_per_tick,
                                paired_expected=False,
                            )
                        )
                    except ValueError:
                        pass
            elif line.startswith("IPC_T,"):
                p = line.split(",")
                if len(p) == 5:
                    try:
                        mname, raw_unit, ticks, work = p[1], p[2], int(p[3]), int(p[4])
                        secs = ticks / float(freq_hz) if ticks > 0 else 1e-9
                        val = (work / (1024.0 * 1024.0)) / secs if raw_unit == "bytes" else work / secs
                        unit = "MiB/s" if raw_unit == "bytes" else "ops/s"
                        add(
                            _metric_rec(
                                category="mem_io",
                                suite_group="ivshmem_ipc",
                                metric=mname,
                                label=f"ivshmem {mname}",
                                unit=unit,
                                better="higher",
                                value=val,
                                paired_expected=False,
                            )
                        )
                    except ValueError:
                        pass

    # 9. SMP Guest & Multi-VM isolation (SMP,... and MV,...)
    if "SMP_GUEST BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("SMP,"):
                p = line.split(",")
                if len(p) == 5:
                    try:
                        mname, raw_unit, ticks, work = p[1], p[2], int(p[3]), int(p[4])
                        secs = ticks / float(freq_hz) if ticks > 0 else 1e-9
                        val = (work / (1024.0 * 1024.0)) / secs if raw_unit == "bytes" else work / secs
                        unit = "MiB/s" if raw_unit == "bytes" else "ops/s"
                        add(
                            _metric_rec(
                                category="multi_vm_smp",
                                suite_group="smp_guest",
                                metric=mname,
                                label=mname,
                                unit=unit,
                                better="higher",
                                value=val,
                            )
                        )
                    except ValueError:
                        pass

    if "MULTI_VM BENCHMARK COMPLETE" in clean:
        for raw in lines:
            line = raw.strip()
            if line.startswith("MV,"):
                p = line.split(",")
                if len(p) == 5:
                    try:
                        mname, raw_unit, ticks, work = p[1], p[2], int(p[3]), int(p[4])
                        secs = ticks / float(freq_hz) if ticks > 0 else 1e-9
                        val = (work / (1024.0 * 1024.0)) / secs if raw_unit == "bytes" else work / secs
                        unit = "MiB/s" if raw_unit == "bytes" else "ops/s"
                        add(
                            _metric_rec(
                                category="multi_vm_smp",
                                suite_group="multi_vm",
                                metric=f"{canonical_case.split('.')[-1]}.{mname}",
                                label=f"Multi-VM {mname}",
                                unit=unit,
                                better="higher",
                                value=val,
                                paired_expected=False,
                            )
                        )
                    except ValueError:
                        pass

    # 10. Upstream Zephyr latency_measure
    lat_suite = (
        "latency_measure_userspace"
        if "userspace" in canonical_case
        else "latency_measure"
    )
    for raw in lines:
        m = LATENCY_MEASURE_RE.match(raw)
        if m:
            mname = m.group(1).strip()
            desc = m.group(2).strip()
            ns_val = float(m.group(4))
            add(
                _metric_rec(
                    category="rtos",
                    suite_group=lat_suite,
                    metric=mname,
                    label=desc,
                    unit="ns",
                    better="lower",
                    value=ns_val,
                )
            )

    # 10b. Zephyr ZTEST_BENCHMARK CSV format (S/M stats + P percentiles in cycles -> ns)
    if "PROJECT EXECUTION SUCCESSFUL" in clean and any(
        raw.strip().startswith(("S,", "M,")) and len(raw.split(",")) >= 12 for raw in lines
    ):
        ztest_suite = (
            "host_regression"
            if "host_regression" in canonical_case
            else "kernel_latency_ztest"
        )
        zstats: dict[str, dict[str, float]] = {}
        for raw in lines:
            p = [x.strip() for x in raw.strip().split(",")]
            if not p:
                continue
            if p[0] in ("S", "M") and len(p) >= 12:
                try:
                    k = f"{p[1]}.{p[2]}"
                    zstats.setdefault(k, {}).update(
                        {
                            "mean": float(p[5]) * ns_per_tick,
                            "min": float(p[8]) * ns_per_tick,
                            "max": float(p[10]) * ns_per_tick,
                        }
                    )
                except ValueError:
                    pass
            elif p[0] == "P" and len(p) >= 11:
                try:
                    k = f"{p[1]}.{p[2]}"
                    zstats.setdefault(k, {}).update(
                        {
                            "p50": float(p[5]) * ns_per_tick,
                            "p99": float(p[7]) * ns_per_tick,
                        }
                    )
                except ValueError:
                    pass
        for mname, st in zstats.items():
            # Prefer p50 over mean to avoid single host-preemption spikes on shared runners;
            # skip invalid negative/zero calibration artifacts (ZTEST_BENCHMARK calib overshoot).
            p50_v = st.get("p50")
            mean_v = st.get("mean")
            val = p50_v if (p50_v is not None and p50_v > 0.0) else (mean_v if (mean_v is not None and mean_v > 0.0) else None)
            if val is not None:
                add(
                    _metric_rec(
                        category="rtos",
                        suite_group=ztest_suite,
                        metric=f"kl.{mname}",
                        label=f"Kernel Latency {mname}",
                        unit="ns",
                        better="lower",
                        value=val,
                        min_val=st.get("min") if (st.get("min") is not None and st["min"] >= 0.0) else None,
                        p50=p50_v if (p50_v is not None and p50_v > 0.0) else None,
                        mean_val=mean_v if (mean_v is not None and mean_v > 0.0) else None,
                        p99=st.get("p99") if (st.get("p99") is not None and st["p99"] > 0.0) else None,
                        max_val=st.get("max") if (st.get("max") is not None and st["max"] > 0.0) else None,
                    )
                )

    # 11. Upstream Zephyr PSA Crypto & sched_cpu_mask Ops/Sec benchmarks
    if "crypto.psa" in canonical_case or "Cycles/Ops:" in clean:
        is_psa = "crypto.psa" in canonical_case
        cat = "crypto" if is_psa else "multi_vm_smp"
        sg = "psa_crypto" if is_psa else "sched_cpu_mask"
        pfx = "psa" if is_psa else "cpu_mask"
        lbl_pfx = "PSA Crypto" if is_psa else "CPU Mask"
        cur_algo: str | None = None
        for raw in lines:
            ms = PSA_SECTION_RE.match(raw)
            if ms:
                cand = ms.group(1).strip().lower()
                if cand not in ("testsuite", "start", "pass", "fail"):
                    cur_algo = cand
                continue
            mo = PSA_OPS_RE.match(raw)
            if mo and cur_algo:
                add(
                    _metric_rec(
                        category=cat,
                        suite_group=sg,
                        metric=f"{pfx}.{cur_algo}",
                        label=f"{lbl_pfx} {cur_algo.upper() if is_psa else cur_algo}",
                        unit="ops/s",
                        better="higher",
                        value=float(mo.group(1)),
                    )
                )
                cur_algo = None

    # 12. Upstream Zephyr ipi_metric (idle, preemptive, primitive)
    if "IPI-Metric" in clean or "ipi_metric" in canonical_case:
        avgs = [float(m.group(1)) for m in IPI_AVG_RE.finditer(clean)]
        maxs = [float(m.group(1)) for m in IPI_MAX_RE.finditer(clean)]
        trips = [int(m.group(1)) for m in IPI_TRIPS_RE.finditer(clean)]
        preempts = [int(m.group(1)) for m in IPI_PREEMPT_TOTAL_RE.finditer(clean)]
        issued = [int(m.group(1)) for m in IPI_ISSUED_RE.finditer(clean)]
        works = [int(m.group(1)) for m in IPI_TOTAL_WORK_RE.finditer(clean)]
        short_id = canonical_case.replace("benchmark.ipi_metric.", "")
        is_paired = not short_id.endswith(".7vcpu")
        if avgs:
            add(
                _metric_rec(
                    category="multi_vm_smp",
                    suite_group="ipi_metric",
                    metric=f"ipi.{short_id}.avg_cycles",
                    label=f"IPI {short_id} avg latency",
                    unit="cycles",
                    better="lower",
                    value=float(statistics.median(avgs[-5:])),
                    max_val=float(max(maxs[-5:])) if maxs else None,
                    paired_expected=is_paired,
                )
            )
        if trips:
            add(
                _metric_rec(
                    category="multi_vm_smp",
                    suite_group="ipi_metric",
                    metric=f"ipi.{short_id}.round_trips",
                    label=f"IPI {short_id} wake round-trips",
                    unit="trips/5s",
                    better="higher",
                    value=float(statistics.median(trips[-5:])),
                    paired_expected=is_paired,
                )
            )
        if preempts:
            add(
                _metric_rec(
                    category="multi_vm_smp",
                    suite_group="ipi_metric",
                    metric=f"ipi.{short_id}.preemptive_total",
                    label=f"IPI {short_id} preemptive ops",
                    unit="ops/30s",
                    better="higher",
                    value=float(statistics.median(preempts[-5:])),
                    paired_expected=is_paired,
                )
            )
        if issued:
            add(
                _metric_rec(
                    category="multi_vm_smp",
                    suite_group="ipi_metric",
                    metric=f"ipi.{short_id}.ipis_issued",
                    label=f"IPI {short_id} schedule IPIs issued",
                    unit="ipis/30s",
                    better="higher",
                    value=float(statistics.median(issued[-5:])),
                    paired_expected=is_paired,
                )
            )
        if works and (preempts or issued):
            add(
                _metric_rec(
                    category="multi_vm_smp",
                    suite_group="ipi_metric",
                    metric=f"ipi.{short_id}.total_work",
                    label=f"IPI {short_id} background work",
                    unit="ops/30s",
                    better="higher",
                    value=float(statistics.median(works[-5:])),
                    paired_expected=is_paired,
                )
            )

    # 13. Upstream Zephyr kernel.scheduler & kernel.scheduler_userspace
    if "kernel.scheduler" in canonical_case:
        sched_avgs = [int(m.group(1)) for m in SCHED_AVG_RE.finditer(clean)]
        if sched_avgs:
            short_id = canonical_case.replace("benchmark.", "")
            add(
                _metric_rec(
                    category="rtos",
                    suite_group="kernel_sched",
                    metric=f"sched.{short_id}.avg_cycles",
                    label=f"Scheduler {short_id} avg cycle cost",
                    unit="cycles",
                    better="lower",
                    value=float(sched_avgs[-1]),
                )
            )
        for m in SCHED_USER_SWAP_RE.finditer(clean):
            nthr = m.group(1)
            ns_val = float(m.group(2))
            add(
                _metric_rec(
                    category="rtos",
                    suite_group="kernel_sched",
                    metric=f"sched_userspace.swap_{nthr}_threads",
                    label=f"Userspace yield swap ({nthr} threads)",
                    unit="ns",
                    better="lower",
                    value=ns_val,
                )
            )

    # 14. Upstream Zephyr sched_queues & wait_queues (REC: lines)
    if "sched_queues" in canonical_case or "wait_queues" in canonical_case:
        is_waitq = "wait_queues" in canonical_case
        q_group = "wait_queues" if is_waitq else "sched_queues"
        variant = canonical_case.split(".")[-1]
        q_stats: dict[str, dict[str, Any]] = {}
        for raw in lines:
            mq = QUEUE_REC_RE.match(raw)
            if not mq:
                continue
            full_key = mq.group(1).strip()
            desc = mq.group(2).strip()
            ns_val = float(mq.group(4))
            parts = full_key.rsplit(".", 1)
            if len(parts) == 2 and parts[1] in ("min", "max", "avg", "stddev"):
                base_k, stat_k = parts[0], parts[1]
                entry = q_stats.setdefault(base_k, {"desc": desc.rsplit(",", 1)[0].strip()})
                entry[stat_k] = ns_val
        for base_k, st in q_stats.items():
            if "avg" not in st:
                continue
            add(
                _metric_rec(
                    category="rtos",
                    suite_group=q_group,
                    metric=f"{q_group}.{variant}.{base_k}",
                    label=f"{q_group} ({variant}) {st['desc']}",
                    unit="ns",
                    better="lower",
                    value=st["avg"],
                    min_val=st.get("min"),
                    max_val=st.get("max"),
                )
            )

    # 15. Upstream Zephyr timeout_mgmt
    if "timeout_mgmt" in canonical_case or "Time Measurements for timeout system" in clean:
        variant = canonical_case.split(".")[-1] if "." in canonical_case else "simple"
        cur_title: str | None = None
        cur_vals: dict[str, float] = {}

        def _flush_timeout() -> None:
            if cur_title and "Average" in cur_vals:
                slug = _slugify(cur_title)
                add(
                    _metric_rec(
                        category="rtos",
                        suite_group="timeout_mgmt",
                        metric=f"timeout_mgmt.{variant}.{slug}",
                        label=f"Timeout {cur_title}",
                        unit="ns",
                        better="lower",
                        value=cur_vals["Average"],
                        min_val=cur_vals.get("Minimum"),
                        max_val=cur_vals.get("Maximum"),
                    )
                )

        expect_title = False
        for raw in lines:
            s = raw.strip()
            if s.startswith("--------"):
                _flush_timeout()
                cur_title = None
                cur_vals = {}
                expect_title = True
                continue
            if expect_title and s and not s.startswith(("Timing results", "Time Measurements", "PROJECT EXECUTION")):
                cur_title = s
                expect_title = False
                continue
            mt = TIMEOUT_STAT_RE.match(raw)
            if mt and cur_title:
                cur_vals[mt.group(1)] = float(mt.group(2))
        _flush_timeout()

    # 16. Upstream Zephyr posix.threads
    if "posix.threads" in canonical_case or "rate (threads/s/core)" in clean:
        for raw in lines:
            mp = POSIX_THREAD_RATE_RE.match(raw)
            if mp:
                api = mp.group(1)
                rate = float(mp.group(2))
                add(
                    _metric_rec(
                        category="rtos",
                        suite_group="posix_threads",
                        metric=f"posix_threads.{api}_rate",
                        label=f"Thread create/join ({api})",
                        unit="threads/s",
                        better="higher",
                        value=rate,
                    )
                )

    # 17. Upstream Zephyr memory_allocators
    if "memory_allocators" in canonical_case:
        cur_alloc: str | None = None
        cur_op: str | None = None
        for raw in lines:
            ma = MEM_ALLOC_HDR_RE.match(raw)
            if ma:
                cur_alloc = ma.group(1).lower()
                cur_op = None
                continue
            mo = MEM_ALLOC_OP_RE.match(raw)
            if mo and cur_alloc:
                cur_op = mo.group(1).lower()
                continue
            mm = MEM_ALLOC_MEAN_RE.match(raw)
            if mm and cur_alloc and cur_op:
                mean_ns = float(mm.group(1)) * ns_per_tick
                add(
                    _metric_rec(
                        category="mem_io",
                        suite_group="memory_allocators",
                        metric=f"mem_alloc.{cur_alloc}.{cur_op}",
                        label=f"Allocator {cur_alloc} {cur_op}",
                        unit="ns",
                        better="lower",
                        value=mean_ns,
                    )
                )
                cur_op = None

    # 18. Upstream Zephyr kernel.core (sys_kernel)
    if "kernel.core" in canonical_case or "END TEST CASE" in clean:
        cur_tc: str | None = None
        for raw in lines:
            mc = SYS_KERNEL_CASE_RE.match(raw)
            if mc:
                cur_tc = mc.group(1).strip()
                continue
            ma = SYS_KERNEL_AVG_RE.match(raw)
            if ma and cur_tc:
                slug = _slugify(cur_tc)
                add(
                    _metric_rec(
                        category="rtos",
                        suite_group="sys_kernel",
                        metric=f"sys_kernel.{slug}",
                        label=f"sys_kernel {cur_tc}",
                        unit="ns",
                        better="lower",
                        value=float(ma.group(1)),
                    )
                )
                cur_tc = None

    # 19. Upstream Zephyr kernel.application (app_kernel)
    if "kernel.application" in canonical_case:
        variant = canonical_case.replace("benchmark.kernel.application", "").lstrip(".") or "default"
        m_oh = APP_KERNEL_MSG_OH_RE.search(clean)
        if m_oh:
            add(
                _metric_rec(
                    category="rtos",
                    suite_group="app_kernel",
                    metric=f"app_kernel.{variant}.msg_overhead",
                    label=f"app_kernel ({variant}) message overhead",
                    unit="ns",
                    better="lower",
                    value=float(m_oh.group(1)),
                )
            )
        for raw in lines:
            mp = APP_KERNEL_PIPE_2048_RE.match(raw.strip())
            if mp:
                # Use big-buf 2048B matching pipe latency (ns) and throughput (MiB/s)
                add(
                    _metric_rec(
                        category="rtos",
                        suite_group="app_kernel",
                        metric=f"app_kernel.{variant}.pipe_2048_latency",
                        label=f"app_kernel ({variant}) pipe 2048B latency",
                        unit="ns",
                        better="lower",
                        value=float(mp.group(3)),
                    )
                )
                add(
                    _metric_rec(
                        category="rtos",
                        suite_group="app_kernel",
                        metric=f"app_kernel.{variant}.pipe_2048_bw",
                        label=f"app_kernel ({variant}) pipe 2048B bandwidth",
                        unit="MiB/s",
                        better="higher",
                        value=float(mp.group(6)) / 1024.0,
                    )
                )
                break

    return out


def compute_overhead_pct(
    candidate: float | None,
    baseline: float | None,
    better: str,
) -> float | None:
    """Return normalized overhead % where positive ALWAYS means slower/worse."""
    if candidate is None or baseline is None:
        return None
    if baseline == 0.0:
        return 0.0 if candidate == 0.0 else None
    if better == "higher":
        # Throughput/score: lower than baseline -> positive overhead
        raw = ((baseline - candidate) / abs(baseline)) * 100.0
    else:
        # Latency/size: higher than baseline -> positive overhead
        raw = ((candidate - baseline) / abs(baseline)) * 100.0
    if not math.isfinite(raw):
        return None
    return round(raw, 2)


def classify_overhead_status(overhead_pct: float | None, paired_expected: bool) -> str:
    if not paired_expected:
        return "info"
    if overhead_pct is None:
        return "unpaired"
    if overhead_pct <= OK_THRESHOLD_PCT:
        return "ok"
    if overhead_pct <= WARN_THRESHOLD_PCT:
        return "warn"
    return "regress"


def load_optional_json(path: Path | None) -> Any:
    if path is None or not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def extract_benchmarks(
    cases: list[dict[str, Any]],
    logs_dir: Path | None,
    logs_map: dict[tuple[str, str], str] | None = None,
    *,
    run_date: str = "",
    generated_at_utc: str = "",
    generated_at_cst: str = "",
    zephyr_sha: str = "unknown",
    repo_sha: str = "unknown",
    run_url: str = "",
    xen_ref: dict[str, Any] | None = None,
    hypervisor_refs: dict[str, Any] | None = None,
    footprint_data: list[dict[str, Any]] | None = None,
    host_regression_data: dict[str, Any] | None = None,
    el2_breakdown_data: dict[str, Any] | None = None,
    build_provenance_data: dict[str, Any] | None = None,
    silicon_only: bool = True,
) -> dict[str, Any]:
    """Extract and pair all benchmark metrics across real hardware platforms."""
    # platform_group -> (suite_group, metric) -> combined row
    grouped: dict[str, dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)
    platform_kinds: dict[str, str] = {}

    for c in cases:
        if c.get("status") != "passed":
            continue
        suite = c.get("suite", "")
        name = c.get("name", "")
        if not is_benchmark_case(suite, name):
            continue

        plat = c.get("platform", "")
        pgroup, pkind = platform_group_for(plat)
        if silicon_only and pkind != "silicon":
            continue
        platform_kinds[pgroup] = pkind
        role, canon = classify_role_and_canonical(name, suite)

        # Locate log text from logs_map or materialized log_file on disk
        text = ""
        if logs_map is not None:
            text = logs_map.get((name, plat), "")
        if not text and logs_dir is not None and c.get("log_file"):
            lf = logs_dir / c["log_file"]
            if lf.is_file():
                try:
                    text = lf.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    text = ""

        if not text:
            continue

        metrics = parse_log_metrics(
            text,
            case_name=name,
            canonical_case=canon,
            platform_group=pgroup,
        )
        for m in metrics:
            mkey = (m["suite_group"], m["metric"])
            row = grouped[pgroup].get(mkey)
            if row is None:
                row = {
                    "category": m["category"],
                    "suite_group": m["suite_group"],
                    "metric": m["metric"],
                    "label": m["label"],
                    "unit": m["unit"],
                    "better": m["better"],
                    "paired_expected": m["paired_expected"],
                    "el1": None,
                    "el2": None,
                    "zvisor": None,
                    "bao": None,
                    "hvisor": None,
                    "xen": None,
                    "stats": {},
                    "cases": {},
                }
                grouped[pgroup][mkey] = row

            row[role] = m["value"]
            row["cases"][role] = {"platform": plat, "name": name, "suite": suite}
            extra_stats = {
                k: m[k]
                for k in ("min", "p50", "mean", "p99", "max", "runs", "run_min", "run_max", "run_stdev")
                if k in m
            }
            if extra_stats:
                row["stats"][role] = extra_stats

    # Merge optional footprint rows
    for fp in footprint_data or []:
        pgroup = fp.get("platform_group") or platform_group_for(fp.get("platform", ""))[0]
        pkind = fp.get("platform_kind") or platform_group_for(pgroup)[1]
        if silicon_only and pkind != "silicon":
            continue
        platform_kinds.setdefault(pgroup, pkind)
        mkey = ("footprint", fp["metric"])
        grouped[pgroup][mkey] = {
            "category": "lifecycle_footprint",
            "suite_group": "footprint",
            "metric": fp["metric"],
            "label": fp.get("label", fp["metric"]),
            "unit": fp.get("unit", "KiB"),
            "better": "lower",
            "paired_expected": fp.get("paired_expected", True),
            "el1": fp.get("el1"),
            "el2": fp.get("el2"),
            "zvisor": fp.get("zvisor"),
            "bao": fp.get("bao"),
            "hvisor": fp.get("hvisor"),
            "xen": fp.get("xen"),
            "stats": {},
            "cases": {},
        }

    # Merge optional multi-hypervisor reference metrics (Bao, hvisor, Xen, etc.)
    platform_hv_refs: dict[str, dict[str, Any]] = defaultdict(dict)
    excluded_hvs: dict[str, Any] = {}
    if isinstance(hypervisor_refs, dict):
        if isinstance(hypervisor_refs.get("excluded_hypervisors"), dict):
            excluded_hvs = hypervisor_refs["excluded_hypervisors"]
        hv_map = hypervisor_refs.get("hypervisors")
        if isinstance(hv_map, dict):
            for hv_key, hv_entry in hv_map.items():
                if not isinstance(hv_entry, dict):
                    continue
                hv_label = hv_entry.get("label", hv_key)
                hv_plats = hv_entry.get("platforms")
                if not isinstance(hv_plats, dict):
                    continue
                for pgroup, p_entry in hv_plats.items():
                    if not isinstance(p_entry, dict):
                        continue
                    hv_metrics = p_entry.get("metrics")
                    if not isinstance(hv_metrics, dict):
                        continue
                    matched = 0
                    for mkey, row in grouped.get(pgroup, {}).items():
                        if row["metric"] in hv_metrics:
                            row[hv_key] = hv_metrics[row["metric"]]
                            matched += 1
                    if matched > 0:
                        platform_hv_refs[pgroup][hv_key] = {
                            "label": hv_label,
                            "matched_metrics": matched,
                            "metadata": p_entry.get("metadata") or {},
                        }

    # Merge optional Xen reference metrics (keyed by platform_group -> metric -> value)
    if isinstance(xen_ref, dict):
        for pgroup, xen_map in xen_ref.items():
            if not isinstance(xen_map, dict):
                continue
            matched_xen = 0
            for mkey, row in grouped.get(pgroup, {}).items():
                if row["metric"] in xen_map:
                    row["xen"] = xen_map[row["metric"]]
                    matched_xen += 1
            if matched_xen > 0 and "xen" not in platform_hv_refs[pgroup]:
                platform_hv_refs[pgroup]["xen"] = {
                    "label": "Xen",
                    "matched_metrics": matched_xen,
                    "metadata": {},
                }

    platforms_out: dict[str, Any] = {}
    for pgroup in sorted(
        grouped.keys(),
        key=lambda p: (0 if platform_kinds.get(p) == "silicon" else 1, p),
    ):
        rows: list[dict[str, Any]] = []
        overheads_rtos: list[float] = []
        overheads_all: list[float] = []
        status_counts = {"ok": 0, "warn": 0, "regress": 0, "info": 0, "unpaired": 0}

        p_prov = (build_provenance_data or {}).get(pgroup) if isinstance(build_provenance_data, dict) else None
        if isinstance(p_prov, dict) and p_prov.get("sources"):
            sources_list = p_prov["sources"]
            sources_by_id = {s["id"]: s for s in sources_list if isinstance(s, dict) and "id" in s}
            suite_map = p_prov.get("suite_map") or {}
            default_src_id = p_prov.get("default_source") or sources_list[0]["id"]
        else:
            fallback_src = {
                "id": "current_run",
                "scope_zh": "本次 CI / 回归全量测试",
                "scope_en": "Current CI / regression run",
                "zephyr_sha": zephyr_sha,
                "bench_sha": "-",
                "cases_sha": repo_sha,
                "toolchain": "Zephyr SDK",
                "date": run_date,
            }
            sources_list = [fallback_src]
            sources_by_id = {"current_run": fallback_src}
            suite_map = {}
            default_src_id = "current_run"

        for row in grouped[pgroup].values():
            bare = row["el1"] if row["el1"] is not None else row["el2"]
            bare_source = "el1" if row["el1"] is not None else ("el2" if row["el2"] is not None else None)
            overhead_pct = compute_overhead_pct(row["zvisor"], bare, row["better"])
            host_delta_pct = compute_overhead_pct(row["el2"], row["el1"], row["better"])
            status = classify_overhead_status(overhead_pct, row["paired_expected"])
            status_counts[status] += 1

            src_id = suite_map.get(row["suite_group"], default_src_id)
            src_info = sources_by_id.get(src_id) or sources_list[0]
            row["build_version"] = {
                "zephyr_sha": src_info.get("zephyr_sha", zephyr_sha),
                "bench_sha": src_info.get("bench_sha", "-"),
                "cases_sha": src_info.get("cases_sha", repo_sha),
                "toolchain": src_info.get("toolchain", ""),
                "date": src_info.get("date", run_date),
            }
            row["bare_source"] = bare_source
            row["overhead_pct"] = overhead_pct
            row["host_delta_pct"] = host_delta_pct
            row["status"] = status
            row["is_key"] = row["metric"] in KEY_METRIC_SET
            rows.append(row)

            if overhead_pct is not None and row["paired_expected"]:
                overheads_all.append(overhead_pct)
                if row["category"] == "rtos":
                    overheads_rtos.append(overhead_pct)

        rows.sort(
            key=lambda r: (
                CATEGORY_ORDER.get(r["category"], 99),
                r["suite_group"],
                r["metric"],
            )
        )

        # Build headline KPIs for this platform
        by_metric = {r["metric"]: r for r in rows}

        def pick_val(mname: str, role: str = "zvisor") -> float | None:
            r = by_metric.get(mname)
            if not r:
                return None
            return r.get(role) if r.get(role) is not None else (r.get("el2") or r.get("el1"))

        kpis = {
            "total_metrics": len(rows),
            "paired_metrics": len(overheads_all),
            "ok_count": status_counts["ok"],
            "warn_count": status_counts["warn"],
            "regress_count": status_counts["regress"],
            "median_overhead_pct": round(statistics.median(overheads_all), 2) if overheads_all else None,
            "rtos_median_overhead_pct": round(statistics.median(overheads_rtos), 2) if overheads_rtos else None,
            "coremark_zvisor": pick_val("coremark.iterations_per_sec", "zvisor"),
            "coremark_overhead_pct": by_metric.get("coremark.iterations_per_sec", {}).get("overhead_pct"),
            "vmexit_hvc_p50_ns": pick_val("vmexit.hvc.psci_version", "zvisor"),
            "vtimer_e2e_p99_ns": (
                by_metric.get("irq.vtimer_e2e_wakeup", {}).get("stats", {}).get("zvisor", {}).get("p99")
            ),
            "ivshmem_bw_mibs": pick_val("ipc.copy_16k", "zvisor"),
            "cold_boot_us": pick_val("lifecycle.cold_boot_to_main", "zvisor"),
        }

        platforms_out[pgroup] = {
            "platform_group": pgroup,
            "platform_kind": platform_kinds.get(pgroup, "silicon"),
            "kpis": kpis,
            "metrics": rows,
            "build_sources": sources_list,
            "host_regression": (host_regression_data or {}).get(pgroup),
            "el2_breakdown": (el2_breakdown_data or {}).get(pgroup),
            "hypervisor_refs": {
                "hypervisors": platform_hv_refs.get(pgroup, {}),
                "excluded": excluded_hvs,
            }
            if platform_hv_refs.get(pgroup)
            else None,
        }

    return {
        "schema_version": 1,
        "run_date": run_date,
        "generated_at_utc": generated_at_utc,
        "generated_at_cst": generated_at_cst,
        "zephyr_sha": zephyr_sha,
        "repo_sha": repo_sha,
        "run_url": run_url,
        "thresholds": {
            "ok_max_pct": OK_THRESHOLD_PCT,
            "warn_max_pct": WARN_THRESHOLD_PCT,
        },
        "platforms": platforms_out,
    }


def update_benchmarks_history(
    history_in: Path | None,
    latest_bench: dict[str, Any],
    max_entries: int = 90,
) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    if history_in and history_in.is_file():
        try:
            loaded = json.loads(history_in.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                for item in loaded:
                    if not isinstance(item, dict):
                        continue
                    cleaned_plats = {
                        k: v
                        for k, v in (item.get("platforms") or {}).items()
                        if isinstance(v, dict) and v.get("platform_kind") == "silicon" and "qemu" not in k.lower()
                    }
                    if cleaned_plats:
                        rec = dict(item)
                        rec["platforms"] = cleaned_plats
                        history.append(rec)
        except Exception:
            history = []

    run_date = latest_bench.get("run_date") or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    plat_snapshots: dict[str, Any] = {}
    for pgroup, pdata in (latest_bench.get("platforms") or {}).items():
        key_snap: dict[str, float] = {}
        for r in pdata.get("metrics") or []:
            if r.get("is_key") and r.get("zvisor") is not None:
                key_snap[r["metric"]] = r["zvisor"]
        plat_snapshots[pgroup] = {
            "platform_kind": pdata.get("platform_kind"),
            "kpis": pdata.get("kpis", {}),
            "key_metrics": key_snap,
        }

    entry = {
        "date": run_date,
        "zephyr_sha": latest_bench.get("zephyr_sha", "unknown"),
        "repo_sha": latest_bench.get("repo_sha", "unknown"),
        "run_url": latest_bench.get("run_url", ""),
        "platforms": plat_snapshots,
    }
    history = [h for h in history if h.get("date") != run_date]
    history.append(entry)
    return sorted(history, key=lambda h: h.get("date", ""))[-max_entries:]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract structured benchmark metrics from zvisor-cases latest.json and logs."
    )
    parser.add_argument("--latest-json", type=Path, required=True)
    parser.add_argument("--site-dir", type=Path, required=True, help="Root dir containing data/logs/...")
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--history-in", type=Path, default=None)
    parser.add_argument("--history-out", type=Path, default=None)
    parser.add_argument("--xen-ref", type=Path, default=None)
    parser.add_argument("--hypervisor-refs", type=Path, default=None)
    parser.add_argument("--footprint-json", type=Path, default=None)
    args = parser.parse_args()

    latest = json.loads(args.latest_json.read_text(encoding="utf-8"))
    xen_ref = load_optional_json(args.xen_ref)
    hv_refs = load_optional_json(args.hypervisor_refs)
    fp_data = load_optional_json(args.footprint_json)

    bench = extract_benchmarks(
        latest.get("cases") or [],
        logs_dir=args.site_dir,
        run_date=latest.get("run_date", ""),
        generated_at_utc=latest.get("generated_at_utc", ""),
        generated_at_cst=latest.get("generated_at_cst", ""),
        zephyr_sha=latest.get("zephyr_sha", "unknown"),
        repo_sha=latest.get("repo_sha", "unknown"),
        run_url=latest.get("run_url", ""),
        xen_ref=xen_ref,
        hypervisor_refs=hv_refs,
        footprint_data=fp_data if isinstance(fp_data, list) else None,
    )

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(bench, indent=2), encoding="utf-8")

    if args.history_out is not None:
        hist = update_benchmarks_history(args.history_in, bench)
        args.history_out.parent.mkdir(parents=True, exist_ok=True)
        args.history_out.write_text(json.dumps(hist, indent=2), encoding="utf-8")

    for pgroup, pdata in bench["platforms"].items():
        k = pdata["kpis"]
        print(
            f"[bench] {pgroup} ({pdata['platform_kind']}): "
            f"{k['total_metrics']} metrics ({k['paired_metrics']} paired, "
            f"median overhead={k['median_overhead_pct']}%)"
        )


if __name__ == "__main__":
    main()
