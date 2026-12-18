import argparse
import concurrent.futures
import datetime
import fnmatch
import functools
import hashlib
import http.server
import json
import os
import queue
import re
import select
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tarfile
import termios
import threading
import time
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import extract_benchmarks as eb  # noqa: E402


DEFAULT_RELEASE_URL = (
    "https://github.com/zevorn/zvisor-cases/releases/download/"
    "rock5b-latest/zvisor-rock5b-bundle.tar.gz"
)
DEFAULT_BOARD_PATTERN = "radxa-rock-5b*"
DEFAULT_DOWNLOAD_RETRIES = 8
DEFAULT_DOWNLOAD_CONNECT_TIMEOUT = 30
DEFAULT_DOWNLOAD_MAX_TIME = 600
DEFAULT_DOWNLOAD_RETRY_DELAY = 30.0
DEFAULT_DOWNLOAD_MAX_RETRY_DELAY = 180.0
DEFAULT_DOWNLOAD_SPEED_LIMIT = 10240
DEFAULT_DOWNLOAD_SPEED_TIME = 60

ZTEST_SUBCASE_RE = re.compile(
    r"^\s*(PASS|FAIL|SKIP)\s+-\s+([A-Za-z0-9_.-]+)(?:\s+in\s+([0-9.]+)\s+seconds)?",
    re.M,
)
SESSION_RE = re.compile(r"session:\s*(\S+)")
REGEX_META_RE = re.compile(r"[\\^$.*+?()[\]{}|]")
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
BINARY_SYNC_SEQUENCE = bytes([0x44, 0x9C, 0x64, 0xCF, 0x84, 0x1C, 0xFB, 0x40, 0x73, 0x2F])


def _strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text)


def classify_case_mode(harness: str, harness_config: dict, case_name: str = "", guest_path: str = "") -> str:
    if harness == "ztest":
        return "ztest"
    if harness == "console":
        return "console"
    if harness == "shell":
        return "shell"
    if harness == "keyboard" and (
        case_name.startswith("zvisor.sample.shell.")
        or guest_path.startswith("samples/subsys/shell/")
    ):
        if case_name.endswith(".login"):
            return "shell_login"
        return "shell"
    if harness == "pytest":
        roots = harness_config.get("pytest_root") or []
        if isinstance(roots, str):
            roots = [roots]
        joined = " ".join(str(r) for r in roots)
        if "profiling/perf" in joined:
            return "pytest_perf"
        if "pytest/shell" in joined:
            return "pytest_shell"
        if "test_dictionary_uart.py" in joined:
            return "pytest_dict_uart"
        if "test_logging_dictionary.py" in joined:
            return "pytest_dict_log"
        return "pytest_unknown"
    return "boot"


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)


class _CancelRequested(BaseException):
    def __init__(self, signum: int) -> None:
        super().__init__(f"Cancelled by signal {signum}")
        self.signum = signum


_ACTIVE_CHILD_LOCK = threading.Lock()
_ACTIVE_CHILD_PROCS: dict[int, subprocess.Popen] = {}
_CANCEL_EVENT = threading.Event()


def is_benchmark_case(case_name: str, suite: str) -> bool:
    s = (suite or "").strip()
    name = (case_name or "").strip()
    if s in eb.BENCHMARK_SUITES or "bench" in s:
        return True
    if "zvisor_bench" in name:
        return True
    if name.startswith(("benchmark.", "el1.benchmark.", "el2.benchmark.", "zvisor.benchmark.")):
        return True
    return False


def effective_bench_runs(
    case_name: str, suite: str, requested_runs: int, mode: str = "tiered"
) -> int:
    """Return repetition count for a case under 'tiered' or 'uniform' averaging.

    In 'tiered' mode (default), high-sensitivity virtualization micro-benchmarks
    and short ZVisor suites run `requested_runs` times across reboots for mean
    stabilization, whereas long internally multi-period / steady-state suites
    (upstream thread_metric, ipi_metric, coremark_pro, and upstream Zephyr
    benchmarks) run once because each single boot already aggregates multiple
    internal periods/iterations with sub-0.1% variance.
    """
    if not is_benchmark_case(case_name, suite):
        return 1
    runs = max(1, int(requested_runs))
    if runs == 1 or mode == "uniform":
        return runs
    name = (case_name or "").strip()
    s = (suite or "").strip()
    # Core ZVisor out-of-tree micro/RT benchmarks repeat across reboots;
    # CoreMark-PRO already runs 50 internal iterations (~100s, stdev ~0).
    if ("zvisor_bench" in name or s in ("zvisor_bench", "el1_zvisor_bench", "el2_zvisor_bench")):
        if "coremark_pro" in name:
            return 1
        return runs
    # Upstream Zephyr benchmarks (thread_metric, ipi_metric, latency_measure,
    # kernel.core, psa_crypto, etc.) already execute multi-period / batched loops
    # inside one boot; external cold-reboot repetition adds hours without improving
    # signal.
    return 1


def build_work_units(cases: list[dict]) -> list[tuple[bool, list[dict]]]:
    """Group paired benchmark cases by canonical ID so EL1/EL2/ZVisor share one physical board.

    Non-benchmark cases remain individual work units for maximum farm parallelism.
    Returns list of (is_bench_unit, [case, ...]) preserving original discovery order.
    """
    units: list[tuple[bool, list[dict]]] = []
    bench_groups: dict[str, list[dict]] = {}
    for case in cases:
        name = case.get("name", "")
        suite = case.get("suite", "")
        if is_benchmark_case(name, suite):
            _, canon = eb.classify_role_and_canonical(name, suite)
            if canon not in bench_groups:
                grp: list[dict] = []
                bench_groups[canon] = grp
                units.append((True, grp))
            bench_groups[canon].append(case)
        else:
            units.append((False, [case]))
    return units


def _terminate_proc_group(proc: subprocess.Popen, grace_s: float = 1.5) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2.0)
    except Exception:
        pass


def _run_flash_subprocess(cmd: list[str]) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    with _ACTIVE_CHILD_LOCK:
        _ACTIVE_CHILD_PROCS[proc.pid] = proc
    try:
        out, _ = proc.communicate()
        return subprocess.CompletedProcess(cmd, proc.returncode, out, "")
    except BaseException:
        _terminate_proc_group(proc)
        raise
    finally:
        with _ACTIVE_CHILD_LOCK:
            _ACTIVE_CHILD_PROCS.pop(proc.pid, None)


def run_cmd(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=check,
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def release_sha256(connect_timeout: int, max_time: int) -> str:
    proc = _run_flash_subprocess([
        "curl", "-fsSL", "--connect-timeout", str(connect_timeout), "--max-time", str(max_time),
        "https://api.github.com/repos/zevorn/zvisor-cases/releases/tags/rock5b-latest",
    ])
    if proc.returncode:
        raise RuntimeError(f"Release metadata request failed (curl {proc.returncode})")
    for asset in json.loads(proc.stdout).get("assets", []):
        if asset["name"] == DEFAULT_RELEASE_URL.rsplit("/", 1)[-1]:
            digest = asset.get("digest") or ""
            if re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                return digest.removeprefix("sha256:")
    raise RuntimeError("Missing SHA-256 for the ROCK 5B+ release bundle")


def download_release_bundle(
    url: str,
    tar_dest: Path,
    retries: int = DEFAULT_DOWNLOAD_RETRIES,
    connect_timeout: int = DEFAULT_DOWNLOAD_CONNECT_TIMEOUT,
    max_time: int = DEFAULT_DOWNLOAD_MAX_TIME,
    retry_delay: float = DEFAULT_DOWNLOAD_RETRY_DELAY,
    max_retry_delay: float = DEFAULT_DOWNLOAD_MAX_RETRY_DELAY,
    expected_sha256: str = "",
) -> Path:
    tar_dest.parent.mkdir(parents=True, exist_ok=True)
    if expected_sha256 and not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("Invalid bundle SHA-256")
    expected_sha256 = expected_sha256.lower()
    attempts = max(1, retries + 1)
    last_err = ""

    for attempt in range(1, attempts + 1):
        if attempt > 1:
            wait_s = min(max_retry_delay, retry_delay * (2 ** (attempt - 2)))
            print(f"WARNING: {last_err}, retrying in {wait_s:.0f}s...", file=sys.stderr, flush=True)
            time.sleep(wait_s)
        if not expected_sha256 and url == DEFAULT_RELEASE_URL:
            try:
                expected_sha256 = release_sha256(connect_timeout, max_time)
            except (RuntimeError, ValueError) as exc:
                last_err = str(exc)
                continue

        # Only append to a partial file belonging to the same immutable asset.
        tmp_dest = tar_dest.with_name(f"{tar_dest.name}.{expected_sha256 or 'custom'}.part")
        offset = tmp_dest.stat().st_size if expected_sha256 and tmp_dest.exists() else 0
        if offset and file_sha256(tmp_dest) == expected_sha256:
            tmp_dest.replace(tar_dest)
            return tar_dest
        print(
            f"Downloading ROCK 5B+ bundle from {url} "
            f"(attempt {attempt}/{attempts}, offset={offset} bytes)...",
            flush=True,
        )
        cmd = [
            "curl",
            "-fsSL",
            "--connect-timeout",
            str(connect_timeout),
            "--max-time",
            str(max_time),
            "--speed-limit",
            str(DEFAULT_DOWNLOAD_SPEED_LIMIT),
            "--speed-time",
            str(DEFAULT_DOWNLOAD_SPEED_TIME),
            "--write-out",
            "%{http_code}",
            url,
            "-o",
            str(tmp_dest),
        ]
        if offset:
            cmd.extend(["--continue-at", "-"])
        proc = _run_flash_subprocess(cmd)
        if offset and (proc.returncode in (33, 36) or proc.stdout.strip().endswith("416")):
            tmp_dest.unlink(missing_ok=True)
            last_err = "Server rejected the resume offset"
            continue
        if proc.returncode == 0 and tmp_dest.is_file():
            if expected_sha256 and file_sha256(tmp_dest) != expected_sha256:
                tmp_dest.unlink()
                last_err = "Release bundle SHA-256 mismatch"
                continue
            tmp_dest.replace(tar_dest)
            return tar_dest

        last_err = f"curl failed ({proc.returncode}): {proc.stdout.strip()}"

    raise RuntimeError(f"Failed to download {url} after {attempts} attempts; last error: {last_err}")


def extract_bundle(tar_path: Path, extract_dir: Path) -> Path:
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:*") as tf:
        tf.extractall(extract_dir)
    if not (extract_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"Extracted bundle missing manifest.json in {extract_dir}")
    return extract_dir


def parse_ztest_subcases(log_text: str) -> list[dict]:
    results: list[dict] = []
    seen: dict[str, int] = {}
    status_map = {"PASS": "passed", "FAIL": "failed", "SKIP": "skipped"}
    for m in ZTEST_SUBCASE_RE.finditer(log_text):
        st = status_map[m.group(1)]
        ident = m.group(2)
        dur = m.group(3) or "0.00"
        entry = {
            "identifier": ident,
            "status": st,
            "execution_time": dur,
        }
        if ident in seen:
            results[seen[ident]] = entry
        else:
            seen[ident] = len(results)
            results.append(entry)
    return results


TRANSIENT_FLASH_ERR_MARKERS = (
    "SerialException",
    "Input/output error",
    "No such file or directory",
    "could not open port",
    "Device or resource busy",
    "Failed to reach U-Boot prompt",
    "Refusing to boot",
    "Serial port disconnected",
)


def is_transient_flash_failure(returncode: int, exec_time: float, proc_out: str, log_text: str) -> bool:
    if returncode == 0:
        return False
    combined = f"{proc_out}\n{log_text}"
    if any(m in combined for m in TRANSIENT_FLASH_ERR_MARKERS):
        return True
    if exec_time < 12.0 and "PROJECT EXECUTION" not in log_text:
        return True
    return False


def choose_boot_expect(
    harness: str, harness_config: dict, case_name: str = "", guest_path: str = ""
) -> tuple[str, str, bool, float | None]:
    mode = classify_case_mode(harness, harness_config, case_name, guest_path)
    if mode == "ztest":
        if case_name.startswith(("el1.benchmark.", "el2.benchmark.")):
            # A kernel panic during native benchmark boot cannot reach the Ztest summary.
            return "PROJECT EXECUTION SUCCESSFUL", "PROJECT EXECUTION FAILED|ZEPHYR FATAL ERROR 4: Kernel panic", False, None
        return "PROJECT EXECUTION SUCCESSFUL", "PROJECT EXECUTION FAILED", False, None
    if mode == "console":
        regexes = harness_config.get("regex") or []
        if isinstance(regexes, str):
            regexes = [regexes]
        if regexes:
            last = str(regexes[-1])
            if not REGEX_META_RE.search(last):
                return last, "", False, None
            if "IPI-Metric" in last and "Elapsed Time:" in last:
                return "Elapsed Time:", "ZEPHYR FATAL ERROR", False, 60.0
            # Upstream infinite-loop benchmarks print fixed periodic timestamps.
            # Stopping on the (N+1)-th period header guarantees all N required
            # report blocks have flushed completely instead of idling until the
            # 300s harness timeout fires.
            if "Time Period Total:" in last or ".thread_metric." in case_name:
                return "Relative Time: 120", "ZEPHYR FATAL ERROR", False, 150.0
            if ".ipi_metric.idle." in case_name or "Maximum Wake Latency Cycles:" in last:
                return "Elapsed Time: 20000 ms", "ZEPHYR FATAL ERROR", False, 50.0
            if ".ipi_metric." in case_name:
                return "Elapsed Time: 120", "ZEPHYR FATAL ERROR", False, 150.0
        return "", "", False, None
    if mode == "shell_login":
        return "login:", "ZEPHYR FATAL ERROR", True, 35.0
    if mode in ("shell", "pytest_shell", "pytest_perf"):
        return "uart:~$", "ZEPHYR FATAL ERROR", True, 35.0
    if mode in ("pytest_dict_uart", "pytest_dict_log"):
        return "", "", False, 8.0
    if harness in ("keyboard", "net"):
        return "*** Booting Zephyr OS", "ZEPHYR FATAL ERROR", False, None
    return "", "ZEPHYR FATAL ERROR", False, None


def get_board_serial_info(board_cmd: str, board_id: str) -> tuple[str, int]:
    proc = run_cmd([board_cmd, "status", board_id], check=False)
    serial_dev = ""
    baud = 1500000
    for ln in proc.stdout.splitlines():
        parts = ln.strip().split(None, 1)
        if len(parts) != 2:
            continue
        k, v = parts[0].strip(), parts[1].strip()
        if k == "serial":
            serial_dev = v
        elif k == "baud":
            try:
                baud = int(v)
            except ValueError:
                pass
    return serial_dev, baud


class _RawSerialPort:
    def __init__(self, port: str, baud: int) -> None:
        self._pyserial = None
        self._fd: int | None = None
        try:
            import serial  # type: ignore

            self._pyserial = serial.Serial(port, baud, timeout=0.1, write_timeout=1.0)
            return
        except Exception:
            pass

        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0
        attrs[1] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0
        speed = getattr(termios, f"B{baud}", termios.B115200)
        attrs[4] = speed
        attrs[5] = speed
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        self._fd = fd

    def write(self, data: bytes) -> None:
        if self._pyserial is not None:
            self._pyserial.write(data)
            self._pyserial.flush()
            return
        assert self._fd is not None
        view = memoryview(data)
        sent = 0
        while sent < len(view):
            n = os.write(self._fd, view[sent:])
            sent += n

    def read_available(self, timeout_s: float = 0.1) -> bytes:
        if self._pyserial is not None:
            self._pyserial.timeout = timeout_s
            return self._pyserial.read(4096)
        assert self._fd is not None
        r, _, _ = select.select([self._fd], [], [], timeout_s)
        if not r:
            return b""
        try:
            return os.read(self._fd, 4096)
        except BlockingIOError:
            return b""

    def drain(self, duration_s: float = 0.25) -> bytes:
        buf = b""
        end = time.monotonic() + duration_s
        while time.monotonic() < end:
            chunk = self.read_available(0.05)
            if chunk:
                buf += chunk
        return buf

    def close(self) -> None:
        if self._pyserial is not None:
            try:
                self._pyserial.close()
            except Exception:
                pass
            self._pyserial = None
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


def _shell_exec_command(
    port: _RawSerialPort,
    command: str,
    prompt: str = "uart:~$",
    timeout_s: float = 10.0,
) -> tuple[str, list[str]]:
    port.drain(0.15)
    port.write((command + "\r\n").encode("ascii"))
    raw = b""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        chunk = port.read_available(0.1)
        if chunk:
            raw += chunk
            clean = _strip_ansi(raw.decode("utf-8", errors="replace"))
            # Wait for a prompt that appears after the echoed command line
            nl_pos = clean.find("\n")
            if nl_pos >= 0 and prompt in clean[nl_pos:]:
                break
    text = _strip_ansi(raw.decode("utf-8", errors="replace")).replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return text, lines


def _shell_read_until(
    port: _RawSerialPort,
    pattern: str,
    timeout_s: float = 20.0,
) -> tuple[bool, str]:
    rx = re.compile(pattern)
    raw = b""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        chunk = port.read_available(0.15)
        if chunk:
            raw += chunk
            clean = _strip_ansi(raw.decode("utf-8", errors="replace"))
            if rx.search(clean):
                return True, clean
    return False, _strip_ansi(raw.decode("utf-8", errors="replace"))


def run_shell_interaction(
    mode: str,
    case_name: str,
    hcfg: dict,
    serial_dev: str,
    baud: int,
) -> tuple[str, str, list[dict], str]:
    if not serial_dev:
        return "failed", "Unable to determine board serial port for shell interaction", [], ""

    transcript_parts: list[str] = ["\n--- [interactive shell session] ---\n"]
    subcases: list[dict] = []
    port = _RawSerialPort(serial_dev, baud)
    try:
        # Sync prompt once (skip sending bare CR on login prompt)
        port.drain(0.2)
        if mode == "shell_login":
            t0 = time.monotonic()
            out_login, lines_login = _shell_exec_command(port, "zephyr", prompt="uart:~$", timeout_s=10.0)
            dt_login = round(time.monotonic() - t0, 2)
            transcript_parts.append(out_login)
            ok_login = ("uart:~$" in out_login) or any("Shell Login Demo" in ln for ln in lines_login)
            subcases.append(
                {
                    "identifier": "shell.login",
                    "status": "passed" if ok_login else "failed",
                    "execution_time": f"{dt_login:.2f}",
                }
            )
            if not ok_login:
                return "failed", "Shell login with default password failed", subcases, "".join(transcript_parts)
        else:
            port.write(b"\r\n")
            port.drain(0.25)

        if mode == "pytest_perf":
            t0 = time.monotonic()
            out1, lines1 = _shell_exec_command(port, "perf record 200 99", timeout_s=10.0)
            transcript_parts.append(out1)
            ok_enable = any("Enabled perf" in ln for ln in lines1)
            ok_done = False
            if ok_enable:
                ok_done, out_wait = _shell_read_until(port, r"Perf done!", timeout_s=20.0)
                transcript_parts.append(out_wait)
            dt1 = round(time.monotonic() - t0, 2)
            subcases.append(
                {
                    "identifier": "perf.record",
                    "status": "passed" if (ok_enable and ok_done) else "failed",
                    "execution_time": f"{dt1:.2f}",
                }
            )
            if not ok_enable:
                return "failed", "perf record did not print 'Enabled perf'", subcases, "".join(transcript_parts)
            if not ok_done:
                return "failed", "perf record timed out waiting for 'Perf done!'", subcases, "".join(transcript_parts)

            t1 = time.monotonic()
            out2, lines2 = _shell_exec_command(port, "perf printbuf", timeout_s=15.0)
            transcript_parts.append(out2)
            dt2 = round(time.monotonic() - t1, 2)

            buf_lines: list[str] = []
            length = -1
            for ln in lines2:
                m = re.match(r"Perf buf length (\d+)", ln)
                if m:
                    length = int(m.group(1))
                    buf_lines = []
                    continue
                if length >= 0:
                    if ln.startswith("uart:~$"):
                        break
                    if re.fullmatch(r"[0-9a-fA-F]+", ln):
                        buf_lines.append(ln)

            ok_buf = False
            buf_err = ""
            if length <= 0:
                buf_err = f"Invalid or zero Perf buf length ({length})"
            elif length != len(buf_lines):
                buf_err = f"Perf buf length mismatch: header={length}, lines={len(buf_lines)}"
            else:
                i = 0
                ok_walk = True
                while i < length:
                    i += int(buf_lines[i], 16) + 1
                    if i > length:
                        ok_walk = False
                        buf_err = f"Corrupt perf sample frame at index {i} > {length}"
                        break
                ok_buf = ok_walk

            subcases.append(
                {
                    "identifier": "perf.printbuf",
                    "status": "passed" if ok_buf else "failed",
                    "execution_time": f"{dt2:.2f}",
                }
            )
            if not ok_buf:
                return "failed", buf_err, subcases, "".join(transcript_parts)
            return "passed", "", subcases, "".join(transcript_parts)

        # Build list of (subtest_id, command, expected_regex)
        cmds: list[tuple[str, str, str]] = []
        if mode == "pytest_shell":
            cmds = [
                ("test_shell_print_help", "help", r"Available commands:"),
                ("test_shell_print_version", "kernel version", r"Zephyr version"),
            ]
        else:
            raw_cmds = hcfg.get("shell_commands") or []
            if raw_cmds:
                for idx_c, item in enumerate(raw_cmds, start=1):
                    c_str = str(item.get("command", "")).strip()
                    e_str = str(item.get("expected", "")).strip()
                    if c_str:
                        cmds.append((f"shell_cmd_{idx_c}_{sanitize_filename(c_str)}", c_str, e_str))
            elif case_name.startswith("zvisor.sample.shell.shell_module"):
                if case_name.endswith(".minimal"):
                    cmds = [
                        ("shell.demo_ping", "demo ping", r"pong"),
                        ("shell.version", "version", r"Zephyr version"),
                    ]
                else:
                    cmds = [
                        ("shell.help", "help", r"Available commands:"),
                        ("shell.demo_ping", "demo ping", r"pong"),
                        ("shell.version", "version", r"Zephyr version"),
                    ]
            elif case_name.startswith("zvisor.sample.shell.devmem_load"):
                cmds = [
                    ("shell.help", "help", r"devmem"),
                ]
            else:
                cmds = [("shell.help", "help", r"Available commands:")]

        failed_msgs: list[str] = []
        for sid, cmd_str, exp_pat in cmds:
            t0 = time.monotonic()
            out_txt, out_lines = _shell_exec_command(port, cmd_str, timeout_s=10.0)
            dt = round(time.monotonic() - t0, 2)
            transcript_parts.append(out_txt)
            matched = True
            if exp_pat:
                matched = any(re.search(exp_pat, ln) for ln in out_lines)
            subcases.append(
                {
                    "identifier": sid,
                    "status": "passed" if matched else "failed",
                    "execution_time": f"{dt:.2f}",
                }
            )
            if not matched:
                failed_msgs.append(f"'{cmd_str}' missing /{exp_pat}/")

        if failed_msgs:
            return "failed", "; ".join(failed_msgs), subcases, "".join(transcript_parts)
        return "passed", "", subcases, "".join(transcript_parts)
    finally:
        port.close()


DICT_LOG_PREFIX = r"[\s]*\[[0-9,:\. ]+\] "


def _dict_expected_patterns(is_fpu: bool) -> list[tuple[str, re.Pattern]]:
    def lr(level: str, body: str) -> re.Pattern:
        return re.compile(DICT_LOG_PREFIX + rf"<{level}> hello_world: (?:\w+: )?{body}")

    pats: list[tuple[str, re.Pattern]] = [
        ("boot_banner", re.compile(r"[*]{3} Booting Zephyr OS build [0-9a-z.-]+")),
        ("hello_world", re.compile(r"Hello World! [\w-]+")),
        ("err_string", lr("err", "error string")),
        ("dbg_string", lr("dbg", "debug string")),
        ("inf_string", lr("inf", "info string")),
        ("int8_uint8", lr("dbg", "int8_t 1, uint8_t 2")),
        ("int16_uint16", lr("dbg", "int16_t 16, uint16_t 17")),
        ("int32_uint32", lr("dbg", "int32_t 32, uint32_t 33")),
        ("int64_uint64", lr("dbg", "int64_t 64, uint64_t 65")),
        ("char", lr("dbg", "char !")),
        ("static_str", lr("dbg", "s str static str c str")),
        ("dynamic_str", lr("dbg", "d str dynamic str")),
        (
            "mixed_str",
            lr(
                "dbg",
                "mixed str dynamic str --- dynamic str --- another dynamic str --- another dynamic str",
            ),
        ),
        ("mixed_cs", lr("dbg", "mixed c/s ! static str dynamic str static str !")),
        ("pointer", lr("dbg", r"pointer 0x[0-9a-f]+")),
        ("hexdump_header", lr("dbg", "For HeXdUmP!")),
        ("hexdump_line1", re.compile(r"[0-9a-f ]{48,52}[|]HEXDUMP!  HEXDUMP")),
        ("hexdump_line2", re.compile(r"[0-9a-f ]{48,52}[|]@ HEXDUM P#")),
    ]
    if is_fpu:
        pats.append(("fpu_float_double", lr("dbg", r"float 66\.[0-9]+, double 68\.[0-9]+")))
    return pats


def evaluate_dict_logging(
    mode: str,
    case: dict,
    bundle_dir: Path,
    boot_log: Path,
    work_dir: Path,
) -> tuple[str, str, list[dict], str]:
    dict_rel = case.get("dict_relpath") or ""
    dict_json = (bundle_dir / dict_rel).resolve() if dict_rel else None
    parser_py = (bundle_dir / "tools" / "log_dictionary" / "log_parser.py").resolve()
    if dict_json is None or not dict_json.is_file():
        return "failed", "Missing log_dictionary.json in bundle", [], ""
    if not parser_py.is_file():
        return "failed", "Missing bundled log_parser.py in bundle/tools/log_dictionary", [], ""
    if not boot_log.is_file():
        return "failed", "Missing captured serial boot_log", [], ""

    raw_bytes = boot_log.read_bytes()
    hcfg = case.get("harness_config") or {}
    pytest_args = list(hcfg.get("pytest_args") or [])
    is_fpu = "--fpu" in pytest_args
    is_bin = ("--bin" in pytest_args) or (mode == "pytest_dict_uart")

    tmp_in = work_dir / f"{sanitize_filename(case['name'])}.dict_in"
    cmd = [sys.executable, str(parser_py)]

    if mode == "pytest_dict_uart":
        idx = raw_bytes.find(BINARY_SYNC_SEQUENCE)
        if idx < 0:
            return "failed", "Binary dictionary sync sequence not found in serial output", [], ""
        payload = raw_bytes[idx:]
        tmp_in.write_bytes(payload)
        cmd.extend([str(dict_json), str(tmp_in)])
    elif is_bin:
        marker = b"Starting kernel ..."
        idx = raw_bytes.find(marker)
        if idx >= 0:
            nl = raw_bytes.find(b"\n", idx)
            payload = raw_bytes[nl + 1 :] if nl >= 0 else raw_bytes[idx + len(marker) :]
        else:
            payload = raw_bytes
        # Trim leading CR/LF emitted by U-Boot right after Starting kernel ...
        while payload.startswith((b"\r", b"\n")):
            payload = payload[1:]
        tmp_in.write_bytes(payload)
        cmd.extend([str(dict_json), str(tmp_in)])
    else:
        text = raw_bytes.decode("utf-8", errors="replace")
        compact = "".join(ln.strip() for ln in text.splitlines())
        ridx = compact.rfind("##ZLOGV1##")
        if ridx < 0:
            return "failed", "Hex dictionary marker '##ZLOGV1##' not found in serial output", [], ""
        encoded = compact[ridx:]
        tmp_in.write_text(encoded, encoding="utf-8")
        cmd.extend(["--hex", str(dict_json), str(tmp_in)])

    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    decoded = _strip_ansi(res.stdout)
    if res.returncode != 0 and not decoded.strip():
        return "failed", f"log_parser.py failed (rc={res.returncode}): {res.stderr.strip()[:200]}", [], decoded

    patterns = _dict_expected_patterns(is_fpu=is_fpu)
    subcases: list[dict] = []
    missing: list[str] = []
    for pname, rx in patterns:
        ok = rx.search(decoded) is not None
        subcases.append({"identifier": f"dict.{pname}", "status": "passed" if ok else "failed", "execution_time": "0.00"})
        if not ok:
            missing.append(pname)

    if missing:
        return "failed", f"Decoded dictionary log missing: {', '.join(missing[:5])}", subcases, decoded
    return "passed", "", subcases, decoded


def evaluate_console_harness(log_text: str, harness_config: dict) -> tuple[bool, str]:
    regexes = harness_config.get("regex") or []
    if isinstance(regexes, str):
        regexes = [regexes]
    if not regexes:
        return True, ""

    mode = str(harness_config.get("type", "one_line"))
    ordered = bool(harness_config.get("ordered", False))
    lines = log_text.splitlines()

    if mode == "one_line":
        for pat in regexes:
            if any(re.search(pat, ln) for ln in lines):
                return True, ""
        return False, f"Console output did not match any expected regex: {regexes}"

    pos = 0
    for pat in regexes:
        matched_idx = -1
        start_idx = pos if ordered else 0
        for idx in range(start_idx, len(lines)):
            if re.search(pat, lines[idx]):
                matched_idx = idx
                break
        if matched_idx < 0:
            return False, f"Console output missing expected pattern: {pat!r}"
        if ordered:
            pos = matched_idx + 1
    return True, ""


def evaluate_ztest_harness(log_text: str, flash_ok: bool) -> tuple[str, str, list[dict]]:
    subcases = parse_ztest_subcases(log_text)
    if "PROJECT EXECUTION FAILED" in log_text:
        failed_names = [s["identifier"] for s in subcases if s["status"] == "failed"]
        reason = (
            f"Failed subtests: {', '.join(failed_names[:5])}"
            if failed_names
            else "PROJECT EXECUTION FAILED"
        )
        return "failed", reason, subcases
    if "PROJECT EXECUTION SUCCESSFUL" in log_text:
        return "passed", "", subcases
    if "ZEPHYR FATAL ERROR" in log_text:
        return "failed", "Zephyr fatal error on hardware", subcases
    if not flash_ok:
        return "failed", "Hardware boot/test timed out or flash failed", subcases
    return "failed", "Missing PROJECT EXECUTION SUCCESSFUL marker", subcases


def parse_board_list_output(output: str) -> list[tuple[str, str]]:
    """Return list of (board_id, status) parsed from `board list` stdout."""
    boards: list[tuple[str, str]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("-") or stripped.startswith("BOARD"):
            continue
        cols = stripped.split()
        if len(cols) >= 2:
            boards.append((cols[0], cols[1]))
    return boards


def discover_free_boards(
    board_cmd: str,
    pattern: str = DEFAULT_BOARD_PATTERN,
    preferred: list[str] | None = None,
) -> list[str]:
    """Discover all FREE boards matching pattern from `board list`."""
    proc = run_cmd([board_cmd, "list"], check=False)
    parsed = parse_board_list_output(proc.stdout)
    free_set = {bid for bid, st in parsed if st == "FREE"}

    if preferred:
        chosen = [b for b in preferred if b in free_set]
        if chosen:
            return chosen
        status_map = {bid: st for bid, st in parsed}
        details = ", ".join(f"{b}={status_map.get(b, 'NOT_FOUND')}" for b in preferred)
        raise RuntimeError(f"None of the requested boards are FREE ({details}).")

    matched = [bid for bid, st in parsed if st == "FREE" and fnmatch.fnmatchcase(bid, pattern)]
    # Prefer ROCK 5B+ first, then ROCK 5B slots in lexical order
    matched.sort(key=lambda b: (0 if "plus" in b else 1, b))
    if not matched:
        raise RuntimeError(
            f"No FREE boards matching {pattern!r} found in '{board_cmd} list':\n{proc.stdout}"
        )
    return matched


def check_board_free(board_cmd: str, board_id: str) -> None:
    proc = run_cmd([board_cmd, "list"], check=False)
    for bid, status in parse_board_list_output(proc.stdout):
        if bid == board_id:
            if status != "FREE":
                raise RuntimeError(
                    f"Board {board_id} is currently {status} (not FREE); aborting to avoid conflict."
                )
            return
    raise RuntimeError(f"Board {board_id} not found in '{board_cmd} list':\n{proc.stdout}")


def acquire_board(board_cmd: str, board_id: str) -> str:
    check_board_free(board_cmd, board_id)
    proc = run_cmd([board_cmd, "acquire", board_id, "--no-screen"], check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to acquire {board_id}:\n{proc.stdout}")
    m = SESSION_RE.search(proc.stdout)
    session_id = m.group(1) if m else ""
    print(f"Acquired {board_id} (session={session_id or 'unknown'})", flush=True)
    return session_id


def release_board(board_cmd: str, board_id: str, session_id: str) -> None:
    if session_id:
        st = run_cmd([board_cmd, "status", board_id], check=False)
        if session_id not in st.stdout:
            print(
                f"WARNING: Skipping release of {board_id}; active session does not match {session_id}.",
                file=sys.stderr,
                flush=True,
            )
            return
    proc = run_cmd([board_cmd, "release", board_id], check=False)
    if proc.returncode == 0:
        print(f"Released {board_id} cleanly.", flush=True)
    else:
        print(f"WARNING: release {board_id} returned {proc.returncode}:\n{proc.stdout}", file=sys.stderr)


def _git_extraheader(repo_dir: Path) -> str:
    return run_cmd(
        ["git", "-C", str(repo_dir), "config", "--get", "http.https://github.com/.extraheader"],
        check=False,
    ).stdout.strip()


def _recompute_summary(testsuites: list[dict]) -> dict:
    total = len(testsuites)
    passed = sum(1 for t in testsuites if t.get("status") == "passed")
    failed = sum(1 for t in testsuites if t.get("status") == "failed")
    error = sum(1 for t in testsuites if t.get("status") == "error")
    not_run = sum(1 for t in testsuites if t.get("status") not in ("passed", "failed", "error"))
    sub_passed = 0
    sub_total = 0
    for t in testsuites:
        for sc in t.get("testcases") or []:
            st = sc.get("status")
            if st == "passed":
                sub_passed += 1
            if st in ("passed", "failed", "error"):
                sub_total += 1
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "error": error,
        "not_run": not_run,
        "pass_rate": round(100.0 * passed / total, 2) if total else 0.0,
        "subtests_passed": sub_passed,
        "subtests_total": sub_total,
    }


def push_results_to_branch(
    repo_dir: Path,
    remote: str,
    branch: str,
    twister_json: Path,
    meta_json: Path,
    history_json: Path,
    work_dir: Path,
    meta: dict,
    merge_remote: bool = False,
) -> None:
    sync_dir = work_dir / "hw-results-sync"
    if sync_dir.exists():
        shutil.rmtree(sync_dir)
    sync_dir.mkdir(parents=True, exist_ok=True)
    try:
        _push_results_to_branch_impl(
            sync_dir=sync_dir,
            repo_dir=repo_dir,
            remote=remote,
            branch=branch,
            twister_json=twister_json,
            meta_json=meta_json,
            history_json=history_json,
            meta=meta,
            merge_remote=merge_remote,
        )
    finally:
        shutil.rmtree(sync_dir, ignore_errors=True)


def _push_results_to_branch_impl(
    sync_dir: Path,
    repo_dir: Path,
    remote: str,
    branch: str,
    twister_json: Path,
    meta_json: Path,
    history_json: Path,
    meta: dict,
    merge_remote: bool = False,
) -> None:
    remote_url = run_cmd(["git", "-C", str(repo_dir), "remote", "get-url", remote]).stdout.strip()
    extraheader = _git_extraheader(repo_dir)
    git_auth_prefix = (
        ["git", "-c", f"http.https://github.com/.extraheader={extraheader}"]
        if extraheader
        else ["git"]
    )
    print(f"Syncing hardware results to {remote_url} branch '{branch}' (merge={merge_remote})...", flush=True)

    clone_proc = run_cmd(
        [*git_auth_prefix, "clone", "--depth=1", "--branch", branch, "--single-branch", remote_url, str(sync_dir)],
        check=False,
    )
    if clone_proc.returncode != 0:
        if sync_dir.exists():
            shutil.rmtree(sync_dir)
        sync_dir.mkdir(parents=True, exist_ok=True)
        run_cmd(["git", "-C", str(sync_dir), "init"])
        run_cmd(["git", "-C", str(sync_dir), "checkout", "--orphan", branch])
        run_cmd(["git", "-C", str(sync_dir), "remote", "add", "origin", remote_url])

    if extraheader:
        run_cmd(
            ["git", "-C", str(sync_dir), "config", "http.https://github.com/.extraheader", extraheader],
            check=False,
        )

    dst_dir = sync_dir / "rock5b"
    dst_dir.mkdir(parents=True, exist_ok=True)

    new_twister = json.loads(twister_json.read_text(encoding="utf-8"))
    new_meta = dict(meta)
    final_twister = new_twister

    if merge_remote and (dst_dir / "twister.json").is_file():
        try:
            prev_twister = json.loads((dst_dir / "twister.json").read_text(encoding="utf-8"))
            prev_suites = list(prev_twister.get("testsuites") or [])
        except Exception:
            prev_suites = []
        merged_by_name: dict[str, dict] = {}
        order: list[str] = []
        for ts in prev_suites:
            nm = ts.get("name")
            if nm:
                if nm not in merged_by_name:
                    order.append(nm)
                merged_by_name[nm] = ts
        for ts in new_twister.get("testsuites") or []:
            nm = ts.get("name")
            if nm:
                if nm not in merged_by_name:
                    order.append(nm)
                merged_by_name[nm] = ts
        merged_suites = [merged_by_name[nm] for nm in order]
        final_twister = {
            "environment": new_twister.get("environment") or {},
            "testsuites": merged_suites,
        }
        new_meta["summary"] = _recompute_summary(merged_suites)

    # Merge with remote history if present before updating
    prev_hist_path = dst_dir / "history.json"
    history: list[dict] = []
    if prev_hist_path.is_file():
        try:
            loaded = json.loads(prev_hist_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        except Exception:
            history = []

    s = new_meta.get("summary", {})
    hist_entry = {
        "date": new_meta.get("run_date", ""),
        "zephyr_sha": new_meta.get("zephyr_sha", "unknown"),
        "repo_sha": new_meta.get("repo_sha", "unknown"),
        "total": s.get("total", 0),
        "passed": s.get("passed", 0),
        "failed": s.get("failed", 0),
        "error": s.get("error", 0),
        "not_run": s.get("not_run", 0),
        "pass_rate": s.get("pass_rate", 0.0),
        "run_url": new_meta.get("run_url", ""),
    }
    history = [h for h in history if h.get("date") != hist_entry["date"]]
    history.append(hist_entry)
    history = sorted(history, key=lambda h: h.get("date", ""))[-90:]

    (dst_dir / "twister.json").write_text(json.dumps(final_twister, indent=2), encoding="utf-8")
    (dst_dir / "meta.json").write_text(json.dumps(new_meta, indent=2), encoding="utf-8")
    (dst_dir / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")

    # Include the lightweight hw-results workflow so pushing to this orphan branch
    # automatically triggers GitHub Pages regeneration without any PAT.
    wf_src = repo_dir / ".github" / "workflows" / "hw-results-pages.yml"
    add_paths = ["rock5b/twister.json", "rock5b/meta.json", "rock5b/history.json"]
    if wf_src.is_file():
        wf_dst = sync_dir / ".github" / "workflows" / "hw-results-pages.yml"
        wf_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(wf_src, wf_dst)
        add_paths.append(".github/workflows/hw-results-pages.yml")

    # Preserve git author identity from parent repo or fall back to github-actions[bot]
    defaults = {
        "user.name": "github-actions[bot]",
        "user.email": "41898282+github-actions[bot]@users.noreply.github.com",
    }
    for key, fallback in defaults.items():
        val = run_cmd(["git", "-C", str(repo_dir), "config", "--get", key], check=False).stdout.strip()
        if not val:
            val = run_cmd(["git", "config", "--global", "--get", key], check=False).stdout.strip()
        run_cmd(["git", "-C", str(sync_dir), "config", key, val or fallback], check=False)

    run_cmd(["git", "-C", str(sync_dir), "add", *add_paths])
    diff_proc = run_cmd(["git", "-C", str(sync_dir), "diff", "--cached", "--quiet"], check=False)
    if diff_proc.returncode == 0:
        print("No changes to commit on hw-results branch.", flush=True)
        return

    msg = (
        f"rock5b: update hardware results ({new_meta.get('run_date', '')}, "
        f"{s.get('passed', 0)}/{s.get('total', 0)} passed)"
    )
    run_cmd(["git", "-C", str(sync_dir), "commit", "-s", "-m", msg])
    run_cmd(["git", "-C", str(sync_dir), "push", "origin", f"HEAD:refs/heads/{branch}"])
    print(f"Pushed hardware results to {remote}/{branch}.", flush=True)


def serve_preview(preview_dir: Path, port: int) -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(preview_dir))
    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)
    host_ip = "127.0.0.1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.1.1.1", 80))
            host_ip = s.getsockname()[0]
    except OSError:
        pass
    print(
        f"Serving local ZVisor preview from {preview_dir} at http://{host_ip}:{port}/ (Ctrl+C to stop)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _run_case_once(
    *,
    case: dict,
    board_cmd: str,
    board_id: str,
    board_serial_dev: str,
    board_baud: int,
    bundle_dir: Path,
    work_dir: Path,
    boot_log: Path,
    timeout_multiplier: float,
) -> tuple[str, str, float, list[dict], str]:
    """Flash and evaluate a single execution of one case on a specific board."""
    name = case["name"]
    bin_path = (bundle_dir / case["bin_relpath"]).resolve()
    harness = case.get("harness") or "ztest"
    hcfg = case.get("harness_config") or {}
    guest_path = case.get("guest_path") or ""
    mode = classify_case_mode(harness, hcfg, name, guest_path)
    expect_str, fail_str, send_cr_flag, override_timeout = choose_boot_expect(
        harness, hcfg, name, guest_path
    )
    if override_timeout is not None:
        boot_timeout = override_timeout
    else:
        boot_timeout = min(420.0, max(20.0, float(case.get("timeout", 30)) * timeout_multiplier))

    flash_cmd = [
        board_cmd,
        "flash",
        board_id,
        str(bin_path),
        "--opt",
        f"boot_expect={expect_str}",
        "--opt",
        f"boot_fail={fail_str}",
        "--opt",
        f"boot_timeout={boot_timeout:.1f}",
        "--opt",
        f"boot_log={boot_log}",
        "--opt",
        f"send_cr={'1' if send_cr_flag else '0'}",
    ]

    proc = None
    exec_time = 0.0
    log_text = ""
    for attempt in range(1, 3):
        if _CANCEL_EVENT.is_set():
            return "failed", "Cancelled", exec_time, [], log_text
        if boot_log.exists():
            boot_log.unlink()
        t0 = time.monotonic()
        proc = _run_flash_subprocess(flash_cmd)
        exec_time = round(time.monotonic() - t0, 2)
        log_text = (
            boot_log.read_text(encoding="utf-8", errors="replace")
            if boot_log.is_file()
            else proc.stdout
        )
        if attempt == 1 and is_transient_flash_failure(
            proc.returncode, exec_time, proc.stdout, log_text
        ):
            print(
                f"  -> [{board_id}] transient flash/USB error ({exec_time:.2f}s); retrying after 3s...",
                flush=True,
            )
            time.sleep(3.0)
            continue
        break

    assert proc is not None
    subcases: list[dict] = []
    if mode == "ztest":
        status, reason, subcases = evaluate_ztest_harness(log_text, proc.returncode == 0)
    elif mode == "console":
        ok_console, console_reason = evaluate_console_harness(log_text, hcfg)
        if ok_console:
            status, reason = "passed", ""
        elif "ZEPHYR FATAL ERROR" in log_text:
            status, reason = "failed", "Zephyr fatal error on hardware"
        else:
            status, reason = "failed", console_reason
    elif mode in ("shell", "shell_login", "pytest_shell", "pytest_perf"):
        if proc.returncode != 0:
            status, reason = "failed", "Shell prompt did not appear on hardware"
        else:
            t_sh = time.monotonic()
            status, reason, subcases, transcript = run_shell_interaction(
                mode=mode,
                case_name=name,
                hcfg=hcfg,
                serial_dev=board_serial_dev,
                baud=board_baud,
            )
            exec_time = round(exec_time + (time.monotonic() - t_sh), 2)
            if transcript:
                log_text = log_text + transcript
                boot_log.write_text(log_text, encoding="utf-8")
    elif mode in ("pytest_dict_uart", "pytest_dict_log"):
        if proc.returncode != 0:
            status, reason = "failed", f"board flash exited with {proc.returncode}"
        else:
            status, reason, subcases, decoded = evaluate_dict_logging(
                mode=mode,
                case=case,
                bundle_dir=bundle_dir,
                boot_log=boot_log,
                work_dir=work_dir,
            )
            if decoded:
                log_text = f"--- [decoded dictionary logs] ---\n{decoded}\n"
                boot_log.write_text(log_text, encoding="utf-8")
    else:
        status = "passed" if proc.returncode == 0 else "failed"
        reason = "" if status == "passed" else f"board flash exited with {proc.returncode}"

    return status, reason, exec_time, subcases, log_text


def aggregate_benchmark_runs(
    *,
    case_name: str,
    suite: str,
    board_name: str,
    board_id: str,
    run_records: list[dict],
) -> tuple[str, str, float, list[dict], str, list[dict]]:
    """Combine N benchmark run records, compute arithmetic means, and build unified log."""
    total_runs = len(run_records)
    passed_recs = [r for r in run_records if r["status"] == "passed"]
    passed_count = len(passed_recs)
    pgroup, _ = eb.platform_group_for(board_name)
    _, canon = eb.classify_role_and_canonical(case_name, suite)

    per_run_metrics: list[list[dict]] = []
    parts: list[str] = []
    for idx, rec in enumerate(run_records, start=1):
        parts.append(
            f"=== [BENCH RUN {idx}/{total_runs}] (board={board_id}, status={rec['status']}, time={rec['exec_time']:.2f}s) ==="
        )
        parts.append(rec["log_text"].rstrip())
        if rec["status"] == "passed":
            parsed = eb.parse_log_metrics(
                rec["log_text"],
                case_name=case_name,
                canonical_case=canon,
                platform_group=pgroup,
            )
            if parsed:
                per_run_metrics.append(parsed)

    averaged = eb.average_metric_runs(per_run_metrics) if per_run_metrics else []
    parts.append(
        f"=== [BENCH AVG SUMMARY: {passed_count}/{total_runs} PASSED, board={board_id}] ==="
    )
    for m in averaged:
        vals_str = ",".join(f"{v:g}" for v in m.get("run_values") or [])
        parts.append(
            f"AVG | {m['metric']} = {m['value']:g} {m['unit']} "
            f"(runs={m['runs']}, min={m['run_min']:g}, max={m['run_max']:g}, "
            f"stdev={m['run_stdev']:g}, samples=[{vals_str}])"
        )
    combined_log = "\n".join(parts) + "\n"

    total_exec = round(sum(float(r["exec_time"]) for r in run_records), 2)
    last_subcases = passed_recs[-1]["subcases"] if passed_recs else (run_records[-1]["subcases"] if run_records else [])

    majority = (total_runs + 1) // 2
    if passed_count == total_runs and total_runs > 0:
        status, reason = "passed", ""
    elif passed_count >= majority and passed_count > 0:
        status = "passed"
        reason = f"{passed_count}/{total_runs} benchmark runs passed (averaged over {passed_count} passing runs)"
    else:
        failed_reasons = [r["reason"] for r in run_records if r["status"] != "passed" and r.get("reason")]
        status = "failed"
        reason = (
            f"Only {passed_count}/{total_runs} benchmark runs passed"
            + (f": {failed_reasons[0]}" if failed_reasons else "")
        )

    return status, reason, total_exec, last_subcases, combined_log, averaged


def format_bench_avg_brief(averaged: list[dict], max_items: int = 3) -> str:
    if not averaged:
        return ""
    bits = []
    for m in averaged[:max_items]:
        bits.append(f"{m['metric']}={m['value']:g} {m['unit']} (avg/{m['runs']}x, σ={m['run_stdev']:g})")
    if len(averaged) > max_items:
        bits.append(f"+{len(averaged) - max_items} more")
    return " | " + "; ".join(bits)


def validate_checkpoint(meta: dict, report: dict, manifest: dict, board_id: str, build_url: str,
                        retry_failed: bool = False) -> None:
    if manifest.get("run_url") != build_url or meta.get("board_id") != board_id:
        raise ValueError("Checkpoint board or source build does not match")
    if report["environment"]["board_id"] != board_id:
        raise ValueError("Twister board does not match")
    for field in ("zephyr_sha", "repo_sha", "board"):
        if not manifest.get(field) or meta.get(field) != manifest[field]:
            raise ValueError(f"Checkpoint {field} does not match the bundle")
    if report["environment"]["zephyr_sha"] != manifest["zephyr_sha"]:
        raise ValueError("Twister revision does not match")
    completed = [ts["name"] for ts in report["testsuites"]]
    expected = [case["name"] for case in manifest["cases"]]
    if not completed or completed != expected[:len(completed)]:
        raise ValueError("Checkpoint does not match the ordered full run")
    if len(completed) != meta["summary"]["total"]:
        raise ValueError("Incomplete checkpoint")
    if len(completed) == len(expected) and not retry_failed:
        raise ValueError("Run already complete, publish its artifact instead")


def recovery_plan(cases: list[dict], previous: list[dict], primary: str, workers: list[str]) -> dict:
    """Keep retries on the original board and split untested guests among compatible boards."""
    boards = workers or [primary]
    plan = {board: [] for board in [primary, *workers]}
    if len(plan) != 1 + len(workers):
        raise ValueError("Each physical board may only be assigned once")
    previous_by_name = {ts["name"]: ts for ts in previous}
    pending = 0
    for case in cases:
        name = case["name"]
        if name in previous_by_name:
            if previous_by_name[name]["status"] in ("failed", "error"):
                plan[primary].append(name)
        elif case["profile"].startswith("1vcpu") and case["suite"] in ("subsys", "ztest"):
            plan[boards[pending % len(boards)]].append(name)
            pending += 1
        else:
            plan[primary].append(name)
    if any(any(ch in name for ch in "*?[") for names in plan.values() for name in names):
        raise ValueError("Recovery requires literal case names")
    return {board: names for board, names in plan.items() if names}


def run_recovery(args, cases: list[dict], previous: list[dict], bundle: Path,
                 work_dir: Path, logs_dir: Path) -> None:
    plan = recovery_plan(cases, previous, args.board_id, args.pending_boards)
    if not plan:
        raise ValueError("No failed or pending cases to run")
    for board, names in plan.items():
        check_board_free(args.board_cmd, board)
        print(f"{board}: {len(names)} selected", flush=True)

    def execute(board, names):
        dest = work_dir / board
        cmd = [
            sys.executable, str(Path(__file__).resolve()), "--board-cmd", args.board_cmd,
            "--board-id", board, "--bundle-dir", str(bundle), "--out-dir", str(dest),
            "--work-dir", str(dest / "work"), "--run-url", args.run_url,
            "--timeout-multiplier", str(args.timeout_multiplier), "--sync-every", "5",
            "--bench-runs", str(max(1, int(getattr(args, "bench_runs", 1)))),
            "--cases", *names,
        ]
        subprocess.run(cmd, check=True)
        report = json.loads((dest / "twister.json").read_text(encoding="utf-8"))
        if report["environment"]["board_id"] != board or [ts["name"] for ts in report["testsuites"]] != names:
            raise ValueError(f"Unexpected results from {board}")
        return report["testsuites"]

    results = {ts["name"]: ts for ts in previous}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(plan)) as pool:
        futures = {board: pool.submit(execute, board, names) for board, names in plan.items()}
        for board, future in futures.items():
            for ts in future.result():
                name = ts["name"]
                ts["board_id"] = board
                results[name] = ts
                log = f"{sanitize_filename(name)}.log"
                src = work_dir / board / "logs" / log
                if src.is_file():
                    shutil.copy2(src, logs_dir / log)
                else:
                    (logs_dir / log).unlink(missing_ok=True)
    if len(results) != len(cases):
        raise ValueError("Incomplete recovery, refusing to publish")
    previous[:] = [results[case["name"]] for case in cases]


def main() -> None:
    repo_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Run ZVisor ROCK 5B/5B+ images via minilab board farm CLI, average multi-run benchmarks, collect twister.json, preview locally, and optionally push to hw-results."
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--bundle-dir", type=Path, help="Local extracted bundle directory containing manifest.json")
    src_group.add_argument("--bundle-tar", type=Path, help="Local bundle .tar.gz archive")
    src_group.add_argument("--from-release", action="store_true", help="Download latest bundle from GitHub Releases")

    parser.add_argument("--release-url", default=DEFAULT_RELEASE_URL)
    parser.add_argument("--download-dir", type=Path, help="Keep partial releases across runner checkouts")
    parser.add_argument("--bundle-sha256", default="", help="Expected SHA-256 for verified resume")
    parser.add_argument(
        "--download-retries",
        type=int,
        default=DEFAULT_DOWNLOAD_RETRIES,
        help="Number of retry attempts when downloading the release bundle",
    )
    parser.add_argument(
        "--download-connect-timeout",
        type=int,
        default=DEFAULT_DOWNLOAD_CONNECT_TIMEOUT,
        help="TCP/TLS connect timeout in seconds for bundle download",
    )
    parser.add_argument(
        "--download-max-time",
        type=int,
        default=DEFAULT_DOWNLOAD_MAX_TIME,
        help="Per-attempt maximum transfer duration in seconds for bundle download",
    )
    parser.add_argument(
        "--download-retry-delay",
        type=float,
        default=DEFAULT_DOWNLOAD_RETRY_DELAY,
        help="Initial backoff delay in seconds between failed bundle downloads",
    )
    parser.add_argument(
        "--download-max-retry-delay",
        type=float,
        default=DEFAULT_DOWNLOAD_MAX_RETRY_DELAY,
        help="Maximum backoff delay cap in seconds between failed bundle downloads",
    )
    parser.add_argument(
        "--board-id",
        default="radxa-rock-5b-plus-00",
        help="Single board ID, or 'auto' to pick 1 FREE matching board from the farm",
    )
    parser.add_argument(
        "--board-ids",
        nargs="+",
        default=None,
        help="Optional board ID list, or 'auto' to select up to --max-boards FREE matching boards",
    )
    parser.add_argument(
        "--max-boards",
        type=int,
        default=1,
        help="Maximum number of FREE boards to acquire when using 'auto' selection (default: 1)",
    )
    parser.add_argument(
        "--board-pattern",
        default=DEFAULT_BOARD_PATTERN,
        help="Glob pattern used with 'auto' board selection (default: radxa-rock-5b*)",
    )
    parser.add_argument(
        "--board-exclude",
        nargs="*",
        default=None,
        help="Board ID(s) to exclude when using 'auto' board discovery (e.g. radxa-rock-5b-01)",
    )
    parser.add_argument(
        "--bench-board-id",
        default="",
        help="Optional single board ID to pin benchmark work units while functional cases fan out across all boards",
    )
    parser.add_argument(
        "--bench-runs",
        type=int,
        default=1,
        help="Number of repeated runs to execute and average for benchmark cases (non-benchmark cases always run once)",
    )
    parser.add_argument(
        "--bench-runs-mode",
        choices=["tiered", "uniform"],
        default="tiered",
        help="tiered (default): repeat core micro-benchmarks N times and long multi-period upstream benchmarks 1x; uniform: repeat all benchmarks N times",
    )
    parser.add_argument("--board-cmd", default="board")
    parser.add_argument("--out-dir", type=Path, default=repo_dir / "rock5b-results")
    parser.add_argument("--work-dir", type=Path, default=repo_dir / ".work-rock5b-run")
    parser.add_argument("--suites", nargs="*", default=None, help="Optional suite name filter (e.g. smoke arch kernel)")
    parser.add_argument("--exclude-suites", nargs="*", default=None, help="Optional suite name(s) to exclude")
    parser.add_argument("--cases", nargs="*", default=None, help="Optional case name or glob filter")
    parser.add_argument("--resume", action="store_true", help="Skip cases already present in out-dir/twister.json")
    parser.add_argument("--resume-build-url", help="Require a full checkpoint matching this build URL")
    parser.add_argument("--retry-failed", action="store_true", help="Retry failures during a verified resume")
    parser.add_argument("--pending-boards", nargs="+", choices=["radxa-rock-5b-00", "radxa-rock-5b-01"],
                        default=[], help="Run untested single-vCPU subsystem cases on these boards")
    parser.add_argument("--sync-every", type=int, default=0, help="Checkpoint and optionally push results every N cases")
    parser.add_argument("--merge-remote", action="store_true", help="Merge results into existing hw-results rock5b/twister.json instead of replacing")
    parser.add_argument("--run-url", default="", help="Optional CI run URL to record in meta.json")
    parser.add_argument("--timeout-multiplier", type=float, default=1.0)
    parser.add_argument("--skip-acquire", action="store_true")
    parser.add_argument("--preview-dir", type=Path, default=None, help="Generate local static dashboard preview")
    parser.add_argument("--qemu-latest-url", default="", help="Optional published QEMU latest.json URL to merge in preview")
    parser.add_argument("--serve-port", type=int, default=0, help="Serve --preview-dir on this TCP port")
    parser.add_argument("--push-results", action="store_true", help="Push results to upstream hw-results branch")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--results-branch", default="hw-results")
    args = parser.parse_args()
    if args.retry_failed and not args.resume_build_url:
        parser.error("--retry-failed requires --resume-build-url")
    if args.pending_boards and not args.retry_failed:
        parser.error("--pending-boards requires --retry-failed")

    bench_runs = max(1, int(args.bench_runs))
    out_dir = args.out_dir.resolve()
    work_dir = args.work_dir.resolve()
    logs_dir = out_dir / "logs"
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    if args.bundle_dir is not None:
        bundle_dir = args.bundle_dir.resolve()
    elif args.bundle_tar is not None:
        bundle_dir = extract_bundle(args.bundle_tar.resolve(), work_dir / "bundle")
    else:
        tar_path = download_release_bundle(
            args.release_url,
            (args.download_dir or work_dir) / "zvisor-rock5b-bundle.tar.gz",
            retries=args.download_retries,
            connect_timeout=args.download_connect_timeout,
            max_time=args.download_max_time,
            retry_delay=args.download_retry_delay,
            max_retry_delay=args.download_max_retry_delay,
            expected_sha256=args.bundle_sha256,
        )
        bundle_dir = extract_bundle(tar_path, work_dir / "bundle")

    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    board_name = manifest.get("board", "rock_5b_plus/rk3588/smp")
    cases = list(manifest.get("cases") or [])
    if args.suites:
        want_suites = set(args.suites)
        cases = [c for c in cases if c.get("suite") in want_suites]
    if args.exclude_suites:
        drop_suites = set(args.exclude_suites)
        cases = [c for c in cases if c.get("suite") not in drop_suites]
    if args.cases:
        patterns = list(args.cases)
        cases = [
            c for c in cases
            if any(c.get("name") == p or fnmatch.fnmatchcase(c.get("name", ""), p) for p in patterns)
        ]
    if not cases:
        print("ERROR: No cases found in bundle matching selection.", file=sys.stderr)
        sys.exit(2)

    twister_json = out_dir / "twister.json"
    meta_json = out_dir / "meta.json"
    history_json = out_dir / "history.json"

    case_order = {c["name"]: i for i, c in enumerate(cases)}
    results_by_name: dict[str, dict] = {}
    done_names: set[str] = set()
    if args.resume_build_url:
        if not args.resume or args.suites or args.cases:
            parser.error("--resume-build-url requires --resume without case or suite filters")
        if not twister_json.is_file():
            raise FileNotFoundError(twister_json)
    if args.resume and twister_json.is_file():
        try:
            prev = json.loads(twister_json.read_text(encoding="utf-8"))
            if args.resume_build_url:
                meta = json.loads(meta_json.read_text(encoding="utf-8"))
                validate_checkpoint(meta, prev, manifest, args.board_id, args.resume_build_url,
                                    args.retry_failed)
            for ts in prev.get("testsuites") or []:
                nm = ts.get("name")
                if nm:
                    results_by_name[nm] = ts
                    done_names.add(nm)
            print(f"Resuming: loaded {len(done_names)} completed cases from {twister_json}", flush=True)
        except Exception as exc:
            if args.resume_build_url:
                raise
            print(f"WARNING: Could not read {twister_json} for --resume: {exc}", file=sys.stderr)

    # Resolve candidate board list and acquisition cap (default: 1 free board when using 'auto')
    max_boards = max(1, int(args.max_boards))
    excluded_boards = {
        tok
        for item in (args.board_exclude or [])
        for tok in item.replace(",", " ").split()
        if tok
    }
    if args.board_ids:
        raw_ids: list[str] = []
        for item in args.board_ids:
            raw_ids.extend(tok for tok in item.replace(",", " ").split() if tok)
        if len(raw_ids) == 1 and raw_ids[0].lower() == "auto":
            target_boards = [
                b for b in discover_free_boards(args.board_cmd, pattern=args.board_pattern)
                if b not in excluded_boards
            ]
            acquire_limit = max_boards
        else:
            target_boards = raw_ids
            acquire_limit = len(raw_ids)
    elif args.board_id.strip().lower() == "auto":
        target_boards = [
            b for b in discover_free_boards(args.board_cmd, pattern=args.board_pattern)
            if b not in excluded_boards
        ]
        acquire_limit = max_boards
    else:
        target_boards = [args.board_id]
        acquire_limit = 1
    if not target_boards:
        raise RuntimeError(
            f"No eligible FREE boards remain after exclusions ({sorted(excluded_boards)})."
        )

    primary_board_id = target_boards[0]
    active_boards: list[str] = []

    def ordered_testsuites() -> list[dict]:
        known = [results_by_name[c["name"]] for c in cases if c["name"] in results_by_name]
        extra = [ts for nm, ts in results_by_name.items() if nm not in case_order]
        return extra + known

    def write_outputs() -> dict:
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        now_cst = now_utc + datetime.timedelta(hours=8)
        run_date = now_cst.strftime("%Y-%m-%d")
        ts_list = ordered_testsuites()
        summary = _recompute_summary(ts_list)
        used_boards = active_boards or target_boards
        twister_payload = {
            "environment": {
                "board": board_name,
                "board_id": primary_board_id,
                "board_ids": used_boards,
                "bench_runs": bench_runs,
                "host": socket.gethostname(),
                "zephyr_sha": manifest.get("zephyr_sha", "unknown"),
            },
            "testsuites": ts_list,
        }
        twister_json.write_text(json.dumps(twister_payload, indent=2), encoding="utf-8")
        meta = {
            "target_id": "rock5b",
            "label": "ROCK 5B+ (HW)",
            "board": board_name,
            "board_id": primary_board_id,
            "board_ids": used_boards,
            "bench_runs": bench_runs,
            "runner_host": socket.gethostname(),
            "run_date": run_date,
            "generated_at_utc": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
            "generated_at_cst": now_cst.strftime("%Y-%m-%d %H:%M UTC+8"),
            "zephyr_sha": manifest.get("zephyr_sha", "unknown"),
            "repo_sha": manifest.get("repo_sha", "unknown"),
            "run_url": args.run_url or manifest.get("run_url", ""),
            "summary": summary,
        }
        meta_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        history_entry = [
            {
                "date": run_date,
                "zephyr_sha": meta["zephyr_sha"],
                "repo_sha": meta["repo_sha"],
                "total": summary["total"],
                "passed": summary["passed"],
                "failed": summary["failed"],
                "error": summary["error"],
                "not_run": summary["not_run"],
                "pass_rate": summary["pass_rate"],
                "run_url": meta["run_url"],
            }
        ]
        history_json.write_text(json.dumps(history_entry, indent=2), encoding="utf-8")
        return meta

    if args.retry_failed:
        prev_list = ordered_testsuites()
        run_recovery(args, cases, prev_list, bundle_dir, work_dir, logs_dir)
        results_by_name.clear()
        for ts in prev_list:
            results_by_name[ts["name"]] = ts
        meta = write_outputs()
        print(f"Recovered hardware run: {meta['summary']}", flush=True)
        return

    acquired_sessions: dict[str, str] = {}
    board_serial_map: dict[str, tuple[str, int]] = {}
    results_lock = threading.Lock()
    executed_since_sync = 0
    progress_counter = 0
    total_cases = len(cases)
    bench_summary_rows: list[tuple[str, str, list[dict]]] = []
    cancel_signum: int | None = None
    _CANCEL_EVENT.clear()

    def _on_cancel_signal(signum: int, _frame) -> None:
        nonlocal cancel_signum
        cancel_signum = signum
        _CANCEL_EVENT.set()
        with _ACTIVE_CHILD_LOCK:
            procs = list(_ACTIVE_CHILD_PROCS.values())
        for proc in procs:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass
        raise _CancelRequested(signum)

    prev_sigint = signal.getsignal(signal.SIGINT)
    prev_sigterm = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGINT, _on_cancel_signal)
    signal.signal(signal.SIGTERM, _on_cancel_signal)

    def _record_result(entry: dict, avg_metrics: list[dict] | None = None) -> None:
        nonlocal executed_since_sync
        with results_lock:
            results_by_name[entry["name"]] = entry
            done_names.add(entry["name"])
            if avg_metrics:
                bench_summary_rows.append((entry["name"], entry.get("board_id", primary_board_id), avg_metrics))
            executed_since_sync += 1
            if args.sync_every > 0 and executed_since_sync >= args.sync_every:
                ck_meta = write_outputs()
                if args.push_results:
                    push_results_to_branch(
                        repo_dir=repo_dir,
                        remote=args.remote,
                        branch=args.results_branch,
                        twister_json=twister_json,
                        meta_json=meta_json,
                        history_json=history_json,
                        work_dir=work_dir,
                        meta=ck_meta,
                        merge_remote=args.merge_remote,
                    )
                executed_since_sync = 0

    def _run_case_on_board(case: dict, board_id: str) -> None:
        nonlocal progress_counter
        name = case["name"]
        suite = case["suite"]
        with results_lock:
            progress_counter += 1
            idx = progress_counter
            already_done = name in done_names
        if already_done:
            print(f"[{idx}/{total_cases}] [{board_id}] {name}: SKIP (already completed)", flush=True)
            return

        safe = sanitize_filename(name)
        build_time = str(case.get("build_time") or "0.00")
        if case.get("build_status") != "built" or not case.get("bin_relpath"):
            print(f"[{idx}/{total_cases}] [{board_id}] {name}: BUILD ERROR", flush=True)
            _record_result(
                {
                    "name": name,
                    "path": case.get("path") or suite,
                    "platform": board_name,
                    "board_id": board_id,
                    "status": "error",
                    "reason": case.get("build_reason") or "Build failed",
                    "execution_time": "0.00",
                    "build_time": build_time,
                    "testcases": [],
                }
            )
            return

        serial_dev, baud = board_serial_map.get(board_id, ("", 1500000))
        n_runs = effective_bench_runs(name, suite, bench_runs, mode=args.bench_runs_mode)
        boot_log = logs_dir / f"{safe}.log"

        if n_runs > 1:
            print(
                f"[{idx}/{total_cases}] [{board_id}] Running {name} ({suite}, benchmark {n_runs}x avg)...",
                flush=True,
            )
            run_records: list[dict] = []
            for r_idx in range(1, n_runs + 1):
                if _CANCEL_EVENT.is_set():
                    return
                iter_log = logs_dir / f"{safe}.run{r_idx}.log"
                st, rsn, dt, sc, txt = _run_case_once(
                    case=case,
                    board_cmd=args.board_cmd,
                    board_id=board_id,
                    board_serial_dev=serial_dev,
                    board_baud=baud,
                    bundle_dir=bundle_dir,
                    work_dir=work_dir,
                    boot_log=iter_log,
                    timeout_multiplier=args.timeout_multiplier,
                )
                run_records.append(
                    {
                        "status": st,
                        "reason": rsn,
                        "exec_time": dt,
                        "subcases": sc,
                        "log_text": txt,
                    }
                )
                print(
                    f"  -> [{board_id}] run {r_idx}/{n_runs}: {st.upper()} ({dt:.2f}s"
                    + (f", reason: {rsn}" if rsn else "")
                    + ")",
                    flush=True,
                )

            status, reason, exec_time, subcases, log_text, averaged = aggregate_benchmark_runs(
                case_name=name,
                suite=suite,
                board_name=board_name,
                board_id=board_id,
                run_records=run_records,
            )
            boot_log.write_text(log_text, encoding="utf-8")
            passed_runs = sum(1 for r in run_records if r["status"] == "passed")
            brief = format_bench_avg_brief(averaged)
            print(
                f"  => [{board_id}] {name}: {status.upper()} ({passed_runs}/{n_runs} runs, total {exec_time:.2f}s){brief}",
                flush=True,
            )
            log_tail = "\n".join(log_text.splitlines()[-60:])
            entry = {
                "name": name,
                "path": case.get("path") or suite,
                "platform": board_name,
                "board_id": board_id,
                "profile": case.get("profile", ""),
                "guest_path": case.get("guest_path", ""),
                "extra_args": case.get("extra_args") or [],
                "status": status,
                "reason": reason,
                "execution_time": f"{exec_time:.2f}",
                "build_time": build_time,
                "bench_runs": n_runs,
                "bench_runs_passed": passed_runs,
                "bench_metrics_avg": {
                    m["metric"]: {
                        "value": m["value"],
                        "unit": m["unit"],
                        "runs": m["runs"],
                        "min": m["run_min"],
                        "max": m["run_max"],
                        "stdev": m["run_stdev"],
                        "values": m["run_values"],
                    }
                    for m in averaged
                },
                "testcases": subcases,
                "log_tail": log_tail,
            }
            _record_result(entry, avg_metrics=averaged)
            return

        print(f"[{idx}/{total_cases}] [{board_id}] Running {name} ({suite}, {case.get('profile', '')})...", flush=True)
        status, reason, exec_time, subcases, log_text = _run_case_once(
            case=case,
            board_cmd=args.board_cmd,
            board_id=board_id,
            board_serial_dev=serial_dev,
            board_baud=baud,
            bundle_dir=bundle_dir,
            work_dir=work_dir,
            boot_log=boot_log,
            timeout_multiplier=args.timeout_multiplier,
        )
        if _CANCEL_EVENT.is_set():
            return

        sub_p = sum(1 for sc in subcases if sc.get("status") == "passed")
        sub_t = sum(1 for sc in subcases if sc.get("status") in ("passed", "failed", "error"))
        print(
            f"  -> [{board_id}] {status.upper()} ({exec_time:.2f}s"
            + (f", subtests {sub_p}/{sub_t}" if sub_t else "")
            + (f", reason: {reason}" if reason else "")
            + ")",
            flush=True,
        )
        log_tail = "\n".join(log_text.splitlines()[-60:])
        _record_result(
            {
                "name": name,
                "path": case.get("path") or suite,
                "platform": board_name,
                "board_id": board_id,
                "profile": case.get("profile", ""),
                "guest_path": case.get("guest_path", ""),
                "extra_args": case.get("extra_args") or [],
                "status": status,
                "reason": reason,
                "execution_time": f"{exec_time:.2f}",
                "build_time": build_time,
                "testcases": subcases,
                "log_tail": log_tail,
            }
        )

    try:
        # Acquire up to acquire_limit FREE board(s) (default: 1 free board in 'auto' mode)
        for bid in target_boards:
            if len(active_boards) >= acquire_limit:
                break
            if not args.skip_acquire:
                try:
                    sid = acquire_board(args.board_cmd, bid)
                    acquired_sessions[bid] = sid
                    active_boards.append(bid)
                    if sid and os.environ.get("ZVISOR_SESSION_DIR"):
                        sessions = Path(os.environ["ZVISOR_SESSION_DIR"])
                        sessions.mkdir(parents=True, exist_ok=True)
                        (sessions / sanitize_filename(bid)).write_text(sid, encoding="utf-8")
                except RuntimeError as exc:
                    if len(target_boards) > 1:
                        print(f"WARNING: Skipping unavailable board {bid}: {exc}", file=sys.stderr, flush=True)
                        continue
                    raise
            else:
                active_boards.append(bid)
            board_serial_map[bid] = get_board_serial_info(args.board_cmd, bid)

        if not active_boards:
            raise RuntimeError(f"Failed to acquire any board from pool: {target_boards}")
        primary_board_id = active_boards[0]

        work_units = build_work_units(cases)
        bench_pin = args.bench_board_id.strip()
        if bench_pin and bench_pin not in active_boards:
            print(
                f"WARNING: --bench-board-id={bench_pin} not in active pool {active_boards}; using pool scheduling.",
                file=sys.stderr,
                flush=True,
            )
            bench_pin = ""

        n_bench_cases = sum(len(u) for is_b, u in work_units if is_b)
        print(
            f"Hardware farm ready: {len(active_boards)} board(s) {active_boards} | "
            f"{total_cases} case(s) ({n_bench_cases} benchmark @ {bench_runs}x avg, "
            f"{total_cases - n_bench_cases} functional @ 1x)",
            flush=True,
        )

        if len(active_boards) == 1:
            bid = active_boards[0]
            for _, unit_cases in work_units:
                for c in unit_cases:
                    if _CANCEL_EVENT.is_set():
                        break
                    _run_case_on_board(c, bid)
        else:
            pinned_q: queue.Queue[list[dict]] = queue.Queue()
            shared_q: queue.Queue[list[dict]] = queue.Queue()
            for is_b, unit_cases in work_units:
                if is_b and bench_pin:
                    pinned_q.put(unit_cases)
                else:
                    shared_q.put(unit_cases)

            worker_errors: list[tuple[str, BaseException]] = []

            def _worker(bid: str) -> None:
                try:
                    while not _CANCEL_EVENT.is_set():
                        unit_cases = None
                        if bid == bench_pin:
                            try:
                                unit_cases = pinned_q.get_nowait()
                            except queue.Empty:
                                pass
                        if unit_cases is None:
                            try:
                                unit_cases = shared_q.get_nowait()
                            except queue.Empty:
                                break
                        for c in unit_cases:
                            if _CANCEL_EVENT.is_set():
                                break
                            _run_case_on_board(c, bid)
                except BaseException as exc:
                    if not isinstance(exc, _CancelRequested):
                        worker_errors.append((bid, exc))

            threads = [
                threading.Thread(target=_worker, args=(bid,), name=f"board-{bid}", daemon=False)
                for bid in active_boards
            ]
            for th in threads:
                th.start()
            while any(th.is_alive() for th in threads):
                for th in threads:
                    th.join(timeout=0.25)
            if worker_errors and cancel_signum is None:
                bid0, err0 = worker_errors[0]
                raise RuntimeError(f"Worker on board {bid0} failed: {err0}") from err0

    except _CancelRequested as exc:
        cancel_signum = exc.signum
        _CANCEL_EVENT.set()
        print(
            f"\nReceived signal {cancel_signum}; aborting remaining cases and releasing {list(acquired_sessions.keys())}...",
            file=sys.stderr,
            flush=True,
        )
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            for bid, sid in list(acquired_sessions.items()):
                release_board(args.board_cmd, bid, sid)
        finally:
            signal.signal(signal.SIGINT, prev_sigint)
            signal.signal(signal.SIGTERM, prev_sigterm)

    if cancel_signum is not None:
        if results_by_name:
            write_outputs()
        sys.exit(128 + cancel_signum)

    meta = write_outputs()
    summary = meta["summary"]

    print(
        f"\nHardware run summary ({', '.join(active_boards or target_boards)}): "
        f"{summary['passed']}/{summary['total']} passed "
        f"({summary['pass_rate']}%), {summary['failed']} failed, {summary['error']} build errors -> {twister_json}",
        flush=True,
    )

    if bench_summary_rows:
        print(f"\n=== Benchmark Averaged Summary ({bench_runs}x runs) ===", flush=True)
        for cname, bid, avg_list in bench_summary_rows:
            for m in avg_list:
                print(
                    f"  [{bid}] {cname} | {m['metric']}: avg={m['value']:g} {m['unit']} "
                    f"(n={m['runs']}, min={m['run_min']:g}, max={m['run_max']:g}, σ={m['run_stdev']:g})",
                    flush=True,
                )

    if args.push_results:
        push_results_to_branch(
            repo_dir=repo_dir,
            remote=args.remote,
            branch=args.results_branch,
            twister_json=twister_json,
            meta_json=meta_json,
            history_json=history_json,
            work_dir=work_dir,
            meta=meta,
            merge_remote=args.merge_remote,
        )

    if args.preview_dir is not None:
        preview_dir = args.preview_dir.resolve()
        build_pages = repo_dir / "scripts" / "build_pages.py"
        cmd = [
            sys.executable,
            str(build_pages),
            "--out-dir",
            str(preview_dir),
            "--hw-twister-json",
            str(twister_json),
            "--hw-meta-json",
            str(meta_json),
            "--hw-history-in",
            str(history_json),
        ]
        if args.qemu_latest_url:
            q_latest = work_dir / "qemu_latest.json"
            q_hist = work_dir / "qemu_history.json"
            q_logs = work_dir / "qemu_logs.tar.gz"
            curl_preview_base = [
                "curl",
                "-fsSL",
                "--connect-timeout",
                str(args.download_connect_timeout),
                "--max-time",
                "120",
                "--retry",
                "3",
                "--retry-delay",
                "5",
                "--retry-all-errors",
            ]
            subprocess.run([*curl_preview_base, args.qemu_latest_url, "-o", str(q_latest)], check=False)
            hist_url = args.qemu_latest_url.replace("latest.json", "history.json")
            logs_url = args.qemu_latest_url.replace("latest.json", "logs.tar.gz")
            subprocess.run([*curl_preview_base, hist_url, "-o", str(q_hist)], check=False)
            subprocess.run([*curl_preview_base, logs_url, "-o", str(q_logs)], check=False)
            if q_latest.is_file():
                cmd.extend(["--reuse-latest", str(q_latest)])
            if q_hist.is_file():
                cmd.extend(["--history-in", str(q_hist)])
            if q_logs.is_file():
                cmd.extend(["--reuse-logs-tar", str(q_logs)])
        subprocess.run(cmd, check=True)
        print(f"Generated local preview dashboard in {preview_dir}", flush=True)
        if args.serve_port > 0:
            serve_preview(preview_dir, args.serve_port)


if __name__ == "__main__":
    main()
