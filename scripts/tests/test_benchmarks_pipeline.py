#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for benchmark extraction, pairing, overhead math, and Pages build."""

from __future__ import annotations

import contextlib
import io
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
import run_hypervisor_bench as rhb  # noqa: E402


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

    def test_build_pages_embeds_rk3588_hypervisor_references_with_unit_consistency(self) -> None:
        repo_root = SCRIPTS_DIR.parent
        hv_refs_path = repo_root / "data" / "hypervisor_references.json"
        xen_ref_path = repo_root / "data" / "xen_reference.json"
        hv_refs = json.loads(hv_refs_path.read_text(encoding="utf-8"))
        xen_ref = json.loads(xen_ref_path.read_text(encoding="utf-8"))

        # Existing QEMU Xen 4.20 reference preserved alongside new RK3588 Xen dom0less reference
        self.assertIn("qemu_cortex_a53", xen_ref)
        self.assertIn("rock_5b_plus/rk3588/smp", xen_ref)
        self.assertAlmostEqual(xen_ref["rock_5b_plus/rk3588/smp"]["coremark.iterations_per_sec"], 3064.8243, places=4)
        self.assertIn("jailhouse", hv_refs["excluded_hypervisors"])
        self.assertIn("acrn", hv_refs["excluded_hypervisors"])

        plat = "rock_5b_plus/rk3588/smp"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            twister_json = root / "twister.json"
            logs_dir = root / "logs"
            out_dir = root / "site"
            logs_dir.mkdir()

            twister_cases = [
                ("zvisor.zvisor_bench.coremark", "cases/zvisor_bench/coremark"),
                ("zvisor.zvisor_bench.vmexit", "cases/zvisor_bench/vmexit"),
                ("zvisor.zvisor_bench.irq_latency", "cases/zvisor_bench/irq_latency"),
                ("zvisor.zvisor_bench.mem_io", "cases/zvisor_bench/mem_io"),
                ("zvisor.zvisor_bench.smp_guest", "cases/zvisor_bench/smp_guest"),
            ]
            twister_json.write_text(
                json.dumps(
                    {
                        "testsuites": [
                            {
                                "name": cname,
                                "path": cpath,
                                "platform": plat,
                                "status": "passed",
                            }
                            for cname, cpath in twister_cases
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (logs_dir / "zvisor.zvisor_bench.coremark.log").write_text(
                "B,1,24000000,1,1,40000,2000,1\n"
                "Total ticks      : 316802423\n"
                "Iterations       : 40000\n"
                "Iterations/Sec   : 3030.28\n"
                "Correct operation validated.\n"
                "COREMARK BENCHMARK COMPLETE\n",
                encoding="utf-8",
            )
            (logs_dir / "zvisor.zvisor_bench.vmexit.log").write_text(
                "B,1,24000000,1,1,500,1,1\n"
                "V,hvc.null_nosys,500,180,196,196.43,210,240\n"
                "V,mmio.gicd_typer_read,500,240,260,260.84,280,310\n"
                "VMEXIT BENCHMARK COMPLETE\n",
                encoding="utf-8",
            )
            (logs_dir / "zvisor.zvisor_bench.irq_latency.log").write_text(
                "B,1,24000000,1,1,500,2,1\n"
                "IRQ,irq.vtimer_e2e_wakeup,500,14,15,15.5,18,20\n"
                "IRQ_LATENCY BENCHMARK COMPLETE\n",
                encoding="utf-8",
            )
            (logs_dir / "zvisor.zvisor_bench.mem_io.log").write_text(
                "B,1,24000000,1,1,1,1,1\n"
                "M,mem.stream_copy_2m,bytes,467271,134217728\n"
                "M,io.emulated_gicd_read,ops,17927,2000\n"
                "MEM_IO BENCHMARK COMPLETE\n",
                encoding="utf-8",
            )
            (logs_dir / "zvisor.zvisor_bench.smp_guest.log").write_text(
                "B,1,24000000,1,1,1,1,2\n"
                "SMP,smp.cross_cpu_ipi_pingpong,ops,348152,4000\n"
                "SMP_GUEST BENCHMARK COMPLETE\n",
                encoding="utf-8",
            )

            argv_saved = sys.argv
            try:
                sys.argv = [
                    "build_pages.py",
                    "--hw-twister-json",
                    str(twister_json),
                    "--hw-logs-dir",
                    str(logs_dir),
                    "--out-dir",
                    str(out_dir),
                ]
                build_pages.main()
            finally:
                sys.argv = argv_saved

            bench = json.loads((out_dir / "data" / "benchmarks_latest.json").read_text(encoding="utf-8"))
            pdata = bench["platforms"][plat]
            by_m = {m["metric"]: m for m in pdata["metrics"]}

            # CoreMark (iter/s): Bao and Xen references present
            cm = by_m["coremark.iterations_per_sec"]
            self.assertEqual(cm["unit"], "iter/s")
            self.assertAlmostEqual(cm["bao"], 3029.497, places=3)
            self.assertAlmostEqual(cm["xen"], 3064.8243, places=4)

            # VMExit (p50 in ns): Bao present, Xen absent
            hvc = by_m["vmexit.hvc.null_nosys"]
            self.assertEqual(hvc["unit"], "ns")
            self.assertAlmostEqual(hvc["bao"], 291.6667, places=4)
            self.assertIsNone(hvc["xen"])

            gicd = by_m["vmexit.mmio.gicd_typer_read"]
            self.assertEqual(gicd["unit"], "ns")
            self.assertAlmostEqual(gicd["bao"], 291.6667, places=4)
            self.assertIsNone(gicd["xen"])

            # IRQ latency (p50 in ns): Bao present, Xen absent
            vtimer = by_m["irq.vtimer_e2e_wakeup"]
            self.assertEqual(vtimer["unit"], "ns")
            self.assertAlmostEqual(vtimer["bao"], 625.0, places=4)
            self.assertIsNone(vtimer["xen"])

            # Memory & I/O (MiB/s and ops/s): exact unit match with extract_benchmarks.py
            stream2m = by_m["mem.stream_copy_2m"]
            self.assertEqual(stream2m["unit"], "MiB/s")
            self.assertAlmostEqual(stream2m["bao"], stream2m["zvisor"], places=4)

            io_gicd = by_m["io.emulated_gicd_read"]
            self.assertEqual(io_gicd["unit"], "ops/s")
            self.assertAlmostEqual(io_gicd["bao"], io_gicd["zvisor"], places=4)

            # SMP IPI pingpong (ops/s): exact unit match with extract_benchmarks.py
            ipi = by_m["smp.cross_cpu_ipi_pingpong"]
            self.assertEqual(ipi["unit"], "ops/s")
            self.assertAlmostEqual(ipi["bao"], ipi["zvisor"], places=4)

            # Platform provenance metadata embedded
            hv_meta = pdata["hypervisor_refs"]
            self.assertEqual(set(hv_meta["hypervisors"].keys()), {"bao", "xen"})
            self.assertEqual(hv_meta["hypervisors"]["bao"]["metadata"]["short_commit"], "91925b8")
            self.assertIn("jailhouse", hv_meta["excluded"])
            self.assertIn("acrn", hv_meta["excluded"])

            # HTML dashboard renders EN/ZH reference columns, side-by-side deltas, and summary bar
            html = (out_dir / "index.html").read_text(encoding="utf-8")
            for token in (
                "Bao Ref",
                "Xen Ref",
                "Bao 参考",
                "Xen 参考",
                "renderBenchMatrix",
                "computeHvDelta",
                "fmtRefCell",
                "bench-hv-summary",
                "benchHvSummary",
                "delta-pass",
                "delta-fail",
                "delta-info",
            ):
                self.assertIn(token, html)


class TestMultiHypervisorBench(unittest.TestCase):
    def test_load_shared_bench_cases(self) -> None:
        all_cases = rhb.load_shared_bench_cases()
        self.assertGreater(len(all_cases), 0)
        by_id = {c["id"]: c for c in all_cases}
        self.assertIn("zvisor.zvisor_bench.coremark", by_id)
        self.assertTrue(by_id["zvisor.zvisor_bench.coremark"]["guest_path"])
        self.assertTrue(by_id["zvisor.zvisor_bench.coremark"]["profile"])

        filtered = rhb.load_shared_bench_cases(["*coremark*"])
        self.assertGreater(len(filtered), 0)
        self.assertTrue(all("coremark" in c["id"] for c in filtered))

    def test_build_comparison_rows_direction_aware(self) -> None:
        plat = "rock_5b_plus/rk3588/smp"
        zvisor_metrics = {
            "vmexit.hvc.null_nosys": {
                "metric": "vmexit.hvc.null_nosys",
                "unit": "ns",
                "el1": None,
                "zvisor": 250.0,
            },
            "coremark.iterations_per_sec": {
                "metric": "coremark.iterations_per_sec",
                "unit": "iter/s",
                "el1": 3100.0,
                "zvisor": 3000.0,
            },
        }
        hv_refs = {
            "hypervisors": {
                "bao": {
                    "platforms": {
                        plat: {
                            "metrics": {
                                "vmexit.hvc.null_nosys": 300.0,
                                "coremark.iterations_per_sec": 3030.0,
                            }
                        }
                    }
                },
                "xen": {
                    "platforms": {
                        plat: {
                            "metrics": {
                                "vmexit.hvc.null_nosys": 200.0,
                                "coremark.iterations_per_sec": 2800.0,
                            }
                        }
                    }
                },
            }
        }
        rows = {r["metric"]: r for r in rhb.build_comparison_rows(zvisor_metrics, hv_refs, plat)}

        # Latency (lower_is_better=True)
        vmexit = rows["vmexit.hvc.null_nosys"]
        self.assertTrue(vmexit["lower_is_better"])
        self.assertLess(vmexit["refs"]["bao"]["delta_pct"], -2.0)
        self.assertEqual(vmexit["refs"]["bao"]["verdict"], "better")
        self.assertGreater(vmexit["refs"]["xen"]["delta_pct"], 2.0)
        self.assertEqual(vmexit["refs"]["xen"]["verdict"], "worse")

        # Throughput (lower_is_better=False)
        cm = rows["coremark.iterations_per_sec"]
        self.assertFalse(cm["lower_is_better"])
        self.assertEqual(cm["refs"]["bao"]["verdict"], "tie")
        self.assertGreater(cm["refs"]["xen"]["delta_pct"], 2.0)
        self.assertEqual(cm["refs"]["xen"]["verdict"], "better")

    def test_cmd_compare_outputs_table_and_summary(self) -> None:
        plat = "rock_5b_plus/rk3588/smp"
        with tempfile.TemporaryDirectory() as td:
            bench_json = Path(td) / "benchmarks_latest.json"
            bench_json.write_text(
                json.dumps(
                    {
                        "platforms": {
                            plat: {
                                "metrics": [
                                    {
                                        "metric": "coremark.iterations_per_sec",
                                        "unit": "iter/s",
                                        "el1": 3100.0,
                                        "zvisor": 3030.28,
                                    },
                                    {
                                        "metric": "vmexit.hvc.null_nosys",
                                        "unit": "ns",
                                        "el1": None,
                                        "zvisor": 250.0,
                                    },
                                ]
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = rhb.main(
                    [
                        "--mode",
                        "compare",
                        "--platform",
                        plat,
                        "--benchmarks-json",
                        str(bench_json),
                    ]
                )
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn(f"Platform: {plat}", out)
            self.assertIn("coremark.iterations_per_sec", out)
            self.assertIn("vmexit.hvc.null_nosys", out)
            self.assertIn("Summary ZVisor vs bao:", out)
            self.assertIn("Summary ZVisor vs xen:", out)


class TestArm64El2Dashboard(unittest.TestCase):
    def test_html_template_includes_decoupled_el2_tab_and_views(self) -> None:
        html = build_pages.HTML_TEMPLATE
        for token in (
            'id="tab-el2" href="#/el2"',
            "function renderEl2View()",
            "function renderEl2HostRegTable(hr)",
            "function renderEl2BenchRows(all)",
            'hash.startsWith("#/el2")',
            "bench-crosslink",
        ):
            self.assertIn(token, html)

    def test_load_twister_cases_classifies_standalone_arm64_el2_suite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            jp = Path(td) / "twister.json"
            jp.write_text(
                json.dumps(
                    {
                        "testsuites": [
                            {
                                "name": "zvisor_cases.arm64.el2_runtime.smp",
                                "path": "cases/arm64_el2",
                                "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
                                "status": "passed",
                                "execution_time": "1.25",
                                "testcases": [{"status": "passed"}],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            loaded = build_pages.load_twister_cases([jp])
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["suite"], "arm64_el2")
            self.assertEqual(loaded[0]["platform"], "qemu_cortex_a53/smp_el2")


class TestScorecardBenchmarksPanel(unittest.TestCase):
    def test_scorecard_renders_rk3588_benchmarks_and_omits_when_absent(self) -> None:
        import render_scorecard as rs

        latest = {
            "run_date": "2026-12-21",
            "generated_at_utc": "2026-12-21 00:00 UTC",
            "zephyr_sha": "f4f59c26bb77",
            "summary": {
                "total": 10,
                "passed": 10,
                "failed": 0,
                "error": 0,
                "not_run": 0,
                "pass_rate": 100.0,
                "subtests_passed": 20,
                "subtests_total": 20,
            },
            "by_suite": {"kernel": {"total": 10, "passed": 10, "failed": 0, "error": 0, "not_run": 0}},
            "cases": [{"platform": "rock_5b_plus/rk3588/smp", "suite": "kernel", "status": "passed"}],
        }
        benchmarks = {
            "platforms": {
                "rock_5b_plus/rk3588/smp": {
                    "kpis": {"median_overhead_pct": -0.29},
                    "hypervisor_refs": {
                        "hypervisors": {
                            "bao": {"metadata": {"short_commit": "91925b8"}},
                        }
                    },
                    "metrics": [
                        {
                            "metric": "coremark.iterations_per_sec",
                            "better": "higher",
                            "el1": 3026.0,
                            "zvisor": 3030.5,
                            "bao": 3029.5,
                        },
                        {
                            "metric": "irq.vtimer_e2e_wakeup",
                            "better": "lower",
                            "el1": 583.3,
                            "zvisor": 583.3,
                            "bao": 625.0,
                        },
                        {
                            "metric": "vmexit.hvc.psci_version",
                            "better": "lower",
                            "el1": None,
                            "zvisor": 583.3,
                            "bao": 291.7,
                        },
                    ],
                }
            }
        }

        svg_plain = rs.render_scorecard_svg(latest, [], theme="light")
        self.assertNotIn("RK3588 BENCHMARKS", svg_plain)

        for theme in ("light", "dark"):
            svg_bench = rs.render_scorecard_svg(latest, [], theme=theme, benchmarks=benchmarks)
            self.assertIn("RK3588 BENCHMARKS", svg_bench)
            self.assertIn("Median vs Bare EL1: -0.29%", svg_bench)
            self.assertIn("Bao (91925b8)", svg_bench)
            self.assertIn("Bare EL1", svg_bench)
            self.assertIn("3,030 iter/s", svg_bench)
            self.assertIn("583 ns", svg_bench)
            self.assertIn("-6.7%", svg_bench)
            self.assertIn("2.0x", svg_bench)


if __name__ == "__main__":
    unittest.main()
