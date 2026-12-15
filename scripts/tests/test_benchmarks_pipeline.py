#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for benchmark extraction, pairing, overhead math, and Pages build."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_pages  # noqa: E402
import extract_benchmarks as eb  # noqa: E402


class TestBenchmarkExtraction(unittest.TestCase):
    def test_role_and_canonical_pairing(self) -> None:
        self.assertEqual(
            eb.classify_role_and_canonical("el1.zvisor_bench.coremark", "el1_zvisor_bench"),
            ("el1", "zvisor_bench.coremark"),
        )
        self.assertEqual(
            eb.classify_role_and_canonical("zvisor_bench.coremark", "el2_zvisor_bench"),
            ("el2", "zvisor_bench.coremark"),
        )
        self.assertEqual(
            eb.classify_role_and_canonical("zvisor.zvisor_bench.coremark", "zvisor_bench"),
            ("zvisor", "zvisor_bench.coremark"),
        )
        self.assertEqual(
            eb.classify_role_and_canonical("benchmark.kernel.latency", "el2_benchmarks"),
            ("el2", "benchmark.kernel.latency"),
        )
        self.assertEqual(
            eb.classify_role_and_canonical("zvisor.benchmark.kernel.latency", "benchmarks"),
            ("zvisor", "benchmark.kernel.latency"),
        )

    def test_overhead_direction_normalization(self) -> None:
        # Higher is better: guest 98 vs bare 100 -> +2.0% overhead
        self.assertEqual(eb.compute_overhead_pct(98.0, 100.0, "higher"), 2.0)
        # Higher is better: guest 102 vs bare 100 -> -2.0% (faster)
        self.assertEqual(eb.compute_overhead_pct(102.0, 100.0, "higher"), -2.0)
        # Lower is better: guest 105 ns vs bare 100 ns -> +5.0% overhead
        self.assertEqual(eb.compute_overhead_pct(105.0, 100.0, "lower"), 5.0)
        # Threshold classification
        self.assertEqual(eb.classify_overhead_status(1.5, True), "ok")
        self.assertEqual(eb.classify_overhead_status(3.5, True), "warn")
        self.assertEqual(eb.classify_overhead_status(7.2, True), "regress")
        self.assertEqual(eb.classify_overhead_status(None, False), "info")

    def test_parse_all_zvisor_benchmark_formats(self) -> None:
        cm_log = """
B,1,24000000,1,1,4000,2000,1
Total ticks      : 34285714
Iterations       : 4000
Iterations/Sec   : 2800.00
Correct operation validated.
COREMARK BENCHMARK COMPLETE
"""
        m_cm = eb.parse_log_metrics(
            cm_log,
            case_name="zvisor.zvisor_bench.coremark",
            canonical_case="zvisor_bench.coremark",
            platform_group="rock_5b_plus/rk3588/smp",
        )
        self.assertEqual(len(m_cm), 1)
        self.assertEqual(m_cm[0]["metric"], "coremark.iterations_per_sec")
        self.assertAlmostEqual(m_cm[0]["value"], 2800.0, places=2)

        cmpro_log = """
CMPRO_PHASE,PERF
-- linear_alg-mid-100x100-sp:workloads/sec= 2.50039
COREMARK_PRO BENCHMARK COMPLETE
"""
        m_cp = eb.parse_log_metrics(
            cmpro_log,
            case_name="zvisor.zvisor_bench.coremark_pro.linear_alg",
            canonical_case="zvisor_bench.coremark_pro.linear_alg",
            platform_group="qemu_cortex_a53",
        )
        self.assertEqual(len(m_cp), 1)
        self.assertEqual(m_cp[0]["metric"], "coremark_pro.linear_alg-mid-100x100-sp")
        self.assertAlmostEqual(m_cp[0]["value"], 2.5004, places=3)

        vmexit_log = """
B,1,24000000,1,1,500,1,1
V,hvc.psci_version,500,200,240,242.50,260,300
V,mmio.gicd_typer_read,500,200,264,265.00,280,310
VMEXIT BENCHMARK COMPLETE
"""
        m_vx = eb.parse_log_metrics(
            vmexit_log,
            case_name="zvisor.zvisor_bench.vmexit",
            canonical_case="zvisor_bench.vmexit",
            platform_group="rock_5b_plus/rk3588/smp",
        )
        by_m = {x["metric"]: x for x in m_vx}
        # 240 ticks @ 24 MHz = 10000 ns
        self.assertAlmostEqual(by_m["vmexit.hvc.psci_version"]["value"], 10000.0, places=1)
        self.assertFalse(by_m["vmexit.hvc.psci_version"]["paired_expected"])
        self.assertFalse(by_m["vmexit.mmio.gicd_typer_read"]["paired_expected"])

        irq_log = """
B,1,24000000,1,1,500,2,1
IRQ,irq.vtimer_e2e_wakeup,500,10,24,25.00,48,72
IRQ_LATENCY BENCHMARK COMPLETE
"""
        m_irq = eb.parse_log_metrics(
            irq_log,
            case_name="zvisor.zvisor_bench.irq_latency",
            canonical_case="zvisor_bench.irq_latency",
            platform_group="rock_5b_plus/rk3588/smp",
        )
        self.assertAlmostEqual(m_irq[0]["p50"], 1000.0, places=1)
        self.assertAlmostEqual(m_irq[0]["p99"], 2000.0, places=1)
        self.assertAlmostEqual(m_irq[0]["max"], 3000.0, places=1)

        ipc_log = """
B,1,62500000,1,1,500,1000,1
IPC_L,ipc.doorbell_rtt,500,50000,62500,63000.00,75000,80000
IPC_T,ipc.copy_16k,bytes,62500000,10485760
IVSHMEM_IPC BENCHMARK COMPLETE
"""
        m_ipc = eb.parse_log_metrics(
            ipc_log,
            case_name="zvisor.zvisor_bench.ivshmem_ipc",
            canonical_case="zvisor_bench.ivshmem_ipc",
            platform_group="qemu_cortex_a53",
        )
        by_ipc = {x["metric"]: x for x in m_ipc}
        self.assertAlmostEqual(by_ipc["ipc.doorbell_rtt"]["value"], 1_000_000.0, places=1)
        self.assertAlmostEqual(by_ipc["ipc.copy_16k"]["value"], 10.0, places=2)

    def test_end_to_end_pairing_and_history(self) -> None:
        cases = [
            {
                "name": "el1.zvisor_bench.coremark",
                "suite": "el1_zvisor_bench",
                "platform": "rock_5b_plus/rk3588/smp",
                "status": "passed",
            },
            {
                "name": "el2.zvisor_bench.coremark",
                "suite": "el2_zvisor_bench",
                "platform": "rock_5b_plus/rk3588/smp",
                "status": "passed",
            },
            {
                "name": "zvisor.zvisor_bench.coremark",
                "suite": "zvisor_bench",
                "platform": "rock_5b_plus/rk3588/smp",
                "status": "passed",
            },
        ]
        logs = {
            ("el1.zvisor_bench.coremark", "rock_5b_plus/rk3588/smp"): (
                "Iterations/Sec : 1000.0\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
            ),
            ("el2.zvisor_bench.coremark", "rock_5b_plus/rk3588/smp"): (
                "Iterations/Sec : 995.0\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
            ),
            ("zvisor.zvisor_bench.coremark", "rock_5b_plus/rk3588/smp"): (
                "Iterations/Sec : 990.0\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
            ),
        }
        bench = eb.extract_benchmarks(
            cases,
            logs_dir=None,
            logs_map=logs,
            run_date="2026-12-11",
            zephyr_sha="abc1234",
        )
        plat = bench["platforms"]["rock_5b_plus/rk3588/smp"]
        self.assertEqual(plat["platform_kind"], "silicon")
        self.assertEqual(len(plat["metrics"]), 1)
        m = plat["metrics"][0]
        self.assertEqual(m["el1"], 1000.0)
        self.assertEqual(m["el2"], 995.0)
        self.assertEqual(m["zvisor"], 990.0)
        self.assertEqual(m["overhead_pct"], 1.0)
        self.assertEqual(m["host_delta_pct"], 0.5)
        self.assertEqual(m["status"], "ok")

        with tempfile.TemporaryDirectory() as td:
            hist_path = Path(td) / "benchmarks_history.json"
            hist1 = eb.update_benchmarks_history(None, bench)
            hist_path.write_text(json.dumps(hist1), encoding="utf-8")
            hist2 = eb.update_benchmarks_history(hist_path, bench)
            self.assertEqual(len(hist2), 1)
            self.assertEqual(hist2[0]["platforms"]["rock_5b_plus/rk3588/smp"]["kpis"]["coremark_zvisor"], 990.0)

    def test_build_pages_classifies_zvisor_bench_suites(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tj = Path(td) / "twister.json"
            tj.write_text(
                json.dumps(
                    {
                        "testsuites": [
                            {
                                "name": "zvisor.zvisor_bench.coremark",
                                "path": "cases/zvisor_bench",
                                "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
                                "status": "passed",
                            },
                            {
                                "name": "zvisor_bench.coremark",
                                "path": "modules/benchmark/zvisor-benchmark/suites/coremark/payload",
                                "platform": "qemu_cortex_a53/qemu_cortex_a53/el2",
                                "status": "passed",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            loaded = build_pages.load_twister_cases([tj])
            suites = {c["name"]: c["suite"] for c in loaded}
            self.assertEqual(suites["zvisor.zvisor_bench.coremark"], "zvisor_bench")
            self.assertEqual(suites["zvisor_bench.coremark"], "el2_zvisor_bench")

    def test_silicon_only_and_functional_benchmark_split(self) -> None:
        cases = [
            {
                "name": "zvisor.arch.arm64.irq",
                "suite": "arch",
                "platform": "qemu_cortex_a53/smp_el2",
                "status": "passed",
            },
            {
                "name": "zvisor.zvisor_bench.coremark",
                "suite": "zvisor_bench",
                "platform": "qemu_cortex_a53/smp_el2",
                "status": "passed",
            },
            {
                "name": "el1.benchmark.posix.threads",
                "suite": "el2_benchmarks",
                "platform": "rock_5b_plus/rk3588/smp",
                "status": "passed",
            },
            {
                "name": "zvisor.benchmark.posix.threads",
                "suite": "benchmarks",
                "platform": "rock_5b_plus/rk3588/smp",
                "status": "passed",
            },
        ]
        func, bench = build_pages.split_functional_and_benchmark_cases(cases)
        self.assertEqual([c["name"] for c in func], ["zvisor.arch.arm64.irq"])
        self.assertEqual(
            [(c["suite"], c["name"]) for c in bench],
            [
                ("el1_benchmarks", "el1.benchmark.posix.threads"),
                ("benchmarks", "zvisor.benchmark.posix.threads"),
            ],
        )

        logs = {
            ("zvisor.zvisor_bench.coremark", "qemu_cortex_a53/smp_el2"): (
                "Iterations/Sec : 100.0\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
            ),
            ("el1.benchmark.posix.threads", "rock_5b_plus/rk3588/smp"): (
                "API, Thread ID, time(s), threads, cores, rate (threads/s/core)\n"
                "k_thread, ALL, 5, 2215656, 1, 443131\n"
                "pthread, ALL, 5, 1238870, 1, 247774\n"
            ),
            ("zvisor.benchmark.posix.threads", "rock_5b_plus/rk3588/smp"): (
                "API, Thread ID, time(s), threads, cores, rate (threads/s/core)\n"
                "k_thread, ALL, 5, 2210000, 1, 442000\n"
                "pthread, ALL, 5, 1235000, 1, 247000\n"
            ),
        }
        extracted = eb.extract_benchmarks(cases, logs_dir=None, logs_map=logs)
        self.assertEqual(list(extracted["platforms"].keys()), ["rock_5b_plus/rk3588/smp"])
        by_m = {m["metric"]: m for m in extracted["platforms"]["rock_5b_plus/rk3588/smp"]["metrics"]}
        self.assertIn("posix_threads.k_thread_rate", by_m)
        self.assertIn("posix_threads.pthread_rate", by_m)
        self.assertEqual(by_m["posix_threads.k_thread_rate"]["status"], "ok")

    def test_hw_logs_dir_overrides_truncated_log_tail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hw_logs = root / "logs"
            hw_logs.mkdir()
            full_log = (
                "=== [BENCH RUN 1/2] ===\n"
                "thread.yield.preemptive.ctx.k_to_k - Context switch via k_yield : 10 cycles , 416 ns :\n"
                "=== [BENCH RUN 2/2] ===\n"
                "thread.yield.preemptive.ctx.k_to_k - Context switch via k_yield : 12 cycles , 500 ns :\n"
            )
            (hw_logs / "zvisor.benchmark.kernel.latency.log").write_text(full_log, encoding="utf-8")
            cases = [
                {
                    "name": "zvisor.benchmark.kernel.latency",
                    "suite": "benchmarks",
                    "platform": "rock_5b_plus/rk3588/smp",
                    "status": "passed",
                    "log_tail": "PROJECT EXECUTION SUCCESSFUL\n",
                }
            ]
            loaded = build_pages.load_hw_logs_dir(hw_logs, cases)
            site_dir = root / "site"
            build_pages.materialize_case_logs(cases, site_dir, loaded, None)
            self.assertNotIn("log_tail", cases[0])
            written_log = (site_dir / cases[0]["log_file"]).read_text(encoding="utf-8")
            self.assertIn("BENCH RUN 1/2", written_log)
            extracted = eb.extract_benchmarks(cases, logs_dir=site_dir, logs_map=loaded)
            metrics = extracted["platforms"]["rock_5b_plus/rk3588/smp"]["metrics"]
            self.assertEqual(len(metrics), 1)
            self.assertAlmostEqual(metrics[0]["zvisor"], 458.0, places=1)


if __name__ == "__main__":
    unittest.main()
