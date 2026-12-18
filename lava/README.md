# LAVA Daily Silicon Regression Plan (`radxa-rock-5b-01`, 07:00–09:00 CST)

This directory defines the dedicated **2-hour daily silicon regression & benchmark slot** for internal `pm/poc/zvisor` (`gerrit.jcsmt.com:2222/oss/zephyr`) on the Shanghai hardware farm (`ulan-worker` / `https://lava.jcsmt.com/`).

## Hardware Ownership & Window

| Parameter | Value |
| --- | --- |
| Dedicated Board | `radxa-rock-5b-01` (RK3588, PDU slot 3) |
| LAVA Server / Worker | `https://lava.jcsmt.com/` (`ulan-worker`) |
| Daily Window | **07:00–09:00 UTC+8** (`cron: 0 23 * * *` UTC, `timeout: 120m`) |
| Flash Rule | `rock5b-uboot-loady` (`deploy: to: flasher` + `boot: minimal`; TFTP upgrade planned) |
| Board Isolation | Nightly functional CI excludes `radxa-rock-5b-01` (`--board-exclude radxa-rock-5b-01`) |
| QEMU Benchmarks | **Deprecated** (silicon-only benchmarks; QEMU simulation will be removed in the next version) |

## 2-Hour Budget Allocation (`daily-plan-radxa-rock-5b-01.yaml`)

1. **L1 Core Virtualization & Arch (~25 min, 1×)**: `smoke`, `arm64_el2`, `arm64_virt`, `multi_vm`, `all_cpus`, `arch`, `drivers`, `ztest` (78 cases).
2. **L2 Selected Kernel Regression (~30 min, 1×)**: SMP / scheduler / lock / timer / MMU core cases (excluding multi-minute `timer.cycle64` / `timer.starve`).
3. **L3 Silicon Virtualization Benchmarks (~45 min, tiered averaging)**:
   - **Tier-1 (3× reboot-averaged)**: `vmexit`, `irq_latency`, `mem_io`, `smp_guest`, `lifecycle_boot`, `ivshmem_ipc`, `multi_vm`, `host_interference` (RFC #129322), `host_regression` (64B aligned), `coremark`, `zvisor_bench.thread_metric`.
   - **Tier-2 (1× single-boot multi-period with early-stop)**: `coremark_pro`, `ipi_metric.idle.optimize`, and upstream Zephyr benchmarks.
4. **L4 Headroom (~20 min)**: LAVA job scheduling & transient serial retry buffer.

## Quick Usage

```bash
# Generate LAVA job YAML definitions (PoC or from a compiled rock5b manifest.json)
python3 lava/generate_lava_jobs.py --out-dir /tmp/lava-jobs

# Run the exact same 2h silicon profile directly on radxa-rock-5b-01
just daily-bench
```
