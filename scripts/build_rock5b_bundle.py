import argparse
import datetime
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import yaml


UNSUPPORTED_HARNESSES: set[str] = set()
# These suites spend around or more than 30 seconds in timed waits on RK3588.
ROCK5B_MIN_TIMEOUTS = {
    "zvisor.net.socket.tls": 60,
    "zvisor.net.socket.tls.dtls_three_sessions": 60,
    "zvisor.net.socket.tls.no_dtls_cid": 60,
    "zvisor.net.socket.tls.preempt": 60,
    "zvisor.net.socket.tls.sendmsg_no_buf": 60,
    "zvisor.rtio.api": 60,
    "zvisor.rtio.api.no_cqe_callback": 60,
    "zvisor.rtio.api.submit_sem": 60,
    "zvisor.rtio.api.userspace": 60,
    "zvisor.rtio.api.userspace.submit_sem": 60,
}
EXCLUDED_ROCK5B_CASES: set[str] = {
    # 1-hour soak variant of zvisor.kernel.timer.starve (already covered by 90s run;
    # skipped as slow=true on QEMU).
    "zvisor.kernel.timer.starve.soak",
}

ROCK5B_EL2_BASE_CONFIGS = [
    "CONFIG_ZVISOR_CASES_ROCK5B_EL2=y",
    "CONFIG_ARM64_KERNEL_EL2=y",
    "CONFIG_ARM64_SET_CNTFRQ_EL0=n",
    "CONFIG_BUILD_OUTPUT_BIN=y",
]

ROCK5B_EL1_BASE_CONFIGS = [
    "CONFIG_ARM64_SET_CNTFRQ_EL0=n",
    "CONFIG_BUILD_OUTPUT_BIN=y",
]

EL2_BARE_UPSTREAM_DIRS = (
    "tests/arch/arm64/arm64_el2",
    "tests/arch/arm64/arm64_isa_features",
    "tests/drivers/interrupt_controller/gic_v3_virt",
)

EL2_BENCHMARK_EXCLUDED_PREFIXES = (
    "tests/benchmarks/cmsis_dsp/",
    "tests/benchmarks/pmu",
    "tests/benchmarks/footprints",
)

EL2_SMP_BENCHMARK_DIRS = (
    "tests/benchmarks/ipi_metric",
    "tests/benchmarks/sched_cpu_mask",
)

# Sysbuild dual-VM cases under cases/<suite>: suite -> (profile, guest path).
DUAL_VM_CASE_SUITES = {
    "multi_vm": ("dual_vm_a55_a76", "cases/multi_vm/guest"),
    # VM0: a55_cpu0-3 + a76_cpu0-2 (vCPU0 on CPU0), VM1: a76_cpu3.
    "all_cpus": ("dual_vm_all_8cpu", "cases/all_cpus/guest_vm0"),
}

ZVISOR_BENCH_BARE_DIRS = (
    ("suites/coremark/payload", False),
    ("suites/coremark_pro/payload", False),
    ("suites/thread_metric/payload", False),
    ("suites/vmexit/payload", False),
    ("suites/mem_io/payload", False),
    ("suites/irq_latency/payload", False),
    ("suites/smp_guest/payload", True),
)

ZVISOR_BENCH_HOST_DIRS = (
    ("suites/lifecycle_boot", "1vcpu_lifecycle"),
    ("suites/ivshmem_ipc", "dual_vm_ivshmem"),
    ("suites/multi_vm", "dual_vm_isolation"),
)


def _as_list(val) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [x.strip() for x in val.split() if x.strip()]
    if isinstance(val, list):
        return [str(x) for x in val]
    return [str(val)]


def _merge_yaml_spec(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, list) and isinstance(out.get(k), list):
            out[k] = list(out[k]) + list(v)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            merged = dict(out[k])
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    return out


def _filter_standalone_cfg(cfg: str) -> str | None:
    cfg = cfg.strip()
    if not cfg:
        return None
    if cfg.startswith("arch:"):
        parts = cfg.split(":", 2)
        return parts[2] if len(parts) == 3 and parts[1] == "arm64" else None
    if cfg.startswith("platform:"):
        parts = cfg.split(":", 2)
        return parts[2] if len(parts) == 3 and parts[1].startswith("rock_5b_plus") else None
    if cfg.startswith("CONFIG_QEMU_"):
        return None
    return cfg


def _load_standalone_bare_dir(
    zephyr_dir: Path,
    rel_path: str,
    suite_name: str,
    case_filter: set[str] | None,
    available_modules: set[str],
    is_smp: bool,
    el_mode: str = "el2",
) -> list[dict]:
    app_dir = zephyr_dir / rel_path
    yfile = None
    for yname in ("tests.yaml", "testcase.yaml", "sample.yaml"):
        cand = app_dir / yname
        if cand.is_file():
            yfile = cand
            break
    if yfile is None or not (app_dir / "CMakeLists.txt").is_file():
        return []

    doc = yaml.safe_load(yfile.read_text(encoding="utf-8")) or {}
    common = doc.get("common") if isinstance(doc.get("common"), dict) else {}
    tests_map = doc.get("tests") if isinstance(doc.get("tests"), dict) else {}
    out: list[dict] = []
    base_configs = ROCK5B_EL2_BASE_CONFIGS if el_mode == "el2" else ROCK5B_EL1_BASE_CONFIGS

    for tname, raw_spec in tests_map.items():
        spec = _merge_yaml_spec(common, raw_spec if isinstance(raw_spec, dict) else {})
        if spec.get("build_only"):
            continue
        req_mods = set(_as_list(spec.get("modules")))
        if req_mods and not req_mods.issubset(available_modules):
            continue

        cid = f"{el_mode}.{tname}"
        if not _matches_case_filter(cid, case_filter):
            continue

        extra_args: list[str] = []
        extra_cfgs: list[str] = list(base_configs)
        extra_confs: list[str] = []

        if isinstance(spec.get("conf_file"), str):
            extra_args.append(f"CONF_FILE={spec['conf_file']}")
        for cf in _as_list(spec.get("extra_conf_files")):
            for item in cf.split(";"):
                item = item.strip()
                if item and (app_dir / item).is_file():
                    extra_confs.append(item)

        for ec in _as_list(spec.get("extra_configs")):
            cleaned = _filter_standalone_cfg(ec)
            if cleaned:
                extra_cfgs.append(cleaned)

        for ea in _as_list(spec.get("extra_args")):
            cleaned = _filter_standalone_cfg(ea)
            if not cleaned:
                continue
            if cleaned.startswith(("EXTRA_CONF_FILE=", "OVERLAY_CONFIG=")):
                val = cleaned.split("=", 1)[1].strip('"').strip("'")
                for item in val.split(";"):
                    item = item.strip()
                    if item and (app_dir / item).is_file():
                        extra_confs.append(item)
            elif cleaned.startswith(("CONF_FILE=", "FILE_SUFFIX=")):
                extra_args.append(cleaned)
            elif cleaned.startswith("CONFIG_"):
                extra_cfgs.append(cleaned)

        if extra_confs:
            extra_args.append(f"EXTRA_CONF_FILE={';'.join(dict.fromkeys(extra_confs))}")

        # Skip EL0 userspace variants under EL2 (ARM64_KERNEL_EL2 disables ARCH_HAS_USERSPACE).
        if el_mode == "el2":
            cfg_blob = "\n".join(extra_cfgs) + "\n" + str(spec.get("filter") or "")
            prj_text = (app_dir / "prj.conf").read_text(encoding="utf-8", errors="replace") if (app_dir / "prj.conf").is_file() else ""
            if (
                ".user" in tname
                or "_userspace" in tname
                or "userspace" in set(_as_list(spec.get("tags")))
                or re.search(r"CONFIG_(USERSPACE|TEST_USERSPACE)\s*=\s*y|CONFIG_ARCH_HAS_USERSPACE", cfg_blob + "\n" + prj_text)
            ):
                continue

        full_topology = rel_path == "cases/arm64_el2" and "CONFIG_SMP=y" in extra_cfgs
        if is_smp or full_topology:
            extra_cfgs.append("CONFIG_SMP=y")
            if full_topology:
                # Keep the board's full CPU topology (8 heterogeneous cores on RK3588).
                profile = f"{el_mode}_smp"
            else:
                if not any(c.startswith("CONFIG_MP_MAX_NUM_CPUS=") for c in extra_cfgs):
                    extra_cfgs.append("CONFIG_MP_MAX_NUM_CPUS=2")
                profile = f"{el_mode}_smp_2cpu"
        else:
            extra_cfgs = [
                c for c in extra_cfgs
                if not c.startswith(("CONFIG_SMP=", "CONFIG_MP_MAX_NUM_CPUS="))
            ]
            extra_cfgs.extend(["CONFIG_SMP=n", "CONFIG_MP_MAX_NUM_CPUS=1"])
            profile = f"{el_mode}_up"

        # Deduplicate configs preserving last assignment per symbol.
        dedup_cfgs: dict[str, str] = {}
        for c in extra_cfgs:
            if "=" in c:
                k, _ = c.split("=", 1)
                dedup_cfgs[k] = c
        final_cfgs = list(dedup_cfgs.values())

        out.append(
            {
                "name": cid,
                "suite": suite_name,
                "app_dir": app_dir,
                "app_name": app_dir.name,
                "rel_app_path": rel_path,
                "profile": profile,
                "guest_path": "",
                "standalone": True,
                "extra_args": extra_args,
                "extra_configs": final_cfgs,
                "harness": spec.get("harness") or "ztest",
                "harness_config": spec.get("harness_config") or {},
                "timeout": int(spec.get("timeout", 60)),
                "testcases": list(_as_list(spec.get("testcases"))),
            }
        )
    return out


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)


def git_rev_parse(repo_dir: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except Exception:
        return "unknown"


def discover_available_modules(ws_dir: Path) -> set[str]:
    mods_dir = ws_dir / "modules"
    found: set[str] = set()
    if not mods_dir.is_dir():
        return found
    for yml in mods_dir.rglob("module.yml"):
        if yml.parent.name != "zephyr":
            continue
        try:
            doc = yaml.safe_load(yml.read_text(encoding="utf-8", errors="replace"))
            mod_name = (
                str(doc["name"])
                if isinstance(doc, dict) and doc.get("name")
                else yml.parent.parent.name
            )
            found.add(mod_name)
        except Exception:
            continue
    return found


def _matches_case_filter(cid: str, case_filter: set[str] | None) -> bool:
    if not case_filter:
        return True
    return any(cid == pat or fnmatch.fnmatchcase(cid, pat) for pat in case_filter)


def load_cases(
    zephyr_dir: Path,
    module_dir: Path,
    suites: list[str],
    case_filter: set[str] | None,
    available_modules: set[str],
    max_cases: int | None,
) -> list[dict]:
    selected: list[dict] = []

    for suite in suites:
        if suite == "arm64_el2":
            selected.extend(
                _load_standalone_bare_dir(
                    module_dir, "cases/arm64_el2", suite, case_filter, available_modules, is_smp=False
                )
            )
            for rel in EL2_BARE_UPSTREAM_DIRS:
                selected.extend(
                    _load_standalone_bare_dir(
                        zephyr_dir, rel, "arm64_el2", case_filter, available_modules, is_smp=False, el_mode="el2"
                    )
                )
            continue

        if suite in ("el1_benchmarks", "el2_benchmarks"):
            el_mode = "el1" if suite == "el1_benchmarks" else "el2"
            bench_root = zephyr_dir / "tests" / "benchmarks"
            seen_dirs: set[str] = set()
            for yml in sorted(bench_root.rglob("*.yaml")):
                if yml.name not in ("tests.yaml", "testcase.yaml", "sample.yaml"):
                    continue
                rel = yml.parent.relative_to(zephyr_dir).as_posix()
                if rel in seen_dirs:
                    continue
                seen_dirs.add(rel)
                if any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in EL2_BENCHMARK_EXCLUDED_PREFIXES):
                    continue
                is_smp = rel in EL2_SMP_BENCHMARK_DIRS
                selected.extend(
                    _load_standalone_bare_dir(
                        zephyr_dir, rel, suite, case_filter, available_modules, is_smp=is_smp, el_mode=el_mode
                    )
                )
            continue

        if suite in ("el1_zvisor_bench", "el2_zvisor_bench"):
            el_mode = "el1" if suite == "el1_zvisor_bench" else "el2"
            bench_mod = module_dir / "benchmarks"
            if bench_mod.is_dir():
                for rel, is_smp in ZVISOR_BENCH_BARE_DIRS:
                    selected.extend(
                        _load_standalone_bare_dir(
                            bench_mod, rel, suite, case_filter, available_modules, is_smp=is_smp, el_mode=el_mode
                        )
                    )
            continue

        if suite == "zvisor_bench":
            app_dir = module_dir / "cases" / "zvisor_bench"
            if (app_dir / "tests.yaml").is_file():
                doc = yaml.safe_load((app_dir / "tests.yaml").read_text(encoding="utf-8")) or {}
                common_cfg = doc.get("common") or {}
                for cid, spec in (doc.get("tests") or {}).items():
                    if not _matches_case_filter(cid, case_filter):
                        continue
                    spec = spec or {}
                    raw_extra_args = list(spec.get("extra_args") or [])
                    parsed_args: dict[str, str] = {}
                    cleaned_args: list[str] = []
                    for item in raw_extra_args:
                        if item.startswith("platform:"):
                            parts = item.split(":", 2)
                            if len(parts) != 3 or not parts[1].startswith("rock_5b_plus"):
                                continue
                            item = parts[2]
                        if "=" not in item:
                            continue
                        k, v = item.split("=", 1)
                        parsed_args[k] = v
                        cleaned_args.append(f"{k}={v}")
                    raw_extra_cfgs = []
                    for c in (spec.get("extra_configs") or []):
                        if c.startswith("platform:"):
                            parts = c.split(":", 2)
                            if len(parts) != 3 or not parts[1].startswith("rock_5b_plus"):
                                continue
                            c = parts[2]
                        if c.startswith("CONFIG_QEMU_"):
                            continue
                        raw_extra_cfgs.append(c)
                    selected.append(
                        {
                            "name": cid,
                            "suite": "zvisor_bench",
                            "app_dir": app_dir,
                            "app_name": app_dir.name,
                            "rel_app_path": "cases/zvisor_bench",
                            "profile": parsed_args.get("ZVISOR_GUEST_PROFILE", "1vcpu_16m"),
                            "guest_path": parsed_args.get("ZVISOR_GUEST_PATH", ""),
                            "extra_args": cleaned_args,
                            "extra_configs": raw_extra_cfgs,
                            "harness": spec.get("harness") or common_cfg.get("harness") or "console",
                            "harness_config": spec.get("harness_config") or {},
                            "timeout": int(spec.get("timeout", common_cfg.get("timeout", 120))),
                            "testcases": list(spec.get("testcases") or []),
                        }
                    )
            bench_mod = module_dir / "benchmarks"
            if bench_mod.is_dir():
                for rel, prof in ZVISOR_BENCH_HOST_DIRS:
                    hdir = bench_mod / rel
                    yfile = hdir / "testcase.yaml"
                    if not yfile.is_file():
                        continue
                    doc = yaml.safe_load(yfile.read_text(encoding="utf-8")) or {}
                    common_cfg = doc.get("common") or {}
                    for cid, spec in (doc.get("tests") or {}).items():
                        if not _matches_case_filter(cid, case_filter):
                            continue
                        spec = spec or {}
                        host_extra_args: list[str] = []
                        if rel == "suites/multi_vm":
                            override_conf = (module_dir / "cases" / "zvisor_bench" / "multi_vm_host.conf").resolve()
                            if override_conf.is_file():
                                host_extra_args.append(f"{hdir.name}_CONF_FILE={override_conf}")
                        selected.append(
                            {
                                "name": cid,
                                "suite": "zvisor_bench",
                                "app_dir": hdir,
                                "app_name": hdir.name,
                                "rel_app_path": f"benchmarks/{rel}",
                                "profile": prof,
                                "guest_path": "",
                                "extra_args": host_extra_args,
                                "extra_configs": list(spec.get("extra_configs") or []),
                                "harness": spec.get("harness") or common_cfg.get("harness") or "console",
                                "harness_config": spec.get("harness_config") or common_cfg.get("harness_config") or {},
                                "timeout": int(spec.get("timeout", common_cfg.get("timeout", 120))),
                                "testcases": list(spec.get("testcases") or []),
                            }
                        )
            continue

        if suite == "smoke":
            app_dir = module_dir / "cases" / "smoke" / "hello_world"
            doc = yaml.safe_load((app_dir / "sample.yaml").read_text(encoding="utf-8"))
            for cid, spec in (doc.get("tests") or {}).items():
                if not _matches_case_filter(cid, case_filter):
                    continue
                selected.append(
                    {
                        "name": cid,
                        "suite": "smoke",
                        "app_dir": app_dir,
                        "app_name": app_dir.name,
                        "rel_app_path": "cases/smoke/hello_world",
                        "profile": "1vcpu",
                        "guest_path": "samples/hello_world",
                        "extra_args": [],
                        "extra_configs": [],
                        "harness": spec.get("harness", "console"),
                        "harness_config": spec.get("harness_config") or {},
                        "timeout": int(spec.get("timeout", 20)),
                        "testcases": list(spec.get("testcases") or []),
                    }
                )
            continue

        if suite == "arm64_virt":
            app_dir = module_dir / "cases" / "arm64_virt"
            doc = yaml.safe_load((app_dir / "tests.yaml").read_text(encoding="utf-8"))
            common_timeout = int((doc.get("common") or {}).get("timeout", 60))
            for cid, spec in (doc.get("tests") or {}).items():
                if not _matches_case_filter(cid, case_filter):
                    continue
                selected.append(
                    {
                        "name": cid,
                        "suite": "arm64_virt",
                        "app_dir": app_dir,
                        "app_name": app_dir.name,
                        "rel_app_path": "cases/arm64_virt",
                        "profile": "2vcpu_smp",
                        "guest_path": "cases/arm64_virt/guest",
                        "extra_args": list(spec.get("extra_args") or []),
                        "extra_configs": list(spec.get("extra_configs") or []),
                        "harness": spec.get("harness") or "ztest",
                        "harness_config": spec.get("harness_config") or {},
                        "timeout": int(spec.get("timeout", common_timeout)),
                        "testcases": list(spec.get("testcases") or []),
                    }
                )
            continue

        if suite in DUAL_VM_CASE_SUITES:
            profile, guest_path = DUAL_VM_CASE_SUITES[suite]
            app_dir = module_dir / "cases" / suite
            doc = yaml.safe_load((app_dir / "tests.yaml").read_text(encoding="utf-8"))
            common = doc.get("common") or {}
            for cid, spec in (doc.get("tests") or {}).items():
                if not _matches_case_filter(cid, case_filter):
                    continue
                spec = {**common, **spec}
                selected.append(
                    {
                        "name": cid,
                        "suite": suite,
                        "app_dir": app_dir,
                        "app_name": app_dir.name,
                        "rel_app_path": f"cases/{suite}",
                        "profile": profile,
                        "guest_path": guest_path,
                        "extra_args": [],
                        "extra_configs": list(spec.get("extra_configs") or []),
                        "harness": spec.get("harness") or "ztest",
                        "harness_config": spec.get("harness_config") or {},
                        "timeout": int(spec.get("timeout", 60)),
                        "testcases": list(spec.get("testcases") or []),
                    }
                )
            continue

        suite_dir = module_dir / "suites" / suite
        tests_yaml = suite_dir / "tests.yaml"
        if not tests_yaml.is_file():
            raise FileNotFoundError(f"Suite tests.yaml not found: {tests_yaml}")
        doc = yaml.safe_load(tests_yaml.read_text(encoding="utf-8"))
        for cid, spec in (doc.get("tests") or {}).items():
            if not _matches_case_filter(cid, case_filter):
                continue
            if cid in EXCLUDED_ROCK5B_CASES:
                continue
            harness = spec.get("harness") or "ztest"
            if harness in UNSUPPORTED_HARNESSES:
                continue
            req_mods = set(spec.get("modules") or [])
            if req_mods and not req_mods.issubset(available_modules):
                continue

            raw_extra_args = list(spec.get("extra_args") or [])
            parsed_args: dict[str, str] = {}
            cleaned_args: list[str] = []
            for item in raw_extra_args:
                if item.startswith("platform:"):
                    parts = item.split(":", 2)
                    if len(parts) != 3 or not parts[1].startswith("rock_5b_plus"):
                        continue
                    item = parts[2]
                if "=" not in item:
                    continue
                k, v = item.split("=", 1)
                if k == "DTC_OVERLAY_FILE" and v.startswith("boards/host_"):
                    continue
                parsed_args[k] = v
                cleaned_args.append(f"{k}={v}")

            raw_extra_cfgs = []
            for c in (spec.get("extra_configs") or []):
                if c.startswith("platform:"):
                    parts = c.split(":", 2)
                    if len(parts) != 3 or not parts[1].startswith("rock_5b_plus"):
                        continue
                    c = parts[2]
                if c.startswith("CONFIG_QEMU_"):
                    continue
                raw_extra_cfgs.append(c)

            selected.append(
                {
                    "name": cid,
                    "suite": suite,
                    "app_dir": suite_dir,
                    "app_name": suite_dir.name,
                    "rel_app_path": f"suites/{suite}",
                    "profile": parsed_args.get("ZVISOR_GUEST_PROFILE", "1vcpu_16m"),
                    "guest_path": parsed_args.get("ZVISOR_GUEST_PATH", ""),
                    "extra_args": cleaned_args,
                    "extra_configs": raw_extra_cfgs,
                    "harness": harness,
                    "harness_config": spec.get("harness_config") or {},
                    "timeout": max(int(spec.get("timeout", 30)), ROCK5B_MIN_TIMEOUTS.get(cid, 0)),
                    "testcases": list(spec.get("testcases") or []),
                }
            )
            if max_cases is not None and len(selected) >= max_cases:
                return selected

    return selected


def build_case(
    case: dict,
    zephyr_dir: Path,
    board: str,
    build_dir: Path,
    python_exe: str,
    extra_modules: list[Path],
) -> tuple[bool, float, Path | None, Path | None, str]:
    if build_dir.exists():
        shutil.rmtree(build_dir)

    if case.get("standalone"):
        cmake_cmd = [
            "cmake",
            "-GNinja",
            "-S",
            str(case["app_dir"]),
            "-B",
            str(build_dir),
            f"-DBOARD={board}",
            f"-DPython3_EXECUTABLE={python_exe}",
        ]
        if extra_modules:
            mod_str = ";".join(str(p) for p in extra_modules)
            cmake_cmd.append(f"-DZEPHYR_EXTRA_MODULES={mod_str}")
        if case["rel_app_path"] == "tests/benchmarks/sched_cpu_mask" and board.startswith("rock_5b"):
            overlay = Path(__file__).resolve().parents[1] / "dts/common/rock5b_cpu_mask.overlay"
            cmake_cmd.append(f"-DEXTRA_DTC_OVERLAY_FILE={overlay}")
        for arg in case["extra_args"]:
            cmake_cmd.append(f"-D{arg}")
        for cfg in case["extra_configs"]:
            cmake_cmd.append(f"-D{cfg}")
    else:
        cmake_cmd = [
            "cmake",
            "-GNinja",
            "-S",
            str(zephyr_dir / "share" / "sysbuild"),
            "-B",
            str(build_dir),
            f"-DBOARD={board}",
            f"-DAPP_DIR={case['app_dir']}",
            f"-DPython3_EXECUTABLE={python_exe}",
        ]
        if extra_modules:
            mod_str = ";".join(str(p) for p in extra_modules)
            cmake_cmd.append(f"-DZEPHYR_EXTRA_MODULES={mod_str}")

        for arg in case["extra_args"]:
            cmake_cmd.append(f"-D{arg}")
        for cfg in case["extra_configs"]:
            cmake_cmd.append(f"-D{case['app_name']}_{cfg}")

    env = os.environ.copy()
    env["ZEPHYR_BASE"] = str(zephyr_dir)

    t0 = time.monotonic()
    cfg_proc = subprocess.run(
        cmake_cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if cfg_proc.returncode != 0:
        dt = round(time.monotonic() - t0, 2)
        tail = "\n".join(cfg_proc.stdout.splitlines()[-25:])
        return False, dt, None, None, f"cmake failed (rc={cfg_proc.returncode}): {tail}"

    bld_proc = subprocess.run(
        ["ninja", "-C", str(build_dir)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    dt = round(time.monotonic() - t0, 2)
    if bld_proc.returncode != 0:
        tail = "\n".join(bld_proc.stdout.splitlines()[-25:])
        return False, dt, None, None, f"ninja failed (rc={bld_proc.returncode}): {tail}"

    if case.get("standalone"):
        bin_path = build_dir / "zephyr" / "zephyr.bin"
    else:
        bin_path = build_dir / case["app_name"] / "zephyr" / "zephyr.bin"
    if not bin_path.is_file():
        return False, dt, None, None, f"missing output binary: {bin_path}"

    dict_path: Path | None = None
    for cand in (
        build_dir / "zephyr" / "log_dictionary.json",
        build_dir / case["app_name"] / "zephyr" / "log_dictionary.json",
        build_dir / "zvisor_guest" / "zephyr" / "log_dictionary.json",
    ):
        if cand.is_file():
            dict_path = cand
            break
    return True, dt, bin_path, dict_path, ""


def copy_log_dict_tools(zephyr_dir: Path, out_dir: Path) -> None:
    src_root = zephyr_dir / "scripts" / "logging" / "dictionary"
    if not (src_root / "log_parser.py").is_file():
        return
    dst_root = out_dir / "tools" / "log_dictionary"
    dst_root.mkdir(parents=True, exist_ok=True)
    for fname in ("log_parser.py", "parserlib.py"):
        sf = src_root / fname
        if sf.is_file():
            shutil.copy2(sf, dst_root / fname)
    src_pkg = src_root / "dictionary_parser"
    if src_pkg.is_dir():
        dst_pkg = dst_root / "dictionary_parser"
        if dst_pkg.exists():
            shutil.rmtree(dst_pkg)
        shutil.copytree(src_pkg, dst_pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def _add_dir_to_tar(tf: tarfile.TarFile, base_dir: Path, rel_dir: str) -> None:
    target = base_dir / rel_dir
    if not target.is_dir():
        return
    for p in sorted(target.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
            tf.add(p, arcname=p.relative_to(base_dir).as_posix())


def merge_bundles(bundle_dirs: list[Path], out_dir: Path, tar_out: Path | None) -> None:
    bins_dir = out_dir / "bins"
    bins_dir.mkdir(parents=True, exist_ok=True)
    merged_cases: list[dict] = []
    seen: set[str] = set()
    suites_all: list[str] = []
    board = "rock_5b_plus/rk3588/smp"
    zephyr_sha = "unknown"
    repo_sha = "unknown"
    run_url = ""

    for bdir in sorted(bundle_dirs):
        mpath = bdir / "manifest.json"
        if not mpath.is_file():
            continue
        m = json.loads(mpath.read_text(encoding="utf-8"))
        board = m.get("board") or board
        if zephyr_sha == "unknown" and m.get("zephyr_sha"):
            zephyr_sha = m["zephyr_sha"]
        if repo_sha == "unknown" and m.get("repo_sha"):
            repo_sha = m["repo_sha"]
        if not run_url and m.get("run_url"):
            run_url = m["run_url"]
        for s in m.get("suites") or []:
            if s not in suites_all:
                suites_all.append(s)
        for c in m.get("cases") or []:
            cname = c["name"]
            if cname in seen:
                continue
            seen.add(cname)
            rel = c.get("bin_relpath") or ""
            if rel:
                src_bin = bdir / rel
                if src_bin.is_file():
                    dst_bin = out_dir / rel
                    dst_bin.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_bin, dst_bin)
            drel = c.get("dict_relpath") or ""
            if drel:
                src_dict = bdir / drel
                if src_dict.is_file():
                    dst_dict = out_dir / drel
                    dst_dict.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_dict, dst_dict)
            merged_cases.append(c)

        src_tools = bdir / "tools" / "log_dictionary"
        dst_tools = out_dir / "tools" / "log_dictionary"
        if src_tools.is_dir() and not dst_tools.is_dir():
            dst_tools.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src_tools, dst_tools, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    # Run the core virtualization checks before the longer subsystem suites.
    first = {"smoke", "all_cpus", "arm64_virt", "multi_vm"}
    merged_cases.sort(key=lambda case: case["suite"] not in first)
    built_ok = sum(1 for c in merged_cases if c.get("build_status") == "built")
    built_err = len(merged_cases) - built_ok
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    manifest = {
        "schema_version": 1,
        "board": board,
        "zephyr_sha": zephyr_sha,
        "repo_sha": repo_sha,
        "run_url": run_url,
        "built_at_utc": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "suites": suites_all,
        "summary": {
            "total": len(merged_cases),
            "built": built_ok,
            "error": built_err,
        },
        "cases": merged_cases,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if tar_out is not None:
        tar_out = tar_out.resolve()
        tar_out.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tar_out, "w:gz") as tf:
            tf.add(manifest_path, arcname="manifest.json")
            for bf in sorted(bins_dir.glob("*.bin")):
                tf.add(bf, arcname=f"bins/{bf.name}")
            _add_dir_to_tar(tf, out_dir, "dicts")
            _add_dir_to_tar(tf, out_dir, "tools")
        print(f"Packed merged bundle archive: {tar_out} ({tar_out.stat().st_size} bytes)", flush=True)

    print(
        f"Merged bundle in {out_dir}: {built_ok}/{len(merged_cases)} built, {built_err} errors",
        flush=True,
    )


def summarize_build_reason(raw: str, max_len: int = 160) -> str:
    """Extract a concise single-line summary from CMake/compiler build output."""
    if not raw:
        return "build error"
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return "build error"

    for idx, ln in enumerate(lines):
        if ln.startswith("CMake Error"):
            for nxt in lines[idx + 1 :]:
                if nxt.startswith("Call Stack") or nxt.startswith("-- "):
                    break
                if nxt:
                    summary = " ".join(nxt.split())
                    return summary if len(summary) <= max_len else summary[: max_len - 3] + "..."
            break

    for ln in lines:
        low = ln.lower()
        if any(tok in low for tok in ("error:", "fatal error:", "undefined reference", "kconfig")):
            summary = " ".join(ln.split())
            return summary if len(summary) <= max_len else summary[: max_len - 3] + "..."

    for ln in reversed(lines):
        if not ln.startswith("Call Stack") and not ln.startswith("-- Configuring"):
            summary = " ".join(ln.split())
            return summary if len(summary) <= max_len else summary[: max_len - 3] + "..."

    summary = " ".join(lines[-1].split())
    return summary if len(summary) <= max_len else summary[: max_len - 3] + "..."


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a Radxa ROCK 5B+ ZVisor binary bundle for minilab hardware execution."
    )
    parser.add_argument("--zephyr-dir", type=Path, default=None)
    parser.add_argument("--module-dir", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--merge-bundles", nargs="+", type=Path, default=None)
    parser.add_argument("--suites", nargs="+", default=["smoke", "arch"])
    parser.add_argument("--cases", nargs="*", default=None)
    parser.add_argument("--shard", default="", help="Optional 1-based shard spec like 1/3")
    parser.add_argument("--max-cases", type=int, default=None)
    parser.add_argument("--board", default="rock_5b_plus/rk3588/smp")
    parser.add_argument("--python-exe", default=sys.executable)
    parser.add_argument("--tar-out", type=Path, default=None)
    parser.add_argument("--zephyr-sha", default="")
    parser.add_argument("--repo-sha", default="")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--keep-build", action="store_true")
    args = parser.parse_args()

    if args.merge_bundles:
        merge_bundles([p.resolve() for p in args.merge_bundles], args.out_dir.resolve(), args.tar_out)
        return
    if args.zephyr_dir is None or args.module_dir is None:
        parser.error("--zephyr-dir and --module-dir are required unless --merge-bundles is set")

    zephyr_dir = args.zephyr_dir.resolve()
    module_dir = args.module_dir.resolve()
    out_dir = args.out_dir.resolve()
    ws_dir = zephyr_dir.parent

    available_modules = discover_available_modules(ws_dir)
    case_filter = set(args.cases) if args.cases else None
    cases = load_cases(zephyr_dir, module_dir, args.suites, case_filter, available_modules, None)
    if args.shard:
        idx_s, total_s = args.shard.split("/", 1)
        shard_idx, shard_total = int(idx_s), int(total_s)
        if shard_idx < 1 or shard_idx > shard_total:
            parser.error(f"Invalid --shard value: {args.shard}")
        cases = [c for i, c in enumerate(cases) if (i % shard_total) == (shard_idx - 1)]
    if args.max_cases is not None:
        cases = cases[: args.max_cases]
    if not cases:
        print("ERROR: No matching cases selected for ROCK 5B+ build.", file=sys.stderr)
        sys.exit(2)

    bins_dir = out_dir / "bins"
    dicts_dir = out_dir / "dicts"
    work_dir = out_dir / "_build"
    bins_dir.mkdir(parents=True, exist_ok=True)
    dicts_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    copy_log_dict_tools(zephyr_dir, out_dir)

    manifest_cases: list[dict] = []
    built_ok = 0
    built_err = 0

    extra_mods = [module_dir]

    for idx, case in enumerate(cases, start=1):
        safe = sanitize_filename(case["name"])
        bdir = work_dir / safe
        print(
            f"[{idx}/{len(cases)}] Building {case['name']} ({case['suite']}, {case['profile']})...",
            flush=True,
        )
        ok, build_time, bin_path, dict_path, reason = build_case(
            case,
            zephyr_dir,
            args.board,
            bdir,
            args.python_exe,
            extra_mods,
        )
        bin_relpath = ""
        dict_relpath = ""
        bin_size_bytes = 0
        if ok and bin_path is not None:
            dst = bins_dir / f"{safe}.bin"
            shutil.copy2(bin_path, dst)
            bin_relpath = f"bins/{safe}.bin"
            bin_size_bytes = dst.stat().st_size
            if dict_path is not None and dict_path.is_file():
                ddst = dicts_dir / f"{safe}.json"
                shutil.copy2(dict_path, ddst)
                dict_relpath = f"dicts/{safe}.json"
            built_ok += 1
            print(f"  -> OK ({build_time:.2f}s, {bin_size_bytes} bytes)", flush=True)
        else:
            built_err += 1
            reason_summary = summarize_build_reason(reason)
            print(f"  -> ERROR ({build_time:.2f}s): {reason_summary}", flush=True)

        if not args.keep_build and bdir.exists():
            shutil.rmtree(bdir)

        manifest_cases.append(
            {
                "name": case["name"],
                "suite": case["suite"],
                "path": case["rel_app_path"],
                "profile": case["profile"],
                "guest_path": case["guest_path"],
                "extra_args": case["extra_args"],
                "harness": case["harness"],
                "harness_config": case["harness_config"],
                "timeout": case["timeout"],
                "testcases": case["testcases"],
                "bin_relpath": bin_relpath,
                "bin_size_bytes": bin_size_bytes,
                "dict_relpath": dict_relpath,
                "build_status": "built" if ok else "error",
                "build_time": f"{build_time:.2f}",
                "build_reason": "" if ok else reason_summary,
            }
        )

    if not args.keep_build and work_dir.exists():
        shutil.rmtree(work_dir)

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    manifest = {
        "schema_version": 1,
        "board": args.board,
        "zephyr_sha": args.zephyr_sha or git_rev_parse(zephyr_dir),
        "repo_sha": args.repo_sha or git_rev_parse(module_dir),
        "run_url": args.run_url,
        "built_at_utc": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "suites": args.suites,
        "summary": {
            "total": len(manifest_cases),
            "built": built_ok,
            "error": built_err,
        },
        "cases": manifest_cases,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if args.tar_out is not None:
        tar_out = args.tar_out.resolve()
        tar_out.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tar_out, "w:gz") as tf:
            tf.add(manifest_path, arcname="manifest.json")
            for bf in sorted(bins_dir.glob("*.bin")):
                tf.add(bf, arcname=f"bins/{bf.name}")
            _add_dir_to_tar(tf, out_dir, "dicts")
            _add_dir_to_tar(tf, out_dir, "tools")
        print(f"Packed bundle archive: {tar_out} ({tar_out.stat().st_size} bytes)", flush=True)

    print(
        f"Bundle complete in {out_dir}: {built_ok}/{len(manifest_cases)} built, {built_err} errors",
        flush=True,
    )


if __name__ == "__main__":
    main()
