/* SPDX-License-Identifier: Apache-2.0 */

#ifndef ZVISOR_CASES_ALL_CPUS_SHM_H_
#define ZVISOR_CASES_ALL_CPUS_SHM_H_

#include <stdint.h>

#define ALL_CPUS_SHM_MAGIC       0x5a564143U /* "ZVAC" */
#define ALL_CPUS_DIRTY_SENTINEL  0xdeadbeefU
#define ALL_CPUS_PRIVATE_WORDS   2048U
#define ALL_CPUS_VM1_SLEEP_MS    25U
#define ALL_CPUS_MIN_SLEEP_MS    15ULL
#define ALL_CPUS_MIN_WINDOW_MS   30ULL
#define ALL_CPUS_TIMEOUT_MS      15000ULL

struct all_cpus_vm0_state {
	uint32_t magic;
	uint32_t window_open;
	uint32_t done;
	uint32_t reserved;
	uint64_t busy_iters;
	uint64_t window_start_cnt;
	uint64_t window_end_cnt;
};

struct all_cpus_vm1_state {
	uint32_t boot_count;
	uint32_t pre_reset_wakes;
	uint32_t post_reset_wakes;
	uint32_t reset_requested;
	uint32_t reset_verified;
	uint32_t pre_reset_elapsed_ms;
	uint32_t post_reset_elapsed_ms;
	uint32_t private_mismatches;
	int32_t err;
};

struct all_cpus_shm {
	struct all_cpus_vm0_state vm0 __aligned(64);
	struct all_cpus_vm1_state vm1 __aligned(64);
};

static inline uint32_t all_cpus_private_pattern(uint32_t vm_id, uint32_t idx)
{
	uint32_t base = (vm_id == 0U) ? 0xa55a0000U : 0x5aa50000U;

	return base ^ (idx * 0x01010101U);
}

#endif /* ZVISOR_CASES_ALL_CPUS_SHM_H_ */
