/* SPDX-License-Identifier: Apache-2.0 */

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>

#include <zephyr/arch/arm64/lib_helpers.h>
#include <zephyr/arch/cpu.h>
#include <zephyr/devicetree.h>
#include <zephyr/kernel.h>
#ifdef CONFIG_MMU
#include <zephyr/kernel/internal/mm.h>
#endif
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/barrier.h>
#include <zephyr/sys/printk.h>

#include "all_cpus_shm.h"

#define SHARED_MEM_GPA  DT_REG_ADDR(DT_NODELABEL(shared_mem))
#define SHARED_MEM_SIZE DT_REG_SIZE(DT_NODELABEL(shared_mem))

static uint32_t vm0_private_buf[ALL_CPUS_PRIVATE_WORDS];

static volatile struct all_cpus_shm *shm_map(void)
{
#ifdef CONFIG_MMU
	uint8_t *mapped = NULL;

	k_mem_map_phys_bare(&mapped, SHARED_MEM_GPA, SHARED_MEM_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	return (volatile struct all_cpus_shm *)mapped;
#else
	return (volatile struct all_cpus_shm *)(uintptr_t)SHARED_MEM_GPA;
#endif
}

#if CONFIG_MP_MAX_NUM_CPUS > 1
#define VM0_SECONDARY_CPUS (CONFIG_MP_MAX_NUM_CPUS - 1)
#define VM0_WORKER_STACK   1024
#define VM0_MPIDR_AFF_MASK 0xff00ffffffULL

struct vm0_worker {
	atomic_t started;
	uint32_t cpu_id;
	uint64_t mpidr;
	volatile uint64_t beats;
	uint64_t window_beats;
} __aligned(64);

K_THREAD_STACK_ARRAY_DEFINE(vm0_worker_stacks, VM0_SECONDARY_CPUS, VM0_WORKER_STACK);
static struct k_thread vm0_worker_threads[VM0_SECONDARY_CPUS];
static struct vm0_worker vm0_workers[VM0_SECONDARY_CPUS];
static atomic_t vm0_workers_stop;
static uint64_t vm0_main_mpidr;

static void vm0_worker_entry(void *p1, void *p2, void *p3)
{
	struct vm0_worker *w = p1;

	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	w->cpu_id = arch_curr_cpu()->id;
	w->mpidr = read_mpidr_el1() & VM0_MPIDR_AFF_MASK;
	atomic_set(&w->started, 1);

	/* Keep every secondary vCPU executing, without WFI, until VM0 is done. */
	while (atomic_get(&vm0_workers_stop) == 0) {
		w->beats++;
	}
}

/* Start one pinned worker per secondary vCPU and check where each one runs. */
static const char *vm0_cpus_start(uint64_t timeout_cycles)
{
	uint64_t wait_start;

	vm0_main_mpidr = read_mpidr_el1() & VM0_MPIDR_AFF_MASK;
	if (arch_curr_cpu()->id != 0U) {
		return "main_not_cpu0";
	}

	for (uint32_t i = 0U; i < VM0_SECONDARY_CPUS; i++) {
		k_tid_t tid = k_thread_create(&vm0_worker_threads[i], vm0_worker_stacks[i],
					      K_THREAD_STACK_SIZEOF(vm0_worker_stacks[i]),
					      vm0_worker_entry, &vm0_workers[i], NULL, NULL,
					      K_PRIO_PREEMPT(1), 0, K_FOREVER);

		if (k_thread_cpu_pin(tid, (int)(i + 1U)) != 0) {
			return "secondary_pin_failed";
		}
		k_thread_start(tid);
	}

	wait_start = read_cntvct_el0();
	for (uint32_t i = 0U; i < VM0_SECONDARY_CPUS; i++) {
		while (atomic_get(&vm0_workers[i].started) == 0) {
			if ((read_cntvct_el0() - wait_start) > timeout_cycles) {
				return "secondary_cpu_timeout";
			}
			arch_nop();
		}
	}

	for (uint32_t i = 0U; i < VM0_SECONDARY_CPUS; i++) {
		if (vm0_workers[i].cpu_id != i + 1U) {
			return "secondary_cpu_mismatch";
		}
		if (vm0_workers[i].mpidr == vm0_main_mpidr) {
			return "secondary_mpidr_duplicate";
		}
		for (uint32_t j = 0U; j < i; j++) {
			if (vm0_workers[i].mpidr == vm0_workers[j].mpidr) {
				return "secondary_mpidr_duplicate";
			}
		}
	}
	return NULL;
}

static void vm0_cpus_window_open(void)
{
	for (uint32_t i = 0U; i < VM0_SECONDARY_CPUS; i++) {
		vm0_workers[i].window_beats = vm0_workers[i].beats;
	}
}

/* Every secondary vCPU must have kept running across the VM1 reset window. */
static const char *vm0_cpus_window_close(void)
{
	const char *reason = NULL;

	for (uint32_t i = 0U; i < VM0_SECONDARY_CPUS; i++) {
		if (vm0_workers[i].beats <= vm0_workers[i].window_beats) {
			reason = "secondary_cpu_stalled";
		}
	}
	atomic_set(&vm0_workers_stop, 1);

	if (arch_curr_cpu()->id != 0U) {
		reason = "main_not_cpu0";
	}
	return reason;
}

static void vm0_cpus_report(void)
{
	printk("ALL_CPUS_VM0_CPUS count=%u main_cpu=%u mpidr=0x%" PRIx64,
	       CONFIG_MP_MAX_NUM_CPUS, arch_curr_cpu()->id, vm0_main_mpidr);
	for (uint32_t i = 0U; i < VM0_SECONDARY_CPUS; i++) {
		printk(",0x%" PRIx64, vm0_workers[i].mpidr);
	}
	printk("\n");
}
#endif /* CONFIG_MP_MAX_NUM_CPUS > 1 */

static uint32_t init_private_buf(void)
{
	uint32_t acc = 0U;

	for (uint32_t i = 0U; i < ALL_CPUS_PRIVATE_WORDS; i++) {
		uint32_t v = all_cpus_private_pattern(0U, i);

		vm0_private_buf[i] = v;
		acc ^= v;
	}
	return acc;
}

static uint32_t verify_private_buf_full(void)
{
	uint32_t mismatches = 0U;

	for (uint32_t i = 0U; i < ALL_CPUS_PRIVATE_WORDS; i++) {
		if (vm0_private_buf[i] != all_cpus_private_pattern(0U, i)) {
			mismatches++;
		}
	}
	return mismatches;
}

int main(void)
{
	volatile struct all_cpus_shm *shm = shm_map();
	uint64_t cntfrq = read_cntfrq_el0();
	uint64_t timeout_cycles;
	uint64_t wait_start;
	uint64_t t_start;
	uint64_t t_end;
	uint64_t elapsed_ms;
	uint64_t busy_iters = 0ULL;
	uint32_t vm0_mismatches = 0U;
	uint32_t acc;
	bool saw_pre_reset_wake = false;
	bool saw_reset_req = false;
	bool saw_reboot = false;
	const char *fail_reason = NULL;

	if (cntfrq == 0ULL) {
		printk("ALL_CPUS_FAIL reason=zero_cntfrq\nPROJECT EXECUTION FAILED\n");
		for (;;) {
			arch_nop();
		}
	}
	timeout_cycles = (cntfrq * ALL_CPUS_TIMEOUT_MS) / 1000ULL;

	acc = init_private_buf();
	barrier_dmem_fence_full();

	if (shm == NULL || shm->vm0.magic != ALL_CPUS_SHM_MAGIC) {
		printk("ALL_CPUS_FAIL reason=bad_magic magic=0x%08x\nPROJECT EXECUTION FAILED\n",
		       (shm == NULL) ? 0U : shm->vm0.magic);
		for (;;) {
			arch_nop();
		}
	}

#if CONFIG_MP_MAX_NUM_CPUS > 1
	fail_reason = vm0_cpus_start(timeout_cycles);
#endif

	/* Busy-wait for VM1 initial boot without executing WFI. */
	wait_start = read_cntvct_el0();
	while (fail_reason == NULL && shm->vm1.boot_count < 1U) {
		barrier_dmem_fence_full();
		if (shm->vm1.err != 0) {
			fail_reason = "vm1_boot_error";
			break;
		}
		if ((read_cntvct_el0() - wait_start) > timeout_cycles) {
			fail_reason = "vm1_boot_timeout";
			break;
		}
		arch_nop();
	}

	t_start = read_cntvct_el0();
	shm->vm0.window_start_cnt = t_start;
	shm->vm0.busy_iters = 0ULL;
#if CONFIG_MP_MAX_NUM_CPUS > 1
	vm0_cpus_window_open();
#endif
	barrier_dmem_fence_full();
	shm->vm0.window_open = 1U;
	barrier_dmem_fence_full();

	/*
	 * Stay continuously busy on CPU0 with zero WFI/sleep calls while VM1
	 * wakes via its virtual timer on CPU1 and executes PSCI SYSTEM_RESET.
	 */
	while (fail_reason == NULL) {
		uint32_t offset = (uint32_t)(busy_iters & 15ULL);

		for (uint32_t i = offset; i < ALL_CPUS_PRIVATE_WORDS; i += 16U) {
			uint32_t expected = all_cpus_private_pattern(0U, i);
			uint32_t actual = vm0_private_buf[i];

			if (actual != expected) {
				vm0_mismatches++;
			}
			acc = (acc * 1664525U) + 1013904223U + actual;
		}

		busy_iters++;
		shm->vm0.busy_iters = busy_iters;
		barrier_dmem_fence_full();

		if (shm->vm1.pre_reset_wakes >= 1U) {
			saw_pre_reset_wake = true;
		}
		if (shm->vm1.reset_requested >= 1U) {
			saw_reset_req = true;
		}
		if (shm->vm1.boot_count >= 2U) {
			saw_reboot = true;
		}
		if (shm->vm1.err != 0) {
			fail_reason = "vm1_error";
			break;
		}
		if (shm->vm1.reset_verified != 0U) {
			break;
		}
		if ((read_cntvct_el0() - t_start) > timeout_cycles) {
			fail_reason = "window_timeout";
			break;
		}
	}

	t_end = read_cntvct_el0();
	shm->vm0.window_end_cnt = t_end;
	shm->vm0.done = 1U;
	barrier_dmem_fence_full();

	vm0_mismatches += verify_private_buf_full();
	elapsed_ms = (t_end >= t_start) ? (((t_end - t_start) * 1000ULL) / cntfrq) : 0ULL;

	if (fail_reason == NULL) {
		if (shm->vm1.err != 0) {
			fail_reason = "vm1_error";
		} else if (shm->vm1.boot_count != 2U) {
			fail_reason = "unexpected_boot_count";
		} else if (!saw_pre_reset_wake || shm->vm1.pre_reset_wakes != 1U) {
			fail_reason = "missing_pre_reset_wake";
		} else if (!saw_reset_req || shm->vm1.reset_requested != 1U) {
			fail_reason = "missing_reset_request";
		} else if (!saw_reboot || shm->vm1.reset_verified != 1U) {
			fail_reason = "reset_not_verified";
		} else if (shm->vm1.post_reset_wakes != 1U) {
			fail_reason = "missing_post_reset_wake";
		} else if (vm0_mismatches != 0U || shm->vm1.private_mismatches != 0U) {
			fail_reason = "stage2_isolation_mismatch";
		} else if (busy_iters == 0ULL || elapsed_ms < ALL_CPUS_MIN_WINDOW_MS) {
			fail_reason = "window_too_short";
		}
	}

#if CONFIG_MP_MAX_NUM_CPUS > 1
	{
		const char *cpus_reason = vm0_cpus_window_close();

		if (fail_reason == NULL) {
			fail_reason = cpus_reason;
		}
	}
	vm0_cpus_report();
#endif

	if (fail_reason == NULL) {
		printk("ALL_CPUS_PASS vm0_iters=%" PRIu64 " elapsed_ms=%" PRIu64
		       " vm1_boots=%u vm1_wakes=%u+%u vm1_sleep_ms=%u+%u"
		       " iso_err=%u+%u acc=0x%08x\n",
		       busy_iters, elapsed_ms, shm->vm1.boot_count,
		       shm->vm1.pre_reset_wakes, shm->vm1.post_reset_wakes,
		       shm->vm1.pre_reset_elapsed_ms, shm->vm1.post_reset_elapsed_ms,
		       vm0_mismatches, shm->vm1.private_mismatches, acc);
	} else {
		printk("ALL_CPUS_FAIL reason=%s vm0_iters=%" PRIu64 " elapsed_ms=%" PRIu64
		       " vm1_boots=%u vm1_wakes=%u+%u reset_req=%u verified=%u"
		       " vm1_err=%d iso_err=%u+%u\n"
		       "PROJECT EXECUTION FAILED\n",
		       fail_reason, busy_iters, elapsed_ms, shm->vm1.boot_count,
		       shm->vm1.pre_reset_wakes, shm->vm1.post_reset_wakes,
		       shm->vm1.reset_requested, shm->vm1.reset_verified,
		       shm->vm1.err, vm0_mismatches, shm->vm1.private_mismatches);
	}

	for (;;) {
		k_sleep(K_FOREVER);
	}
	return 0;
}
