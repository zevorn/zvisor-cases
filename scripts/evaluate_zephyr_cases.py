import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
import yaml


LOCAL_MODULES = {"cmsis_6", "hal_stm32", "lvgl", "picolibc"}

ZVISOR_PRESENT_COMPAT = {
    "arm,cortex-a53",
    "arm,psci-0.2",
    "arm,armv8-timer",
    "fixed-clock",
    "arm,gic-v3",
    "arm,gic",
    "arm,pl011",
    "mmio-sram",
}

ZVISOR_OVERLAY_COMPAT = {
    "qemu,ivshmem-flat",
    "arm,pl031",
    "zephyr,ram-disk",
    "zephyr,sim-flash",
    "zephyr,ipc-openamp-static-vrings",
    "zephyr,ipc-icmsg",
    "zephyr,ipc-icmsg-me",
}

ZVISOR_PRESENT_CHOSEN = {
    "zephyr,sram",
    "zephyr,console",
    "zephyr,shell-uart",
}

ZVISOR_PRESENT_NODELABELS = {
    "sram0",
    "uart0",
    "gic",
    "uartclk",
}

C2_COMPAT_HINTS = (
    "virtio,",
    "pci-host",
    "qemu,ramfb",
    "qemu,fw-cfg",
    "cfi-flash",
    "arm,gic-v3-its",
    "intel,e1000",
    "ns16550",
    "zephyr,flash-controller",
    "soc-nv-flash",
)

EXTERNAL_MODULE_KCONFIGS = {
    "CONFIG_MBEDTLS": "mbedtls",
    "CONFIG_PSA_CRYPTO": "mbedtls",
    "CONFIG_SECURE_STORAGE": "mbedtls",
    "CONFIG_ZCBOR": "zcbor",
    "CONFIG_FILE_SYSTEM_LITTLEFS": "littlefs",
    "CONFIG_FAT_FILESYSTEM_ELM": "fatfs",
    "CONFIG_TINYCRYPT": "tinycrypt",
    "CONFIG_LORAMAC": "loramac-node",
    "CONFIG_OPENTHREAD": "openthread",
    "CONFIG_OPENAMP": "open-amp",
    "CONFIG_LIBMETAL": "libmetal",
    "CONFIG_NANOPB": "nanopb",
    "CONFIG_MCUBOOT": "mcuboot",
    "CONFIG_BOOTUTIL": "mcuboot",
    "CONFIG_SEGGER_RTT": "segger",
    "CONFIG_TRUSTED_EXECUTION_NONSECURE": "trusted-firmware-m",
    "CONFIG_BUILD_WITH_TFM": "trusted-firmware-m",
    "CONFIG_TFM_": "trusted-firmware-m",
    "CONFIG_HOSTAP": "hostap",
}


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


def as_list(val) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [x.strip() for x in val.split() if x.strip()]
    if isinstance(val, list):
        return [str(x) for x in val]
    return [str(val)]


def collect_case_configs(zephyr_dir: Path, rel_path: str, spec: dict) -> str:
    case_dir = zephyr_dir / rel_path
    parts: list[str] = []

    prj_conf = case_dir / "prj.conf"
    if prj_conf.is_file():
        parts.append(read_text_safe(prj_conf))

    conf_file = spec.get("conf_file")
    if isinstance(conf_file, str):
        cf = case_dir / conf_file
        if cf.is_file():
            parts.append(read_text_safe(cf))

    for extra_cf in as_list(spec.get("extra_conf_files")):
        for item in extra_cf.split(";"):
            cf = case_dir / item.strip()
            if cf.is_file():
                parts.append(read_text_safe(cf))

    for ec in as_list(spec.get("extra_configs")):
        parts.append(ec)

    for ea in as_list(spec.get("extra_args")):
        parts.append(ea)
        m = re.search(r"(?:EXTRA_CONF_FILE|CONF_FILE|OVERLAY_CONFIG)=([^\s]+)", ea)
        if m:
            for item in m.group(1).strip('"').strip("'").split(";"):
                cf = case_dir / item.strip()
                if cf.is_file():
                    parts.append(read_text_safe(cf))

    return "\n".join(parts)


def get_top_group(rel_path: str) -> str:
    parts = Path(rel_path).parts
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0] if parts else "other"


def get_domain(rel_path: str) -> str:
    parts = Path(rel_path).parts
    if len(parts) >= 3 and parts[1] in (
        "subsys", "drivers", "arch", "lib", "kernel", "net", "benchmarks", "basic", "sensor",
    ):
        return f"{parts[0]}/{parts[1]}/{parts[2]}"
    return get_top_group(rel_path)


def has_cfg(blob: str, pattern: str) -> bool:
    return re.search(pattern, blob, re.MULTILINE) is not None


def check_filter_dt_requirements(flt: str) -> tuple[str | None, str]:
    if not flt:
        return None, ""

    # Negative checks like "not dt_alias_exists(...)" are ignored for missing-node checks
    # Positive dt_alias_exists("...")
    for m in re.finditer(r'(?<!not\s)dt_alias_exists\(["\']([^"\']+)["\']\)', flt):
        alias = m.group(1)
        if alias in ("rtc", "rtc0"):
            return "B5_sw_emul_backend", f"filter requires alias {alias} (PL031 passthrough)"
        return "D3_missing_hw_peripheral", f"filter requires DT alias '{alias}'"

    # Positive dt_chosen_enabled("...")
    for m in re.finditer(r'(?<!not\s)dt_chosen_enabled\(["\']([^"\']+)["\']\)', flt):
        ch = m.group(1)
        if ch in ZVISOR_PRESENT_CHOSEN:
            continue
        if ch in ("zephyr,flash", "zephyr,code-partition", "zephyr,display", "zephyr,touch", "zephyr,pcie-controller", "zephyr,entropy"):
            return "C2_needs_virtio_pcie_flash", f"filter requires chosen '{ch}'"
        return "D3_missing_hw_peripheral", f"filter requires DT chosen '{ch}'"

    # Positive dt_compat_enabled / dt_has_compat_status_okay
    for m in re.finditer(r'(?<!not\s)dt_(?:compat_enabled|has_compat_status_okay)\(["\']([^"\']+)["\']\)', flt):
        compat = m.group(1)
        if compat in ZVISOR_PRESENT_COMPAT:
            continue
        if compat in ZVISOR_OVERLAY_COMPAT:
            return "B5_sw_emul_backend", f"filter requires overlay compat '{compat}'"
        if any(compat.startswith(h) or h in compat for h in C2_COMPAT_HINTS):
            return "C2_needs_virtio_pcie_flash", f"filter requires compat '{compat}'"
        return "D3_missing_hw_peripheral", f"filter requires DT compat '{compat}'"

    # Positive dt_nodelabel_enabled / dt_nodelabel_exists
    for m in re.finditer(r'(?<!not\s)dt_nodelabel_(?:enabled|exists)\(["\']([^"\']+)["\']\)', flt):
        lbl = m.group(1)
        if lbl in ZVISOR_PRESENT_NODELABELS:
            continue
        if lbl in ("storage_partition", "slot0_partition", "flash0"):
            return "C2_needs_virtio_pcie_flash", f"filter requires flash nodelabel '{lbl}'"
        if lbl in ("emul_bus", "ramdisk0"):
            return "B5_sw_emul_backend", f"filter requires software nodelabel '{lbl}'"
        return "D3_missing_hw_peripheral", f"filter requires DT nodelabel '{lbl}'"

    # TF-M / TrustZone / Secure-only Kconfig filters
    if re.search(r"\b(CONFIG_BUILD_WITH_TFM|CONFIG_TFM_|CONFIG_TRUSTED_EXECUTION_)", flt):
        return "D1_non_arm64", "Requires TF-M / Cortex-M TrustZone"

    # Physical peripheral driver Kconfig filters
    if re.search(
        r"(?<!not\s)\b(CONFIG_ENTROPY_HAS_DRIVER|CONFIG_GPIO|CONFIG_I2C|CONFIG_SPI|CONFIG_PWM|CONFIG_ADC|CONFIG_DAC|CONFIG_WATCHDOG|CONFIG_CAN|CONFIG_USB_DEVICE|CONFIG_USB_HOST|CONFIG_BT|CONFIG_WIFI|CONFIG_DISPLAY|CONFIG_VIDEO|CONFIG_AUDIO|CONFIG_SENSOR|CONFIG_HWINFO|CONFIG_RESET|CONFIG_REGULATOR|CONFIG_LED|CONFIG_BBRAM|CONFIG_EEPROM|CONFIG_SDHC|CONFIG_MODEM)\b",
        flt,
    ):
        return "D3_missing_hw_peripheral", f"filter requires hardware driver: {flt[:80]}"

    if re.search(r"(?<!not\s)\b(CONFIG_FLASH_HAS_DRIVER_ENABLED|CONFIG_FLASH_MAP|CONFIG_PCIE|CONFIG_VIRTIO)\b", flt):
        return "C2_needs_virtio_pcie_flash", f"filter requires flash/pcie/virtio: {flt[:80]}"

    if re.search(r"(?<!not\s)\b(CONFIG_ARM64_SVE|CONFIG_ARM_PAC|CONFIG_ARM_BTI|CONFIG_ARM64_KERNEL_EL2)\b", flt):
        return "C3_needs_arm64_ext", f"filter requires unsupported ARM64 ext: {flt[:80]}"

    if re.search(r"(?<!not\s)\b(CONFIG_REBOOT|CONFIG_POWEROFF|CONFIG_PM_STATE)\b", flt):
        return "C1_needs_psci_reset_off", f"filter requires reboot/poweroff/pm: {flt[:80]}"

    return None, ""


def detect_missing_modules(spec: dict, cfg_blob: str, flt: str) -> list[str]:
    mods = set(as_list(spec.get("modules")))
    combined = cfg_blob + "\n" + flt
    for kcfg, mod in EXTERNAL_MODULE_KCONFIGS.items():
        if re.search(rf"{re.escape(kcfg)}[^\s]*=y", combined):
            mods.add(mod)
        elif re.search(rf"(?<!not\s)\b{re.escape(kcfg)}\b", flt):
            mods.add(mod)
    return sorted(m for m in mods if m not in LOCAL_MODULES)


def classify_case(
    rel_path: str,
    name: str,
    spec: dict,
    cfg_blob: str,
    a53_status: str,
    a53_reason: str,
    smp_status: str,
    smp_reason: str,
    zvm_status: str,
    zvm_reason: str,
) -> tuple[str, str]:
    flt = str(spec.get("filter") or "")
    combined = cfg_blob + "\n" + flt
    tags = set(as_list(spec.get("tags")))
    depends_on = set(as_list(spec.get("depends_on")))
    arch_allow = set(as_list(spec.get("arch_allow")))
    arch_exclude = set(as_list(spec.get("arch_exclude")))
    plat_allow = set(as_list(spec.get("platform_allow")))
    plat_type = set(as_list(spec.get("platform_type")))
    harness = str(spec.get("harness") or "")
    build_only = bool(spec.get("build_only", False))
    case_type = str(spec.get("type") or "").lower()
    min_ram = int(spec.get("min_ram") or 0)

    # D4: ZVisor / hypervisor Host-side or Xen/EL2-specific cases
    if (
        rel_path.startswith(("tests/subsys/zvisor", "samples/subsys/zvisor", "tests/arch/arm64/zvisor"))
        or has_cfg(combined, r"CONFIG_ZVISOR=y|CONFIG_ARM64_KERNEL_EL2=y|CONFIG_XEN=y")
    ):
        return "D4_host_or_hypervisor", "ZVisor/EL2/Xen host or hypervisor-internal test"

    # D5: Host unit tests, BabbleSim, Twister/CMake/Kconfig meta tests, build_only/build_all compile checks
    if (
        case_type == "unit"
        or build_only
        or rel_path.startswith((
            "tests/unit/",
            "tests/twister/",
            "tests/cmake/",
            "tests/kconfig/",
            "tests/bsim/",
            "tests/drivers/build_all/",
            "tests/misc/dtdoctor",
            "tests/misc/check_init_priorities",
            "tests/misc/kconfig",
            "tests/misc/print_format",
            "tests/misc/iterable_sections",
        ))
    ):
        # Exception: iterable_sections and print_format are real runnable ztest cases if not build_only!
        if rel_path.startswith(("tests/misc/print_format", "tests/misc/iterable_sections")) and not build_only:
            pass
        else:
            reason = "build_only compile test (not a runtime guest workload)" if build_only or "build_all" in rel_path else "Host unit test, BabbleSim, or build/meta test"
            return "D5_build_only_or_unit_meta", reason

    # D1: Non-ARM64 architecture or TF-M / TrustZone
    if "arm64" in arch_exclude:
        return "D1_non_arm64", "arch_exclude includes arm64"
    if arch_allow and "arm64" not in arch_allow:
        return "D1_non_arm64", f"arch_allow={sorted(arch_allow)}"
    if rel_path.startswith("tests/arch/") and not rel_path.startswith(("tests/arch/arm64", "tests/arch/common")):
        return "D1_non_arm64", "Non-ARM64 architecture test"
    if rel_path.startswith("samples/tfm_integration") or "trusted-firmware-m" in tags:
        return "D1_non_arm64", "TF-M / Cortex-M TrustZone integration"
    if plat_type and not (plat_type & {"mcu", "qemu"}):
        return "D1_non_arm64", f"platform_type={sorted(plat_type)}"

    # Check ARM64 extensions explicitly trapped/unsupported in ZVisor
    if (
        "pacbti" in rel_path
        or "sve" in rel_path
        or "semihost" in rel_path
        or "semihost" in name
        or rel_path == "tests/benchmarks/pmu"
        or has_cfg(combined, r"CONFIG_ARM64_SVE=y|CONFIG_ARM_PAC[^\s]*=y|CONFIG_ARM_BTI[^\s]*=y|CONFIG_SEMIHOST=y|CONFIG_GDBSTUB=y|CONFIG_PMU=y|CONFIG_COREDUMP=y")
    ):
        return "C3_needs_arm64_ext", "Requires SVE/PAC/BTI/Semihosting/GDB/PMU/Coredump"

    # Check if this is a self-contained software net test (loopback/dummy/net_test)
    is_sw_net = (
        rel_path.startswith(("tests/net/", "samples/net/"))
        and has_cfg(cfg_blob, r"CONFIG_NET_TEST=y|CONFIG_NET_LOOPBACK=y|CONFIG_NET_L2_DUMMY=y")
        and not has_cfg(cfg_blob, r"CONFIG_ETH_|CONFIG_NET_L2_WIFI_MGMT=y|CONFIG_NET_L2_IEEE802154=y|CONFIG_NET_L2_OPENTHREAD=y|CONFIG_MODEM=y|CONFIG_NET_L2_PPP=y|CONFIG_NET_SLIP=y")
        and not has_cfg(cfg_blob, r"CONFIG_TRACING_BACKEND_POSIX=y|CONFIG_NATIVE_UART_0_ON_STDINOUT=y")
    )

    # Check board/hardware-specific restrictions
    if rel_path.startswith(("tests/boards/", "samples/boards/", "samples/shields/", "tests/bluetooth/", "samples/bluetooth/", "tests/soc/")):
        return "D2_hw_or_board_specific", "Board/SoC/Shield/Bluetooth-controller specific"

    # Check platform_allow restrictions
    if plat_allow:
        has_a53_or_zvm = any(p.startswith(("qemu_cortex_a53", "zvisor_vm")) for p in plat_allow)
        if not has_a53_or_zvm:
            if is_sw_net and plat_allow <= {"native_sim", "native_sim/native/64", "native_posix", "native_posix/native/64", "qemu_x86", "qemu_x86_64"}:
                missing_mods = detect_missing_modules(spec, cfg_blob, flt)
                if missing_mods:
                    return "B6_needs_west_module", f"Software net test needing module(s): {', '.join(missing_mods)}"
                return "B5_sw_emul_backend", "Software net loopback/dummy test (expand platform_allow to zvisor_vm)"
            if has_cfg(cfg_blob, r"CONFIG_EMUL=y|CONFIG_DISK_DRIVER_RAM=y|CONFIG_FLASH_SIMULATOR=y") and plat_allow <= {"native_sim", "native_sim/native/64", "qemu_x86", "qemu_x86_64", "qemu_cortex_m3"}:
                return "B5_sw_emul_backend", "Software emul/ramdisk/sim-flash test (expand platform_allow)"
            return "D2_hw_or_board_specific", f"Restricted platform_allow={sorted(plat_allow)[:3]}"

    # Evaluate filter: DT/Kconfig requirements statically
    flt_tier, flt_reason = check_filter_dt_requirements(flt)
    if flt_tier is not None and not is_sw_net:
        return flt_tier, flt_reason

    a53_ok = a53_status == "None"
    smp_ok = smp_status == "None"
    zvm_ok = zvm_status == "None"

    # Catch pure-software net tests that Twister filtered only due to depends_on: netif or ignore_tags: net
    if is_sw_net and not (a53_ok or smp_ok or zvm_ok):
        missing_mods = detect_missing_modules(spec, cfg_blob, flt)
        if missing_mods:
            return "B6_needs_west_module", f"Software net test needing module(s): {', '.join(missing_mods)}"
        return "B5_sw_emul_backend", "Pure-software net test (CONFIG_NET_TEST/LOOPBACK/DUMMY)"

    # Handle cases filtered by Twister on all 3 platforms (a53, smp, zvisor_vm)
    a53_only_module_missing = (not a53_ok) and ("Missing modules" in a53_reason)
    if not (a53_ok or smp_ok or zvm_ok or a53_only_module_missing):
        # Check if ivshmem or pl031
        if "ivshmem" in rel_path or "CONFIG_IVSHMEM=y" in cfg_blob:
            if "pcie" in cfg_blob.lower() or "CONFIG_PCIE=y" in cfg_blob:
                return "C2_needs_virtio_pcie_flash", "Uses PCIe ivshmem (ZVisor provides qemu,ivshmem-flat)"
            return "B5_sw_emul_backend", "Uses ivshmem-flat (supported by ZVisor)"
        if "pl031" in rel_path or "arm,pl031" in combined:
            return "B5_sw_emul_backend", "Uses PL031 RTC (supported via ZVisor passthrough)"
        if any(k in (a53_reason + smp_reason) for k in ("virtio", "pcie", "flash", "display", "entropy")):
            return "C2_needs_virtio_pcie_flash", f"Requires VirtIO/PCIe/Flash/Display: {a53_reason}"
        return "D3_missing_hw_peripheral", f"Filtered on qemu_cortex_a53: {a53_reason}"

    # From here: runnable on qemu_cortex_a53 / smp / zvisor_vm (or missing optional module only)
    # Check C-tier ZVisor hypervisor gaps
    if (
        has_cfg(cfg_blob, r"CONFIG_VIRTIO[^\s]*=y|CONFIG_PCIE=y|CONFIG_MSI=y|CONFIG_GIC_V3_ITS=y|CONFIG_DISPLAY=y|CONFIG_INPUT=y|CONFIG_ENTROPY_VIRTIO=y|CONFIG_FLASH_CFI|CONFIG_DISK_DRIVER_VIRTIO|CONFIG_NVME=y|CONFIG_QEMU_FWCFG=y")
        or any(k in rel_path for k in ("virtio", "pcie", "gicv3_its", "qemu_fwcfg", "ramfb", "nvme"))
        or "nvme" in name
    ):
        return "C2_needs_virtio_pcie_flash", "Requires VirtIO, PCIe/MSI/ITS, NVMe, Display/Input, or fw-cfg"

    if has_cfg(cfg_blob, r"CONFIG_XIP=y") or rel_path == "tests/arch/common/xip":
        return "C2_needs_virtio_pcie_flash", "Requires XIP / physical Flash"

    if (
        has_cfg(cfg_blob, r"CONFIG_REBOOT=y|CONFIG_POWEROFF=y")
        or "reboot" in rel_path
        or "poweroff" in rel_path
    ):
        return "C1_needs_psci_reset_off", "Requires PSCI SYSTEM_RESET / SYSTEM_OFF"

    if has_cfg(cfg_blob, r"CONFIG_PM=y|CONFIG_PM_DEVICE=y") and not has_cfg(cfg_blob, r"CONFIG_PM_CPU_OPS=y"):
        return "C1_needs_psci_reset_off", "Requires system/device PM beyond PSCI CPU_SUSPEND standby"

    if has_cfg(cfg_blob, r"CONFIG_FLASH=y") and not has_cfg(cfg_blob, r"CONFIG_FLASH_SIMULATOR=y"):
        if "flash_simulator" not in rel_path and "sim_flash" not in cfg_blob:
            return "C2_needs_virtio_pcie_flash", "Requires Flash controller driver"

    if has_cfg(cfg_blob, r"CONFIG_ETH_|CONFIG_NET_DRIVERS=y") and not is_sw_net and not has_cfg(cfg_blob, r"CONFIG_NET_LOOPBACK=y|CONFIG_NET_L2_DUMMY=y|CONFIG_NET_TEST=y"):
        if "ivshmem" in rel_path:
            return "C2_needs_virtio_pcie_flash", "Uses PCIe ivshmem Ethernet"
        return "C2_needs_virtio_pcie_flash", "Requires Ethernet/NIC hardware driver"

    if has_cfg(cfg_blob, r"CONFIG_BT=y|CONFIG_USB_DEVICE_STACK|CONFIG_USB_HOST_STACK|CONFIG_WIFI=y|CONFIG_MODEM=y"):
        return "D3_missing_hw_peripheral", "Requires BT/USB/WiFi/Modem hardware"

    # Check missing optional west modules (e.g. mbedtls, zcbor, littlefs, fatfs, open-amp, nanopb)
    missing_mods = detect_missing_modules(spec, cfg_blob, flt)
    if missing_mods:
        if "trusted-firmware-m" in missing_mods:
            return "D1_non_arm64", "Requires TF-M (Cortex-M TrustZone)"
        return "B6_needs_west_module", f"Needs west module(s): {', '.join(missing_mods)}"

    # Check B-tier adaptations (doable today on ZVisor)
    needs_sw_backend = (
        is_sw_net
        or has_cfg(cfg_blob, r"CONFIG_NET_LOOPBACK=y|CONFIG_NET_TEST=y|CONFIG_NET_L2_DUMMY=y|CONFIG_DISK_DRIVER_RAM=y|CONFIG_FLASH_SIMULATOR=y|CONFIG_EMUL=y|CONFIG_IVSHMEM=y|CONFIG_FILE_SYSTEM=y")
        or rel_path.startswith(("tests/net/", "samples/net/", "tests/subsys/fs/", "samples/subsys/fs/"))
    )
    needs_userspace = (
        has_cfg(combined, r"CONFIG_USERSPACE=y|CONFIG_TEST_USERSPACE=y|CONFIG_DEMAND_PAGING=y|CONFIG_ARM_MMU=y|CONFIG_MMU=y|CONFIG_ARCH_HAS_USERSPACE")
        or "userspace" in tags
        or "mmu" in tags
        or "demand_paging" in rel_path
        or ".user" in name
    )
    needs_fpu = (
        has_cfg(combined, r"CONFIG_FPU=y|CONFIG_FPU_SHARING=y|CONFIG_FP_HARDABI=y")
        or "fpu" in tags
        or "fp_sharing" in rel_path
    )
    needs_smp = (
        (smp_ok and not a53_ok)
        or has_cfg(combined, r"CONFIG_SMP=y|CONFIG_MP_MAX_NUM_CPUS=[2-9]")
        or "smp" in tags
        or "ipi_metric" in rel_path
        or "_smp_" in name
    )
    needs_uart_irq_or_shell = (
        has_cfg(combined, r"CONFIG_UART_INTERRUPT_DRIVEN=y|CONFIG_SHELL=y|CONFIG_CONSOLE_GETCHAR=y|CONFIG_UART_ASYNC_API=y")
        or harness in ("pytest", "shell")
    )
    needs_ram_bump = min_ram > 2048

    if needs_sw_backend:
        return "B5_sw_emul_backend", "Software loopback/ramdisk/sim-flash/emul/ivshmem backend"
    if needs_userspace:
        return "B2_guest_mmu_userspace", "Requires Stage-1 MMU / Userspace / Demand Paging in Guest EL1"
    if needs_fpu:
        return "B3_guest_fpu", "Requires CONFIG_FPU=y in Guest (ZVisor lazy FP switch)"
    if needs_uart_irq_or_shell:
        return "B4_uart_irq_shell_pytest", "Requires PL011 IRQ-driven UART, Shell, or pytest harness"
    if needs_smp or needs_ram_bump:
        reasons = []
        if needs_smp:
            reasons.append("SMP multi-vCPU overlay")
        if needs_ram_bump:
            reasons.append(f"RAM>{min_ram}KB overlay")
        return "B1_smp_or_ram_overlay", " + ".join(reasons)

    if zvm_ok:
        return "A1_direct_zvisor_vm", "Directly compatible with zvisor_vm (wrap via sysbuild)"
    if a53_ok:
        return "A2_direct_from_a53", f"Directly compatible via qemu_cortex_a53 baseline ({zvm_reason})"
    if smp_ok:
        return "B1_smp_or_ram_overlay", "Passes qemu_cortex_a53/smp; needs 2-vCPU overlay"

    return "D3_missing_hw_peripheral", f"Unclassified fallback (a53={a53_reason}, zvm={zvm_reason})"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zephyr-dir", type=Path, required=True)
    parser.add_argument("--testplan", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()

    plan = json.loads(args.testplan.read_text(encoding="utf-8"))
    by_case: dict[tuple[str, str], dict[str, tuple[str, str]]] = defaultdict(dict)

    for entry in plan.get("testsuites", []):
        key = (entry["path"], entry["name"])
        plat = entry["platform"]
        status = str(entry.get("status"))
        reason = str(entry.get("reason") or "")
        prev = by_case[key].get(plat)
        if prev is None or (prev[0] == "filtered" and status != "filtered"):
            by_case[key][plat] = (status, reason)

    yaml_cache: dict[str, dict] = {}
    results = []
    tier_counts: Counter = Counter()
    tier_by_top: dict[str, Counter] = defaultdict(Counter)
    tier_by_domain: dict[str, Counter] = defaultdict(Counter)

    for (rel_path, name), plats in sorted(by_case.items()):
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

        cfg_blob = collect_case_configs(args.zephyr_dir, rel_path, spec)
        a53_status, a53_reason = plats.get("qemu_cortex_a53/qemu_cortex_a53", ("missing", ""))
        smp_status, smp_reason = plats.get("qemu_cortex_a53/qemu_cortex_a53/smp", ("missing", ""))
        zvm_status, zvm_reason = plats.get("zvisor_vm/zvisor_arm64", ("missing", ""))

        tier, reason = classify_case(
            rel_path, name, spec, cfg_blob,
            a53_status, a53_reason,
            smp_status, smp_reason,
            zvm_status, zvm_reason,
        )

        top = get_top_group(rel_path)
        domain = get_domain(rel_path)
        rec = {
            "path": rel_path,
            "name": name,
            "top": top,
            "domain": domain,
            "tier": tier,
            "reason": reason,
            "a53_ok": a53_status == "None",
            "smp_ok": smp_status == "None",
            "zvm_ok": zvm_status == "None",
            "harness": str(spec.get("harness") or "ztest"),
            "tags": sorted(as_list(spec.get("tags"))),
            "modules": sorted(as_list(spec.get("modules"))),
        }
        results.append(rec)
        tier_counts[tier] += 1
        tier_by_top[top][tier] += 1
        tier_by_domain[domain][tier] += 1

    summary = {
        "total_cases": len(results),
        "total_unique_dirs": len({r["path"] for r in results}),
        "tier_counts": dict(sorted(tier_counts.items())),
        "a53_ok_count": sum(1 for r in results if r["a53_ok"]),
        "smp_ok_count": sum(1 for r in results if r["smp_ok"]),
        "zvm_ok_count": sum(1 for r in results if r["zvm_ok"]),
        "tier_by_top": {k: dict(v) for k, v in sorted(tier_by_top.items())},
        "tier_by_domain": {k: dict(v) for k, v in sorted(tier_by_domain.items())},
        "cases": results,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"Total unique cases (tests + samples): {summary['total_cases']} across {summary['total_unique_dirs']} directories")
    print(f"Twister static pass: qemu_cortex_a53={summary['a53_ok_count']}, smp={summary['smp_ok_count']}, zvisor_vm={summary['zvm_ok_count']}")
    print("\n=== Tier Breakdown ===")
    for tier, cnt in sorted(tier_counts.items()):
        print(f"  {tier:30s}: {cnt:5d}")

    a_total = tier_counts["A1_direct_zvisor_vm"] + tier_counts["A2_direct_from_a53"]
    b_total = sum(v for k, v in tier_counts.items() if k.startswith("B"))
    c_total = sum(v for k, v in tier_counts.items() if k.startswith("C"))
    d_total = sum(v for k, v in tier_counts.items() if k.startswith("D"))
    print(f"\nTotals: A={a_total}, B={b_total} (A+B={a_total + b_total}), C={c_total}, D={d_total}")

    print("\n=== Top Groups (Adaptable A + B + C) ===")
    rows = []
    for top, counts in tier_by_top.items():
        a_cnt = counts.get("A1_direct_zvisor_vm", 0) + counts.get("A2_direct_from_a53", 0)
        b_cnt = sum(v for k, v in counts.items() if k.startswith("B"))
        c_cnt = sum(v for k, v in counts.items() if k.startswith("C"))
        d_cnt = sum(v for k, v in counts.items() if k.startswith("D"))
        rows.append((a_cnt + b_cnt, top, a_cnt, b_cnt, c_cnt, d_cnt))
    for _, top, a_cnt, b_cnt, c_cnt, d_cnt in sorted(rows, reverse=True):
        if a_cnt + b_cnt + c_cnt > 0:
            print(f"  {top:32s}: A={a_cnt:4d}  B={b_cnt:4d}  C={c_cnt:4d}  D={d_cnt:4d}")

    if args.details:
        print("\n=== Detailed Domains (A+B >= 5 or C >= 3) ===")
        dom_rows = []
        for dom, cnt in tier_by_domain.items():
            a = cnt.get("A1_direct_zvisor_vm", 0) + cnt.get("A2_direct_from_a53", 0)
            b = sum(v for k, v in cnt.items() if k.startswith("B"))
            c_ = sum(v for k, v in cnt.items() if k.startswith("C"))
            if a + b >= 5 or c_ >= 3:
                detail = {k[:2]: v for k, v in sorted(cnt.items()) if k[0] in ("A", "B", "C")}
                dom_rows.append((a + b, dom, a, b, c_, detail))
        for _, dom, a, b, c_, detail in sorted(dom_rows, reverse=True):
            print(f"  {dom:44s} A={a:3d} B={b:3d} C={c_:2d}  {detail}")

        print("\n=== C-Tier Blockers Sample ===")
        for tier in ("C1_needs_psci_reset_off", "C2_needs_virtio_pcie_flash", "C3_needs_arm64_ext"):
            sub = [r for r in results if r["tier"] == tier]
            print(f"\n-- {tier} ({len(sub)}) --")
            for r in sub[:25]:
                print(f"  {r['path']} :: {r['name']} [{r['reason']}]")

        print("\n=== B6 Missing West Modules ===")
        b6_mods: Counter = Counter()
        for r in results:
            if r["tier"] == "B6_needs_west_module":
                for m in r["reason"].split(": ")[-1].split(", "):
                    b6_mods[m] += 1
        for mod, cnt in b6_mods.most_common():
            print(f"  {mod:24s}: {cnt}")

        print("\n=== tests/drivers Tier A ===")
        for r in results:
            if r["top"] == "tests/drivers" and r["tier"].startswith("A"):
                print(f"  {r['path']} :: {r['name']}")

        print("\n=== tests/arch Tier A & B ===")
        for r in results:
            if r["top"] == "tests/arch" and r["tier"][0] in ("A", "B"):
                print(f"  {r['tier']:24s} {r['path']} :: {r['name']}")

        print("\n=== tests/benchmarks Tier A & B ===")
        for r in results:
            if r["top"] == "tests/benchmarks" and r["tier"][0] in ("A", "B"):
                print(f"  {r['tier']:24s} {r['path']} :: {r['name']}")


if __name__ == "__main__":
    main()
