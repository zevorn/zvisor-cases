/* SPDX-License-Identifier: Apache-2.0 */

#include <errno.h>
#include <string.h>

#include <zephyr/cache.h>
#include <zephyr/devicetree.h>
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/sys/barrier.h>
#include <zephyr/sys/util.h>
#include <zephyr/zvisor/zvisor.h>
#include <zephyr/zvisor_generated.h>

#include "all_cpus_shm.h"

BUILD_ASSERT(ZVISOR_GENERATED_VCPU_COUNT == CONFIG_MP_MAX_NUM_CPUS,
	     "Assign every Host CPU to a Guest vCPU");
BUILD_ASSERT(ZVISOR_GENERATED_VM_COUNT == 2,
	     "All-CPUs isolation case requires exactly two VMs");
BUILD_ASSERT(CONFIG_ZVISOR_SYS_INIT_PRIORITY > 500,
	     "Shared memory init must run before ZVisor auto-start");

static int all_cpus_shm_init(void)
{
	uint8_t *mapped = NULL;
	struct all_cpus_shm *shm;

	k_mem_map_phys_bare(&mapped, DT_REG_ADDR(DT_NODELABEL(host_shm0)),
			    DT_REG_SIZE(DT_NODELABEL(host_shm0)),
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	if (mapped == NULL) {
		return -ENOMEM;
	}

	memset(mapped, 0, sizeof(*shm));
	shm = (struct all_cpus_shm *)mapped;
	shm->vm0.magic = ALL_CPUS_SHM_MAGIC;
	(void)sys_cache_data_flush_range(
		mapped, ROUND_UP(sizeof(*shm), CONFIG_DCACHE_LINE_SIZE));
	barrier_dmem_fence_full();
	return 0;
}

SYS_INIT(all_cpus_shm_init, SMP, 500);

int main(void)
{
	return zvisor_boot_status_get();
}
