#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate LAVA job definitions for radxa-rock-5b-01 (07:00-09:00 CST daily regression).

Follows the verified ulan-worker pattern on https://lava.jcsmt.com/
(`deploy: to: flasher` + `boot: minimal` + `test: monitors`), targeting the
`pm/poc/zvisor` internal branch and linking outputs directly to the Pages
benchmark dashboard via `scripts/build_pages.py`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml


def build_lava_job(
    *,
    job_name: str,
    device_type: str,
    image_url: str,
    case_name: str,
    suite: str,
    timeout_minutes: int = 5,
    expected_start: str = "Starting kernel ...",
    expected_end: str = "PROJECT EXECUTION SUCCESSFUL",
    is_benchmark: bool = False,
) -> dict[str, Any]:
    """Return a single LAVA v2 job dict compatible with ulan-worker flasher."""
    monitor_fixup = (
        r"(?P<test_case_id>[A-Za-z0-9_.-]+)\s*[:=]\s*(?P<measurement>[0-9.]+)"
        if is_benchmark
        else r"(?P<result>PASS|FAIL|SKIP)\s+-\s+(?P<test_case_id>[A-Za-z0-9_.-]+)"
    )
    return {
        "device_type": device_type,
        "job_name": job_name,
        "timeouts": {
            "job": {"minutes": max(timeout_minutes + 3, 5)},
            "action": {"minutes": max(timeout_minutes, 3)},
            "connection": {"minutes": 2},
        },
        "priority": "medium",
        "visibility": "public",
        "metadata": {
            "branch": "pm/poc/zvisor",
            "board_id": "radxa-rock-5b-01",
            "schedule_cst": "07:00-09:00",
            "suite": suite,
            "case": case_name,
        },
        "actions": [
            {
                "deploy": {
                    "to": "flasher",
                    "images": {
                        "image": {
                            "url": image_url,
                        }
                    },
                }
            },
            {
                "boot": {
                    "method": "minimal",
                    "reset": False,
                }
            },
            {
                "test": {
                    "timeout": {"minutes": max(timeout_minutes, 2)},
                    "monitors": [
                        {
                            "name": f"{suite}-{case_name}"[:64],
                            "start": expected_start,
                            "end": expected_end,
                            "pattern": monitor_fixup,
                        }
                    ],
                }
            },
        ],
    }


def generate_from_plan(
    plan_path: Path,
    manifest_path: Path | None,
    image_base_url: str,
    out_dir: Path,
) -> list[Path]:
    plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    meta = plan.get("meta") or {}
    device_type = meta.get("device_type", "radxa-rock-5b")
    out_dir.mkdir(parents=True, exist_ok=True)

    cases: list[dict[str, Any]] = []
    if manifest_path and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        cases = list(manifest.get("cases") or [])
    else:
        # Emit representative PoC jobs when no compiled bundle manifest is passed.
        cases = [
            {
                "name": "zvisor.smoke.boot",
                "suite": "smoke",
                "bin_relpath": "bins/zvisor.smoke.boot.bin",
                "harness": "ztest",
            },
            {
                "name": "zvisor.zvisor_bench.vmexit",
                "suite": "zvisor_bench",
                "bin_relpath": "bins/zvisor.zvisor_bench.vmexit.bin",
                "harness": "console",
                "end_marker": "VMEXIT BENCHMARK COMPLETE",
            },
            {
                "name": "zvisor.zvisor_bench.host_interference.active_host",
                "suite": "zvisor_bench",
                "bin_relpath": "bins/zvisor.zvisor_bench.host_interference.active_host.bin",
                "harness": "console",
                "end_marker": "HOST_INTERFERENCE BENCHMARK COMPLETE",
            },
        ]

    written: list[Path] = []
    base = image_base_url.rstrip("/")
    for c in cases:
        name = c["name"]
        suite = c.get("suite", "zvisor")
        rel = c.get("bin_relpath") or f"bins/{name}.bin"
        is_bench = "bench" in suite or "zvisor_bench" in name
        end_marker = c.get("end_marker") or (
            "ZVISOR BENCHMARK COMPLETE" if is_bench else "PROJECT EXECUTION SUCCESSFUL"
        )
        job = build_lava_job(
            job_name=f"pm-poc-zvisor-{name}"[:100],
            device_type=device_type,
            image_url=f"{base}/{rel}",
            case_name=name,
            suite=suite,
            timeout_minutes=4 if is_bench else 3,
            expected_end=end_marker,
            is_benchmark=is_bench,
        )
        safe = name.replace("/", "_")
        dst = out_dir / f"{safe}.yaml"
        dst.write_text(yaml.safe_dump(job, sort_keys=False), encoding="utf-8")
        written.append(dst)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate LAVA job YAMLs for radxa-rock-5b-01 daily regression")
    parser.add_argument(
        "--plan",
        type=Path,
        default=Path(__file__).resolve().parent / "daily-plan-radxa-rock-5b-01.yaml",
    )
    parser.add_argument("--manifest", type=Path, default=None, help="Optional compiled rock5b bundle manifest.json")
    parser.add_argument(
        "--image-base-url",
        default="file:///opt/zvisor-images/daily",
        help="Base URL/path visible to ulan-worker for flashing images",
    )
    parser.add_argument("--out-dir", type=Path, default=Path("lava-jobs"))
    args = parser.parse_args()

    files = generate_from_plan(args.plan, args.manifest, args.image_base_url, args.out_dir)
    print(f"Generated {len(files)} LAVA job definition(s) in {args.out_dir}")


if __name__ == "__main__":
    main()
