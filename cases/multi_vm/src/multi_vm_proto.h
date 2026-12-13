/* SPDX-License-Identifier: Apache-2.0 */

#ifndef ZVISOR_CASES_MULTI_VM_PROTO_H_
#define ZVISOR_CASES_MULTI_VM_PROTO_H_

#include <stdint.h>

#define MULTI_VM_SHM_MAGIC        0x5a564d31U
#define MULTI_VM_IPC_ROUNDS       16U
#define MULTI_VM_PAYLOAD_WORDS    1024U /* 4 KiB zero-copy payload */
#define MULTI_VM_JITTER_SAMPLES   40U
#define MULTI_VM_JITTER_PERIOD_MS 2U

#define MULTI_VM_PHASE_BOOT       0U
#define MULTI_VM_PHASE_IPC        1U
#define MULTI_VM_PHASE_ISOLATION  2U
#define MULTI_VM_PHASE_DONE       3U
#define MULTI_VM_PHASE_HEARTBEAT  4U
#define MULTI_VM_PHASE_BUSY       5U

struct multi_vm_shm {
	uint32_t magic;
	uint32_t host_cmd;
	uint32_t vm0_ivpos;
	uint32_t vm1_ivpos;
	uint32_t vm0_ready;
	uint32_t vm1_ready;
	int32_t vm0_err;
	int32_t vm1_err;
	uint32_t heartbeat[2];
	uint32_t busy_started;
	uint32_t busy_done;

	/* Phase 1: ivshmem-flat doorbell & zero-copy payload */
	uint32_t ipc_round;
	uint32_t vm0_ipc_done;
	uint32_t vm1_ipc_done;
	uint32_t vm0_doorbells;
	uint32_t vm1_doorbells;

	/* Phase 2: concurrent Stage-2 isolation & real-time timer jitter */
	uint32_t iso_vm0_done;
	uint32_t iso_vm1_done;
	uint32_t iso_vm0_mismatches;
	uint32_t iso_vm1_mismatches;
	uint32_t vm1_stress_stop;
	uint32_t vm1_stress_iters;
	uint32_t timer_samples;
	uint32_t timer_min_jitter_us;
	uint32_t timer_avg_jitter_us;
	uint32_t timer_max_jitter_us;
	uint32_t cntfrq_hz;

	/* Zero-copy 4 KiB payload buffers */
	uint32_t vm0_to_vm1[MULTI_VM_PAYLOAD_WORDS];
	uint32_t vm1_to_vm0[MULTI_VM_PAYLOAD_WORDS];
};

static inline uint32_t multi_vm_pattern(uint32_t sender, uint32_t round, uint32_t idx)
{
	return ((sender + 1U) << 28) ^ (round * 0x01010101U) ^ (idx * 0x9e3779b1U);
}

#endif /* ZVISOR_CASES_MULTI_VM_PROTO_H_ */
