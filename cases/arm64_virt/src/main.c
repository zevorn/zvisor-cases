/*
 * SPDX-License-Identifier: Apache-2.0
 */

#include <zephyr/cache.h>
#include <zephyr/devicetree.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/kernel/mm.h>
#include <kernel_arch_interface.h>
#include <zephyr/sys/sys_io.h>
#include <zephyr/sys/util.h>
#include <zephyr/ztest.h>
#include <zephyr/zvisor/internal/vm.h>
#include <zephyr/zvisor/zvisor.h>

#include "verify_mailbox.h"

#define HOST_GICD_BASE      DT_REG_ADDR_BY_IDX(DT_NODELABEL(gic), 0)
#define HOST_VERIFY_SPI_IRQ DT_IRQN(DT_NODELABEL(verify_spi_host))
#define HOST_MB_PHYS        DT_REG_ADDR(DT_NODELABEL(host_vm0_mb))
#define WAIT_US             3000000U

#define EL2_PAGE_SIZE       4096U
#define EL2_EXEC_ALIAS      0x70000000UL
#define EL2_RW_EXEC_ALIAS   0x70001000UL

extern int arch_page_phys_get(void *virt, uintptr_t *phys);

#if defined(CONFIG_ZVISOR_CASE_EL2_MMU_WX)
static const uint32_t el2_exec_code[EL2_PAGE_SIZE / sizeof(uint32_t)]
	__aligned(EL2_PAGE_SIZE) = {
	0x52800540U, /* mov w0, #42 */
	0xd65f03c0U, /* ret */
};
#endif

static const struct zvisor_vm *target_vm;
static uint8_t *mb_raw;
static volatile struct verify_mailbox *mb;
static uint32_t cmd_seq;
static volatile bool expect_el2_fault;
static bool rw_exec_mapped;

void k_sys_fatal_error_handler(unsigned int reason, const struct arch_esf *esf)
{
	ARG_UNUSED(esf);

	if (expect_el2_fault && reason == 0U) {
		expect_el2_fault = false;
		ztest_test_pass();
		return;
	}

	printk("Unexpected fatal error (reason %u)\n", reason);
	k_fatal_halt(reason);
}

#if defined(CONFIG_ZVISOR_CASE_VGIC_SPI_ROUTING) || defined(CONFIG_ZVISOR_CASE_PSCI_SYSTEM_POWER)
static void mb_invd(void)
{
	(void)sys_cache_data_invd_range(
		mb_raw, ROUND_UP(sizeof(*mb), CONFIG_DCACHE_LINE_SIZE));
}

static void mb_flush(void)
{
	(void)sys_cache_data_flush_range(
		mb_raw, ROUND_UP(sizeof(*mb), CONFIG_DCACHE_LINE_SIZE));
}

static bool guest_booted(void)
{
	mb_invd();
	return mb->magic == VERIFY_MAILBOX_MAGIC && mb->boot_ready == 1U;
}

static uint32_t send_cmd_nowait(enum verify_cmd cmd)
{
	uint32_t seq = ++cmd_seq;

	mb->cmd = (uint32_t)cmd;
	mb->cmd_seq = seq;
	mb_flush();
	return seq;
}

static uint32_t send_cmd_wait(enum verify_cmd cmd)
{
	uint32_t seq = send_cmd_nowait(cmd);

	zassert_true(WAIT_FOR((mb_invd(), mb->ack_seq == seq), WAIT_US, k_msleep(1)),
		     "Guest did not acknowledge command %u", (unsigned int)cmd);
	return mb->status;
}
#endif

static int collect_vm(const struct zvisor_vm *vm, void *unused)
{
	ARG_UNUSED(unused);
	if (target_vm == NULL) {
		target_vm = vm;
	}
	return 0;
}

static void *verify_setup(void)
{
	zassert_ok(zvisor_vm_foreach(collect_vm, NULL));
	zassert_not_null(target_vm);
	k_mem_map_phys_bare(&mb_raw, HOST_MB_PHYS, CONFIG_MMU_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	mb = (volatile struct verify_mailbox *)mb_raw;
	return NULL;
}

static void verify_before(void *unused)
{
	ARG_UNUSED(unused);

	if (zvisor_vm_state_get(target_vm) != ZVISOR_VM_DEFINED) {
		zassert_ok(zvisor_vm_destroy(target_vm));
	}
	cmd_seq = 0U;
}

static void verify_after(void *unused)
{
	ARG_UNUSED(unused);

	if (rw_exec_mapped) {
		(void)arch_mem_unmap((void *)EL2_RW_EXEC_ALIAS, EL2_PAGE_SIZE);
		rw_exec_mapped = false;
	}
	expect_el2_fault = false;
	if (zvisor_vm_state_get(target_vm) != ZVISOR_VM_DEFINED) {
		zassert_ok(zvisor_vm_destroy(target_vm));
	}
}

#if defined(CONFIG_ZVISOR_CASE_VGIC_SPI_ROUTING) || defined(CONFIG_ZVISOR_CASE_PSCI_SYSTEM_POWER)
static void boot_guest(void)
{
	zassert_ok(zvisor_vm_create(target_vm));
	zassert_ok(zvisor_vm_start(target_vm));
	zassert_true(WAIT_FOR(guest_booted(), WAIT_US, k_msleep(1)),
		     "Guest did not reach boot_ready");
}
#endif

#if defined(CONFIG_ZVISOR_CASE_EL2_MMU_WX)
ZTEST(arm64_virt, test_el2_mmu_wx_enforced)
{
	int (*ro_code)(void) = (int (*)(void))EL2_EXEC_ALIAS;
	int (*rw_code)(void) = (int (*)(void))EL2_RW_EXEC_ALIAS;
	uintptr_t physical;

	zassert_ok(arch_page_phys_get((void *)el2_exec_code, &physical));

	/* RO+X page must execute cleanly at EL2. */
	arch_mem_map((void *)EL2_EXEC_ALIAS, physical, EL2_PAGE_SIZE,
		     K_MEM_CACHE_WB | K_MEM_PERM_EXEC);
	zassert_equal(ro_code(), 42);
	arch_mem_unmap((void *)EL2_EXEC_ALIAS, EL2_PAGE_SIZE);

	/* RW+EXEC without USER must still enforce W^X via EL2 XN (bit 54). */
	arch_mem_map((void *)EL2_RW_EXEC_ALIAS, physical, EL2_PAGE_SIZE,
		     K_MEM_CACHE_WB | K_MEM_PERM_RW | K_MEM_PERM_EXEC);
	rw_exec_mapped = true;
	expect_el2_fault = true;
	(void)rw_code();
	ztest_test_fail();
}
#endif

#if defined(CONFIG_ZVISOR_CASE_VGIC_SPI_ROUTING)
ZTEST(arm64_virt, test_vgic_guest_priority_isolation)
{
	uint8_t phys_prio;

	boot_guest();
	zassert_equal(send_cmd_wait(VERIFY_CMD_SET_SPI_PRIO_ZERO), 0U);
	mb_invd();
	zassert_equal(mb->guest_spi_intid, HOST_VERIFY_SPI_IRQ);
	zassert_equal(mb->guest_spi_prio, 0U,
		      "Guest virtual GICD_IPRIORITYR did not retain 0x00");

	/* Physical GICD_IPRIORITYR must remain at Host spi_init_priority (0xa0). */
	phys_prio = sys_read8(HOST_GICD_BASE + 0x0400U + HOST_VERIFY_SPI_IRQ);
	zassert_equal(phys_prio, 0xa0U,
		      "Guest altered physical GICD_IPRIORITYR to 0x%02x", phys_prio);
}

ZTEST(arm64_virt, test_vgic_spi_active_migration_no_uie_livelock)
{
	boot_guest();
	zassert_equal(send_cmd_wait(VERIFY_CMD_UIE_MIGRATION), 0U,
		      "Guest UIE/migration test failed (status=%u)", mb->status);
	mb_invd();
	zassert_true(mb->path1_hits >= 1U, "Path 1 HW-active SPI did not complete");
	zassert_true(mb->path2_vcpu1_loops >= 4U, "Path 2 vCPU 1 stalled");
	zassert_true(mb->path2_vcpu1_hits >= 1U, "Path 2 migrated SPI not handled on vCPU 1");
	zassert_false(zvisor_vm_fault_pending(target_vm));
}
#endif

#if defined(CONFIG_ZVISOR_CASE_PSCI_SYSTEM_POWER)
ZTEST(arm64_virt, test_psci_guest_system_reset_and_poweroff)
{
	boot_guest();

	/* Dirty private RAM, then trigger real Zephyr sys_reboot(SYS_REBOOT_COLD). */
	zassert_equal(send_cmd_wait(VERIFY_CMD_MARK_DIRTY), 0U);
	mb_invd();
	zassert_equal(mb->dirty, VERIFY_DIRTY_SENTINEL);

	(void)send_cmd_nowait(VERIFY_CMD_SYSTEM_RESET);
	cmd_seq = 0U;
	zassert_true(WAIT_FOR((mb_invd(),
			       mb->magic == VERIFY_MAILBOX_MAGIC &&
			       mb->boot_ready == 1U &&
			       mb->dirty == 0U &&
			       zvisor_vm_state_get(target_vm) == ZVISOR_VM_RUNNING),
			      WAIT_US, k_msleep(1)),
		     "Guest PSCI SYSTEM_RESET did not reboot with cleared RAM");
	zassert_false(zvisor_vm_fault_pending(target_vm));

	/* Trigger real Zephyr sys_poweroff() -> VM transitions cleanly to STOPPED. */
	(void)send_cmd_nowait(VERIFY_CMD_SYSTEM_OFF);
	zassert_true(WAIT_FOR(zvisor_vm_state_get(target_vm) == ZVISOR_VM_STOPPED,
			      WAIT_US, k_msleep(1)),
		     "Guest PSCI SYSTEM_OFF did not stop the VM");
	zassert_false(zvisor_vm_fault_pending(target_vm));

	/* Restart after SYSTEM_OFF must boot cleanly again. */
	cmd_seq = 0U;
	zassert_ok(zvisor_vm_start(target_vm));
	zassert_true(WAIT_FOR(guest_booted(), WAIT_US, k_msleep(1)),
		     "VM did not restart after PSCI SYSTEM_OFF");
}
#endif

ZTEST_SUITE(arm64_virt, NULL, verify_setup, verify_before, verify_after, NULL);
