import argparse
import json
from pathlib import Path


MAX_LINES = 250
MAX_BYTES = 24 * 1024


def trim_log(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not text:
        return ""
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        head = lines[:40]
        tail = lines[-(MAX_LINES - 40) :]
        lines = head + [f"... ({len(lines) - MAX_LINES} lines omitted) ..."] + tail
    out = "\n".join(lines)
    if len(out.encode("utf-8", errors="replace")) > MAX_BYTES:
        out = out[-MAX_BYTES:]
    return out


def read_if_nonempty(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def find_case_dir(out_dir: Path, ts: dict) -> Path | None:
    plat_norm = (ts.get("platform") or "").replace("/", "_")
    tc_norm = (ts.get("toolchain") or "zephyr").replace("/", "_")
    name = ts.get("name") or ""
    raw_path = ts.get("path") or ""
    rel = raw_path.rsplit("../", 1)[-1].lstrip("/")

    candidates = [
        out_dir / plat_norm / tc_norm / rel / name,
        out_dir / plat_norm / tc_norm / name,
        out_dir / plat_norm / rel / name,
        out_dir / plat_norm / name,
    ]
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def collect_logs(out_dir: Path, out_json: Path) -> int:
    twister_json = out_dir / "twister.json"
    if not twister_json.is_file():
        out_json.write_text("{}", encoding="utf-8")
        return 0

    data = json.loads(twister_json.read_text(encoding="utf-8"))
    logs: dict[str, str] = {}

    for ts in data.get("testsuites", []):
        status = ts.get("status", "")
        if status == "filtered":
            continue
        plat = ts.get("platform") or ""
        name = ts.get("name") or ""
        key = f"{plat}|{name}"

        cdir = find_case_dir(out_dir, ts)
        text = ""
        if cdir is not None:
            for fname in ("handler.log", "twister_harness.log", "device.log"):
                text = read_if_nonempty(cdir / fname)
                if text.strip():
                    break
            stderr_text = read_if_nonempty(cdir / "handler_stderr.log").strip()
            if stderr_text:
                text = f"{text}\n{stderr_text}" if text.strip() else stderr_text
            if not text.strip():
                text = read_if_nonempty(cdir / "build.log")

        if not text.strip() and ts.get("log"):
            text = str(ts["log"])

        trimmed = trim_log(text)
        if trimmed:
            logs[key] = trimmed

    out_json.write_text(json.dumps(logs, ensure_ascii=False), encoding="utf-8")
    return len(logs)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect per-case Twister execution/build logs into a compact logs.json map."
    )
    parser.add_argument("--twister-out", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    out_dir = args.twister_out.resolve()
    out_json = (args.out_json or (out_dir / "logs.json")).resolve()
    count = collect_logs(out_dir, out_json)
    print(f"Collected {count} execution logs from {out_dir} -> {out_json}")


if __name__ == "__main__":
    main()
