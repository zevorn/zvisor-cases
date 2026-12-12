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

# Inapplicable upstream paths: board/emul/native_sim peripherals, unsupported
# hardware mechanisms, and native_sim simulated-clock-only network tests.
EXCLUDED_PATH_PREFIXES = (
    "tests/drivers/adc/ads1x1x",
    "tests/drivers/audio/wm8960",
    "tests/drivers/bbram/",
    "tests/drivers/entropy/api",
    "tests/drivers/espi",
    "tests/drivers/fuel_gauge/",
    "tests/drivers/gpio/gpio_ite_it8300",
    "tests/drivers/i2c/i2c_emul",
    "tests/drivers/rtc/",
    "tests/drivers/sdhc/",
    "tests/drivers/sensor/",
    "tests/drivers/syscon",
    "tests/drivers/firmware/scmi",
    "tests/drivers/modem/cellular_on_demand_connect",
    "tests/drivers/modem/cellular_state_machine",
    "tests/drivers/uart/uart_emul",
    "tests/subsys/emul",
    "tests/subsys/rtio/rtio_i2c",
    "tests/subsys/sensing",
    "tests/subsys/cpu_freq/cpu_freq_soc",
    "tests/subsys/cpu_freq/policies/on_demand",
    "tests/subsys/mgmt/mcumgr/transport_uart_async",
    "tests/lib/shared_multi_heap",
    "tests/arch/common/irq_multilevel",
    "tests/arch/common/irq_pending",
    "tests/net/dhcpv4/client",
    "tests/net/lib/wireguard",
    "tests/net/pmtu",
    "tests/net/lib/sntp_server",
    "tests/net/ptp/port_events",
    "tests/net/ptp/clock_decision",
    "tests/net/ptp/foreign_master",
    "tests/net/ptp/msg_post_recv",
    "samples/sensor/",
    "samples/subsys/rtio/sensor_batch_processing",
    "samples/subsys/cpu_freq/",
    "samples/subsys/ipc/ipc_service/static_vrings",
    "samples/drivers/uart/async_api",
    "samples/subsys/bindesc/",
    "samples/subsys/logging/rtt",
    "samples/net/dhcpv4_client",
    "tests/bsim/",
)

# Pure software paths kept under an otherwise excluded parent prefix.
ALLOWED_PATH_OVERRIDES = (
    "tests/drivers/sensor/generic",
)

# Specific test variants excluded due to toolchain, ASAN, RTT, multi-DUT,
# or upstream board-whitelist constraints.
EXCLUDED_CASE_NAMES = {
    "sample.shell.shell_module.minimal_rtt",
    "sample.logging.rtt",
    "sample.logging.basic.dictionary.uart_async_frontend",
    "sample.bindesc",
    "sample.net.dhcpv4_client.qemu",
    "cpp.libcxx.libcxx.picolibc",
    "net.rtp.srtp.asan",
    "net.socket.websocket.asan",
    "net.lwm2m.block_transfer.custom_section",
    "net.http.server.static.fs",
    "net.http.server.static.fs.min_response_size",
    "net.coap.oscore_master_salt_zero_storage",
    "arch.interrupt.multilevel",
    "arch.interrupt.multilevel_l3",
    "multidut.basic",
    "multidut.other_application",
    "testing.ztest.error_hook",
    "llext.writable_mpu",
    "llext.writable_mpu.pmp_granularity_128",
    "portability.posix.c_lib_ext.picolibc",
}

# Hardware-sensitive timing, timer jitter, native WFI idle-wake, IPI wake, and
# spinlock fairness cases that are unreliable under QEMU TCG emulation; keep
# enabled on real ROCK 5B+ hardware.
QEMU_EXCLUDED_CASE_NAMES = {
    "arch.common.timing",
    "arch.common.timing.smp",
    "kernel.context",
    "kernel.context.minimallibc",
    "kernel.ipi_optimize.smp_idle",
    "kernel.ipi_optimize.smp_idle_metairq",
    "kernel.multiprocessing.spinlock_fairness",
    "kernel.timer.timer",
}

NET_SOCKETS_SERVICE_SELECTORS = (
    "CONFIG_NET_SOCKETS_SERVICE=y",
    "CONFIG_DNS_RESOLVER=y",
    "CONFIG_MDNS_RESPONDER=y",
    "CONFIG_LLMNR_RESPONDER=y",
    "CONFIG_HTTP_SERVER=y",
    "CONFIG_HTTP_CLIENT=y",
    "CONFIG_NET_DHCPV4_SERVER=y",
    "CONFIG_SNTP_SERVER=y",
    "CONFIG_NET_ZPERF_SERVER=y",
    "CONFIG_RTP=y",
    "CONFIG_QUIC=y",
    "CONFIG_NET_SOCKETS_QUIC=y",
)


def is_excluded_case(rel_path: str, name: str) -> bool:
    if name in EXCLUDED_CASE_NAMES:
        return True
    if any(rel_path == ok or rel_path.startswith(ok.rstrip("/") + "/") for ok in ALLOWED_PATH_OVERRIDES):
        return False
    return any(
        rel_path == pref or rel_path.startswith(pref.rstrip("/") + "/")
        for pref in EXCLUDED_PATH_PREFIXES
    )


def _set_cfg_override(extra_cfgs: list[str], sym: str, val: str) -> None:
    prefix = f"{sym}="
    extra_cfgs[:] = [c for c in extra_cfgs if not c.startswith(prefix)]
    extra_cfgs.append(f"{sym}={val}")


def _max_int_in_blob(cfg_blob: str, sym: str) -> int | None:
    vals = [int(m.group(1)) for m in re.finditer(rf"^{sym}\s*=\s*(\d+)", cfg_blob, re.M)]
    return max(vals) if vals else None


ZTEST_NEW_RE = re.compile(
    r"^\s*(?:static\s+)?(?:ZTEST|ZTEST_F|ZTEST_USER|ZTEST_USER_F)\("
    r"\s*([a-zA-Z0-9_]+)\s*,\s*([a-zA-Z0-9_]+)(?![a-zA-Z0-9_#])\s*"
)
PP_IF_RE = re.compile(r"^\s*#\s*(if|ifdef|ifndef)\b")
PP_ENDIF_RE = re.compile(r"^\s*#\s*endif\b")
CMAKE_SRC_FILE_RE = re.compile(r"(?:src/)?[A-Za-z0-9_./-]+\.(?:c|cc|cpp|cxx)\b")


def _cfg_symbol_enabled(sym: str, cfg_blob: str, profile: str) -> bool:
    if sym == "CONFIG_USERSPACE":
        return "userspace" in profile or re.search(r"^CONFIG_USERSPACE\s*=\s*y", cfg_blob, re.M) is not None
    if sym == "CONFIG_SMP":
        return "smp" in profile or re.search(r"^CONFIG_SMP\s*=\s*y", cfg_blob, re.M) is not None
    if sym == "CONFIG_FPU":
        return "fpu" in profile or re.search(r"^CONFIG_FPU\s*=\s*y", cfg_blob, re.M) is not None
    if sym == "CONFIG_PRINTK":
        return re.search(r"^CONFIG_PRINTK\s*=\s*n", cfg_blob, re.M) is None
    if sym == "CONFIG_IRQ_OFFLOAD":
        return re.search(r"^CONFIG_IRQ_OFFLOAD\s*=\s*y", cfg_blob, re.M) is not None
    if sym == "CONFIG_NET_TEST":
        return re.search(r"^CONFIG_NET_TEST\s*=\s*y", cfg_blob, re.M) is not None
    return re.search(rf"^{re.escape(sym)}\s*=\s*y", cfg_blob, re.M) is not None


def _select_active_cmake_sources(case_dir: Path, cfg_blob: str, profile: str) -> list[Path]:
    cmake_path = case_dir / "CMakeLists.txt"
    all_c_files = sorted(
        p for p in case_dir.rglob("*")
        if p.is_file() and p.suffix in (".c", ".cc", ".cpp", ".cxx")
    )
    if not cmake_path.is_file():
        return all_c_files

    cmake_text = read_text_safe(cmake_path)
    # Strip CMake line comments
    clean_lines = [re.sub(r"#.*$", "", ln) for ln in cmake_text.splitlines()]
    clean_text = "\n".join(clean_lines)

    # If CMakeLists.txt uses FILE(GLOB ...) and has no conditional target_sources, scan all C files.
    has_glob = re.search(r"\bfile\s*\(\s*GLOB", clean_text, re.I) is not None
    has_cond_sources = re.search(
        r"\b(?:target_sources_ifn?def|zephyr_library_sources_ifn?def)\b|\bif\s*\(",
        clean_text,
        re.I,
    ) is not None
    if has_glob and not has_cond_sources:
        return all_c_files

    # Parse CMake statements cleanly to separate unconditional and conditional source files.
    # Normalize statement boundaries across multiline calls.
    stmt_re = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(([^()]*)\)", re.S)
    selected: list[Path] = []
    cond_stack: list[tuple[bool, bool]] = []  # (branch_active, any_branch_taken_in_chain)

    def _eval_cmake_cond(expr: str) -> bool | None:
        expr = expr.strip()
        if re.fullmatch(r"CONFIG_[A-Za-z0-9_]+", expr):
            return _cfg_symbol_enabled(expr, cfg_blob, profile)
        m_not = re.fullmatch(r"NOT\s+(CONFIG_[A-Za-z0-9_]+)", expr)
        if m_not:
            return not _cfg_symbol_enabled(m_not.group(1), cfg_blob, profile)
        if "unit_testing" in expr:
            return False
        return None

    def _chain_active() -> bool:
        return all(active for active, _ in cond_stack)

    for m in stmt_re.finditer(clean_text):
        cmd = m.group(1).lower()
        body = m.group(2)
        if cmd == "if":
            val = _eval_cmake_cond(body)
            active = True if val is None else val
            cond_stack.append((active, active))
        elif cmd == "elseif":
            if cond_stack:
                _, taken = cond_stack.pop()
                if taken:
                    cond_stack.append((False, True))
                else:
                    val = _eval_cmake_cond(body)
                    active = False if val is None else val
                    cond_stack.append((active, active))
        elif cmd == "else":
            if cond_stack:
                _, taken = cond_stack.pop()
                cond_stack.append((not taken, True))
        elif cmd == "endif":
            if cond_stack:
                cond_stack.pop()
        elif cmd in ("target_sources", "zephyr_library_sources"):
            if _chain_active():
                for fn in CMAKE_SRC_FILE_RE.findall(body):
                    cand = case_dir / fn
                    if cand.is_file():
                        selected.append(cand)
        elif cmd in ("target_sources_ifdef", "target_sources_ifndef",
                     "zephyr_library_sources_ifdef", "zephyr_library_sources_ifndef"):
            if not _chain_active():
                continue
            tokens = body.split()
            if not tokens:
                continue
            sym = tokens[0]
            enabled = _cfg_symbol_enabled(sym, cfg_blob, profile)
            want = (not enabled) if cmd.endswith("ifndef") else enabled
            if want:
                for fn in CMAKE_SRC_FILE_RE.findall(" ".join(tokens[1:])):
                    cand = case_dir / fn
                    if cand.is_file():
                        selected.append(cand)

    if selected:
        return list(dict.fromkeys(selected))
    return all_c_files


def extract_ztest_subcases(
    zephyr_dir: Path,
    rel_path: str,
    spec: dict,
    cfg_blob: str,
    profile: str,
) -> list[str]:
    # Non-ztest harnesses (console, pytest, shell, etc.) expect Twister's single default case.
    harness = spec.get("harness")
    if harness and harness not in ("ztest", "test"):
        return []

    explicit = as_list(spec.get("testcases"))
    if explicit:
        return explicit

    case_dir = zephyr_dir / rel_path
    active_files = _select_active_cmake_sources(case_dir, cfg_blob, profile)
    uncond: list[str] = []
    for cf in active_files:
        txt = read_text_safe(cf)
        depth = 0
        for ln in txt.splitlines():
            if PP_IF_RE.match(ln):
                depth += 1
                continue
            if PP_ENDIF_RE.match(ln):
                depth = max(0, depth - 1)
                continue
            m = ZTEST_NEW_RE.match(ln)
            if m and depth == 0:
                ts_name, tc_name = m.group(1), m.group(2)
                uncond.append(f"{ts_name}.{tc_name.replace('test_', '', 1)}")
    return list(dict.fromkeys(uncond))


def apply_zvisor_guest_config_fixes(
    rel_path: str,
    name: str,
    cfg_blob: str,
    guest_extra_cfgs: list[str],
    guest_extra_overlays: list[str],
    entry: dict,
) -> None:
    is_net = rel_path.startswith("tests/net/")
    is_modem = rel_path.startswith("tests/drivers/modem/")

    if name == "net.tftp.client":
        entry["timeout"] = max(entry.get("timeout", 0), 120)

    # The idle test expects only the Guest timer to wake the CPU.
    if rel_path == "tests/kernel/context":
        entry.setdefault("extra_configs", []).append(
            "platform:rock_5b_plus/rk3588/smp:CONFIG_ZVISOR_ARM64_NATIVE_WFI=n"
        )

    # Supply RAM-backed sim-flash storage_partition for flash-dependent tests.
    if rel_path in ("tests/net/lib/http_server/h3", "tests/net/socket/tls_keygen"):
        if "dts/common/guest_sim_flash.overlay" not in guest_extra_overlays:
            guest_extra_overlays.append("dts/common/guest_sim_flash.overlay")
        _set_cfg_override(guest_extra_cfgs, "CONFIG_FLASH_SIMULATOR", "y")

    # Expose an idle passthrough SPI at INTID 219 (GIC_SPI 187) matching
    # find_unused_spi() under zvisor_vm's default CONFIG_NUM_IRQS=220.
    if rel_path == "tests/arch/arm64/arm64_irq_affinity":
        if "dts/common/guest_irq_affinity_spi219.overlay" not in guest_extra_overlays:
            guest_extra_overlays.append("dts/common/guest_irq_affinity_spi219.overlay")

    # Provide enough kernel virtual address space for 16 MiB anonymous arena mapping.
    if rel_path == "tests/kernel/mem_protect/demand_paging/mem_map":
        _set_cfg_override(guest_extra_cfgs, "CONFIG_KERNEL_VM_SIZE", "0x4000000")

    # Use deterministic QEMU icount (shift=0, sleep=off) so 200 us DELAY_FOR_IPIS
    # covers EL2 SGI delivery deterministically on 2-vCPU SMP.
    if name == "kernel.ipi_optimize.smp":
        host_cfgs = list(entry.get("extra_configs", []))
        for cfg in (
            "platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_QEMU_ICOUNT=y",
            "platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_QEMU_ICOUNT_SHIFT=0",
            "platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_QEMU_ICOUNT_SLEEP=n",
        ):
            if cfg not in host_cfgs:
                host_cfgs.append(cfg)
        entry["extra_configs"] = host_cfgs

    # Enable deterministic icount for 1-vCPU timeslicing tests that assert tick_delta
    # strictly within [SLICE_TICKS, SLICE_TICKS + 1] (sensitive to MTTCG host jitter).
    if name in (
        "kernel.scheduler.multiq",
        "kernel.scheduler.simple_timeslicing",
        "kernel.scheduler.slice_perthread",
    ):
        host_cfgs = list(entry.get("extra_configs", []))
        cfg = "platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_QEMU_ICOUNT=y"
        if cfg not in host_cfgs:
            host_cfgs.append(cfg)
        entry["extra_configs"] = host_cfgs

    # Supply software PRNG when zvisor_vm has no hardware entropy device.
    if (is_net or is_modem) and not re.search(r"^CONFIG_TEST_RANDOM_GENERATOR\s*=", cfg_blob, re.M):
        guest_extra_cfgs.append("CONFIG_TEST_RANDOM_GENERATOR=y")

    if not is_net:
        return

    # Ensure ARM64 guest threads do not inherit 32-bit stack sizes from upstream prj.conf.
    for sym, floor in (
        ("CONFIG_MAIN_STACK_SIZE", 4096),
        ("CONFIG_ZTEST_STACK_SIZE", 4096),
    ):
        cur = _max_int_in_blob(cfg_blob, sym)
        if cur is not None and cur < floor:
            _set_cfg_override(guest_extra_cfgs, sym, str(floor))

    cur_sys_wq = _max_int_in_blob(cfg_blob, "CONFIG_SYSTEM_WORKQUEUE_STACK_SIZE")
    if cur_sys_wq is None or cur_sys_wq < 4096:
        _set_cfg_override(guest_extra_cfgs, "CONFIG_SYSTEM_WORKQUEUE_STACK_SIZE", "4096")

    if re.search(r"^CONFIG_ZTEST\s*=\s*y", cfg_blob, re.M):
        cur = _max_int_in_blob(cfg_blob, "CONFIG_ZTEST_STACK_SIZE")
        if cur is None or cur < 4096:
            _set_cfg_override(guest_extra_cfgs, "CONFIG_ZTEST_STACK_SIZE", "4096")

    has_native_net = (
        re.search(r"^CONFIG_NETWORKING\s*=\s*y", cfg_blob, re.M) is not None
        and re.search(r"^CONFIG_NET_NATIVE\s*=\s*n", cfg_blob, re.M) is None
    )
    if has_native_net:
        cur_tx = _max_int_in_blob(cfg_blob, "CONFIG_NET_TX_STACK_SIZE")
        if cur_tx is None or cur_tx < 4096:
            _set_cfg_override(guest_extra_cfgs, "CONFIG_NET_TX_STACK_SIZE", "4096")

        if re.search(r"^CONFIG_NET_TC_RX_COUNT\s*=\s*0\b", cfg_blob, re.M) is None:
            cur_rx = _max_int_in_blob(cfg_blob, "CONFIG_NET_RX_STACK_SIZE")
            if cur_rx is None or cur_rx < 4096:
                _set_cfg_override(guest_extra_cfgs, "CONFIG_NET_RX_STACK_SIZE", "4096")

        has_tcp = (
            re.search(r"^CONFIG_(NET_TCP|HTTP_CLIENT|HTTP_SERVER)\s*=\s*y", cfg_blob, re.M) is not None
            and re.search(r"^CONFIG_NET_TCP\s*=\s*n", cfg_blob, re.M) is None
        )
        if has_tcp:
            cur_tcp_wq = _max_int_in_blob(cfg_blob, "CONFIG_NET_TCP_WORKQ_STACK_SIZE")
            if cur_tcp_wq is None or cur_tcp_wq < 4096:
                _set_cfg_override(guest_extra_cfgs, "CONFIG_NET_TCP_WORKQ_STACK_SIZE", "4096")

        if re.search(r"^CONFIG_NET_DEDICATED_WORKQUEUE\s*=\s*n", cfg_blob, re.M) is None:
            cur_wq = _max_int_in_blob(cfg_blob, "CONFIG_NET_DEDICATED_WORKQUEUE_STACK_SIZE")
            if cur_wq is None or cur_wq < 4096:
                _set_cfg_override(guest_extra_cfgs, "CONFIG_NET_DEDICATED_WORKQUEUE_STACK_SIZE", "4096")

    if (
        re.search(r"^CONFIG_NET_MGMT_EVENT\s*=\s*y", cfg_blob, re.M) is not None
        and re.search(r"^CONFIG_NET_MGMT_EVENT_(SYSTEM_WORKQUEUE|DIRECT)\s*=\s*y", cfg_blob, re.M) is None
    ):
        cur_mgmt = _max_int_in_blob(cfg_blob, "CONFIG_NET_MGMT_EVENT_STACK_SIZE")
        if cur_mgmt is None or cur_mgmt < 4096:
            _set_cfg_override(guest_extra_cfgs, "CONFIG_NET_MGMT_EVENT_STACK_SIZE", "4096")

    if any(re.search(rf"^{re.escape(sel)}\b", cfg_blob, re.M) for sel in NET_SOCKETS_SERVICE_SELECTORS):
        svc_floor = 6144 if (
            re.search(r"^CONFIG_RTP\s*=\s*y", cfg_blob, re.M) is not None
            or re.search(r"^CONFIG_QUIC\s*=\s*y", cfg_blob, re.M) is not None
        ) else 4096
        if not (
            re.search(r"^CONFIG_RTP\s*=\s*y", cfg_blob, re.M) is not None
            and re.search(r"^CONFIG_RTP_TRANSPORT_SOCKET\s*=\s*n", cfg_blob, re.M) is not None
            and re.search(r"^CONFIG_NET_SOCKETS_SERVICE\s*=\s*y", cfg_blob, re.M) is None
        ):
            cur_svc = _max_int_in_blob(cfg_blob, "CONFIG_NET_SOCKETS_SERVICE_STACK_SIZE")
            if cur_svc is None or cur_svc < svc_floor:
                _set_cfg_override(guest_extra_cfgs, "CONFIG_NET_SOCKETS_SERVICE_STACK_SIZE", str(svc_floor))

    has_tls = (
        re.search(r"^CONFIG_(NET_SOCKETS_SOCKOPT_TLS|MBEDTLS|QUIC)\s*=\s*y", cfg_blob, re.M) is not None
    )
    if re.search(r"^CONFIG_HTTP_SERVER\s*=\s*y", cfg_blob, re.M) is not None and has_tls:
        cur_http_srv = _max_int_in_blob(cfg_blob, "CONFIG_HTTP_SERVER_STACK_SIZE")
        if cur_http_srv is None or cur_http_srv < 8192:
            _set_cfg_override(guest_extra_cfgs, "CONFIG_HTTP_SERVER_STACK_SIZE", "8192")
        cur_mbedtls_heap = _max_int_in_blob(cfg_blob, "CONFIG_MBEDTLS_HEAP_SIZE")
        if cur_mbedtls_heap is not None and cur_mbedtls_heap < 60000:
            _set_cfg_override(guest_extra_cfgs, "CONFIG_MBEDTLS_HEAP_SIZE", "60000")

    if re.search(r"^CONFIG_QUIC\s*=\s*y", cfg_blob, re.M) is not None:
        cur_quic = _max_int_in_blob(cfg_blob, "CONFIG_QUIC_SERVICE_STACK_SIZE")
        if cur_quic is None or cur_quic < 8192:
            _set_cfg_override(guest_extra_cfgs, "CONFIG_QUIC_SERVICE_STACK_SIZE", "8192")

    if re.search(r"^CONFIG_HTTP_CLIENT_MULTIPROTOCOL\s*=\s*y", cfg_blob, re.M) is not None and has_tls:
        cur_http_cli = _max_int_in_blob(cfg_blob, "CONFIG_HTTP_CLIENT_WORKQUEUE_STACK_SIZE")
        if cur_http_cli is None or cur_http_cli < 8192:
            _set_cfg_override(guest_extra_cfgs, "CONFIG_HTTP_CLIENT_WORKQUEUE_STACK_SIZE", "8192")

    # Enable deterministic icount (shift=1) so sending 128 KB finishes well within the
    # BUILD_ASSERT-enforced 100 ms initial TCP RTO in test_client_win_scale_in_flight.
    if name == "net.tcp.window_scale":
        host_cfgs = list(entry.get("extra_configs", []))
        for cfg in (
            "platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_QEMU_ICOUNT=y",
            "platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_QEMU_ICOUNT_SHIFT=1",
        ):
            if cfg not in host_cfgs:
                host_cfgs.append(cfg)
        entry["extra_configs"] = host_cfgs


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

    # The TFTP block-number wrap test alone needs just over 32 MiB.
    if name == "net.tftp.client":
        return "1vcpu_48m", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"

    # Determine CPU count requirement
    wants_4vcpu = (
        re.search(r"CONFIG_MP_MAX_NUM_CPUS\s*=\s*[34]", cfg_blob) is not None
        or re.search(r"CONFIG_MP_MAX_NUM_CPUS\s*>\s*2", cfg_blob) is not None
        or re.search(r"CONFIG_MP_MAX_NUM_CPUS\s*>=\s*[34]", cfg_blob) is not None
    )
    explicit_1cpu = (
        re.search(r"^CONFIG_MP_MAX_NUM_CPUS\s*=\s*1\b", cfg_blob, re.M) is not None
        and re.search(r"^CONFIG_MP_MAX_NUM_CPUS\s*=\s*[2-9]\b", cfg_blob, re.M) is None
        and re.search(r"^CONFIG_SMP\s*=\s*y\b", cfg_blob, re.M) is None
    )
    wants_smp = (
        not explicit_1cpu
        and (
            wants_4vcpu
            or (rec["smp_ok"] and not rec["a53_ok"])
            or re.search(r"CONFIG_SMP=y|CONFIG_MP_MAX_NUM_CPUS=[2-9]", cfg_blob) is not None
            or "smp" in tags
            or "ipi_metric" in rec["path"]
            or "_smp_" in name
        )
    )

    wants_userspace = (
        name != "libraries.libc.common.mem_alloc_tiny_arena"
        and (
            re.search(r"CONFIG_USERSPACE=y|CONFIG_TEST_USERSPACE=y|CONFIG_ARCH_HAS_USERSPACE", cfg_blob) is not None
            or "userspace" in tags
            or ".user" in name
        )
    )
    wants_mmu = (
        wants_userspace
        or re.search(r"CONFIG_ARM_MMU=y|CONFIG_MMU=y|CONFIG_DEMAND_PAGING=y", cfg_blob) is not None
        or "mmu" in tags
        or rec["path"] in (
            "tests/kernel/mem_protect/protection",
            "tests/kernel/fatal/printk_reentrancy",
            "tests/subsys/debug/coredump",
        )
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
        if wants_mmu:
            return "2vcpu_smp_mmu", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
        if wants_fpu:
            return "2vcpu_smp_fpu", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
        return "2vcpu_smp", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"

    if wants_userspace:
        return "1vcpu_userspace", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
    if wants_mmu:
        return "1vcpu_mmu", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
    if wants_fpu:
        return "1vcpu_fpu", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
    if wants_uart_irq or tier == "B4_uart_irq_shell_pytest":
        return "1vcpu_uart_irq", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"

    return "1vcpu_16m", "qemu_cortex_a53/qemu_cortex_a53/smp_el2"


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
    for obsolete in (
        "qemu_cortex_a53_qemu_cortex_a53_el2.overlay",
        "qemu_cortex_a53_qemu_cortex_a53_el2.conf",
    ):
        (boards_dir / obsolete).unlink(missing_ok=True)
    (boards_dir / "qemu_cortex_a53_qemu_cortex_a53_smp_el2.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_1vcpu_16m_uart.dtsi>\n",
        encoding="utf-8",
    )
    (boards_dir / "qemu_cortex_a53_qemu_cortex_a53_smp_el2.conf").write_text(
        "# SPDX-License-Identifier: Apache-2.0\n"
        "CONFIG_MP_MAX_NUM_CPUS=2\n",
        encoding="utf-8",
    )
    (boards_dir / "host_2vcpu.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_2vcpu_uart.dtsi>\n",
        encoding="utf-8",
    )
    (boards_dir / "host_4vcpu.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_4vcpu_uart.dtsi>\n",
        encoding="utf-8",
    )
    (boards_dir / "rock_5b_plus_rk3588_smp.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_1vcpu_16m_uart_rock5b.dtsi>\n",
        encoding="utf-8",
    )
    (boards_dir / "rock_5b_plus_rk3588_smp.conf").write_text(
        "# SPDX-License-Identifier: Apache-2.0\n"
        "CONFIG_ZVISOR_CASES_ROCK5B_EL2=y\n"
        "CONFIG_ARM64_KERNEL_EL2=y\n"
        "CONFIG_ARM64_SET_CNTFRQ_EL0=n\n"
        "CONFIG_MP_MAX_NUM_CPUS=5\n",
        encoding="utf-8",
    )
    (boards_dir / "host_rock5b_2vcpu.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_2vcpu_uart_rock5b.dtsi>\n",
        encoding="utf-8",
    )
    (boards_dir / "host_rock5b_4vcpu.overlay").write_text(
        "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
        "#include <host_vm0_4vcpu_uart_rock5b.dtsi>\n",
        encoding="utf-8",
    )
    if suite_name == "arch":
        (boards_dir / "host_2vcpu_irq_affinity.overlay").write_text(
            "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
            "#include <host_vm0_2vcpu_uart_spi219.dtsi>\n",
            encoding="utf-8",
        )
        (boards_dir / "host_rock5b_2vcpu_irq_affinity.overlay").write_text(
            "/* SPDX-License-Identifier: Apache-2.0 */\n\n"
            "#include <host_vm0_2vcpu_uart_spi507_rock5b.dtsi>\n",
            encoding="utf-8",
        )


def sync_suites_in_place(module_dir: Path) -> None:
    qemu_el2 = "qemu_cortex_a53/qemu_cortex_a53/el2"
    qemu_smp_el2 = "qemu_cortex_a53/qemu_cortex_a53/smp_el2"
    rock5b_plat = "rock_5b_plus/rk3588/smp"
    suites_root = module_dir / "suites"
    host_prj_conf = (module_dir / "host" / "prj.conf").read_text(encoding="utf-8")
    updated_cases = 0

    for suite_dir in sorted(suites_root.iterdir()):
        tests_yaml = suite_dir / "tests.yaml"
        if not tests_yaml.is_file():
            continue
        write_suite_boilerplate(suite_dir, suite_dir.name, host_prj_conf)
        doc = yaml.safe_load(tests_yaml.read_text(encoding="utf-8")) or {}
        tests_map = doc.get("tests") or {}
        for cid, entry in tests_map.items():
            if not isinstance(entry, dict):
                continue
            name = cid.removeprefix("zvisor.")
            extra_args = list(entry.get("extra_args") or [])
            profile = "1vcpu_16m"
            for arg in extra_args:
                if isinstance(arg, str) and arg.startswith("ZVISOR_GUEST_PROFILE="):
                    profile = arg.split("=", 1)[1].strip()
                    break

            if name in QEMU_EXCLUDED_CASE_NAMES:
                entry["platform_allow"] = [rock5b_plat]
                entry["integration_platforms"] = [rock5b_plat]
                if "extra_configs" in entry:
                    cfgs = [
                        c for c in entry["extra_configs"]
                        if not str(c).startswith("platform:qemu_cortex_a53/")
                    ]
                    if cfgs:
                        entry["extra_configs"] = cfgs
                    else:
                        entry.pop("extra_configs", None)
                entry["extra_args"] = [
                    a for a in extra_args
                    if not str(a).startswith("platform:qemu_cortex_a53/")
                ]
                updated_cases += 1
                continue

            plats = [
                qemu_smp_el2 if p == qemu_el2 else p
                for p in (entry.get("platform_allow") or [])
            ]
            plats = list(dict.fromkeys(plats))
            if rock5b_plat not in plats:
                plats.append(rock5b_plat)
            entry["platform_allow"] = plats

            integ = [
                qemu_smp_el2 if p == qemu_el2 else p
                for p in (entry.get("integration_platforms") or [])
            ]
            if integ:
                entry["integration_platforms"] = list(dict.fromkeys(integ))

            has_qemu = qemu_smp_el2 in plats

            new_args = []
            for arg in extra_args:
                arg_s = str(arg).replace(f"platform:{qemu_el2}:", f"platform:{qemu_smp_el2}:")
                if arg_s.startswith(f"platform:{qemu_smp_el2}:DTC_OVERLAY_FILE=boards/host_"):
                    continue
                new_args.append(arg_s)
            entry["extra_args"] = new_args

            host_cfgs = []
            for cfg in list(entry.get("extra_configs") or []):
                cfg_s = str(cfg)
                if cfg_s == f"platform:{qemu_el2}:CONFIG_QEMU_ICOUNT_SHIFT=1":
                    continue
                cfg_s = cfg_s.replace(f"platform:{qemu_el2}:", f"platform:{qemu_smp_el2}:")
                if cfg_s.startswith(f"platform:{qemu_smp_el2}:CONFIG_MP_MAX_NUM_CPUS="):
                    continue
                host_cfgs.append(cfg_s)

            if has_qemu:
                if profile.startswith("4vcpu_"):
                    host_cfgs.append(f"platform:{qemu_smp_el2}:CONFIG_MP_MAX_NUM_CPUS=5")
                elif profile.startswith("2vcpu_"):
                    host_cfgs.append(f"platform:{qemu_smp_el2}:CONFIG_MP_MAX_NUM_CPUS=3")
                if name == "net.tcp.window_scale":
                    host_cfgs.append(f"platform:{qemu_smp_el2}:CONFIG_QEMU_ICOUNT=y")
                    host_cfgs.append(f"platform:{qemu_smp_el2}:CONFIG_QEMU_ICOUNT_SHIFT=1")
                if name in (
                    "kernel.scheduler.multiq",
                    "kernel.scheduler.simple_timeslicing",
                    "kernel.scheduler.slice_perthread",
                ):
                    host_cfgs.append(f"platform:{qemu_smp_el2}:CONFIG_QEMU_ICOUNT=y")

            host_cfgs = list(dict.fromkeys(host_cfgs))
            if host_cfgs:
                entry["extra_configs"] = host_cfgs
            else:
                entry.pop("extra_configs", None)

            updated_cases += 1

        yaml_text = (
            "# SPDX-License-Identifier: Apache-2.0\n"
            "# Auto-generated by scripts/generate_suites.py from upstream Zephyr Tier A + B cases.\n\n"
            + yaml.safe_dump({"tests": tests_map}, sort_keys=False, width=120)
        )
        tests_yaml.write_text(yaml_text, encoding="utf-8")

    print(f"Synced {qemu_smp_el2} and {rock5b_plat} across {updated_cases} suite cases.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zephyr-dir", type=Path, default=None)
    parser.add_argument("--summary-json", type=Path, default=None)
    parser.add_argument("--module-dir", type=Path, required=True)
    parser.add_argument("--sync-rock5b", "--sync-suites", dest="sync_suites", action="store_true")
    args = parser.parse_args()

    if args.sync_suites:
        sync_suites_in_place(args.module_dir)
        return
    if args.zephyr_dir is None or args.summary_json is None:
        parser.error("--zephyr-dir and --summary-json are required unless --sync-suites is set")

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
        if is_excluded_case(rel_path, name):
            stats["skipped_excluded"] += 1
            continue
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

        if name in QEMU_EXCLUDED_CASE_NAMES:
            platforms = ["rock_5b_plus/rk3588/smp"]
            integration_plats = ["rock_5b_plus/rk3588/smp"]
        else:
            platforms = [host_platform, "rock_5b_plus/rk3588/smp"]
            integration_plats = [host_platform]
        entry: dict = {
            "sysbuild": True,
            "platform_allow": platforms,
            "integration_platforms": integration_plats,
        }
        if spec.get("timeout"):
            entry["timeout"] = int(spec["timeout"])

        apply_zvisor_guest_config_fixes(
            rel_path, name, cfg_blob, guest_extra_cfgs, guest_args["extra_overlays"], entry
        )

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

        entry["extra_args"] = extra_args

        if name not in QEMU_EXCLUDED_CASE_NAMES:
            if profile == "4vcpu_smp":
                host_cfgs = list(entry.get("extra_configs", []))
                host_cfgs.append("platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_MP_MAX_NUM_CPUS=5")
                entry["extra_configs"] = host_cfgs
            elif profile.startswith("2vcpu_"):
                host_cfgs = list(entry.get("extra_configs", []))
                host_cfgs.append("platform:qemu_cortex_a53/qemu_cortex_a53/smp_el2:CONFIG_MP_MAX_NUM_CPUS=3")
                entry["extra_configs"] = host_cfgs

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
            hc_copy = dict(hc) if isinstance(hc, dict) else {}
            if harness == "pytest":
                raw_roots = hc_copy.get("pytest_root", ["pytest"])
                if isinstance(raw_roots, str):
                    raw_roots = [raw_roots]
                resolved_roots = []
                for rr in raw_roots:
                    # Relative from suites/<suite>/ to zephyr/<rel_path>/<rr>
                    resolved_roots.append(f"../../../zephyr/{rel_path}/{rr}")
                hc_copy["pytest_root"] = resolved_roots
            if hc_copy:
                entry["harness_config"] = hc_copy

        if spec.get("ignore_faults"):
            entry["ignore_faults"] = True
        if spec.get("slow"):
            entry["slow"] = True

        # Preserve required modules (so B6 cases auto-skip until fetched)
        req_mods = set(as_list(spec.get("modules")))
        if rec["tier"] == "B6_needs_west_module" and ": " in rec["reason"]:
            for m in rec["reason"].split(": ", 1)[1].split(", "):
                if m:
                    req_mods.add(m.strip())
        if req_mods:
            entry["modules"] = sorted(req_mods)

        subcases = extract_ztest_subcases(args.zephyr_dir, rel_path, spec, cfg_blob, profile)
        if subcases:
            entry["testcases"] = subcases
            stats["with_testcases"] += 1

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
          f"(with_testcases={stats['with_testcases']}, skipped excluded={stats['skipped_excluded']}, "
          f"toolchain={stats['skipped_toolchain']}, no_cmake={stats['skipped_no_cmake']})")
    print("\n=== Per Suite ===")
    for k, v in sorted(stats.items()):
        if k.startswith("suite:"):
            print(f"  {k[6:]:16s}: {v:4d}")
    print("\n=== Per Profile ===")
    for k, v in profile_stats.most_common():
        print(f"  {k:22s}: {v:4d}")


if __name__ == "__main__":
    main()
