import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
import yaml


SUITE_MAP = {
    "tests/kernel": "kernel",
    "tests/arch": "arch",
    "tests/benchmarks": "benchmarks",
    "tests/lib": "lib",
    "tests/subsys": "subsys",
    "tests/net": "net",
    "tests/drivers": "drivers",
    "tests/ztest": "ztest",
    "tests/misc": "ztest",
    "tests/integration": "ztest",
    "tests/crypto": "ztest",
    "tests/application_development": "ztest",
}


def as_list(val) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [x.strip() for x in val.split() if x.strip()]
    if isinstance(val, list):
        return [str(x) for x in val]
    return [str(val)]


def parse_yaml_safe(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            data = yaml.safe_load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def read_text_safe(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def merge_dict(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, list) and isinstance(out.get(k), list):
            out[k] = list(out[k]) + list(v)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            merged = dict(out[k])
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    return out


def suite_for_top(top: str) -> str:
    if top.startswith("samples/"):
        return "samples"
    return SUITE_MAP.get(top, "ztest")


def filter_arch_extra_config(cfg: str) -> str | None:
    cfg = cfg.strip()
    if not cfg:
        return None
    if cfg.startswith("arch:"):
        parts = cfg.split(":", 2)
        if len(parts) == 3 and parts[1] == "arm64":
            return parts[2]
        return None
    if cfg.startswith("platform:"):
        parts = cfg.split(":", 2)
        if len(parts) == 3 and parts[1].startswith(("qemu_cortex_a53", "zvisor_vm")):
            return parts[2]
        return None
    return cfg


def extract_guest_args(zephyr_dir: Path, rel_path: str, spec: dict) -> dict:
    guest_dir = zephyr_dir / rel_path
    conf_file = spec.get("conf_file") if isinstance(spec.get("conf_file"), str) else None
    extra_confs: list[str] = []
    extra_overlays: list[str] = []
    extra_configs: list[str] = []
    file_suffix: str | None = None

    for cf in as_list(spec.get("extra_conf_files")):
        for item in cf.split(";"):
            item = item.strip()
            if item and (guest_dir / item).is_file():
                extra_confs.append(item)

    for ec in as_list(spec.get("extra_configs")):
        cleaned = filter_arch_extra_config(ec)
        if cleaned:
            extra_configs.append(cleaned)

    for ea in as_list(spec.get("extra_args")):
        cleaned = filter_arch_extra_config(ea)
        if not cleaned:
            continue
        if cleaned.startswith("EXTRA_CONF_FILE=") or cleaned.startswith("OVERLAY_CONFIG="):
            val = cleaned.split("=", 1)[1].strip('"').strip("'")
            for item in val.split(";"):
                item = item.strip()
                if item and (guest_dir / item).is_file():
                    extra_confs.append(item)
        elif cleaned.startswith("CONF_FILE="):
            val = cleaned.split("=", 1)[1].strip('"').strip("'")
            if (guest_dir / val).is_file():
                conf_file = val
        elif cleaned.startswith("FILE_SUFFIX="):
            file_suffix = cleaned.split("=", 1)[1].strip('"').strip("'")
        elif cleaned.startswith(("DTC_OVERLAY_FILE=", "EXTRA_DTC_OVERLAY_FILE=")):
            val = cleaned.split("=", 1)[1].strip('"').strip("'")
            for item in val.split(";"):
                item = item.strip()
                if item and (guest_dir / item).is_file() and not item.startswith("boards/"):
                    extra_overlays.append(item)
        elif cleaned.startswith("CONFIG_"):
            extra_configs.append(cleaned)

    # Deduplicate preserving order
    extra_confs = list(dict.fromkeys(extra_confs))
    extra_overlays = list(dict.fromkeys(extra_overlays))
    extra_configs = list(dict.fromkeys(extra_configs))

    return {
        "conf_file": conf_file,
        "extra_confs": extra_confs,
        "extra_overlays": extra_overlays,
        "extra_configs": extra_configs,
        "file_suffix": file_suffix,
    }


def collect_effective_cfg_blob(zephyr_dir: Path, rel_path: str, guest_args: dict, spec: dict) -> str:
    guest_dir = zephyr_dir / rel_path
    chunks: list[str] = []
    base_conf = guest_args["conf_file"] or "prj.conf"
    if (guest_dir / base_conf).is_file():
        chunks.append(read_text_safe(guest_dir / base_conf))
    for cf in guest_args["extra_confs"]:
        chunks.append(read_text_safe(guest_dir / cf))
    chunks.extend(guest_args["extra_configs"])
    if isinstance(spec.get("filter"), str):
        chunks.append(spec["filter"])
    return "\n".join(chunks)


def choose_profile(rec: dict, spec: dict, cfg_blob: str) -> tuple[str, str]:
    tags = set(rec.get("tags", []))
    tier = rec["tier"]
    name = rec["name"]

    # Determine CPU count requirement
    wants_4vcpu = (
        re.search(r"CONFIG_MP_MAX_NUM_CPUS\s*=\s*[34]", cfg_blob) is not None
        or re.search(r"CONFIG_MP_MAX_NUM_CPUS\s*>\s*2", cfg_blob) is not None
        or re.search(r"CONFIG_MP_MAX_NUM_CPUS\s*>=\s*[34]", cfg_blob) is not None
    )
    wants_smp = (
        wants_4vcpu
        or (rec["smp_ok"] and not rec["a53_ok"])
        or re.search(r"CONFIG_SMP=y|CONFIG_MP_MAX_NUM_CPUS=[2-9]", cfg_blob) is not None
        or "smp" in tags
        or "ipi_metric" in rec["path"]
        or "_smp_" in name
    )

    wants_userspace = (
        re.search(r"CONFIG_USERSPACE=y|CONFIG_TEST_USERSPACE=y|CONFIG_ARCH_HAS_USERSPACE", cfg_blob) is not None
        or "userspace" in tags
        or ".user" in name
    )
    wants_mmu = (
        wants_userspace
        or re.search(r"CONFIG_ARM_MMU=y|CONFIG_MMU=y|CONFIG_DEMAND_PAGING=y", cfg_blob) is not None
        or "mmu" in tags
    )
    wants_fpu = (
        re.search(r"CONFIG_FPU=y|CONFIG_FPU_SHARING=y|CONFIG_FP_HARDABI=y", cfg_blob) is not None
        or "fpu" in tags
        or "fp_sharing" in rec["path"]
    )
    wants_uart_irq = (
        re.search(r"CONFIG_UART_INTERRUPT_DRIVEN=y|CONFIG_SHELL=y", cfg_blob) is not None
        or rec["harness"] in ("shell", "pytest")
    )

    if wants_4vcpu:
        return "4vcpu_smp", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
    if wants_smp:
        if wants_userspace:
            return "2vcpu_smp_userspace", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
        if wants_fpu:
            return "2vcpu_smp_fpu", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
        return "2vcpu_smp", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"

    if wants_userspace:
        return "1vcpu_userspace", "qemu_cortex_a53/qemu_cortex_a53/el2"
    if wants_mmu:
        return "1vcpu_mmu", "qemu_cortex_a53/qemu_cortex_a53/el2"
    if wants_fpu:
        return "1vcpu_fpu", "qemu_cortex_a53/qemu_cortex_a53/el2"
    if wants_uart_irq or tier == "B4_uart_irq_shell_pytest":
        return "1vcpu_uart_irq", "qemu_cortex_a53/qemu_cortex_a53/el2"

    return "1vcpu_16m", "qemu_cortex_a53/qemu_cortex_a53/el2"


def sanitize_test_id(name: str, used: set[str]) -> str:
    base = f"zvisor.{name}"
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", base)
    candidate = base
    idx = 2
    while candidate in used:
        candidate = f"{base}_{idx}"
        idx += 1
    used.add(candidate)
    return candidate


def write_suite_boilerplate(suite_dir: Path, suite_name: str, host_prj_conf: str) -> None:
    suite_dir.mkdir(parents=True, exist_ok=True)
    boards_dir = suite_dir / "boards"
    boards_dir.mkdir(exist_ok=True)

    (suite_dir / "CMakeLists.txt").write_text(
        "# SPDX-License-Identifier: Apache-2.0\n\n"
        "cmake_minimum_required(VERSION 3.20.0)\n"
        "find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})\n"
        f"project(zvisor_suite_{suite_name})\n\n"
        "include(${ZEPHYR_BASE}/cmake/modules/zvisor.cmake)\n"
        "zvisor_bind_sysbuild_guests(TARGET app)\n\n"
        "target_sources(app PRIVATE ${ZEPHYR_ZVISOR_CASES_MODULE_DIR}/host/src/main.c)\n",
        encoding="utf-8",
    )
    (suite_dir / "sysbuild.cmake").write_text(
        "# SPDX-License-Identifier: Apache-2.0\n\n"
        "include(${CMAKE_CURRENT_LIST_DIR}/../../cmake/zvisor_case_sysbuild.cmake)\n"
        "zvisor_case_sysbuild_main()\n",
        encoding="utf-8",
    )
    (suite_dir / "prj.conf").write_text(host_prj_conf, encoding="utf-8")
    (boards_dir / "qemu_cortex_a53_qemu_cortex_a53_el2.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_1vcpu_16m_uart.dtsi>\n",
        encoding="utf-8",
    )
    (boards_dir / "qemu_cortex_a53_qemu_cortex_a53_smp_el2.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_2vcpu_uart.dtsi>\n",
        encoding="utf-8",
    )
    (boards_dir / "qemu_cortex_a53_qemu_cortex_a53_smp_el2.conf").write_text(
        "# SPDX-License-Identifier: Apache-2.0\n"
        "CONFIG_MP_MAX_NUM_CPUS=3\n",
        encoding="utf-8",
    )
    (boards_dir / "host_4vcpu.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_4vcpu_uart.dtsi>\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zephyr-dir", type=Path, required=True)
    parser.add_argument("--summary-json", type=Path, required=True)
    parser.add_argument("--module-dir", type=Path, required=True)
    args = parser.parse_args()

    summary = json.loads(args.summary_json.read_text(encoding="utf-8"))
    cases = [c for c in summary["cases"] if c["tier"][0] in ("A", "B")]
    host_prj_conf = (args.module_dir / "host" / "prj.conf").read_text(encoding="utf-8")

    yaml_cache: dict[str, dict] = {}
    suites_data: dict[str, dict[str, dict]] = defaultdict(dict)
    used_ids: dict[str, set[str]] = defaultdict(set)
    stats = Counter()
    profile_stats = Counter()

    for rec in cases:
        rel_path = rec["path"]
        name = rec["name"]
        if rel_path not in yaml_cache:
            case_dir = args.zephyr_dir / rel_path
            doc = {}
            for yname in ("tests.yaml", "testcase.yaml", "sample.yaml"):
                yfile = case_dir / yname
                if yfile.is_file():
                    doc = parse_yaml_safe(yfile)
                    break
            yaml_cache[rel_path] = doc

        doc = yaml_cache[rel_path]
        common = doc.get("common") if isinstance(doc.get("common"), dict) else {}
        tests_map = doc.get("tests") if isinstance(doc.get("tests"), dict) else {}
        case_spec = tests_map.get(name) if isinstance(tests_map.get(name), dict) else {}
        spec = merge_dict(common, case_spec)

        # Skip non-zephyr toolchain-only variants (armclang, arcmwdt, newlib-only)
        tc_allow = set(as_list(spec.get("toolchain_allow")))
        tc_exclude = set(as_list(spec.get("toolchain_exclude")))
        if tc_allow and not (tc_allow & {"zephyr", "zephyr/gnu", "cross-compile"}):
            stats["skipped_toolchain"] += 1
            continue
        if "zephyr/gnu" in tc_exclude or "zephyr" in tc_exclude:
            stats["skipped_toolchain"] += 1
            continue

        # Skip cases whose upstream directory has no CMakeLists.txt or multi-DUT required_applications
        if not (args.zephyr_dir / rel_path / "CMakeLists.txt").is_file():
            stats["skipped_no_cmake"] += 1
            continue
        if spec.get("required_applications"):
            stats["skipped_multidut"] += 1
            continue

        guest_args = extract_guest_args(args.zephyr_dir, rel_path, spec)
        cfg_blob = collect_effective_cfg_blob(args.zephyr_dir, rel_path, guest_args, spec)
        profile, host_platform = choose_profile(rec, spec, cfg_blob)

        # Keep CONFIG_MP_MAX_NUM_CPUS consistent with the VM vCPU count
        expected_vcpus = 4 if profile == "4vcpu_smp" else (2 if profile.startswith("2vcpu_") else 1)
        guest_extra_cfgs = list(guest_args["extra_configs"])
        # Remove conflicting MP_MAX_NUM_CPUS overrides when single-vCPU
        if expected_vcpus == 1:
            guest_extra_cfgs = [
                c for c in guest_extra_cfgs
                if not re.match(r"CONFIG_MP_MAX_NUM_CPUS\s*=", c) and c != "CONFIG_SMP=y"
            ]
        elif expected_vcpus == 2:
            if not any(re.match(r"CONFIG_MP_MAX_NUM_CPUS\s*=", c) for c in guest_extra_cfgs):
                guest_extra_cfgs.append("CONFIG_MP_MAX_NUM_CPUS=2")
        elif expected_vcpus == 4:
            guest_extra_cfgs = [
                c for c in guest_extra_cfgs if not re.match(r"CONFIG_MP_MAX_NUM_CPUS\s*=", c)
            ]
            guest_extra_cfgs.append("CONFIG_MP_MAX_NUM_CPUS=4")

        extra_args = [
            f"ZVISOR_GUEST_PATH={rel_path}",
            f"ZVISOR_GUEST_PROFILE={profile}",
        ]
        if guest_args["conf_file"]:
            extra_args.append(f"ZVISOR_GUEST_CONF_FILE={guest_args['conf_file']}")
        if guest_args["extra_confs"]:
            extra_args.append(f"ZVISOR_GUEST_EXTRA_CONF_FILES={'|'.join(guest_args['extra_confs'])}")
        if guest_args["extra_overlays"]:
            extra_args.append(f"ZVISOR_GUEST_EXTRA_OVERLAYS={'|'.join(guest_args['extra_overlays'])}")
        if guest_extra_cfgs:
            extra_args.append(f"ZVISOR_GUEST_EXTRA_CONFIGS={'|'.join(guest_extra_cfgs)}")
        if guest_args["file_suffix"]:
            extra_args.append(f"ZVISOR_GUEST_FILE_SUFFIX={guest_args['file_suffix']}")

        entry: dict = {
            "sysbuild": True,
            "platform_allow": [host_platform],
            "integration_platforms": [host_platform],
            "extra_args": extra_args,
        }

        if profile == "4vcpu_smp":
            entry["extra_configs"] = ["CONFIG_MP_MAX_NUM_CPUS=5"]
            entry["extra_args"].append("DTC_OVERLAY_FILE=boards/host_4vcpu.overlay")

        tier_code = rec["tier"].split("_", 1)[0].lower()
        tier_major = "tier-a" if tier_code.startswith("a") else "tier-b"
        raw_tags = set(rec.get("tags", []))
        if "net" in raw_tags:
            raw_tags.discard("net")
            raw_tags.add("net-sw")
        raw_tags.discard("bluetooth")
        tags = sorted(raw_tags | {"zvisor", "arm64", "qemu", tier_major, f"tier-{tier_code}"})
        entry["tags"] = tags

        # Propagate upstream harness & harness_config
        harness = spec.get("harness")
        if harness:
            entry["harness"] = harness
            hc = spec.get("harness_config")
            if isinstance(hc, dict):
                hc_copy = dict(hc)
                if harness == "pytest":
                    raw_roots = hc_copy.get("pytest_root", ["pytest"])
                    if isinstance(raw_roots, str):
                        raw_roots = [raw_roots]
                    resolved_roots = []
                    for rr in raw_roots:
                        # Relative from suites/<suite>/ to zephyr/<rel_path>/<rr>
                        resolved_roots.append(f"../../../zephyr/{rel_path}/{rr}")
                    hc_copy["pytest_root"] = resolved_roots
                entry["harness_config"] = hc_copy

        if spec.get("ignore_faults"):
            entry["ignore_faults"] = True
        if spec.get("slow"):
            entry["slow"] = True
        if spec.get("timeout"):
            entry["timeout"] = int(spec["timeout"])

        # Preserve required modules (so B6 cases auto-skip until fetched)
        req_mods = set(as_list(spec.get("modules")))
        if rec["tier"] == "B6_needs_west_module" and ": " in rec["reason"]:
            for m in rec["reason"].split(": ", 1)[1].split(", "):
                if m:
                    req_mods.add(m.strip())
        if req_mods:
            entry["modules"] = sorted(req_mods)

        suite_name = suite_for_top(rec["top"])
        tid = sanitize_test_id(name, used_ids[suite_name])
        suites_data[suite_name][tid] = entry
        stats[f"suite:{suite_name}"] += 1
        stats["generated"] += 1
        profile_stats[profile] += 1

    suites_root = args.module_dir / "suites"
    for suite_name, tests_dict in sorted(suites_data.items()):
        suite_dir = suites_root / suite_name
        write_suite_boilerplate(suite_dir, suite_name, host_prj_conf)
        doc_out = {
            "tests": tests_dict,
        }
        yaml_text = (
            "# SPDX-License-Identifier: Apache-2.0\n"
            "# Auto-generated by scripts/generate_suites.py from upstream Zephyr Tier A + B cases.\n\n"
            + yaml.safe_dump(doc_out, sort_keys=False, width=120)
        )
        (suite_dir / "tests.yaml").write_text(yaml_text, encoding="utf-8")

    print(f"Generated {stats['generated']} cases across {len(suites_data)} suites "
          f"(skipped toolchain={stats['skipped_toolchain']}, no_cmake={stats['skipped_no_cmake']})")
    print("\n=== Per Suite ===")
    for k, v in sorted(stats.items()):
        if k.startswith("suite:"):
            print(f"  {k[6:]:16s}: {v:4d}")
    print("\n=== Per Profile ===")
    for k, v in profile_stats.most_common():
        print(f"  {k:22s}: {v:4d}")


if __name__ == "__main__":
    main()
