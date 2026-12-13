/* SPDX-License-Identifier: Apache-2.0 */

#include <errno.h>
#include <stdint.h>

#include <zephyr/arch/arm64/lib_helpers.h>
#include <zephyr/arch/cpu.h>
#include <zephyr/devicetree.h>
#include <zephyr/irq.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/barrier.h>

#include "multi_vm_proto.h"

#define IVSHMEM_NODE      DT_COMPAT_GET_ANY_STATUS_OKAY(qemu_ivshmem_flat)
#define IVSHMEM_MMR       DT_REG_ADDR_BY_NAME(IVSHMEM_NODE, mmr)
#define IVSHMEM_MMR_SIZE  DT_REG_SIZE_BY_NAME(IVSHMEM_NODE, mmr)
#define IVSHMEM_SHMEM     DT_REG_ADDR_BY_NAME(IVSHMEM_NODE, shmem)
#define IVSHMEM_SHM_SIZE  DT_REG_SIZE_BY_NAME(IVSHMEM_NODE, shmem)
#define IVSHMEM_IRQ       DT_IRQN(IVSHMEM_NODE)
#define IVSHMEM_PRIO      DT_IRQ(IVSHMEM_NODE, priority)
#define IVSHMEM_FLAGS     DT_IRQ(IVSHMEM_NODE, flags)

#define IVSHMEM_REG_IVPOS    0x08U
#define IVSHMEM_REG_DOORBELL 0x0cU

#define PEER_WAIT_TIMEOUT     K_SECONDS(5)
#define DUPLICATE_IRQ_TIMEOUT K_MSEC(50)
#define PRIVATE_BUF_WORDS     4096U

static K_SEM_DEFINE(doorbell_sem, 0, 32);
static atomic_t doorbell_irqs;
static uint32_t private_ram_buf[PRIVATE_BUF_WORDS];
static uintptr_t ivshmem_mmr_va;

static void ivshmem_isr(const void *arg)
{
	ARG_UNUSED(arg);

	(void)atomic_inc(&doorbell_irqs);
	k_sem_give(&doorbell_sem);
}

static void ring_doorbell(uint16_t peer_id, uint16_t vector)
{
	uint32_t val = ((uint32_t)peer_id << 16) | (uint32_t)vector;

	sys_write32(val, ivshmem_mmr_va + IVSHMEM_REG_DOORBELL);
}

static int check_early_doorbell(uint32_t peer_id)
{
	ring_doorbell((uint16_t)peer_id, 0U);

	IRQ_CONNECT(IVSHMEM_IRQ, IVSHMEM_PRIO, ivshmem_isr, NULL, IVSHMEM_FLAGS);
	irq_enable(IVSHMEM_IRQ);

	if (k_sem_take(&doorbell_sem, PEER_WAIT_TIMEOUT) != 0) {
		return -ETIMEDOUT;
	}
	if (k_sem_take(&doorbell_sem, DUPLICATE_IRQ_TIMEOUT) == 0) {
		return -EALREADY;
	}
	(void)atomic_clear(&doorbell_irqs);
	return 0;
}

static void set_err(volatile struct multi_vm_shm *shm, uint32_t peer_id, int32_t err)
{
	if (peer_id == 0U) {
		shm->vm0_err = err;
	} else {
		shm->vm1_err = err;
	}
	barrier_dmem_fence_full();
}

static void run_ipc_phase(volatile struct multi_vm_shm *shm, uint32_t peer_id)
{
	uint16_t other = (peer_id == 0U) ? 1U : 0U;

	for (uint32_t round = 1U; round <= MULTI_VM_IPC_ROUNDS; round++) {
		if (peer_id == 0U) {
			for (uint32_t i = 0U; i < MULTI_VM_PAYLOAD_WORDS; i++) {
				shm->vm0_to_vm1[i] = multi_vm_pattern(0U, round, i);
			}
			shm->ipc_round = round;
			barrier_dmem_fence_full();
			ring_doorbell(other, 0U);

			if (k_sem_take(&doorbell_sem, PEER_WAIT_TIMEOUT) != 0) {
				set_err(shm, peer_id, -ETIMEDOUT);
				return;
			}
			barrier_dmem_fence_full();
			for (uint32_t i = 0U; i < MULTI_VM_PAYLOAD_WORDS; i++) {
				if (shm->vm1_to_vm0[i] != multi_vm_pattern(1U, round, i)) {
					set_err(shm, peer_id, -EIO);
					return;
				}
			}
			shm->vm0_doorbells = (uint32_t)atomic_get(&doorbell_irqs);
			shm->vm0_ipc_done = round;
			barrier_dmem_fence_full();
		} else {
			if (k_sem_take(&doorbell_sem, PEER_WAIT_TIMEOUT) != 0) {
				set_err(shm, peer_id, -ETIMEDOUT);
				return;
			}
			barrier_dmem_fence_full();
			for (uint32_t i = 0U; i < MULTI_VM_PAYLOAD_WORDS; i++) {
				if (shm->vm0_to_vm1[i] != multi_vm_pattern(0U, round, i)) {
					set_err(shm, peer_id, -EIO);
					return;
				}
				shm->vm1_to_vm0[i] = multi_vm_pattern(1U, round, i);
			}
			shm->vm1_doorbells = (uint32_t)atomic_get(&doorbell_irqs);
			shm->vm1_ipc_done = round;
			barrier_dmem_fence_full();
			ring_doorbell(other, 0U);
		}
	}
}

static void run_isolation_jitter_phase(volatile struct multi_vm_shm *shm, uint32_t peer_id)
{
	uint32_t canary_base = (peer_id == 0U) ? 0xA55A0000U : 0x5AA50000U;
	uint32_t mismatches = 0U;

	for (uint32_t i = 0U; i < PRIVATE_BUF_WORDS; i++) {
		private_ram_buf[i] = canary_base ^ (i * 0x01010101U);
	}
	barrier_dmem_fence_full();

	if (peer_id == 0U) {
		uint64_t freq = read_cntfrq_el0();
		uint64_t target_cycles = (freq * MULTI_VM_JITTER_PERIOD_MS) / 1000ULL;
		uint32_t min_us = UINT32_MAX;
		uint32_t max_us = 0U;
		uint64_t sum_us = 0ULL;

		shm->cntfrq_hz = (uint32_t)freq;
		for (uint32_t s = 0U; s < MULTI_VM_JITTER_SAMPLES; s++) {
			uint64_t t0 = read_cntvct_el0();

			k_msleep(MULTI_VM_JITTER_PERIOD_MS);
			uint64_t t1 = read_cntvct_el0();
			uint64_t elapsed = (t1 >= t0) ? (t1 - t0) : 0ULL;
			uint64_t diff_cyc = (elapsed > target_cycles)
						? (elapsed - target_cycles)
						: (target_cycles - elapsed);
			uint32_t jitter_us = (uint32_t)((diff_cyc * 1000000ULL) / freq);

			if (jitter_us < min_us) {
				min_us = jitter_us;
			}
			if (jitter_us > max_us) {
				max_us = jitter_us;
			}
			sum_us += jitter_us;

			for (uint32_t i = 0U; i < PRIVATE_BUF_WORDS; i += 16U) {
				if (private_ram_buf[i] != (canary_base ^ (i * 0x01010101U))) {
					mismatches++;
				}
			}
		}

		shm->vm1_stress_stop = 1U;
		shm->iso_vm0_mismatches = mismatches;
		shm->timer_samples = MULTI_VM_JITTER_SAMPLES;
		shm->timer_min_jitter_us = (min_us == UINT32_MAX) ? 0U : min_us;
		shm->timer_avg_jitter_us = (uint32_t)(sum_us / MULTI_VM_JITTER_SAMPLES);
		shm->timer_max_jitter_us = max_us;
		barrier_dmem_fence_full();
		shm->iso_vm0_done = 1U;
		barrier_dmem_fence_full();
	} else {
		uint32_t iters = 0U;

		while (shm->vm1_stress_stop == 0U) {
			for (uint32_t i = 0U; i < PRIVATE_BUF_WORDS; i++) {
				if (private_ram_buf[i] != (canary_base ^ (i * 0x01010101U))) {
					mismatches++;
				}
				private_ram_buf[i] = canary_base ^ (i * 0x01010101U);
			}
			iters++;
			shm->vm1_stress_iters = iters;
			barrier_dmem_fence_full();
		}
		shm->iso_vm1_mismatches = mismatches;
		barrier_dmem_fence_full();
		shm->iso_vm1_done = 1U;
		barrier_dmem_fence_full();
	}
}

int main(void)
{
	uint8_t *mmr_raw = NULL;
	uint8_t *shm_raw = NULL;
	volatile struct multi_vm_shm *shm;
	uint32_t peer_id;
	int ret;

	k_mem_map_phys_bare(&mmr_raw, IVSHMEM_MMR, IVSHMEM_MMR_SIZE,
			    K_MEM_CACHE_NONE | K_MEM_PERM_RW);
	k_mem_map_phys_bare(&shm_raw, IVSHMEM_SHMEM, IVSHMEM_SHM_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	ivshmem_mmr_va = (uintptr_t)mmr_raw;
	shm = (volatile struct multi_vm_shm *)shm_raw;

	peer_id = sys_read32(ivshmem_mmr_va + IVSHMEM_REG_IVPOS);

	if (peer_id > 1U) {
		shm->vm0_err = -EINVAL;
		barrier_dmem_fence_full();
		for (;;) {
			k_sleep(K_FOREVER);
		}
	}

	if (peer_id == 0U) {
		shm->vm0_ivpos = peer_id;
	} else {
		shm->vm1_ivpos = peer_id;
	}

	ret = check_early_doorbell(peer_id);
	if (ret != 0) {
		set_err(shm, peer_id, ret);
		for (;;) {
			k_sleep(K_FOREVER);
		}
	}

	barrier_dmem_fence_full();
	if (peer_id == 0U) {
		shm->vm0_ready = 1U;
	} else {
		shm->vm1_ready = 1U;
	}
	barrier_dmem_fence_full();

	bool ran_ipc = false;
	bool ran_iso = false;

	for (;;) {
		barrier_dmem_fence_full();
		uint32_t cmd = shm->host_cmd;

		if (cmd == MULTI_VM_PHASE_BUSY && peer_id == 0U && !shm->busy_started) {
			shm->busy_started = 1U;
			barrier_dmem_fence_full();
			k_busy_wait(50000);
			barrier_dmem_fence_full();
			shm->busy_done = 1U;
		} else if (cmd == MULTI_VM_PHASE_IPC && !ran_ipc) {
			run_ipc_phase(shm, peer_id);
			ran_ipc = true;
		} else if (cmd == MULTI_VM_PHASE_ISOLATION && !ran_iso) {
			run_isolation_jitter_phase(shm, peer_id);
			ran_iso = true;
		} else if (cmd == MULTI_VM_PHASE_DONE) {
			break;
		} else {
			if (cmd == MULTI_VM_PHASE_HEARTBEAT) {
				shm->heartbeat[peer_id]++;
			}
			k_msleep(2);
		}
	}

	for (;;) {
		k_sleep(K_FOREVER);
	}
	return 0;
}
