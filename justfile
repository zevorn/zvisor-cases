set shell := ["bash", "-euo", "pipefail", "-c"]

repo := env_var_or_default("ZVISOR_REPO", "zevorn/zvisor-cases")
ref := env_var_or_default("ZVISOR_REF", "main")
board_id := env_var_or_default("ZVISOR_BOARD_ID", "radxa-rock-5b-plus-00")

# Show all available recipes
default:
    @just --list --unsorted

# --- Remote ROCK 5B+ Hardware CI (via gh) ---

# Trigger a single case (or glob) on ROCK 5B+ (default: fresh cloud build + merge to Pages)
[group('ci-hw')]
hw-case case suites="" source="build" merge="true" publish="true":
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="{{source}}" \
      -f suites="{{suites}}" \
      -f cases="{{case}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger specific space-separated cases/globs from rock5b-latest release on ROCK 5B+
[group('ci-hw')]
hw-cases cases suites="" source="release" merge="true" publish="true":
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="{{source}}" \
      -f suites="{{suites}}" \
      -f cases="{{cases}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger one or more space-separated suites on ROCK 5B+ (e.g. just hw-suite "smoke arch")
[group('ci-hw')]
hw-suite suites source="release" merge="true" publish="true":
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="{{source}}" \
      -f suites="{{suites}}" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger full ROCK 5B+ hardware regression from rock5b-latest release
[group('ci-hw')]
hw-all merge="false" publish="true":
    gh workflow run rock5b-hw-test.yml -R "{{repo}}" --ref "{{ref}}" \
      -f source="release" \
      -f merge_results="{{merge}}" \
      -f publish_pages="{{publish}}"

# Trigger cloud build for ROCK 5B+ bundle (empty suites = all 17 shards -> rock5b-latest)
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

# --- Local Helpers ---

# List case names defined in suites (optional suite filter, e.g. just list-cases arch)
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
    for cname in ("arm64_virt", "multi_vm", "all_cpus"):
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

# Run specific case(s) directly on a local minilab host (minilab) from rock5b-latest
[group('local')]
local-hw-case cases suites="":
    args=(--from-release --board-id "{{board_id}}" --cases {{cases}}); \
    if [ -n "{{suites}}" ]; then args+=(--suites {{suites}}); fi; \
    python3 scripts/run_rock5b_minilab.py "${args[@]}"

# Run suite(s) directly on a local minilab host (minilab) from rock5b-latest
[group('local')]
local-hw-suite suites:
    python3 scripts/run_rock5b_minilab.py \
      --from-release \
      --board-id "{{board_id}}" \
      --suites {{suites}}
