import argparse
import datetime
import functools
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
from pathlib import Path


DEFAULT_RELEASE_URL = (
    "https://github.com/zevorn/zvisor-cases/releases/download/"
    "rock5b-latest/zvisor-rock5b-bundle.tar.gz"
)

ZTEST_SUBCASE_RE = re.compile(
    r"^\s*(PASS|FAIL|SKIP)\s+-\s+([A-Za-z0-9_.-]+)(?:\s+in\s+([0-9.]+)\s+seconds)?",
    re.M,
)
SESSION_RE = re.compile(r"session:\s*(\S+)")
REGEX_META_RE = re.compile(r"[\\^$.*+?()[\]{}|]")


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)


def run_cmd(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=check,
    )


def download_release_bundle(url: str, tar_dest: Path) -> Path:
    tar_dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading ROCK 5B+ bundle from {url}...", flush=True)
    proc = subprocess.run(
        ["curl", "-fsSL", url, "-o", str(tar_dest)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"curl failed ({proc.returncode}): {proc.stdout.strip()}")
    return tar_dest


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


def choose_boot_expect(harness: str, harness_config: dict) -> tuple[str, str]:
    if harness == "ztest":
        return "PROJECT EXECUTION SUCCESSFUL", "PROJECT EXECUTION FAILED|ZEPHYR FATAL ERROR"
    if harness == "console":
        regexes = harness_config.get("regex") or []
        if isinstance(regexes, str):
            regexes = [regexes]
        if regexes:
            last = str(regexes[-1])
            if not REGEX_META_RE.search(last):
                return last, "ZEPHYR FATAL ERROR"
        return "", "ZEPHYR FATAL ERROR"
    return "", "ZEPHYR FATAL ERROR"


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
    if "ZEPHYR FATAL ERROR" in log_text:
        return "failed", "Zephyr fatal error on hardware", subcases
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
    if not flash_ok:
        return "failed", "Hardware boot/test timed out or flash failed", subcases
    return "failed", "Missing PROJECT EXECUTION SUCCESSFUL marker", subcases


def check_board_free(board_cmd: str, board_id: str) -> None:
    proc = run_cmd([board_cmd, "list"], check=False)
    for line in proc.stdout.splitlines():
        cols = line.split()
        if cols and cols[0] == board_id:
            status = cols[1] if len(cols) > 1 else "UNKNOWN"
            if status != "FREE":
                raise RuntimeError(
                    f"Board {board_id} is currently {status} (not FREE); aborting to avoid conflict.\n{line}"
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


def push_results_to_branch(
    repo_dir: Path,
    remote: str,
    branch: str,
    twister_json: Path,
    meta_json: Path,
    history_json: Path,
    work_dir: Path,
    meta: dict,
) -> None:
    sync_dir = work_dir / "hw-results-sync"
    if sync_dir.exists():
        shutil.rmtree(sync_dir)
    sync_dir.mkdir(parents=True, exist_ok=True)

    remote_url = run_cmd(["git", "-C", str(repo_dir), "remote", "get-url", remote]).stdout.strip()
    print(f"Syncing hardware results to {remote_url} branch '{branch}'...", flush=True)

    clone_proc = run_cmd(
        ["git", "clone", "--depth=1", "--branch", branch, "--single-branch", remote_url, str(sync_dir)],
        check=False,
    )
    if clone_proc.returncode != 0:
        if sync_dir.exists():
            shutil.rmtree(sync_dir)
        sync_dir.mkdir(parents=True, exist_ok=True)
        run_cmd(["git", "-C", str(sync_dir), "init"])
        run_cmd(["git", "-C", str(sync_dir), "checkout", "--orphan", branch])
        run_cmd(["git", "-C", str(sync_dir), "remote", "add", "origin", remote_url])

    # Merge with remote history if present before updating
    prev_hist_path = sync_dir / "rock5b" / "history.json"
    history: list[dict] = []
    if prev_hist_path.is_file():
        try:
            loaded = json.loads(prev_hist_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        except Exception:
            history = []

    new_hist = json.loads(history_json.read_text(encoding="utf-8"))
    for entry in new_hist:
        history = [h for h in history if h.get("date") != entry.get("date")]
        history.append(entry)
    history = sorted(history, key=lambda h: h.get("date", ""))[-90:]

    dst_dir = sync_dir / "rock5b"
    dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(twister_json, dst_dir / "twister.json")
    shutil.copy2(meta_json, dst_dir / "meta.json")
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

    # Preserve git author identity from parent repo if not globally set
    for key in ("user.name", "user.email"):
        val = run_cmd(["git", "-C", str(repo_dir), "config", "--get", key], check=False).stdout.strip()
        if val:
            run_cmd(["git", "-C", str(sync_dir), "config", key, val], check=False)

    run_cmd(["git", "-C", str(sync_dir), "add", *add_paths])
    diff_proc = run_cmd(["git", "-C", str(sync_dir), "diff", "--cached", "--quiet"], check=False)
    if diff_proc.returncode == 0:
        print("No changes to commit on hw-results branch.", flush=True)
        return

    s = meta.get("summary", {})
    msg = (
        f"rock5b: update hardware results ({meta.get('run_date', '')}, "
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


def main() -> None:
    repo_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Run ZVisor ROCK 5B+ images via minilab board CLI, collect twister.json, preview locally, and optionally push to hw-results."
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--bundle-dir", type=Path, help="Local extracted bundle directory containing manifest.json")
    src_group.add_argument("--bundle-tar", type=Path, help="Local bundle .tar.gz archive")
    src_group.add_argument("--from-release", action="store_true", help="Download latest bundle from GitHub Releases")

    parser.add_argument("--release-url", default=DEFAULT_RELEASE_URL)
    parser.add_argument("--board-id", default="radxa-rock-5b-plus-00")
    parser.add_argument("--board-cmd", default="board")
    parser.add_argument("--out-dir", type=Path, default=repo_dir / "rock5b-results")
    parser.add_argument("--work-dir", type=Path, default=repo_dir / ".work-rock5b-run")
    parser.add_argument("--cases", nargs="*", default=None, help="Optional case name filter")
    parser.add_argument("--timeout-multiplier", type=float, default=1.0)
    parser.add_argument("--skip-acquire", action="store_true")
    parser.add_argument("--preview-dir", type=Path, default=None, help="Generate local static dashboard preview")
    parser.add_argument("--qemu-latest-url", default="", help="Optional published QEMU latest.json URL to merge in preview")
    parser.add_argument("--serve-port", type=int, default=0, help="Serve --preview-dir on this TCP port")
    parser.add_argument("--push-results", action="store_true", help="Push results to upstream hw-results branch")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--results-branch", default="hw-results")
    args = parser.parse_args()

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
        tar_path = download_release_bundle(args.release_url, work_dir / "zvisor-rock5b-bundle.tar.gz")
        bundle_dir = extract_bundle(tar_path, work_dir / "bundle")

    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    board_name = manifest.get("board", "rock_5b_plus/rk3588/smp")
    cases = list(manifest.get("cases") or [])
    if args.cases:
        want = set(args.cases)
        cases = [c for c in cases if c.get("name") in want]
    if not cases:
        print("ERROR: No cases found in bundle matching selection.", file=sys.stderr)
        sys.exit(2)

    testsuites: list[dict] = []
    passed = failed = error = 0
    sub_passed_total = sub_total = 0

    session_id = ""
    acquired = False
    try:
        if not args.skip_acquire:
            session_id = acquire_board(args.board_cmd, args.board_id)
            acquired = True

        for idx, case in enumerate(cases, start=1):
            name = case["name"]
            suite = case["suite"]
            safe = sanitize_filename(name)
            build_time = str(case.get("build_time") or "0.00")

            if case.get("build_status") != "built" or not case.get("bin_relpath"):
                error += 1
                print(f"[{idx}/{len(cases)}] {name}: BUILD ERROR", flush=True)
                testsuites.append(
                    {
                        "name": name,
                        "path": case.get("path") or suite,
                        "platform": board_name,
                        "status": "error",
                        "reason": case.get("build_reason") or "Build failed",
                        "execution_time": "0.00",
                        "build_time": build_time,
                        "testcases": [],
                    }
                )
                continue

            bin_path = (bundle_dir / case["bin_relpath"]).resolve()
            boot_log = logs_dir / f"{safe}.log"
            if boot_log.exists():
                boot_log.unlink()

            harness = case.get("harness") or "ztest"
            hcfg = case.get("harness_config") or {}
            expect_str, fail_str = choose_boot_expect(harness, hcfg)
            boot_timeout = max(12.0, float(case.get("timeout", 25)) * args.timeout_multiplier)

            flash_cmd = [
                args.board_cmd,
                "flash",
                args.board_id,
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
                "send_cr=0",
            ]

            print(f"[{idx}/{len(cases)}] Running {name} ({suite}, {case.get('profile', '')})...", flush=True)
            t0 = time.monotonic()
            proc = subprocess.run(
                flash_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            exec_time = round(time.monotonic() - t0, 2)
            log_text = boot_log.read_text(encoding="utf-8", errors="replace") if boot_log.is_file() else proc.stdout

            subcases: list[dict] = []
            if harness == "ztest":
                status, reason, subcases = evaluate_ztest_harness(log_text, proc.returncode == 0)
            elif harness == "console":
                if "ZEPHYR FATAL ERROR" in log_text:
                    status, reason = "failed", "Zephyr fatal error on hardware"
                else:
                    ok_console, console_reason = evaluate_console_harness(log_text, hcfg)
                    if ok_console:
                        status, reason = "passed", ""
                    else:
                        status, reason = "failed", console_reason
            else:
                status = "passed" if proc.returncode == 0 else "failed"
                reason = "" if status == "passed" else f"board flash exited with {proc.returncode}"

            if status == "passed":
                passed += 1
            else:
                failed += 1

            sub_p = sum(1 for sc in subcases if sc.get("status") == "passed")
            sub_t = sum(1 for sc in subcases if sc.get("status") in ("passed", "failed", "error"))
            sub_passed_total += sub_p
            sub_total += sub_t

            print(
                f"  -> {status.upper()} ({exec_time:.2f}s"
                + (f", subtests {sub_p}/{sub_t}" if sub_t else "")
                + (f", reason: {reason}" if reason else "")
                + ")",
                flush=True,
            )

            log_tail = "\n".join(log_text.splitlines()[-60:])
            testsuites.append(
                {
                    "name": name,
                    "path": case.get("path") or suite,
                    "platform": board_name,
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
    finally:
        if acquired:
            release_board(args.board_cmd, args.board_id, session_id)

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_cst = now_utc + datetime.timedelta(hours=8)
    run_date = now_cst.strftime("%Y-%m-%d")
    total = len(testsuites)
    pass_rate = round(100.0 * passed / total, 2) if total else 0.0

    twister_payload = {
        "environment": {
            "board": board_name,
            "board_id": args.board_id,
            "host": socket.gethostname(),
            "zephyr_sha": manifest.get("zephyr_sha", "unknown"),
        },
        "testsuites": testsuites,
    }
    twister_json = out_dir / "twister.json"
    twister_json.write_text(json.dumps(twister_payload, indent=2), encoding="utf-8")

    meta = {
        "target_id": "rock5b",
        "label": "ROCK 5B+ (HW)",
        "board": board_name,
        "board_id": args.board_id,
        "runner_host": socket.gethostname(),
        "run_date": run_date,
        "generated_at_utc": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "generated_at_cst": now_cst.strftime("%Y-%m-%d %H:%M UTC+8"),
        "zephyr_sha": manifest.get("zephyr_sha", "unknown"),
        "repo_sha": manifest.get("repo_sha", "unknown"),
        "run_url": manifest.get("run_url", ""),
        "summary": {
            "total": total,
            "passed": passed,
            "failed": failed,
            "error": error,
            "not_run": 0,
            "pass_rate": pass_rate,
            "subtests_passed": sub_passed_total,
            "subtests_total": sub_total,
        },
    }
    meta_json = out_dir / "meta.json"
    meta_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    history_entry = [
        {
            "date": run_date,
            "zephyr_sha": meta["zephyr_sha"],
            "repo_sha": meta["repo_sha"],
            "total": total,
            "passed": passed,
            "failed": failed,
            "error": error,
            "not_run": 0,
            "pass_rate": pass_rate,
            "run_url": meta["run_url"],
        }
    ]
    history_json = out_dir / "history.json"
    history_json.write_text(json.dumps(history_entry, indent=2), encoding="utf-8")

    print(
        f"\nHardware run summary ({args.board_id}): {passed}/{total} passed "
        f"({pass_rate}%), {failed} failed, {error} build errors -> {twister_json}",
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
            subprocess.run(["curl", "-fsSL", args.qemu_latest_url, "-o", str(q_latest)], check=False)
            hist_url = args.qemu_latest_url.replace("latest.json", "history.json")
            logs_url = args.qemu_latest_url.replace("latest.json", "logs.tar.gz")
            subprocess.run(["curl", "-fsSL", hist_url, "-o", str(q_hist)], check=False)
            subprocess.run(["curl", "-fsSL", logs_url, "-o", str(q_logs)], check=False)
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
