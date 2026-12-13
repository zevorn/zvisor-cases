# zvisor-cases

<p align="center">
  <strong>Out-of-tree regression test suite &amp; daily dashboard for ZVisor on Zephyr AArch64 EL2</strong>
</p>

<p align="center">
  <a href="https://github.com/zevorn/zvisor-cases/actions/workflows/daily-pages.yml">
    <img src="https://github.com/zevorn/zvisor-cases/actions/workflows/daily-pages.yml/badge.svg" alt="Daily Regression &amp; GitHub Pages" />
  </a>
  <a href="https://github.com/zevorn/zvisor-cases/actions/workflows/pr-ci.yml">
    <img src="https://github.com/zevorn/zvisor-cases/actions/workflows/pr-ci.yml/badge.svg" alt="PR Verification" />
  </a>
  <a href="https://zevorn.github.io/zvisor-cases/?lang=en">
    <img src="https://img.shields.io/badge/Dashboard-GitHub%20Pages-0969da?logo=githubpages&amp;logoColor=white" alt="Live Dashboard" />
  </a>
  <a href="https://github.com/processmission/zephyr/tree/zvisor">
    <img src="https://img.shields.io/badge/Zephyr-zvisor%20branch-7829d1?logo=zephyr&amp;logoColor=white" alt="processmission/zephyr@zvisor" />
  </a>
  <a href="https://www.apache.org/licenses/LICENSE-2.0">
    <img src="https://img.shields.io/badge/License-Apache--2.0-3fb950" alt="License Apache-2.0" />
  </a>
</p>

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a> · <a href="https://zevorn.github.io/zvisor-cases/?lang=en">Live Dashboard</a> · <a href="docs/README.md">Docs</a> · <a href="docs/zephyr-case-evaluation.md">Case Evaluation Report</a>
</p>

---

**zvisor-cases** is an out-of-tree Zephyr module and Sysbuild regression harness targeting [processmission/zephyr (`zvisor` branch)](https://github.com/processmission/zephyr/tree/zvisor). Without modifying upstream Zephyr test sources, it wraps existing `tests/`, `samples/`, and `benchmarks/` into `zvisor_vm` Guest images, executes them on QEMU AArch64 SMP EL2 (`qemu_cortex_a53/smp_el2`) via Twister, and publishes daily pass-rate trends to GitHub Pages.

## Architecture

```mermaid
flowchart LR
    U["Upstream Zephyr<br/>tests / samples / benchmarks"] --> S["Sysbuild Wrapper<br/>zvisor_case_sysbuild.cmake"]
    P["Guest Profiles<br/>1/2/4 vCPU · MMU · Userspace · FPU · UART IRQ"] --> S
    H["Minimal ZVisor Host<br/>qemu_cortex_a53/smp_el2"] --> S
    S --> T["Twister + QEMU AArch64 EL2<br/>17 Parallel CI Shards + ccache"]
    T --> R["twister.json Reports"]
    R --> D["GitHub Pages Dashboard<br/>30-Day Trend · Suite Breakdown · Bilingual UI"]
```

## Key Features

- **Zero upstream test patches**: Consumes upstream Zephyr `tests/`, `samples/`, and `benchmarks/` directly via parametric Sysbuild macros in [`cmake/zvisor_case_sysbuild.cmake`](cmake/zvisor_case_sysbuild.cmake).
- **Dynamic West manifest**: [`west.yml`](west.yml) tracks `processmission/zephyr@zvisor` and imports pure-software modules through `name-allowlist` with no pinned commit SHAs.
- **SMP EL2 Host architecture**: On `qemu_cortex_a53/qemu_cortex_a53/smp_el2`, `cases/arm64_virt` assigns both CPUs to one Guest and `cases/multi_vm` assigns CPU0 to VM0 and CPU1 to VM1. Both run without a Host shell. The CPU0 restart test checks that a sleeping Host thread cannot interrupt a 50 ms Guest busy interval. The generated suites retain their separate Host CPU and 1/2/4-vCPU Guest profiles.
- **CPU0 regression**: `zvisor_cases.multi_vm.cpu0_restart` stops and restarts each VM in turn. It checks that the stopped Guest's counter freezes, its peer advances, and both advance after restart. On ROCK 5B+ the two VMs use A55 CPU0 and A76 CPU0. Use a Zephyr revision that accepts CPU0 mappings directly from devicetree.
- **Fast CI with layered caching**: 17 balanced matrix shards backed by static `ccache 4.14.4` (per-shard compiler cache), cached Python virtualenv, cached `west` modules, and cached Zephyr SDK `1.0.1`.
- **Interactive bilingual dashboard**: Hosted at [zevorn.github.io/zvisor-cases](https://zevorn.github.io/zvisor-cases/?lang=en) with English/Chinese switching, 30-day pass-rate trend chart, clickable suite breakdown, and searchable case-level results.

## Test Suites

| Suite | Path | Scope | Default Host Platform(s) |
| --- | --- | --- | --- |
| `arch` | [`suites/arch`](suites/arch) | ARM64 architecture & exception tests | `smp_el2`, `rock_5b_plus` |
| `benchmarks` | [`suites/benchmarks`](suites/benchmarks) | Kernel, latency, data structure & IPI benchmarks | `smp_el2`, `rock_5b_plus` |
| `drivers` | [`suites/drivers`](suites/drivers) | Virtual/emulated drivers (UART, flash simulator, entropy, etc.) | `smp_el2`, `rock_5b_plus` |
| `kernel` | [`suites/kernel`](suites/kernel) | Scheduler, timers, IPC, memory protection, SMP & userspace | `smp_el2`, `rock_5b_plus` |
| `lib` | [`suites/lib`](suites/lib) | C libraries, crypto, JSON, CBOR, data structures & utilities | `smp_el2`, `rock_5b_plus` |
| `net` | [`suites/net`](suites/net) | IPv4/IPv6, TCP/UDP, HTTP/TLS, DNS, CoAP & loopback networking | `smp_el2`, `rock_5b_plus` |
| `samples` | [`suites/samples`](suites/samples) | Upstream Zephyr samples (shell, logging, pytest, SMP, etc.) | `smp_el2`, `rock_5b_plus` |
| `subsys` | [`suites/subsys`](suites/subsys) | Logging, shell, settings, filesystems, IPC, tracing & coredump | `smp_el2`, `rock_5b_plus` |
| `ztest` | [`suites/ztest`](suites/ztest) | ZTest framework self-tests | `smp_el2`, `rock_5b_plus` |

## Repository Layout

| Path | Description |
| --- | --- |
| [`.github/actions/setup-zvisor-env/`](.github/actions/setup-zvisor-env/) | Composite CI action: `processmission/zephyr@zvisor` checkout, cached Python venv, `west` modules, Zephyr SDK `1.0.1`, and static `ccache 4.14.4` |
| [`.github/workflows/pr-ci.yml`](.github/workflows/pr-ci.yml) | PR gate: `hello_world` smoke check followed by 17-shard regression and Markdown Job Summary |
| [`.github/workflows/daily-pages.yml`](.github/workflows/daily-pages.yml) | Scheduled daily QEMU regression (14:00 UTC / 22:00 UTC+8) and GitHub Pages deployment (preserves published ROCK 5B+ results) |
| [`.github/workflows/rock5b-build.yml`](.github/workflows/rock5b-build.yml) | 17-shard cloud build for `rock_5b_plus/rk3588/smp` published to the rolling `rock5b-latest` Release |
| [`.github/workflows/rock5b-hw-test.yml`](.github/workflows/rock5b-hw-test.yml) | Daily and on-demand ROCK 5B+ hardware execution on `rock5b-hw` self-hosted runner with direct Pages publish |
| [`justfile`](justfile) | `just` wrappers for triggering remote `gh` CI runs (single-case, suite, full batch), checking logs/runners, and local runs |
| [`docs/`](docs/README.md) | Operation manuals (`ci-and-just-guide.md`, `rock5b-runner-setup.md`) and upstream evaluation report |
| [`west.yml`](west.yml) | West manifest importing `processmission/zephyr@zvisor` and software modules |
| [`zephyr/module.yml`](zephyr/module.yml) | Zephyr out-of-tree module declaration (`dts_root: .`) |
| [`cmake/zvisor_case_sysbuild.cmake`](cmake/zvisor_case_sysbuild.cmake) | Parametric Sysbuild wrapper for upstream Guest applications |
| [`conf/`](conf/) | Reusable Guest Kconfig fragments (MMU, Userspace, FPU, SMP, UART IRQ, QEMU clock) |
| [`dts/common/`](dts/common/) | Host and Guest devicetree overlays (1/2/4 vCPU, 16 MiB RAM, PL011 passthrough, simulated flash) |
| [`host/`](host/) | Minimal ZVisor Host application and base Kconfig files |
| [`cases/smoke/hello_world/`](cases/smoke/hello_world/) | Standalone smoke test wrapping `samples/hello_world` |
| [`suites/`](suites/) | Generated domain test suites (1,072 configurations across 9 domains) |
| [`scripts/`](scripts/) | Suite evaluation, generation, Twister analysis, CI summary, and GitHub Pages builder scripts |
| [`docs/zephyr-case-evaluation.md`](docs/zephyr-case-evaluation.md) | Full upstream case evaluation and baseline report |

## Quick Start

### 1. Initialize a West Workspace

```bash
mkdir zvisor-workspace && cd zvisor-workspace
west init -m https://github.com/zevorn/zvisor-cases.git --mr main
west update --narrow -o=--depth=1
```

### 2. Run Smoke Tests or Domain Suites

```bash
export ZEPHYR_BASE=$PWD/zephyr

# Run the hello_world smoke test
python3 zephyr/scripts/twister -v \
  -O twister-smoke \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/cases/smoke/hello_world

# Run a single domain suite (e.g. kernel or benchmarks)
python3 zephyr/scripts/twister -j "$(nproc)" \
  -O twister-kernel \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/suites/kernel \
  --no-detailed-test-id

# Run all 9 suites
python3 zephyr/scripts/twister -j "$(nproc)" \
  -O twister-all \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/suites \
  --no-detailed-test-id
```

## CI & GitHub Pages

- **PR Verification ([`pr-ci.yml`](.github/workflows/pr-ci.yml))**: Runs `cases/smoke/hello_world` first, then fans out across 17 parallel suite shards sharing `ccache` namespaces with the daily pipeline, and renders a Markdown summary.
- **Daily Regression & Dashboard ([`daily-pages.yml`](.github/workflows/daily-pages.yml))**: Runs daily at `14:00 UTC` (`22:00 UTC+8`) against the latest `processmission/zephyr@zvisor` commit, aggregates all `twister.json` artifacts with [`scripts/build_pages.py`](scripts/build_pages.py), and deploys to GitHub Pages. Trigger manually via:

```bash
# Full regression + Pages publish
gh workflow run daily-pages.yml -R zevorn/zvisor-cases

# Redeploy dashboard UI only (reuses published data)
gh workflow run daily-pages.yml -R zevorn/zvisor-cases -f pages_only=true
```

## Radxa ROCK 5B+ Hardware Execution & Dashboard Sync

`zvisor-cases` supports running ZVisor EL2 Hosts with `zvisor_vm` Guests on Radxa ROCK 5B+ (`rock_5b_plus/rk3588/smp`) using RK3588 `uart2` (NS16550, 1500000 bps) passthrough and `minilab`'s `board` CLI:

- **Cloud Bundle Build ([`rock5b-build.yml`](.github/workflows/rock5b-build.yml))**: Builds all 17 shards for `rock_5b_plus/rk3588/smp` via [`scripts/build_rock5b_bundle.py`](scripts/build_rock5b_bundle.py) and publishes `zvisor-rock5b-bundle.tar.gz` to the rolling `rock5b-latest` GitHub Release.
- **Remote Hardware Execution & Direct Pages Publish ([`rock5b-hw-test.yml`](.github/workflows/rock5b-hw-test.yml))**: Runs on the `rock5b-hw` self-hosted runner (dedicated non-sudo `github` user, outbound HTTPS only), automatically chained via `workflow_run` after [`rock5b-build.yml`](.github/workflows/rock5b-build.yml) succeeds or triggered on demand, then merges results directly with published QEMU data into GitHub Pages (single `main` branch only).
- **Quick `just` Commands** (see [`docs/ci-and-just-guide.md`](docs/ci-and-just-guide.md) and [`docs/rock5b-runner-setup.md`](docs/rock5b-runner-setup.md)):

```bash
# List all helper recipes
just

# Cloud-build and run a single case on ROCK 5B+, merging into GitHub Pages
just hw-case zvisor.arch.arm64.irq_affinity arch

# Run suites from rock5b-latest on ROCK 5B+
just hw-suite "smoke arch"

# Watch the latest hardware run and inspect runner status
just watch
just runners
```

## License

Licensed under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0).
