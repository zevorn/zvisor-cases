/* SPDX-License-Identifier: Apache-2.0 */

#include <errno.h>
#include <stdint.h>

#include <zephyr/arch/arm64/lib_helpers.h>
#include <zephyr/arch/cpu.h>
#include <zephyr/devicetree.h>
#include <zephyr/kernel.h>
#ifdef CONFIG_MMU
#include <zephyr/kernel/internal/mm.h>
#endif
#include <zephyr/sys/barrier.h>
#include <zephyr/sys/reboot.h>

#include "all_cpus_shm.h"

#define SHARED_MEM_GPA  DT_REG_ADDR(DT_NODELABEL(shared_mem))
#define SHARED_MEM_SIZE DT_REG_SIZE(DT_NODELABEL(shared_mem))

/* Cleared by ZVisor on PSCI SYSTEM_RESET; verifies private RAM reset. */
static uint32_t vm1_private_sentinel;
static uint32_t vm1_private_buf[ALL_CPUS_PRIVATE_WORDS];

static volatile struct all_cpus_shm *shm_map(void)
{
#ifdef CONFIG_MMU
	uint8_t *mapped = NULL;

	k_mem_map_phys_bare(&mapped, SHARED_MEM_GPA, SHARED_MEM_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	if (mapped == NULL) {
		for (;;) {
			k_sleep(K_FOREVER);
		}
	}
	return (volatile struct all_cpus_shm *)mapped;
#else
	return (volatile struct all_cpus_shm *)(uintptr_t)SHARED_MEM_GPA;
#endif
}

static void fail_and_halt(volatile struct all_cpus_shm *shm, int32_t err)
{
	shm->vm1.err = err;
	barrier_dmem_fence_full();
	for (;;) {
		k_sleep(K_FOREVER);
	}
}

static void fill_private_buf(void)
{
	for (uint32_t i = 0U; i < ALL_CPUS_PRIVATE_WORDS; i++) {
		vm1_private_buf[i] = all_cpus_private_pattern(1U, i);
	}
}

static uint32_t check_private_buf(void)
{
	uint32_t mismatches = 0U;

	for (uint32_t i = 0U; i < ALL_CPUS_PRIVATE_WORDS; i++) {
		if (vm1_private_buf[i] != all_cpus_private_pattern(1U, i)) {
			mismatches++;
		}
	}
	return mismatches;
}

static int sleep_and_measure_ms(uint64_t cntfrq, uint32_t *elapsed_ms_out)
{
	uint64_t t0 = read_cntvct_el0();
	uint64_t t1;
	uint64_t elapsed_ms;

	k_msleep(ALL_CPUS_VM1_SLEEP_MS);
	t1 = read_cntvct_el0();
	elapsed_ms = (t1 >= t0) ? (((t1 - t0) * 1000ULL) / cntfrq) : 0ULL;
	*elapsed_ms_out = (uint32_t)elapsed_ms;

	return (elapsed_ms >= ALL_CPUS_MIN_SLEEP_MS) ? 0 : -ETIME;
}

int main(void)
{
	volatile struct all_cpus_shm *shm = shm_map();
	uint64_t cntfrq = read_cntfrq_el0();
	uint64_t timeout_cycles;
	uint32_t elapsed_ms = 0U;
	uint32_t boot;
	int ret;

	if (cntfrq == 0ULL) {
		fail_and_halt(shm, -EINVAL);
	}
	timeout_cycles = (cntfrq * ALL_CPUS_TIMEOUT_MS) / 1000ULL;

	barrier_dmem_fence_full();
	if (shm->vm0.magic != ALL_CPUS_SHM_MAGIC) {
		fail_and_halt(shm, -EPROTO);
	}

	/* Private RAM must be zeroed on both initial boot and PSCI SYSTEM_RESET. */
	if (vm1_private_sentinel != 0U) {
		fail_and_halt(shm, -EFAULT);
	}
	vm1_private_sentinel = ALL_CPUS_DIRTY_SENTINEL;
	fill_private_buf();

	boot = shm->vm1.boot_count;
	if (boot == 0U) {
		uint64_t wait_start;

		shm->vm1.boot_count = 1U;
		barrier_dmem_fence_full();

		/* Wait until VM0 is actively busy-computing on CPU0. */
		wait_start = read_cntvct_el0();
		while (shm->vm0.window_open == 0U || shm->vm0.busy_iters == 0ULL) {
			barrier_dmem_fence_full();
			if ((read_cntvct_el0() - wait_start) > timeout_cycles) {
				fail_and_halt(shm, -ETIMEDOUT);
			}
			arch_nop();
		}

		ret = sleep_and_measure_ms(cntfrq, &elapsed_ms);
		if (ret != 0) {
			fail_and_halt(shm, ret);
		}

		shm->vm1.private_mismatches += check_private_buf();
		shm->vm1.pre_reset_elapsed_ms = elapsed_ms;
		shm->vm1.pre_reset_wakes = 1U;
		shm->vm1.reset_requested = 1U;
		barrier_dmem_fence_full();

		sys_reboot(SYS_REBOOT_COLD);
		fail_and_halt(shm, -EIO);
	} else if (boot == 1U) {
		if (shm->vm1.reset_requested != 1U) {
			fail_and_halt(shm, -EBADMSG);
		}
		if (shm->vm0.window_open != 1U || shm->vm0.done != 0U) {
			fail_and_halt(shm, -ESTALE);
		}

		shm->vm1.boot_count = 2U;
		barrier_dmem_fence_full();

		ret = sleep_and_measure_ms(cntfrq, &elapsed_ms);
		if (ret != 0) {
			fail_and_halt(shm, ret);
		}

		shm->vm1.private_mismatches += check_private_buf();
		shm->vm1.post_reset_elapsed_ms = elapsed_ms;
		shm->vm1.post_reset_wakes = 1U;
		barrier_dmem_fence_full();
		shm->vm1.reset_verified = 1U;
		barrier_dmem_fence_full();
	} else {
		fail_and_halt(shm, -EALREADY);
	}

	for (;;) {
		k_sleep(K_FOREVER);
	}
	return 0;
}
