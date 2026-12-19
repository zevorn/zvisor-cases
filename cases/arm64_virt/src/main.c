/*
 * SPDX-License-Identifier: Apache-2.0
 */

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>

#include <zephyr/arch/arm64/cpu.h>
#include <zephyr/arch/arm64/lib_helpers.h>
#include <zephyr/devicetree.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/kernel/mm.h>
#include <kernel_arch_interface.h>
#include <zephyr/sys/math_extras.h>
#include <zephyr/sys/sys_io.h>
#include <zephyr/sys/util.h>
#include <zephyr/ztest.h>
#include <zephyr/zvisor/internal/arch.h>
#include <zephyr/zvisor/internal/vcpu.h>
#include <zephyr/zvisor/internal/vm.h>
#include <zephyr/zvisor/zvisor.h>

#include "verify_mailbox.h"

#define HOST_GICD_BASE      DT_REG_ADDR_BY_IDX(DT_NODELABEL(gic), 0)
#define HOST_VERIFY_SPI_IRQ DT_IRQN(DT_NODELABEL(verify_spi_host))
#define HOST_MB_PHYS        DT_REG_ADDR(DT_NODELABEL(host_vm0_mb))
#define WAIT_US             3000000U

#define EL2_IABT_CURRENT    0x21U
#define EL2_IFSC_MASK       0x3cU
#define EL2_IFSC_PERMISSION 0x0cU
#define EL2_PAGE_SIZE       4096U

#if defined(CONFIG_ZVISOR_CASE_VGIC_SPI_ROUTING) || \
	defined(CONFIG_ZVISOR_CASE_PSCI_SYSTEM_POWER) || \
	defined(CONFIG_ZVISOR_CASE_GUEST_CONTEXT) || \
	defined(CONFIG_ZVISOR_CASE_SYSREG_ISOLATION) || \
	defined(CONFIG_ZVISOR_CASE_STAGE2_PSCI_BOUNDS) || \
	defined(CONFIG_ZVISOR_CASE_HOST_CPU0_HANDOFF)
#define NEEDS_GUEST_MAILBOX 1
#else
#define NEEDS_GUEST_MAILBOX 0
#endif

#if defined(CONFIG_ZVISOR_CASE_GUEST_CONTEXT) || \
	defined(CONFIG_ZVISOR_CASE_HOST_CPU0_HANDOFF)
#define NEEDS_GUEST_WAITS 1
#else
#define NEEDS_GUEST_WAITS 0
#endif

#if defined(CONFIG_ZVISOR_CASE_GUEST_CONTEXT) || \
	defined(CONFIG_ZVISOR_CASE_SYSREG_ISOLATION) || \
	defined(CONFIG_ZVISOR_CASE_STAGE2_PSCI_BOUNDS)
#define NEEDS_FAULT_HELPER 1
#else
#define NEEDS_FAULT_HELPER 0
#endif

extern int arch_page_phys_get(void *virt, uintptr_t *phys);

#if defined(CONFIG_ZVISOR_CASE_EL2_MMU_WX)
static const uint32_t el2_exec_code[EL2_PAGE_SIZE / sizeof(uint32_t)]
	__aligned(EL2_PAGE_SIZE) = {
	0xd503245fU, /* bti c */
	0x52800540U, /* mov w0, #42 */
	0xd65f03c0U, /* ret */
};
#endif

static const struct zvisor_vm *target_vm;
static uint8_t *mb_raw;
static volatile struct verify_mailbox *mb;
static uint32_t cmd_seq;
static volatile bool expect_el2_fault;
static volatile uintptr_t expect_el2_fault_va;
static uint8_t *ro_exec_alias;
static uint8_t *rw_exec_alias;
#if defined(CONFIG_ZVISOR_CASE_HOST_CPU0_HANDOFF)
static unsigned int setup_main_cpu;
static unsigned int setup_main_el;
#endif

void k_sys_fatal_error_handler(unsigned int reason, const struct arch_esf *esf)
{
	if (expect_el2_fault && reason == K_ERR_CPU_EXCEPTION && esf != NULL &&
	    (esf->spsr & SPSR_MODE_MASK) == SPSR_MODE_EL2H &&
	    esf->elr == expect_el2_fault_va && read_far_el2() == expect_el2_fault_va &&
	    GET_ESR_EC(read_esr_el2()) == EL2_IABT_CURRENT &&
	    (read_esr_el2() & EL2_IFSC_MASK) == EL2_IFSC_PERMISSION) {
		expect_el2_fault = false;
		ztest_test_pass();
		return;
	}

	printk("Unexpected fatal error (reason %u)\n", reason);
	k_fatal_halt(reason);
}

#if NEEDS_GUEST_MAILBOX
static bool guest_booted(void)
{
	if (mb->guest.boot_ready != 1U) {
		return false;
	}
	verify_mb_acquire();
	return mb->guest.magic == VERIFY_MAILBOX_MAGIC;
}

static uint32_t send_cmd_nowait(enum verify_cmd cmd)
{
	uint32_t seq = ++cmd_seq;

	mb->host.cmd = (uint32_t)cmd;
	verify_mb_release();
	mb->host.cmd_seq = seq;
	verify_mb_release();
	return seq;
}

static int send_cmd_wait_rc(enum verify_cmd cmd, uint32_t *status_out)
{
	uint32_t seq = send_cmd_nowait(cmd);

	if (!WAIT_FOR(mb->guest.ack_seq == seq, WAIT_US, k_msleep(1))) {
		return -ETIMEDOUT;
	}
	verify_mb_acquire();
	if (status_out != NULL) {
		*status_out = mb->guest.status;
	}
	return 0;
}

#if !defined(CONFIG_ZVISOR_CASE_HOST_CPU0_HANDOFF)
static uint32_t send_cmd_wait(enum verify_cmd cmd)
{
	uint32_t status = UINT32_MAX;

	zassert_ok(send_cmd_wait_rc(cmd, &status),
		   "Guest did not acknowledge command %u", (unsigned int)cmd);
	return status;
}
#endif

static int boot_guest_rc(void)
{
	int ret = zvisor_vm_create(target_vm);

	if (ret != 0) {
		return ret;
	}
	ret = zvisor_vm_start(target_vm);
	if (ret != 0) {
		return ret;
	}
	if (!WAIT_FOR(guest_booted(), WAIT_US, k_msleep(1))) {
		return -ETIMEDOUT;
	}
	return 0;
}

#if !defined(CONFIG_ZVISOR_CASE_HOST_CPU0_HANDOFF)
static void boot_guest(void)
{
	zassert_ok(boot_guest_rc(), "Guest did not reach boot_ready");
}
#endif
#endif

#if NEEDS_FAULT_HELPER
static void expect_guest_fault_and_recover(enum verify_cmd cmd, const char *desc)
{
	zassert_equal(zvisor_vm_fault_wait(target_vm, K_NO_WAIT), -EAGAIN);
	zassert_equal(zvisor_vm_fault_wait(target_vm, K_MSEC(1)), -ETIMEDOUT);

	uint32_t seq = send_cmd_nowait(cmd);

	zassert_ok(zvisor_vm_fault_wait(target_vm, K_USEC(WAIT_US)),
		   "Guest did not fault on %s", desc);
	zassert_true(WAIT_FOR(zvisor_vm_state_get(target_vm) == ZVISOR_VM_FAULTED,
			      WAIT_US, k_msleep(1)),
		     "VM did not enter FAULTED on %s", desc);
	verify_mb_acquire();
	zassert_equal(mb->guest.fault_attempt_seq, seq,
		      "Guest never reached faulting instruction for %s", desc);
	zassert_not_equal(mb->guest.ack_seq, seq, "Guest survived %s without faulting", desc);
	zassert_ok(zvisor_vm_fault_wait(target_vm, K_NO_WAIT));
	zassert_equal(zvisor_vm_stop(target_vm), -EIO);
	zassert_not_equal(zvisor_vm_start(target_vm), 0);

	zassert_ok(zvisor_vm_reset(target_vm));
	zassert_equal(zvisor_vm_state_get(target_vm), ZVISOR_VM_READY);
	zassert_equal(zvisor_vm_fault_wait(target_vm, K_NO_WAIT), -EAGAIN);
	cmd_seq = 0U;
	zassert_ok(zvisor_vm_start(target_vm));
	zassert_true(WAIT_FOR(guest_booted(), WAIT_US, k_msleep(1)),
		     "Guest failed to reboot after %s", desc);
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
#if defined(CONFIG_ZVISOR_CASE_HOST_CPU0_HANDOFF)
	/* verify_setup() runs on main(), which zvisor_cpu_init() migrated off CPU0. */
	setup_main_cpu = arch_curr_cpu()->id;
	setup_main_el = GET_EL(read_currentel());
#endif
	int status = zvisor_boot_status_get();

	zassert_ok(status, "ZVisor boot failed (%d)", status);
	zassert_ok(zvisor_vm_foreach(collect_vm, NULL));
	zassert_not_null(target_vm);
	k_mem_map_phys_bare(&mb_raw, HOST_MB_PHYS, CONFIG_MMU_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	zassert_not_null(mb_raw);
	mb = (volatile struct verify_mailbox *)mb_raw;
	return NULL;
}

static void verify_before(void *unused)
{
	ARG_UNUSED(unused);

	if (target_vm != NULL && zvisor_vm_state_get(target_vm) != ZVISOR_VM_DEFINED) {
		zassert_ok(zvisor_vm_destroy(target_vm));
	}
	cmd_seq = 0U;
}

static void verify_after(void *unused)
{
	ARG_UNUSED(unused);

	if (ro_exec_alias != NULL) {
		k_mem_unmap_phys_bare(ro_exec_alias, EL2_PAGE_SIZE);
		ro_exec_alias = NULL;
	}
	if (rw_exec_alias != NULL) {
		k_mem_unmap_phys_bare(rw_exec_alias, EL2_PAGE_SIZE);
		rw_exec_alias = NULL;
	}
	expect_el2_fault = false;
	expect_el2_fault_va = 0U;
	if (target_vm != NULL && zvisor_vm_state_get(target_vm) != ZVISOR_VM_DEFINED) {
		zassert_ok(zvisor_vm_destroy(target_vm));
	}
}

#if defined(CONFIG_ZVISOR_CASE_EL2_MMU_WX)
ZTEST(arm64_virt, test_el2_mmu_wx_enforced)
{
	int (*ro_code)(void);
	int (*rw_code)(void);
	uintptr_t physical = 0U;

	zassert_ok(arch_page_phys_get((void *)el2_exec_code, &physical));

	/* RO+X page must execute cleanly at EL2. */
	k_mem_map_phys_bare(&ro_exec_alias, physical, EL2_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_EXEC);
	zassert_not_null(ro_exec_alias);
	ro_code = (int (*)(void))ro_exec_alias;
	zassert_equal(ro_code(), 42);
	k_mem_unmap_phys_bare(ro_exec_alias, EL2_PAGE_SIZE);
	ro_exec_alias = NULL;

	/* RW+EXEC without USER must still enforce W^X via EL2 XN (bit 54). */
	k_mem_map_phys_bare(&rw_exec_alias, physical, EL2_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW | K_MEM_PERM_EXEC);
	zassert_not_null(rw_exec_alias);
	rw_code = (int (*)(void))rw_exec_alias;
	expect_el2_fault_va = (uintptr_t)rw_exec_alias;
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
	zassert_equal(mb->guest.guest_spi_intid, HOST_VERIFY_SPI_IRQ);
	zassert_equal(mb->guest.guest_spi_prio, 0U,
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
		      "Guest UIE/migration test failed (status=%u)", mb->guest.status);
	zassert_true(mb->guest.path1_hits >= 1U, "Path 1 HW-active SPI did not complete");
	zassert_true(mb->guest.path2_vcpu1_loops >= 4U, "Path 2 vCPU 1 stalled");
	zassert_true(mb->guest.path2_vcpu1_hits >= 1U, "Path 2 migrated SPI not handled on vCPU 1");
	zassert_false(zvisor_vm_fault_pending(target_vm));
}
#endif

#if defined(CONFIG_ZVISOR_CASE_PSCI_SYSTEM_POWER)
static bool guest_rebooted_clean(void)
{
	if (!guest_booted()) {
		return false;
	}
	return mb->guest.dirty == 0U &&
	       zvisor_vm_state_get(target_vm) == ZVISOR_VM_RUNNING;
}

ZTEST(arm64_virt, test_psci_guest_system_reset_and_poweroff)
{
	boot_guest();
	zassert_equal(mb->guest.fp_boot_nonzero, 0U,
		      "Initial boot observed %u non-zero FP words", mb->guest.fp_boot_nonzero);

	/* Dirty RAM + all 32 Q/FPCR/FPSR regs, then trigger real Zephyr sys_reboot(). */
	zassert_equal(send_cmd_wait(VERIFY_CMD_MARK_DIRTY), 0U);
	zassert_equal(mb->guest.dirty, VERIFY_DIRTY_SENTINEL);

	(void)send_cmd_nowait(VERIFY_CMD_SYSTEM_RESET);
	cmd_seq = 0U;
	zassert_true(WAIT_FOR(guest_rebooted_clean(), WAIT_US, k_msleep(1)),
		     "Guest PSCI SYSTEM_RESET did not reboot with cleared RAM");
	zassert_equal(mb->guest.fp_boot_nonzero, 0U,
		      "Stale FP/SIMD state leaked across PSCI SYSTEM_RESET (%u words)",
		      mb->guest.fp_boot_nonzero);
	zassert_false(zvisor_vm_fault_pending(target_vm));

	/* Trigger real Zephyr sys_poweroff() -> VM transitions cleanly to STOPPED. */
	(void)send_cmd_nowait(VERIFY_CMD_SYSTEM_OFF);
	zassert_true(WAIT_FOR(zvisor_vm_state_get(target_vm) == ZVISOR_VM_STOPPED,
			      WAIT_US, k_msleep(1)),
		     "Guest PSCI SYSTEM_OFF did not stop the VM");
	zassert_false(zvisor_vm_fault_pending(target_vm));

	/* Restart after SYSTEM_OFF must boot cleanly again with zeroed FP state. */
	cmd_seq = 0U;
	zassert_ok(zvisor_vm_start(target_vm));
	zassert_true(WAIT_FOR(guest_booted(), WAIT_US, k_msleep(1)),
		     "VM did not restart after PSCI SYSTEM_OFF");
	zassert_equal(mb->guest.fp_boot_nonzero, 0U);
}

ZTEST(arm64_virt, test_psci_secondary_cpu_off_on_and_reset)
{
	boot_guest();

	/* Mark RAM & FP dirty so post-reset state proves secondary vCPU reset occurred. */
	zassert_equal(send_cmd_wait(VERIFY_CMD_MARK_DIRTY), 0U);
	zassert_equal(mb->guest.dirty, VERIFY_DIRTY_SENTINEL);

	/*
	 * Guest executes PSCI CPU_OFF on vCPU 1, verifies AFFINITY_INFO == OFF
	 * and invalid CPU_ON entry GPAs, boots vCPU 1 via CPU_ON with a 64-bit
	 * context_id in x0, and vCPU 1 triggers PSCI SYSTEM_RESET.
	 */
	(void)send_cmd_nowait(VERIFY_CMD_PSCI_SEC_LIFECYCLE);
	cmd_seq = 0U;
	zassert_true(WAIT_FOR(guest_rebooted_clean(), WAIT_US, k_msleep(1)),
		     "Secondary vCPU CPU_OFF -> CPU_ON -> SYSTEM_RESET did not complete "
		     "(status=%u, detail=%#x)",
		     mb->guest.status, mb->guest.detail);
	zassert_equal(mb->guest.fp_boot_nonzero, 0U,
		      "Stale FP/SIMD state leaked across secondary-initiated SYSTEM_RESET");
	zassert_false(zvisor_vm_fault_pending(target_vm));
}
#endif

#if NEEDS_GUEST_WAITS
static unsigned int work_cpu;
static K_SEM_DEFINE(work_done, 0, 1);

static void sample_host_cpu(struct k_work *work)
{
	ARG_UNUSED(work);
	work_cpu = arch_curr_cpu()->id;
	k_sem_give(&work_done);
}

static K_WORK_DEFINE(host_work, sample_host_cpu);

static int check_guest_waits_rc(uint32_t hosts, uint32_t *status_out, uint32_t *rounds_out)
{
	uint32_t seq;

	k_sem_reset(&work_done);
	mb->host.work_seq = 0U;
	verify_mb_release();
	seq = send_cmd_nowait(VERIFY_CMD_TIMER_WAIT);

	if (!WAIT_FOR((verify_mb_acquire(),
		       (mb->guest.wait_seq == seq && mb->guest.wait_rounds == 1U) ||
		       mb->guest.ack_seq == seq),
		      WAIT_US, k_msleep(1))) {
		return -ETIMEDOUT;
	}

	if (k_work_submit(&host_work) < 0) {
		return -EBUSY;
	}
	if (k_sem_take(&work_done, K_SECONDS(1)) != 0) {
		return -ETIME;
	}
	if ((hosts & BIT(work_cpu)) == 0U) {
		return -EXDEV;
	}

	mb->host.work_seq = seq;
	verify_mb_release();
	if (!WAIT_FOR(mb->guest.ack_seq == seq, WAIT_US, k_msleep(1))) {
		return -ETIMEDOUT;
	}
	verify_mb_acquire();
	if (status_out != NULL) {
		*status_out = mb->guest.status;
	}
	if (rounds_out != NULL) {
		*rounds_out = mb->guest.wait_rounds;
	}
	if (mb->guest.status != 0U || mb->guest.wait_rounds != VERIFY_WAIT_ROUNDS ||
	    zvisor_vm_fault_pending(target_vm)) {
		return -EIO;
	}
	return 0;
}

#if defined(CONFIG_ZVISOR_CASE_GUEST_CONTEXT)
static void check_guest_waits(uint32_t hosts)
{
	uint32_t status = UINT32_MAX;
	uint32_t rounds = 0U;
	int ret = check_guest_waits_rc(hosts, &status, &rounds);

	zassert_ok(ret, "Guest timer/wait check failed (rc=%d, status=%u, rounds=%u, work_cpu=%u)",
		   ret, status, rounds, work_cpu);
}
#endif
#endif

#if defined(CONFIG_ZVISOR_CASE_GUEST_CONTEXT)
ZTEST(arm64_virt, test_host_work_during_guest_waits)
{
	uint32_t hosts = zvisor_host_cpu_mask_get();
	uint32_t guests = 0U;

	boot_guest();
	zassert_equal(mb->guest.guest_el, MODE_EL1);
	zassert_equal(GET_EL(read_currentel()), MODE_EL2);
	for (size_t i = 0; i < target_vm->config->vcpu_count; ++i) {
		guests |= BIT(zvisor_vcpu_lcpu_get(&target_vm->config->vcpus[i]));
	}
	zassert_not_equal(guests, 0U);
	zassert_equal(hosts & guests, 0U);
	zassert_equal(hosts | guests, BIT_MASK(arch_num_cpus()));

	check_guest_waits(hosts);
}

ZTEST(arm64_virt, test_guest_wfe_sev_cross_vcpu)
{
	boot_guest();
	uint32_t status = send_cmd_wait(VERIFY_CMD_WFE_SEV_PINGPONG);

	zassert_equal(status, 0U, "Cross-vCPU WFE/SEV failed (status=%u, rounds=%u)",
		      status, mb->guest.wfe_rounds);
	zassert_equal(mb->guest.wfe_rounds, VERIFY_WFE_ROUNDS);
	zassert_false(zvisor_vm_fault_pending(target_vm));
}

ZTEST(arm64_virt, test_guest_fp_across_mmio_exits)
{
	boot_guest();
	zassert_equal(mb->guest.fp_boot_nonzero, 0U);
	uint32_t mismatch = send_cmd_wait(VERIFY_CMD_FP_CONTEXT);

	zassert_equal(mismatch, 0U, "Guest full Q0-Q31 FP mismatch code %#x (vcpu1=%u)",
		      mismatch, mb->guest.vcpu1_fp_status);
	zassert_equal(mb->guest.vcpu1_fp_status, 0U);
	zassert_false(zvisor_vm_fault_pending(target_vm));
}

ZTEST(arm64_virt, test_guest_physical_timer_denied_and_reset)
{
	boot_guest();
	expect_guest_fault_and_recover(VERIFY_CMD_READ_CNTP, "CNTP_CVAL_EL0 read");
	check_guest_waits(zvisor_host_cpu_mask_get());
}
#endif

#if defined(CONFIG_ZVISOR_CASE_SYSREG_ISOLATION)
ZTEST(arm64_virt, test_guest_sysreg_id_debug_sgi0_positive)
{
	boot_guest();
	uint32_t status = send_cmd_wait(VERIFY_CMD_SYSREG_POSITIVE);

	zassert_equal(status, 0U, "Guest sysreg positive check failed (status=%u, detail=%#x)",
		      status, mb->guest.detail);
	zassert_false(zvisor_vm_fault_pending(target_vm));
}

ZTEST(arm64_virt, test_guest_repeat_cntp_disarm_faults_and_recovers)
{
	boot_guest();
	expect_guest_fault_and_recover(VERIFY_CMD_WRITE_CNTP_MAX,
				       "post-boot CNTP_CVAL_EL0=UINT64_MAX write");
	expect_guest_fault_and_recover(VERIFY_CMD_CNTP_XZR_FAULT,
				       "post-boot CNTP_CVAL_EL0=XZR (rt=31) write");
	zassert_equal(send_cmd_wait(VERIFY_CMD_SYSREG_POSITIVE), 0U);
}

ZTEST(arm64_virt, test_guest_debug_and_pmu_traps_fault_and_recover)
{
	uint64_t host_mdcr_before = read_sysreg(mdcr_el2);

	boot_guest();
	expect_guest_fault_and_recover(VERIFY_CMD_DEBUG_ENABLE_FAULT,
				       "unauthorized DBGBCR0_EL1 write");
	zassert_equal(read_sysreg(mdcr_el2), host_mdcr_before,
		      "Host MDCR_EL2 changed after Guest debug trap");

	expect_guest_fault_and_recover(VERIFY_CMD_PMU_READ_FAULT,
				       "unauthorized PMCR_EL0 read");
	zassert_equal(read_sysreg(mdcr_el2), host_mdcr_before,
		      "Host MDCR_EL2 changed after Guest PMU trap");

	expect_guest_fault_and_recover(VERIFY_CMD_ACTLR_FAULT,
				       "trapped ACTLR_EL1 read (HCR.TACR)");
	expect_guest_fault_and_recover(VERIFY_CMD_DC_CISW_FAULT,
				       "trapped DC CISW set/way op (HCR.TSW)");
	zassert_equal(send_cmd_wait(VERIFY_CMD_SYSREG_POSITIVE), 0U);
}
#endif

#if defined(CONFIG_ZVISOR_CASE_STAGE2_PSCI_BOUNDS)
ZTEST(arm64_virt, test_vm_lifecycle_api_bounds)
{
	zassert_equal(zvisor_vm_state_get(target_vm), ZVISOR_VM_DEFINED);
	zassert_equal(zvisor_vm_start(target_vm), -EACCES);
	/* Stop is idempotent when VM is still DEFINED and must not mutate state. */
	zassert_ok(zvisor_vm_stop(target_vm));
	zassert_equal(zvisor_vm_state_get(target_vm), ZVISOR_VM_DEFINED);

	zassert_ok(zvisor_vm_create(target_vm));
	zassert_equal(zvisor_vm_create(target_vm), -EALREADY);
	zassert_equal(zvisor_vm_state_get(target_vm), ZVISOR_VM_READY);

	zassert_ok(zvisor_vm_start(target_vm));
	zassert_equal(zvisor_vm_start(target_vm), -EALREADY);
	zassert_true(WAIT_FOR(guest_booted(), WAIT_US, k_msleep(1)));
}

ZTEST(arm64_virt, test_guest_psci_conduit_and_param_bounds)
{
	boot_guest();
	uint32_t status = send_cmd_wait(VERIFY_CMD_PSCI_BOUNDS);

	zassert_equal(status, 0U, "PSCI bounds check failed (status=%u, detail=%#x)",
		      status, mb->guest.detail);
	zassert_false(zvisor_vm_fault_pending(target_vm));
}

ZTEST(arm64_virt, test_guest_mmio_decode_and_fault_bounds)
{
	boot_guest();
	uint32_t status = send_cmd_wait(VERIFY_CMD_MMIO_DECODE_POS);

	zassert_equal(status, 0U, "MMIO sign-ext/SRT=31 check failed (status=%u, detail=%#x)",
		      status, mb->guest.detail);
	zassert_false(zvisor_vm_fault_pending(target_vm));

	expect_guest_fault_and_recover(VERIFY_CMD_MMIO_ISV0_FAULT,
				       "post-indexed MMIO load (ESR.ISV=0)");
	expect_guest_fault_and_recover(VERIFY_CMD_MMIO_BAD_WIDTH_FAULT,
				       "unsupported 8-bit load on GICD_CTLR");
	zassert_equal(send_cmd_wait(VERIFY_CMD_MMIO_DECODE_POS), 0U);
}

ZTEST(arm64_virt, test_guest_stage2_dabt_and_iabt_isolate_and_recover)
{
	boot_guest();
	expect_guest_fault_and_recover(VERIFY_CMD_STAGE2_DABT, "unmapped GPA data abort");
	expect_guest_fault_and_recover(VERIFY_CMD_STAGE2_IABT, "unmapped GPA instruction abort");
	expect_guest_fault_and_recover(VERIFY_CMD_STAGE2_DEV_IABT,
				       "passthrough Device+XN GPA instruction abort");
	zassert_equal(send_cmd_wait(VERIFY_CMD_PSCI_BOUNDS), 0U);
}
#endif

#if defined(CONFIG_ZVISOR_CASE_HOST_CPU0_HANDOFF)
static K_SEM_DEFINE(handoff_timer_sem, 0, 1);
static unsigned int handoff_timer_cpu;
static unsigned int handoff_timer_el;

static void handoff_timer_cb(struct k_timer *timer)
{
	ARG_UNUSED(timer);
	handoff_timer_cpu = arch_curr_cpu()->id;
	handoff_timer_el = GET_EL(read_currentel());
	k_sem_give(&handoff_timer_sem);
}

static K_TIMER_DEFINE(handoff_timer, handoff_timer_cb, NULL);

static K_THREAD_STACK_DEFINE(dyn_host_stack, 2048);
static struct k_thread dyn_host_thread;
static K_THREAD_STACK_DEFINE(handoff_driver_stack, 4096);
static struct k_thread handoff_driver_thread;
static atomic_t dyn_host_stop;
static uint32_t dyn_host_cpu_mask;
static uint32_t dyn_host_iters;
static int handoff_driver_rc;

static void dyn_host_worker(void *p1, void *p2, void *p3)
{
	ARG_UNUSED(p1);
	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	while (atomic_get(&dyn_host_stop) == 0) {
		dyn_host_cpu_mask |= BIT(arch_curr_cpu()->id);
		dyn_host_iters++;
		k_msleep(2);
	}
}

static void handoff_driver_entry(void *p1, void *p2, void *p3)
{
	uint32_t hosts = (uint32_t)(uintptr_t)p1;
	unsigned int host_cpu = (unsigned int)(uintptr_t)p2;
	uint32_t guests = (uint32_t)(uintptr_t)p3;
	uint32_t status = 0U;
	k_tid_t tid;
	int ret;

	handoff_driver_rc = -EIO;
	if (arch_curr_cpu()->id != host_cpu || GET_EL(read_currentel()) != MODE_EL2) {
		handoff_driver_rc = -EXDEV;
		return;
	}

	/* Verify Host EL2 k_timer expiry ISR fires on a Host CPU (off CPU0). */
	k_sem_reset(&handoff_timer_sem);
	k_timer_start(&handoff_timer, K_MSEC(5), K_NO_WAIT);
	if (k_sem_take(&handoff_timer_sem, K_SECONDS(1)) != 0 ||
	    handoff_timer_cpu == 0U ||
	    (hosts & BIT(handoff_timer_cpu)) == 0U ||
	    handoff_timer_el != MODE_EL2) {
		handoff_driver_rc = -ETIME;
		return;
	}

	ret = boot_guest_rc();
	if (ret != 0) {
		handoff_driver_rc = ret;
		return;
	}

	/*
	 * Under SCHED_CPU_MASK_PIN_ONLY, dynamically created Host threads must
	 * be pinned explicitly to an online Host CPU before k_thread_start().
	 */
	atomic_set(&dyn_host_stop, 0);
	dyn_host_cpu_mask = 0U;
	dyn_host_iters = 0U;
	tid = k_thread_create(&dyn_host_thread, dyn_host_stack,
			      K_THREAD_STACK_SIZEOF(dyn_host_stack),
			      dyn_host_worker, NULL, NULL, NULL,
			      K_PRIO_PREEMPT(10), 0, K_FOREVER);
	if (k_thread_cpu_pin(tid, -1) != -EINVAL ||
	    k_thread_cpu_pin(tid, arch_num_cpus()) != -EINVAL ||
	    k_thread_cpu_pin(tid, (int)host_cpu) != 0) {
		k_thread_abort(tid);
		handoff_driver_rc = -EINVAL;
		return;
	}
	k_thread_start(tid);

	ret = check_guest_waits_rc(hosts, NULL, NULL);
	if (ret != 0 ||
	    send_cmd_wait_rc(VERIFY_CMD_WFE_SEV_PINGPONG, &status) != 0 || status != 0U ||
	    send_cmd_wait_rc(VERIFY_CMD_FP_CONTEXT, &status) != 0 || status != 0U) {
		atomic_set(&dyn_host_stop, 1);
		(void)k_thread_join(tid, K_SECONDS(1));
		handoff_driver_rc = (ret != 0) ? ret : -EFAULT;
		return;
	}

	atomic_set(&dyn_host_stop, 1);
	if (k_thread_join(tid, K_SECONDS(1)) != 0 ||
	    dyn_host_iters < 2U ||
	    dyn_host_cpu_mask != BIT(host_cpu) ||
	    (dyn_host_cpu_mask & guests) != 0U ||
	    zvisor_vm_fault_pending(target_vm)) {
		handoff_driver_rc = -EPERM;
		return;
	}
	handoff_driver_rc = 0;
}

ZTEST(arm64_virt, test_host_migrated_off_cpu0_and_isolates_guest)
{
	uint32_t hosts = zvisor_host_cpu_mask_get();
	uint32_t guests = 0U;
	unsigned int host_cpu;
	k_tid_t driver_tid;

	zassert_not_equal(hosts, 0U, "Expected at least one Host CPU");
	zassert_equal(hosts & BIT(0), 0U, "CPU0 must belong to Guest, not Host (hosts=%#x)", hosts);
	for (size_t i = 0; i < target_vm->config->vcpu_count; ++i) {
		guests |= BIT(zvisor_vcpu_lcpu_get(&target_vm->config->vcpus[i]));
	}
	zassert_true((guests & BIT(0)) != 0U, "Expected Guest vCPU on CPU0 (guests=%#x)", guests);
	zassert_equal(hosts & guests, 0U);
	zassert_equal(hosts | guests, BIT_MASK(arch_num_cpus()));

	/* Verify main() itself migrated off CPU0 onto a Host CPU during zvisor_cpu_init(). */
	zassert_not_equal(setup_main_cpu, 0U, "Host main() remained on Guest CPU0");
	zassert_true((hosts & BIT(setup_main_cpu)) != 0U,
		     "Host main() ran on non-Host CPU %u", setup_main_cpu);
	zassert_equal(setup_main_el, MODE_EL2);

	/*
	 * Run the Guest driver on an explicitly pinned Host CPU thread so the
	 * ztest runner thread stays blocked and never contends with Guest CPU0.
	 */
	host_cpu = u32_count_trailing_zeros(hosts);
	driver_tid = k_thread_create(&handoff_driver_thread, handoff_driver_stack,
				     K_THREAD_STACK_SIZEOF(handoff_driver_stack),
				     handoff_driver_entry,
				     (void *)(uintptr_t)hosts,
				     (void *)(uintptr_t)host_cpu,
				     (void *)(uintptr_t)guests,
				     K_PRIO_PREEMPT(1), 0, K_FOREVER);
	zassert_ok(k_thread_cpu_pin(driver_tid, (int)host_cpu));
	k_thread_start(driver_tid);
	zassert_ok(k_thread_join(driver_tid, K_SECONDS(10)));
	zassert_ok(handoff_driver_rc,
		   "Host CPU0 handoff driver failed (%d, timer_cpu=%u, dyn_mask=%#x, iters=%u)",
		   handoff_driver_rc, handoff_timer_cpu, dyn_host_cpu_mask, dyn_host_iters);
}
#endif

ZTEST_SUITE(arm64_virt, NULL, verify_setup, verify_before, verify_after, NULL);
