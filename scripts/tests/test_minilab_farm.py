#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for multi-board minilab farm scheduling and multi-run benchmark averaging."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import extract_benchmarks as eb  # noqa: E402
import run_bench_flow as rbf  # noqa: E402
import run_rock5b_minilab as rrm  # noqa: E402


SAMPLE_BOARD_LIST = """\
BOARD                   STATUS    OWNER        SINCE                PDU  SESSION                  DESCRIPTION
-----------------------------------------------------------------------------------------------------------------------
01studio-canmv-k230-00  FREE      -            -                    0    -                        01Studio CanMV K230 (slot 0)
radxa-rock-5b-00        FREE      -            -                    2    -                        Radxa ROCK 5B (slot 2)
radxa-rock-5b-01        FREE      -            -                    3    -                        Radxa ROCK 5B (slot 3)
radxa-rock-5b-plus-00   FREE      -            -                    1    -                        Radxa ROCK 5B+ (slot 1)
"""

SAMPLE_BOARD_LIST_ONE_BUSY = """\
BOARD                   STATUS    OWNER        SINCE                PDU  SESSION                  DESCRIPTION
-----------------------------------------------------------------------------------------------------------------------
01studio-canmv-k230-00  FREE      -            -                    0    -                        01Studio CanMV K230 (slot 0)
radxa-rock-5b-00        BUSY      alice        2026-12-14 16:00     2    sess-alice               Radxa ROCK 5B (slot 2)
radxa-rock-5b-01        FREE      -            -                    3    -                        Radxa ROCK 5B (slot 3)
radxa-rock-5b-plus-00   FREE      -            -                    1    -                        Radxa ROCK 5B+ (slot 1)
"""


class TestMinilabFarm(unittest.TestCase):
    def test_discover_free_boards_orders_rock5b_plus_first_and_skips_k230_and_busy(self) -> None:
        fake_proc = subprocess.CompletedProcess(["board", "list"], 0, SAMPLE_BOARD_LIST, "")
        with mock.patch.object(rrm, "run_cmd", return_value=fake_proc):
            boards = rrm.discover_free_boards("board", pattern="radxa-rock-5b*")
        self.assertEqual(
            boards,
            ["radxa-rock-5b-plus-00", "radxa-rock-5b-00", "radxa-rock-5b-01"],
        )

        fake_busy = subprocess.CompletedProcess(["board", "list"], 0, SAMPLE_BOARD_LIST_ONE_BUSY, "")
        with mock.patch.object(rrm, "run_cmd", return_value=fake_busy):
            boards_busy = rrm.discover_free_boards("board", pattern="radxa-rock-5b*")
        self.assertEqual(
            boards_busy,
            ["radxa-rock-5b-plus-00", "radxa-rock-5b-01"],
        )

    def test_build_work_units_groups_paired_benchmarks_and_splits_functional(self) -> None:
        cases = [
            {"name": "el1.zvisor_bench.coremark", "suite": "el1_zvisor_bench"},
            {"name": "zvisor.arch.arm64.irq", "suite": "arch"},
            {"name": "zvisor.zvisor_bench.coremark", "suite": "zvisor_bench"},
            {"name": "zvisor.kernel.timer", "suite": "kernel"},
            {"name": "el2.zvisor_bench.coremark", "suite": "el2_zvisor_bench"},
        ]
        units = rrm.build_work_units(cases)
        # 1 grouped benchmark unit (3 roles) + 2 individual functional units = 3 units
        self.assertEqual(len(units), 3)
        self.assertTrue(units[0][0])
        self.assertEqual(
            [c["name"] for c in units[0][1]],
            [
                "el1.zvisor_bench.coremark",
                "zvisor.zvisor_bench.coremark",
                "el2.zvisor_bench.coremark",
            ],
        )
        self.assertFalse(units[1][0])
        self.assertEqual([c["name"] for c in units[1][1]], ["zvisor.arch.arm64.irq"])
        self.assertFalse(units[2][0])
        self.assertEqual([c["name"] for c in units[2][1]], ["zvisor.kernel.timer"])

    def test_multi_run_benchmark_averaging_and_extract_roundtrip(self) -> None:
        run_logs = [
            "B,1,24000000,1,1,4000,2000,1\nIterations/Sec : 3000.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n",
            "B,1,24000000,1,1,4000,2000,1\nIterations/Sec : 3060.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n",
            "B,1,24000000,1,1,4000,2000,1\nIterations/Sec : 3030.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n",
        ]
        run_records = [
            {"status": "passed", "reason": "", "exec_time": 10.0, "subcases": [], "log_text": txt}
            for txt in run_logs
        ]
        status, reason, total_t, _, combined, avg = rrm.aggregate_benchmark_runs(
            case_name="zvisor.zvisor_bench.coremark",
            suite="zvisor_bench",
            board_name="rock_5b_plus/rk3588/smp",
            board_id="radxa-rock-5b-plus-00",
            run_records=run_records,
        )
        self.assertEqual(status, "passed")
        self.assertEqual(reason, "")
        self.assertAlmostEqual(total_t, 30.0, places=2)
        self.assertEqual(len(avg), 1)
        self.assertAlmostEqual(avg[0]["value"], 3030.0, places=3)
        self.assertEqual(avg[0]["runs"], 3)
        self.assertAlmostEqual(avg[0]["run_min"], 3000.0, places=3)
        self.assertAlmostEqual(avg[0]["run_max"], 3060.0, places=3)
        self.assertAlmostEqual(avg[0]["run_stdev"], 30.0, places=3)

        # Verify extract_benchmarks.parse_log_metrics reads the combined log and reproduces the exact mean
        parsed = eb.parse_log_metrics(
            combined,
            case_name="zvisor.zvisor_bench.coremark",
            canonical_case="zvisor_bench.coremark",
            platform_group="rock_5b_plus/rk3588/smp",
        )
        self.assertEqual(len(parsed), 1)
        self.assertAlmostEqual(parsed[0]["value"], 3030.0, places=3)
        self.assertEqual(parsed[0]["runs"], 3)

    def test_end_to_end_3board_farm_and_3x_bench_averaging(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle_dir = root / "bundle"
            (bundle_dir / "bins").mkdir(parents=True)
            for fn in ("smoke.bin", "cm_el1.bin", "cm_zv.bin"):
                (bundle_dir / "bins" / fn).write_bytes(b"FAKEBIN")

            manifest = {
                "board": "rock_5b_plus/rk3588/smp",
                "zephyr_sha": "10a8e7b",
                "repo_sha": "deadbeef",
                "cases": [
                    {
                        "name": "zvisor_cases.smoke.hello_world",
                        "suite": "smoke",
                        "build_status": "built",
                        "bin_relpath": "bins/smoke.bin",
                        "harness": "console",
                        "harness_config": {"type": "one_line", "regex": ["Hello World"]},
                        "timeout": 20,
                    },
                    {
                        "name": "el1.zvisor_bench.coremark",
                        "suite": "el1_zvisor_bench",
                        "build_status": "built",
                        "bin_relpath": "bins/cm_el1.bin",
                        "harness": "console",
                        "harness_config": {"type": "multi_line", "regex": ["COREMARK BENCHMARK COMPLETE"]},
                        "timeout": 20,
                    },
                    {
                        "name": "zvisor.zvisor_bench.coremark",
                        "suite": "zvisor_bench",
                        "build_status": "built",
                        "bin_relpath": "bins/cm_zv.bin",
                        "harness": "console",
                        "harness_config": {"type": "multi_line", "regex": ["COREMARK BENCHMARK COMPLETE"]},
                        "timeout": 20,
                    },
                ],
            }
            (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            # Fake minilab `board` executable supporting 3 RK3588 boards
            state_log = root / "board_events.log"
            fake_board = root / "fake_board"
            fake_board.write_text(
                f"""#!/usr/bin/env python3
import pathlib, sys
events = pathlib.Path({str(state_log)!r})
args = sys.argv[1:]
cmd = args[0] if args else ""
if cmd == "list":
    print({SAMPLE_BOARD_LIST!r})
elif cmd == "acquire":
    bid = args[1]
    with events.open("a") as f: f.write(f"ACQUIRE {{bid}}\\n")
    print(f"session: sess-{{bid}}")
elif cmd == "status":
    bid = args[1]
    print(f"session: sess-{{bid}}\\nserial: /dev/null\\nbaud: 1500000")
elif cmd == "release":
    bid = args[1]
    with events.open("a") as f: f.write(f"RELEASE {{bid}}\\n")
elif cmd == "flash":
    bid = args[1]
    bin_path = args[2]
    boot_log = ""
    for i, a in enumerate(args):
        if a == "--opt" and i + 1 < len(args) and args[i+1].startswith("boot_log="):
            boot_log = args[i+1].split("=", 1)[1]
    with events.open("a") as f: f.write(f"FLASH {{bid}} {{pathlib.Path(bin_path).name}}\\n")
    if "smoke" in bin_path:
        out = "Hello World! rock_5b_plus\\n"
    elif "cm_el1" in bin_path:
        idx = 1 if ".run1." in boot_log else (2 if ".run2." in boot_log else 3)
        score = 3000.0 + idx * 10.0  # 3010, 3020, 3030 -> avg 3020.0
        out = f"B,1,24000000,1,1,4000,2000,1\\nIterations/Sec : {{score:.2f}}\\nCorrect operation validated.\\nCOREMARK BENCHMARK COMPLETE\\n"
    else:
        idx = 1 if ".run1." in boot_log else (2 if ".run2." in boot_log else 3)
        score = 2970.0 + idx * 10.0  # 2980, 2990, 3000 -> avg 2990.0
        out = f"B,1,24000000,1,1,4000,2000,1\\nIterations/Sec : {{score:.2f}}\\nCorrect operation validated.\\nCOREMARK BENCHMARK COMPLETE\\n"
    if boot_log:
        pathlib.Path(boot_log).write_text(out, encoding="utf-8")
""",
                encoding="utf-8",
            )
            fake_board.chmod(fake_board.stat().st_mode | stat.S_IEXEC)

            out_dir = root / "out"
            work_dir = root / "work"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_rock5b_minilab.py"),
                    "--bundle-dir",
                    str(bundle_dir),
                    "--board-cmd",
                    str(fake_board),
                    "--board-id",
                    "auto",
                    "--bench-runs",
                    "3",
                    "--out-dir",
                    str(out_dir),
                    "--work-dir",
                    str(work_dir),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout)

            events = state_log.read_text(encoding="utf-8").splitlines()
            acquired = {ln.split()[1] for ln in events if ln.startswith("ACQUIRE ")}
            released = {ln.split()[1] for ln in events if ln.startswith("RELEASE ")}
            # Must acquire ONLY ONE free board (preferring ROCK 5B+ first) and leave the other 2 untouched!
            self.assertEqual(acquired, {"radxa-rock-5b-plus-00"})
            self.assertEqual(released, acquired)

            # Verify smoke ran 1x while both coremark roles ran 3x each
            flashes = [ln.split()[2] for ln in events if ln.startswith("FLASH ")]
            self.assertEqual(flashes.count("smoke.bin"), 1)
            self.assertEqual(flashes.count("cm_el1.bin"), 3)
            self.assertEqual(flashes.count("cm_zv.bin"), 3)

            tw = json.loads((out_dir / "twister.json").read_text(encoding="utf-8"))
            by_name = {ts["name"]: ts for ts in tw["testsuites"]}
            # Paired el1 + zvisor coremark must have executed on the exact same physical board!
            self.assertEqual(
                by_name["el1.zvisor_bench.coremark"]["board_id"],
                by_name["zvisor.zvisor_bench.coremark"]["board_id"],
            )
            self.assertEqual(by_name["el1.zvisor_bench.coremark"]["bench_runs"], 3)
            self.assertAlmostEqual(
                by_name["el1.zvisor_bench.coremark"]["bench_metrics_avg"]["coremark.iterations_per_sec"]["value"],
                3020.0,
                places=2,
            )
            self.assertAlmostEqual(
                by_name["zvisor.zvisor_bench.coremark"]["bench_metrics_avg"]["coremark.iterations_per_sec"]["value"],
                2990.0,
                places=2,
            )

            # Feed combined logs straight into extract_benchmarks to verify end-to-end overhead math
            bench = eb.extract_benchmarks(
                [
                    {
                        "name": ts["name"],
                        "suite": ts["path"],
                        "platform": ts["platform"],
                        "status": ts["status"],
                        "log_file": f"{rrm.sanitize_filename(ts['name'])}.log",
                    }
                    for ts in tw["testsuites"]
                ],
                logs_dir=out_dir / "logs",
            )
            m = bench["platforms"]["rock_5b_plus/rk3588/smp"]["metrics"][0]
            self.assertAlmostEqual(m["el1"], 3020.0, places=2)
            self.assertAlmostEqual(m["zvisor"], 2990.0, places=2)
            self.assertEqual(m["stats"]["el1"]["runs"], 3)
            self.assertEqual(m["stats"]["zvisor"]["runs"], 3)

    def test_dual_target_flow_qemu_script_and_summary(self) -> None:
        specs = rbf.resolve_qemu_specs(["el1_zvisor_bench", "zvisor_bench"])
        self.assertEqual(len(specs), 3)
        script_src = rbf.build_qemu_remote_script(
            suites=["el1_zvisor_bench", "zvisor_bench"],
            cases=["zvisor.zvisor_bench.coremark"],
            bench_runs=3,
            out_rel="builds/test_flow",
            timeout_multiplier=2.0,
        )
        # Ensure generated remote container script compiles cleanly
        compile(script_src, "<remote_qemu_script>", "exec")

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            (out_dir / "hw" / "logs").mkdir(parents=True)
            (out_dir / "qemu" / "logs").mkdir(parents=True)

            hw_log = (
                "=== [BENCH RUN 1/3] (board=radxa-rock-5b-plus-00, status=passed) ===\n"
                "Iterations/Sec : 3000.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
                "=== [BENCH RUN 2/3] (board=radxa-rock-5b-plus-00, status=passed) ===\n"
                "Iterations/Sec : 3030.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
                "=== [BENCH RUN 3/3] (board=radxa-rock-5b-plus-00, status=passed) ===\n"
                "Iterations/Sec : 3060.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
            )
            qemu_log = (
                "=== [BENCH RUN 1/3] (board=qemu_cortex_a53, status=passed) ===\n"
                "Iterations/Sec : 90.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
                "=== [BENCH RUN 2/3] (board=qemu_cortex_a53, status=passed) ===\n"
                "Iterations/Sec : 93.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
                "=== [BENCH RUN 3/3] (board=qemu_cortex_a53, status=passed) ===\n"
                "Iterations/Sec : 96.00\nCorrect operation validated.\nCOREMARK BENCHMARK COMPLETE\n"
            )
            (out_dir / "hw" / "logs" / "zvisor.zvisor_bench.coremark.log").write_text(hw_log, encoding="utf-8")
            (out_dir / "qemu" / "logs" / "zvisor.zvisor_bench.coremark.log").write_text(qemu_log, encoding="utf-8")

            hw_data = {
                "testsuites": [
                    {
                        "name": "zvisor.zvisor_bench.coremark",
                        "path": "zvisor_bench",
                        "platform": "rock_5b_plus/rk3588/smp",
                        "status": "passed",
                    }
                ]
            }
            qemu_data = {
                "testsuites": [
                    {
                        "name": "zvisor.zvisor_bench.coremark",
                        "path": "zvisor_bench",
                        "platform": "qemu_cortex_a53/qemu_cortex_a53/smp_el2",
                        "status": "passed",
                    }
                ]
            }
            bench = rbf.summarize_dual_results(hw_data, qemu_data, out_dir)
            self.assertAlmostEqual(
                bench["platforms"]["rock_5b_plus/rk3588/smp"]["metrics"][0]["zvisor"],
                3030.0,
                places=2,
            )
            self.assertAlmostEqual(
                bench["platforms"]["qemu_cortex_a53"]["metrics"][0]["zvisor"],
                93.0,
                places=2,
            )
            self.assertEqual(
                bench["platforms"]["qemu_cortex_a53"]["metrics"][0]["stats"]["zvisor"]["runs"],
                3,
            )


if __name__ == "__main__":
    unittest.main()
