/* SPDX-License-Identifier: Apache-2.0 */

#include <stdint.h>
#include <string.h>

#include <zephyr/devicetree.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/sys/barrier.h>
#include <zephyr/sys/printk.h>
#include <zephyr/ztest.h>
#include <zephyr/zvisor/zvisor.h>

#include "multi_vm_proto.h"

#define POLL_INTERVAL_MS 10
#define POLL_TIMEOUT     K_SECONDS(20)

struct zvisor_multi_vm_fixture {
	const struct zvisor_vm *vm0;
	const struct zvisor_vm *vm1;
	volatile struct multi_vm_shm *shm;
};

static bool wait_condition(volatile uint32_t *v0, uint32_t exp0,
			   volatile uint32_t *v1, uint32_t exp1,
			   volatile struct multi_vm_shm *shm)
{
	k_timepoint_t deadline = sys_timepoint_calc(POLL_TIMEOUT);

	for (;;) {
		barrier_dmem_fence_full();
		if (shm->vm0_err != 0 || shm->vm1_err != 0) {
			return false;
		}
		if (*v0 >= exp0 && *v1 >= exp1) {
			return true;
		}
		if (sys_timepoint_expired(deadline)) {
			return false;
		}
		k_msleep(POLL_INTERVAL_MS);
	}
}

static void *multi_vm_setup(void)
{
	static struct zvisor_multi_vm_fixture fx;
	uint8_t *mapped = NULL;

	zassert_equal(zvisor_boot_status_get(), 0, "ZVisor boot init failed");

	fx.vm0 = zvisor_vm_get_by_id(0U);
	fx.vm1 = zvisor_vm_get_by_id(1U);
	zassert_not_null(fx.vm0, "VM0 not found");
	zassert_not_null(fx.vm1, "VM1 not found");

	k_mem_map_phys_bare(&mapped, DT_REG_ADDR(DT_NODELABEL(host_shm0)),
			    DT_REG_SIZE(DT_NODELABEL(host_shm0)),
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	zassert_not_null(mapped, "failed to map shared memory");
	fx.shm = (volatile struct multi_vm_shm *)mapped;

	memset(mapped, 0, sizeof(*fx.shm));
	fx.shm->magic = MULTI_VM_SHM_MAGIC;
	fx.shm->host_cmd = MULTI_VM_PHASE_BOOT;
	barrier_dmem_fence_full();

	zassert_equal(zvisor_vm_create(fx.vm0), 0, "VM0 create failed");
	zassert_equal(zvisor_vm_create(fx.vm1), 0, "VM1 create failed");
	zassert_equal(zvisor_vm_start(fx.vm0), 0, "VM0 start failed");
	zassert_equal(zvisor_vm_start(fx.vm1), 0, "VM1 start failed");

	zassert_true(wait_condition(&fx.shm->vm0_ready, 1U, &fx.shm->vm1_ready, 1U, fx.shm),
		     "Dual VMs failed to boot and complete early doorbell check (vm0_err=%d vm1_err=%d)",
		     fx.shm->vm0_err, fx.shm->vm1_err);

	return &fx;
}

static void multi_vm_teardown(void *data)
{
	struct zvisor_multi_vm_fixture *fx = data;

	if (fx == NULL) {
		return;
	}
	if (fx->shm != NULL) {
		fx->shm->vm1_stress_stop = 1U;
		fx->shm->host_cmd = MULTI_VM_PHASE_DONE;
		barrier_dmem_fence_full();
	}
	if (fx->vm0 != NULL) {
		(void)zvisor_vm_destroy(fx->vm0);
	}
	if (fx->vm1 != NULL) {
		(void)zvisor_vm_destroy(fx->vm1);
	}
}

#if defined(CONFIG_ZVISOR_CASE_MULTI_VM_CPU0_RESTART)
ZTEST_F(zvisor_multi_vm, test_cpu0_restart)
{
	const struct zvisor_vm *vms[] = {fixture->vm0, fixture->vm1};
	volatile struct multi_vm_shm *shm = fixture->shm;
	volatile uint32_t *beats = shm->heartbeat;

	/* Both QEMU CPUs are assigned. The Host test thread shares CPU0 with VM0. */
	if (IS_ENABLED(CONFIG_QEMU_TARGET)) {
		shm->host_cmd = MULTI_VM_PHASE_BUSY;
		barrier_dmem_fence_full();
		zassert_true(WAIT_FOR(shm->busy_started, 2000000, k_msleep(1)),
			     "VM0 did not start the busy interval");
		barrier_dmem_fence_full();
		zassert_true(shm->busy_done, "Host preempted VM0 on CPU0");
	}

	shm->host_cmd = MULTI_VM_PHASE_HEARTBEAT;
	barrier_dmem_fence_full();
	zassert_true(wait_condition(&beats[0], 2U, &beats[1], 2U, shm));

	for (size_t target = 0; target < ARRAY_SIZE(vms); target++) {
		size_t peer = 1U - target;

		zassert_ok(zvisor_vm_stop(vms[target]));
		uint32_t stopped = beats[target];
		uint32_t next = beats[peer] + 2U;

		zassert_true(wait_condition(&beats[target], stopped, &beats[peer], next, shm),
			     "Peer stalled during stop");
		zassert_equal(beats[target], stopped, "Stopped Guest kept running");

		zassert_ok(zvisor_vm_start(vms[target]));
		zassert_true(wait_condition(&beats[0], beats[0] + 2U, &beats[1], beats[1] + 2U,
					    shm), "Guests stalled after restart");
	}
}
#endif

#if defined(CONFIG_ZVISOR_CASE_MULTI_VM_IVSHMEM_DOORBELL)
ZTEST_F(zvisor_multi_vm, test_early_doorbell_and_ivpos)
{
	barrier_dmem_fence_full();
	zassert_equal(fixture->shm->vm0_ivpos, 0U, "Unexpected VM0 IVPOS (%u)",
		      fixture->shm->vm0_ivpos);
	zassert_equal(fixture->shm->vm1_ivpos, 1U, "Unexpected VM1 IVPOS (%u)",
		      fixture->shm->vm1_ivpos);
	zassert_equal(fixture->shm->vm0_err, 0, "VM0 early doorbell error (%d)",
		      fixture->shm->vm0_err);
	zassert_equal(fixture->shm->vm1_err, 0, "VM1 early doorbell error (%d)",
		      fixture->shm->vm1_err);
}

ZTEST_F(zvisor_multi_vm, test_cross_vm_doorbell_zero_copy)
{
	fixture->shm->host_cmd = MULTI_VM_PHASE_IPC;
	barrier_dmem_fence_full();

	zassert_true(wait_condition(&fixture->shm->vm0_ipc_done, MULTI_VM_IPC_ROUNDS,
				    &fixture->shm->vm1_ipc_done, MULTI_VM_IPC_ROUNDS,
				    fixture->shm),
		     "Cross-VM ivshmem IPC timed out (vm0=%u vm1=%u err0=%d err1=%d)",
		     fixture->shm->vm0_ipc_done, fixture->shm->vm1_ipc_done,
		     fixture->shm->vm0_err, fixture->shm->vm1_err);

	zassert_equal(fixture->shm->vm0_err, 0, "VM0 IPC error (%d)", fixture->shm->vm0_err);
	zassert_equal(fixture->shm->vm1_err, 0, "VM1 IPC error (%d)", fixture->shm->vm1_err);
	zassert_true(fixture->shm->vm0_doorbells >= MULTI_VM_IPC_ROUNDS,
		     "VM0 missed doorbell IRQs (%u < %u)",
		     fixture->shm->vm0_doorbells, MULTI_VM_IPC_ROUNDS);
	zassert_true(fixture->shm->vm1_doorbells >= MULTI_VM_IPC_ROUNDS,
		     "VM1 missed doorbell IRQs (%u < %u)",
		     fixture->shm->vm1_doorbells, MULTI_VM_IPC_ROUNDS);

	printk("multi_vm_ipc: rounds=%u payload=4KiB vm0_db=%u vm1_db=%u\n",
	       MULTI_VM_IPC_ROUNDS, fixture->shm->vm0_doorbells, fixture->shm->vm1_doorbells);
}
#endif

#if defined(CONFIG_ZVISOR_CASE_MULTI_VM_CONCURRENT_ISOLATION_JITTER)
ZTEST_F(zvisor_multi_vm, test_stage2_isolation_and_concurrent_timer_jitter)
{
	fixture->shm->host_cmd = MULTI_VM_PHASE_ISOLATION;
	barrier_dmem_fence_full();

	zassert_true(wait_condition(&fixture->shm->iso_vm0_done, 1U,
				    &fixture->shm->iso_vm1_done, 1U,
				    fixture->shm),
		     "Concurrent isolation/jitter phase timed out (vm0=%u vm1=%u err0=%d err1=%d)",
		     fixture->shm->iso_vm0_done, fixture->shm->iso_vm1_done,
		     fixture->shm->vm0_err, fixture->shm->vm1_err);

	zassert_equal(fixture->shm->iso_vm0_mismatches, 0U,
		      "VM0 private Stage-2 memory corrupted (%u mismatches)",
		      fixture->shm->iso_vm0_mismatches);
	zassert_equal(fixture->shm->iso_vm1_mismatches, 0U,
		      "VM1 private Stage-2 memory corrupted (%u mismatches)",
		      fixture->shm->iso_vm1_mismatches);
	zassert_equal(fixture->shm->timer_samples, MULTI_VM_JITTER_SAMPLES,
		      "Unexpected timer sample count (%u)", fixture->shm->timer_samples);
	zassert_true(fixture->shm->vm1_stress_iters > 0U,
		     "VM1 stress loop did not execute concurrently");

	printk("multi_vm_jitter: samples=%u period=%ums cntfrq=%uHz vm1_iters=%u "
	       "jitter_us(min=%u avg=%u max=%u)\n",
	       fixture->shm->timer_samples, MULTI_VM_JITTER_PERIOD_MS,
	       fixture->shm->cntfrq_hz, fixture->shm->vm1_stress_iters,
	       fixture->shm->timer_min_jitter_us, fixture->shm->timer_avg_jitter_us,
	       fixture->shm->timer_max_jitter_us);

#if defined(CONFIG_BOARD_ROCK_5B_PLUS)
	/* Real RK3588 hardware (VM0 on A55, VM1 stressing A76) should stay well under 2 ms jitter. */
	zassert_true(fixture->shm->timer_max_jitter_us < 2000U,
		     "Excessive real-time timer jitter on RK3588: max=%u us",
		     fixture->shm->timer_max_jitter_us);
#endif
}
#endif

ZTEST_SUITE(zvisor_multi_vm, NULL, multi_vm_setup, NULL, NULL, multi_vm_teardown);
