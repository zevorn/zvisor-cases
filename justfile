set shell := ["bash", "-euo", "pipefail", "-c"]

repo := env_var_or_default("ZVISOR_REPO", "zevorn/zvisor-cases")
ref := env_var_or_default("ZVISOR_REF", "main")
board_id := env_var_or_default("ZVISOR_BOARD_ID", "auto")
bench_runs := env_var_or_default("ZVISOR_BENCH_RUNS", "1")
minilab_host := env_var_or_default("ZVISOR_MINILAB_HOST", "byx@wk1.sh1.lava.jcsmt.com")
minilab_dir := env_var_or_default("ZVISOR_MINILAB_DIR", "~/zvisor-cases-flow")
qemu_host := env_var_or_default("ZVISOR_QEMU_HOST", "devstation1")
qemu_ws := env_var_or_default("ZVISOR_QEMU_WS", "/data/home/byx/zvisor-cases-verify")
qemu_image := env_var_or_default("ZVISOR_QEMU_IMAGE", "registry.jcsmt.com/infra/ci/zephyr-builder:1.0.1-r5")

# Show all available recipes
default:
    @just --list --unsorted

# --- Dual-Target Flow: 1 Free Minilab Board (N-run avg) + Remote QEMU Server (N-run avg) ---

# Inspect minilab board pool availability & flash rules (read-only)
[group('flow')]
farm-status:
    ssh "{{minilab_host}}" 'echo "=== Board Pool ($(hostname)) ==="; board list; echo ""; echo "=== Flash Rules ==="; board flash --list-rules'

# Run benchmarks concurrently on 1 FREE minilab board (N-run avg) + remote QEMU server (N-run avg)
[group('flow')]
flow-bench suites="el1_zvisor_bench el2_zvisor_bench zvisor_bench" runs=bench_runs target_board=board_id:
    python3 scripts/run_bench_flow.py \
      --suites {{suites}} \
      --bench-runs "{{runs}}" \
      --board-id "{{target_board}}" \
      --minilab-host "{{minilab_host}}" \
      --minilab-dir "{{minilab_dir}}" \
      --qemu-host "{{qemu_host}}" \
      --qemu-ws "{{qemu_ws}}" \
      --qemu-image "{{qemu_image}}"

# Run specific case(s) concurrently on 1 FREE minilab board + remote QEMU server (auto-averages if benchmark)
[group('flow')]
flow-case cases suites="zvisor_bench" runs=bench_runs target_board=board_id:
    set -f; \
    python3 scripts/run_bench_flow.py \
      --suites {{suites}} \
      --cases {{cases}} \
      --bench-runs "{{runs}}" \
      --board-id "{{target_board}}" \
      --minilab-host "{{minilab_host}}" \
      --minilab-dir "{{minilab_dir}}" \
      --qemu-host "{{qemu_host}}" \
      --qemu-ws "{{qemu_ws}}" \
      --qemu-image "{{qemu_image}}"

# Run suite(s) concurrently on 1 FREE minilab board + remote QEMU server (benchmarks auto-average)
[group('flow')]
flow-suite suites runs=bench_runs target_board=board_id:
    python3 scripts/run_bench_flow.py \
      --suites {{suites}} \
      --bench-runs "{{runs}}" \
      --board-id "{{target_board}}" \
      --minilab-host "{{minilab_host}}" \
      --minilab-dir "{{minilab_dir}}" \
      --qemu-host "{{qemu_host}}" \
      --qemu-ws "{{qemu_ws}}" \
      --qemu-image "{{qemu_image}}"

# Run remote QEMU simulation only on devstation1 (benchmarks auto-repeat & average)
[group('flow')]
flow-qemu suites="el1_zvisor_bench el2_zvisor_bench zvisor_bench" runs=bench_runs cases="":
    set -f; \
    args=(--qemu-only --suites {{suites}} --bench-runs "{{runs}}" --qemu-host "{{qemu_host}}" --qemu-ws "{{qemu_ws}}" --qemu-image "{{qemu_image}}"); \
    if [ -n "{{cases}}" ]; then args+=(--cases {{cases}}); fi; \
    python3 scripts/run_bench_flow.py "${args[@]}"

# Run 1 FREE minilab board only on ulan over SSH (benchmarks auto-repeat & average)
[group('flow')]
flow-hw suites="el1_zvisor_bench el2_zvisor_bench zvisor_bench" runs=bench_runs target_board=board_id cases="":
    set -f; \
    args=(--hw-only --suites {{suites}} --bench-runs "{{runs}}" --board-id "{{target_board}}" --minilab-host "{{minilab_host}}" --minilab-dir "{{minilab_dir}}"); \
    if [ -n "{{cases}}" ]; then args+=(--cases {{cases}}); fi; \
    python3 scripts/run_bench_flow.py "${args[@]}"

# --- Remote ROCK 5B/5B+ Hardware CI (via gh; 1 FREE board + benchmarks auto-repeat & average) ---

# Trigger a single case (or glob) on 1 FREE ROCK 5B/5B+ board (auto-averages if benchmark)
[group('ci-hw')]
hw-case case suites="" source="build" merge="true" publish="true" runs=bench_runs target_board=board_id:
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="{{source}}" \
      -f suites="{{suites}}" \
      -f cases="{{case}}" \
      -f board_id="{{target_board}}" \
      -f bench_runs="{{runs}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger specific space-separated cases/globs from rock5b-latest on 1 FREE board
[group('ci-hw')]
hw-cases cases suites="" source="release" merge="true" publish="true" runs=bench_runs target_board=board_id:
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="{{source}}" \
      -f suites="{{suites}}" \
      -f cases="{{cases}}" \
      -f board_id="{{target_board}}" \
      -f bench_runs="{{runs}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger one or more space-separated suites on 1 FREE board (benchmarks auto-average)
[group('ci-hw')]
hw-suite suites source="release" merge="true" publish="true" runs=bench_runs target_board=board_id:
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="{{source}}" \
      -f suites="{{suites}}" \
      -f board_id="{{target_board}}" \
      -f bench_runs="{{runs}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger benchmark suites on 1 FREE board with multi-run averaging (default: 3 runs -> arithmetic mean)
[group('ci-hw')]
hw-bench suites="el1_zvisor_bench el2_zvisor_bench zvisor_bench" runs=bench_runs source="release" merge="true" publish="true" target_board=board_id:
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="{{source}}" \
      -f suites="{{suites}}" \
      -f board_id="{{target_board}}" \
      -f bench_runs="{{runs}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger full ROCK 5B/5B+ hardware regression on 1 FREE board (benchmarks averaged)
[group('ci-hw')]
hw-all merge="false" publish="true" runs=bench_runs target_board=board_id:
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="release" \
      -f board_id="{{target_board}}" \
      -f bench_runs="{{runs}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger cloud build for ROCK 5B+ bundle (empty suites = all shards -> rock5b-latest)
[group('ci-hw')]
hw-build suites="":
    gh workflow run rock5b-build.yml -R "{{repo}}" --ref "{{ref}}" \
      -f suites="{{suites}}"

# Publish an existing rock5b-hw-test run artifact directly to GitHub Pages
[group('ci-hw')]
publish-run run_id merge="false":
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f publish_artifact_run_id="{{run_id}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="true"

# --- Remote QEMU CI & Pages (via gh) ---

# Trigger full QEMU daily regression and Pages deploy
[group('ci-qemu')]
qemu-daily:
    gh workflow run daily-pages.yml -R "{{repo}}" --ref "{{ref}}"

# Rebuild and deploy GitHub Pages UI only (reuses published data)
[group('ci-qemu')]
pages-rebuild:
    gh workflow run daily-pages.yml -R "{{repo}}" --ref "{{ref}}" \
      -f pages_only=true

# --- CI Status, Logs & Runners (via gh) ---

# List recent workflow runs across the repository
[group('ci-status')]
runs limit="10":
    gh run list -R "{{repo}}" --limit "{{limit}}"

# List recent ROCK 5B+ hardware test runs
[group('ci-status')]
hw-runs limit="10":
    gh run list -R "{{repo}}" --workflow rock5b-hw-test.yml --limit "{{limit}}"

# Watch a workflow run (defaults to the latest rock5b-hw-test.yml run)
[group('ci-status')]
watch run_id="":
    @id="{{run_id}}"; \
    if [ -z "$id" ]; then \
      id="$(gh run list -R "{{repo}}" --workflow rock5b-hw-test.yml --limit 1 --json databaseId --jq '.[0].databaseId')"; \
    fi; \
    echo "Watching run $id..."; \
    gh run watch "$id" -R "{{repo}}" --exit-status

# Show summary and failed logs for a run (defaults to the latest rock5b-hw-test.yml run)
[group('ci-status')]
log run_id="":
    @id="{{run_id}}"; \
    if [ -z "$id" ]; then \
      id="$(gh run list -R "{{repo}}" --workflow rock5b-hw-test.yml --limit 1 --json databaseId --jq '.[0].databaseId')"; \
    fi; \
    gh run view "$id" -R "{{repo}}"; \
    gh run view "$id" -R "{{repo}}" --log-failed || true

# Cancel a running workflow by run ID
[group('ci-status')]
cancel run_id:
    gh run cancel "{{run_id}}" -R "{{repo}}"

# Show self-hosted runner online/busy status
[group('ci-status')]
runners:
    gh api "repos/{{repo}}/actions/runners" \
      --jq '.runners[] | "\(.name)\tstatus=\(.status)\tbusy=\(.busy)\tlabels=\([.labels[].name] | join(","))"'

# Show rock5b-latest release metadata and asset sizes
[group('ci-status')]
release:
    gh release view rock5b-latest -R "{{repo}}"

# --- Local Helpers (on ulan minilab host directly) ---

# List case names defined in suites (optional suite filter, e.g. just list-cases zvisor_bench)
[group('local')]
list-cases suite="":
    #!/usr/bin/env python3
    import pathlib, re, sys
    want = "{{suite}}".strip()
    root = pathlib.Path(".")
    files = []
    if not want or want == "smoke":
        p = root / "cases/smoke/hello_world/sample.yaml"
        if p.is_file():
            files.append(("smoke", p))
    for cname in ("arm64_el2", "arm64_virt", "multi_vm", "all_cpus", "zvisor_bench"):
        if not want or want == cname:
            p = root / "cases" / cname / "tests.yaml"
            if p.is_file():
                files.append((cname, p))
    for p in sorted((root / "suites").glob("*/tests.yaml")):
        sname = p.parent.name
        if want and sname != want:
            continue
        files.append((sname, p))
    pat = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*$")
    total = 0
    for sname, path in files:
        in_tests = False
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("tests:"):
                in_tests = True
                continue
            if in_tests and line and not line.startswith(" "):
                in_tests = False
            if in_tests:
                m = pat.match(line)
                if m:
                    print(f"{sname}\t{m.group(1)}")
                    total += 1
    print(f"# total: {total}", file=sys.stderr)

# Run specific case(s) directly on local minilab host using 1 FREE board (auto-averages benchmarks)
[group('local')]
local-hw-case cases suites="" runs=bench_runs target_board=board_id:
    set -f; \
    args=(--from-release --board-id "{{target_board}}" --max-boards 1 --bench-runs "{{runs}}" --cases {{cases}}); \
    if [ -n "{{suites}}" ]; then args+=(--suites {{suites}}); fi; \
    python3 scripts/run_rock5b_minilab.py "${args[@]}"

# Run suite(s) directly on local minilab host using 1 FREE board (auto-averages benchmarks)
[group('local')]
local-hw-suite suites runs=bench_runs target_board=board_id:
    python3 scripts/run_rock5b_minilab.py \
      --from-release \
      --board-id "{{target_board}}" \
      --max-boards 1 \
      --bench-runs "{{runs}}" \
      --suites {{suites}}

# Run benchmark suite(s) directly on local minilab host using 1 FREE board (default 3x avg)
[group('local')]
local-hw-bench suites="el1_zvisor_bench el2_zvisor_bench zvisor_bench" runs=bench_runs target_board=board_id:
    python3 scripts/run_rock5b_minilab.py \
      --from-release \
      --board-id "{{target_board}}" \
      --max-boards 1 \
      --bench-runs "{{runs}}" \
      --suites {{suites}}

# List shared benchmark cases and west-managed hypervisor repositories
[group('local')]
hv-list:
    python3 scripts/run_hypervisor_bench.py --mode list

# Compare ZVisor benchmark results against Bao and Xen references
[group('local')]
hv-compare benchmarks_json="" platform="rock_5b_plus/rk3588/smp":
    args=(--mode compare --platform "{{platform}}"); \
    if [ -n "{{benchmarks_json}}" ]; then args+=(--benchmarks-json "{{benchmarks_json}}"); fi; \
    python3 scripts/run_hypervisor_bench.py "${args[@]}"

# Build shared benchmark guests for a west-managed hypervisor (bao, xen)
[group('local')]
hv-build hypervisor="bao" cases="":
    set -f; \
    args=(--mode build --hypervisor "{{hypervisor}}"); \
    if [ -n "{{cases}}" ]; then args+=(--cases {{cases}}); fi; \
    python3 scripts/run_hypervisor_bench.py "${args[@]}"
