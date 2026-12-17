# ARM64 EL2 regression tests

Run the following from the west workspace root with the cases module at
`zvisor_cases`. The standalone app uses Zephyr at non-VHE EL2 with ZVisor
disabled. The virtualization app uses Sysbuild to pair an EL2 Host with a
two-vCPU EL1 Guest.

```sh
export ZEPHYR_BASE="$PWD/zephyr"
python3 zephyr/scripts/twister -v --inline-logs -O twister-el2 \
  -p qemu_cortex_a53/qemu_cortex_a53/el2 \
  -p qemu_cortex_a53/qemu_cortex_a53/smp_el2 \
  -T zvisor_cases/cases/arm64_el2 -T zvisor_cases/cases/arm64_virt
```

## What a passing run means

| Scenario suffix | Positive and negative checks |
| --- | --- |
| `el2_runtime` | Check non-VHE EL2 state, IRQ delivery, PSCI, translation and permissions. Change the virtual offset while observing the physical clock. Mask, expire and rearm the virtual compare, then verify kernel timeout cancellation and one-shot delivery. |
| `.split_eoi`, `.smp` | Exercise split EOI. On SMP, inspect each CPU, reject invalid pin requests and verify that a remote reader observes a remapped page. |
| `.fpu_sharing`, `.fpu_sharing_smp` | Check vector and control state across an asynchronous timer IRQ. The SMP worker migrates across all configured CPUs. |
| `el2_mmu_wx`, `vgic_spi_routing` | Require the expected EL2 instruction permission fault on the writable alias. Exercise virtual priority isolation and active SPI migration. |
| `psci_system_power`, `stage2_psci_bounds` | Exercise shutdown, reset, secondary CPU lifecycle, invalid PSCI parameters, MMIO decoding and Stage-2 access failures. |
| `guest_context_native_wfi`, `guest_context_trapped_wfi` | Exercise the same wait, WFE/SEV, FP/SIMD and timer isolation checks under both WFI policies. The timer CPU retains trapped WFI. Early wakeups are legal. |
| `sysreg_isolation` | Check allowed ID and reset operations. Require a latched VM fault on denied operations, then reset and verify a fresh boot. |
| `host_cpu0_handoff` | Assign CPU0 to the Guest. Verify that main, timer handling and an explicitly pinned dynamic Host worker stay on Host CPUs. |
| `host_service_allowed`, `host_service_conflict` | Pin the same dormant application worker to CPU0 before SMP initialization. With CPU0 reserved for the Host, one VM must be published. With CPU0 assigned to the Guest, require `-EBUSY`, an empty Host mask and no discoverable VM. Start the worker after either outcome and check its original affinity. |

Expected faults are part of these tests. Check each Ztest result and the final
project status. A boot failure in a normal Guest case is a failure even when
the admission test expects that error. These are functional checks. They
do not measure VM exit rates or prove a particular lazy FP save policy.

## Reproduce the CPU0 pair on ROCK 5B

```sh
python3 zvisor_cases/scripts/build_rock5b_bundle.py \
  --zephyr-dir zephyr --module-dir zvisor_cases --out-dir build/arm64-pair \
  --suites arm64_virt --cases 'zvisor_cases.arm64.host_service_*'
```

The two images differ in CPU ownership and the expected admission result.
The conflict profile needs both `ZVISOR_CASE_GUEST_ON_CPU0=1` and
`CONFIG_ZVISOR_CASE_HOST_CONFLICT=y`. Use a fresh bundle after changing
the YAML. The builder reads all scenarios before the first build.

For the standalone eight-core profiles, select `--suites arm64_el2` and
`--cases 'el2.zvisor_cases.arm64.el2_runtime.*smp'`. The RK3588 SMP tests
use the board CPU count. The UP profiles use one CPU.
