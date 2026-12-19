/* SPDX-License-Identifier: Apache-2.0 */

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>

#include <zephyr/arch/arm64/cpu.h>
#include <zephyr/arch/arm64/lib_helpers.h>
#include <zephyr/arch/arm64/timer.h>
#include <zephyr/drivers/pm_cpu_ops.h>
#include <zephyr/drivers/pm_cpu_ops/psci.h>
#include <zephyr/irq_offload.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/kernel/mm.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/barrier.h>
#include <zephyr/sys/util.h>
#include <zephyr/ztest.h>
#include <kernel_arch_interface.h>

BUILD_ASSERT(IS_ENABLED(CONFIG_ARM64_KERNEL_EL2));
BUILD_ASSERT(!IS_ENABLED(CONFIG_ZVISOR));

extern char _vector_table[];
extern int arch_page_phys_get(void *virt, uintptr_t *phys);

#define HCR_REQUIRED      (HCR_RW_BIT | HCR_IMO_BIT | HCR_AMO_BIT)
#define HCR_FORBIDDEN     (HCR_VM_BIT | HCR_E2H_BIT | HCR_TGE_BIT | HCR_FMO_BIT)
#define SCTLR_REQUIRED    (SCTLR_M_BIT | SCTLR_C_BIT | SCTLR_I_BIT | SCTLR_SA_BIT)
#define EL2_SCTLR_EE_BIT  BIT64(25)
#define EL2_TCR_ARCH_MASK (GENMASK64(18, 16) | GENMASK64(15, 8) | GENMASK64(5, 0))
#define CNTHCTL_REQUIRED  (CNTHCTL_EL2_EL1PCEN | CNTHCTL_EL2_EL1PCTEN)
#define ICC_SRE_REQUIRED  (ICC_SRE_ELx_SRE_BIT | ICC_SRE_ELx_EN_BIT | \
			   ICC_SRE_ELx_DIB_BIT | ICC_SRE_ELx_DFB_BIT)

#define EL2_PAGE_SIZE        4096U

#define EL2_EC_UNKNOWN       0x00U
#define EL2_EC_SVC64         0x15U
#define EL2_EC_HVC64         0x16U
#define EL2_EC_IABT_CURRENT  0x21U
#define EL2_EC_DABT_CURRENT  0x25U
#define EL2_FSC_CLASS_MASK   0x3cU
#define EL2_FSC_TRANSLATION  0x04U
#define EL2_FSC_PERMISSION   0x0cU
#define EL2_DABT_WNR_BIT     BIT(6)
#define EL2_HVC_IMM          0x5aU

enum el2_expected_fault {
	EL2_FAULT_NONE = 0,
	EL2_FAULT_RO_WRITE,
	EL2_FAULT_DEV_EXEC,
	EL2_FAULT_UNMAPPED_READ,
	EL2_FAULT_HVC_UNDEF,
	EL2_FAULT_KERNEL_OOPS,
};

static volatile enum el2_expected_fault expected_fault;
static volatile uintptr_t expected_fault_far;
static volatile uintptr_t expected_fault_elr;

/* Dynamically reserved unmapped VA slots (board-independent, no hardcoded VAs). */
static uint8_t *el2_va_window;
static uintptr_t el2_scratch_va;
static uintptr_t el2_never_mapped_va;

static bool scratch_mapped;
static uint8_t *ro_alias;
static uint8_t *dev_exec_alias;

static const uint32_t el2_exec_code[EL2_PAGE_SIZE / sizeof(uint32_t)]
	__aligned(EL2_PAGE_SIZE) = {
	0xd503245fU, /* bti c */
	0x52800540U, /* mov w0, #42 */
	0xd65f03c0U, /* ret */
};

static uint32_t page_a[EL2_PAGE_SIZE / sizeof(uint32_t)] __aligned(EL2_PAGE_SIZE);
static uint32_t page_b[EL2_PAGE_SIZE / sizeof(uint32_t)] __aligned(EL2_PAGE_SIZE);

extern char el2_ro_write_fault_pc[];
extern char el2_unmapped_read_fault_pc[];
extern char el2_hvc_fault_pc[];

static inline uint64_t read_spsel(void)
{
	uint64_t val;

	__asm__ volatile("mrs %0, SPSel" : "=r"(val));
	return val;
}

static inline uint64_t read_cntpct_ordered(void)
{
	barrier_isync_fence_full();
	return read_cntpct_el0();
}

static void __noinline trigger_ro_write(volatile uint32_t *ptr, uint32_t val)
{
	__asm__ volatile(
		".global el2_ro_write_fault_pc\n"
		"el2_ro_write_fault_pc:\n"
		"str %w1, [%0]\n"
		:
		: "r"(ptr), "r"(val)
		: "memory");
}

static uint32_t __noinline trigger_unmapped_read(const volatile uint32_t *ptr)
{
	uint32_t val;

	__asm__ volatile(
		".global el2_unmapped_read_fault_pc\n"
		"el2_unmapped_read_fault_pc:\n"
		"ldr %w0, [%1]\n"
		: "=r"(val)
		: "r"(ptr)
		: "memory");
	return val;
}

static void __noinline trigger_hvc_from_el2(void)
{
	__asm__ volatile(
		".global el2_hvc_fault_pc\n"
		"el2_hvc_fault_pc:\n"
		"hvc #0x5a\n"
		:
		:
		: "memory");
}

void k_sys_fatal_error_handler(unsigned int reason, const struct arch_esf *esf)
{
	enum el2_expected_fault kind = expected_fault;

	if (kind != EL2_FAULT_NONE && esf != NULL) {
		uint64_t esr = read_esr_el2();
		uint64_t far = read_far_el2();
		uint32_t ec = GET_ESR_EC(esr);
		bool spsr_el2h = (esf->spsr & SPSR_MODE_MASK) == SPSR_MODE_EL2H;
		bool ok = false;

		expected_fault = EL2_FAULT_NONE;

		switch (kind) {
		case EL2_FAULT_RO_WRITE:
			ok = (reason == K_ERR_CPU_EXCEPTION) && spsr_el2h &&
			     (ec == EL2_EC_DABT_CURRENT) &&
			     ((esr & EL2_FSC_CLASS_MASK) == EL2_FSC_PERMISSION) &&
			     ((esr & EL2_DABT_WNR_BIT) != 0U) &&
			     (far == expected_fault_far) &&
			     (esf->elr == expected_fault_elr);
			break;
		case EL2_FAULT_DEV_EXEC:
			ok = (reason == K_ERR_CPU_EXCEPTION) && spsr_el2h &&
			     (ec == EL2_EC_IABT_CURRENT) &&
			     ((esr & EL2_FSC_CLASS_MASK) == EL2_FSC_PERMISSION) &&
			     (far == expected_fault_far) &&
			     (esf->elr == expected_fault_elr);
			break;
		case EL2_FAULT_UNMAPPED_READ:
			ok = (reason == K_ERR_CPU_EXCEPTION) && spsr_el2h &&
			     (ec == EL2_EC_DABT_CURRENT) &&
			     ((esr & EL2_FSC_CLASS_MASK) == EL2_FSC_TRANSLATION) &&
			     ((esr & EL2_DABT_WNR_BIT) == 0U) &&
			     (far == expected_fault_far) &&
			     (esf->elr == expected_fault_elr);
			break;
		case EL2_FAULT_HVC_UNDEF:
			ok = (reason == K_ERR_CPU_EXCEPTION) && spsr_el2h &&
			     (((ec == EL2_EC_HVC64) &&
			       ((esr & 0xffffU) == EL2_HVC_IMM) &&
			       (esf->elr == expected_fault_elr + sizeof(uint32_t))) ||
			      ((ec == EL2_EC_UNKNOWN) &&
			       (esf->elr == expected_fault_elr)));
			break;
		case EL2_FAULT_KERNEL_OOPS:
			ok = (reason == K_ERR_KERNEL_OOPS) && spsr_el2h &&
			     (ec == EL2_EC_SVC64);
			break;
		default:
			break;
		}

		if (ok) {
			ztest_test_pass();
			return;
		}

		printk("Unexpected EL2 fault syndrome (kind=%d reason=%u): "
		       "esr=%#llx far=%#llx elr=%#llx spsr=%#llx\n",
		       (int)kind, reason, (unsigned long long)esr,
		       (unsigned long long)far, (unsigned long long)esf->elr,
		       (unsigned long long)esf->spsr);
	}

	printk("Unexpected fatal error in arm64_el2 test (reason %u)\n", reason);
	k_fatal_halt(reason);
}

static void *el2_setup(void)
{
	uintptr_t phys_a = 0U;

	zassert_ok(arch_page_phys_get(page_a, &phys_a));
	zassert_not_equal(phys_a, 0U);

	/*
	 * Reserve two contiguous virtual pages from Zephyr's VA allocator and
	 * immediately unmap their EL2 PTEs so el2_scratch_va and
	 * el2_never_mapped_va stay exclusively owned and unmapped.
	 */
	k_mem_map_phys_bare(&el2_va_window, phys_a, EL2_PAGE_SIZE * 2U, K_MEM_CACHE_WB);
	zassert_not_null(el2_va_window);
	zassert_ok(arch_mem_unmap(el2_va_window, EL2_PAGE_SIZE * 2U));
	el2_scratch_va = (uintptr_t)el2_va_window;
	el2_never_mapped_va = el2_scratch_va + EL2_PAGE_SIZE;
	return NULL;
}

static void el2_after(void *fixture)
{
	ARG_UNUSED(fixture);

	if (scratch_mapped) {
		(void)arch_mem_unmap((void *)el2_scratch_va, EL2_PAGE_SIZE);
		scratch_mapped = false;
	}
	if (ro_alias != NULL) {
		k_mem_unmap_phys_bare(ro_alias, EL2_PAGE_SIZE);
		ro_alias = NULL;
	}
	if (dev_exec_alias != NULL) {
		k_mem_unmap_phys_bare(dev_exec_alias, EL2_PAGE_SIZE);
		dev_exec_alias = NULL;
	}
	expected_fault = EL2_FAULT_NONE;
	expected_fault_far = 0U;
	expected_fault_elr = 0U;
}

struct cpu_el2_snapshot {
	unsigned int cpu_id;
	unsigned int el;
	uint64_t spsel;
	uint64_t vbar;
	uint64_t sctlr;
	uint64_t ttbr0;
	uint64_t tcr;
	uint64_t mair;
	uint64_t hcr;
	uint64_t cptr;
	uint64_t cntvoff;
	uint64_t cnthctl;
	uint64_t cnthp_ctl;
#ifdef CONFIG_GIC_V3
	uint64_t icc_sre;
	uint64_t icc_ctlr;
#endif
	uint64_t cntpct;
};

static void capture_el2_snapshot(struct cpu_el2_snapshot *snap)
{
	unsigned int key = arch_irq_lock();

	snap->cpu_id = arch_curr_cpu()->id;
	snap->el = GET_EL(read_currentel());
	snap->spsel = read_spsel();
	snap->vbar = read_vbar_el2();
	snap->sctlr = read_sctlr_el2();
	snap->ttbr0 = read_ttbr0_el2();
	snap->tcr = read_tcr_el2();
	snap->mair = read_mair_el2();
	snap->hcr = read_hcr_el2();
	snap->cptr = read_cptr_el2();
	snap->cntvoff = read_cntvoff_el2();
	snap->cnthctl = read_cnthctl_el2();
	snap->cnthp_ctl = read_cnthp_ctl_el2();
#ifdef CONFIG_GIC_V3
	snap->icc_sre = read_sysreg(ICC_SRE_EL2);
	snap->icc_ctlr = read_sysreg(ICC_CTLR_EL1);
#endif
	snap->cntpct = read_cntpct_ordered();
	arch_irq_unlock(key);
}

static void assert_el2_snapshot(const struct cpu_el2_snapshot *snap,
				const struct cpu_el2_snapshot *primary)
{
	zassert_equal(snap->el, MODE_EL2, "CPU %u not at EL2", snap->cpu_id);
	zassert_equal(snap->spsel & 1U, 1U, "CPU %u not using SP_EL2", snap->cpu_id);
	zassert_equal(snap->vbar, (uint64_t)_vector_table, "CPU %u VBAR_EL2 mismatch", snap->cpu_id);
	zassert_equal(snap->sctlr & SCTLR_REQUIRED, SCTLR_REQUIRED,
		      "CPU %u SCTLR_EL2 missing required bits: %#llx",
		      snap->cpu_id, (unsigned long long)snap->sctlr);
	zassert_equal(snap->sctlr & SCTLR_EL2_RES1, SCTLR_EL2_RES1,
		      "CPU %u SCTLR_EL2 missing RES1 bits: %#llx",
		      snap->cpu_id, (unsigned long long)snap->sctlr);
	zassert_equal(snap->sctlr & EL2_SCTLR_EE_BIT, 0U,
		      "CPU %u SCTLR_EL2.EE unexpectedly set", snap->cpu_id);
	zassert_not_equal(snap->ttbr0, 0U);
	zassert_equal(snap->tcr & TCR_EL2_RES1, TCR_EL2_RES1,
		      "CPU %u TCR_EL2 missing RES1 bits: %#llx",
		      snap->cpu_id, (unsigned long long)snap->tcr);
	zassert_equal(snap->tcr & BIT64(30), 0U,
		      "CPU %u TCR_EL2 bit 30 unexpectedly set: %#llx",
		      snap->cpu_id, (unsigned long long)snap->tcr);
	zassert_not_equal(snap->mair, 0U);
	zassert_equal(snap->hcr & HCR_REQUIRED, HCR_REQUIRED,
		      "CPU %u HCR_EL2 missing required bits: %#llx",
		      snap->cpu_id, (unsigned long long)snap->hcr);
	zassert_equal(snap->hcr & HCR_FORBIDDEN, 0U,
		      "CPU %u HCR_EL2 has forbidden bits: %#llx",
		      snap->cpu_id, (unsigned long long)snap->hcr);
	zassert_equal(snap->cptr & CPTR_TCPAC_BIT, 0U,
		      "CPU %u CPTR_EL2.TCPAC unexpectedly set", snap->cpu_id);
	if (!IS_ENABLED(CONFIG_FPU_SHARING)) {
		zassert_equal(snap->cptr & CPTR_TFP_BIT, 0U,
			      "CPU %u CPTR_EL2.TFP set without FPU sharing", snap->cpu_id);
	}
	zassert_equal(snap->cntvoff, 0U, "CPU %u CNTVOFF_EL2 non-zero", snap->cpu_id);
	zassert_equal(snap->cnthctl & CNTHCTL_REQUIRED, CNTHCTL_REQUIRED,
		      "CPU %u CNTHCTL_EL2=%#llx", snap->cpu_id, (unsigned long long)snap->cnthctl);
	zassert_equal(snap->cnthp_ctl & CNTV_CTL_ENABLE_BIT, CNTV_CTL_ENABLE_BIT,
		      "CPU %u CNTHP_CTL_EL2 not enabled", snap->cpu_id);
#ifdef CONFIG_GIC_V3
	zassert_equal(snap->icc_sre & ICC_SRE_REQUIRED, ICC_SRE_REQUIRED,
		      "CPU %u ICC_SRE_EL2=%#llx", snap->cpu_id, (unsigned long long)snap->icc_sre);
	zassert_equal((snap->icc_ctlr & ICC_CTLR_EL1_EOI_MODE) != 0U,
		      IS_ENABLED(CONFIG_GIC_V3_EOI_MODE),
		      "CPU %u ICC_CTLR_EL1.EOImode mismatch", snap->cpu_id);
#endif

	if (primary != NULL) {
		zassert_equal(snap->vbar, primary->vbar);
		zassert_equal(snap->ttbr0, primary->ttbr0);
		zassert_equal(snap->tcr & EL2_TCR_ARCH_MASK,
			      primary->tcr & EL2_TCR_ARCH_MASK,
			      "CPU %u TCR_EL2 arch fields diverged (%#llx vs %#llx)",
			      snap->cpu_id, (unsigned long long)snap->tcr,
			      (unsigned long long)primary->tcr);
		zassert_equal(snap->mair, primary->mair);
	}
}

static K_THREAD_STACK_DEFINE(worker_stack, 4096);
static struct k_thread worker;

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
static int pick_remote_cpu(void)
{
	int count = arch_num_cpus();
	unsigned int curr = arch_curr_cpu()->id;

	zassert_true(count > 1);
	return (curr == 0U) ? (count - 1) : 0;
}

static void snapshot_worker(void *p1, void *p2, void *p3)
{
	struct cpu_el2_snapshot *out = p1;

	ARG_UNUSED(p2);
	ARG_UNUSED(p3);
	capture_el2_snapshot(out);
}
#endif

ZTEST(el2_runtime, test_non_vhe_entry_and_all_cpus_contract)
{
	struct cpu_el2_snapshot primary;

	capture_el2_snapshot(&primary);
	assert_el2_snapshot(&primary, NULL);
	zassert_equal(ARM_ARCH_TIMER_IRQ, ARM_TIMER_HYP_IRQ);
	zassert_not_equal(ARM_ARCH_TIMER_IRQ, ARM_TIMER_VIRTUAL_IRQ);

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	int count = arch_num_cpus();

	zassert_true(count > 1);
	for (int cpu = 0; cpu < count; ++cpu) {
		struct cpu_el2_snapshot snap = {0};
		uint64_t t_before = read_cntpct_ordered();
		k_tid_t tid = k_thread_create(&worker, worker_stack,
					      K_THREAD_STACK_SIZEOF(worker_stack),
					      snapshot_worker, &snap, NULL, NULL,
					      K_PRIO_PREEMPT(1), 0, K_FOREVER);

		zassert_ok(k_thread_cpu_pin(tid, cpu));
		k_thread_start(tid);
		zassert_ok(k_thread_join(tid, K_SECONDS(1)));
		zassert_equal(snap.cpu_id, (unsigned int)cpu);
		assert_el2_snapshot(&snap, &primary);
		zassert_true(snap.cntpct >= t_before,
			     "CPU %d CNTPCT_EL0 went backwards (%llu < %llu)",
			     cpu, (unsigned long long)snap.cntpct,
			     (unsigned long long)t_before);
	}
#endif
}

ZTEST(el2_runtime, test_kernel_clock_ignores_virtual_offset)
{
	/*
	 * Distinguish CNTPCT_EL0 vs CNTVCT_EL0 and verify k_busy_wait()
	 * advances the physical counter while CNTVOFF_EL2 is non-zero.
	 */
	uint64_t freq = read_cntfrq_el0();
	unsigned int key = arch_irq_lock();
	uint64_t ctl = read_cntv_ctl_el0();
	uint64_t saved_offset = read_cntvoff_el2();
	uint64_t offset = read_cntpct_ordered();
	uint64_t start;
	uint64_t virt;
	uint64_t kernel;
	uint64_t end;
	uint64_t wait_before;
	uint64_t wait_after;

	write_cntv_ctl_el0(0U);
	write_cntvoff_el2(offset);
	barrier_isync_fence_full();
	start = read_cntpct_ordered();
	virt = read_cntvct_el0();
	kernel = arm_arch_timer_count();
	end = read_cntpct_ordered();

	wait_before = read_cntpct_ordered();
	k_busy_wait(200U);
	wait_after = read_cntpct_ordered();

	write_cntvoff_el2(saved_offset);
	write_cntv_ctl_el0(ctl);
	barrier_isync_fence_full();
	arch_irq_unlock(key);

	zassert_true(virt < start, "Virtual counter did not separate from Host clock");
	zassert_between_inclusive(virt + offset, start, end);
	zassert_between_inclusive(kernel, start, end);
	zassert_true(wait_after >= wait_before + (freq / 5000U),
		     "k_busy_wait(200) under non-zero CNTVOFF_EL2 did not advance CNTPCT_EL0");
}

ZTEST(el2_runtime, test_masked_expiry_and_rearm)
{
	/* Keep the live EL2 clock running. Exercise only the unused virtual timer. */
	unsigned int key = arch_irq_lock();
	uint64_t saved_ctl = read_cntv_ctl_el0();
	uint64_t saved_cval = read_cntv_cval_el0();
	uint64_t host_cval = read_cnthp_cval_el2();
	uint64_t masked = CNTV_CTL_ENABLE_BIT | CNTV_CTL_IMASK_BIT;

	write_cntv_ctl_el0(CNTV_CTL_IMASK_BIT);
	write_sysreg(0U, cntv_tval_el0);
	write_cntv_ctl_el0(masked);
	barrier_isync_fence_full();
	uint64_t expired = read_cntv_ctl_el0();

	write_sysreg(INT32_MAX, cntv_tval_el0);
	barrier_isync_fence_full();
	uint64_t rearmed = read_cntv_ctl_el0();

	write_sysreg(UINT32_MAX, cntv_tval_el0); /* Signed TVAL of -1. */
	barrier_isync_fence_full();
	uint64_t overdue = read_cntv_ctl_el0();
	uint64_t host_after = read_cnthp_cval_el2();

	write_cntv_ctl_el0(CNTV_CTL_IMASK_BIT);
	write_cntv_cval_el0(saved_cval);
	write_cntv_ctl_el0(saved_ctl);
	barrier_isync_fence_full();
	arch_irq_unlock(key);

	/* ISTATUS is meaningful only while enabled, irrespective of IMASK. */
	uint64_t status = masked | CNTV_CTL_ISTATUS_BIT;

	zassert_equal(expired & status, status);
	zassert_equal(rearmed & status, masked);
	zassert_equal(overdue & status, status);
	zassert_equal(host_after, host_cval);
}

static K_SEM_DEFINE(expired_sem, 0, 2);
static unsigned int expiry_el;
static bool expiry_isr;

static void on_expiry(struct k_timer *timer)
{
	ARG_UNUSED(timer);
	expiry_el = GET_EL(read_currentel());
	expiry_isr = k_is_in_isr();
	k_sem_give(&expired_sem);
}

static K_TIMER_DEFINE(oneshot, on_expiry, NULL);

ZTEST(el2_runtime, test_cancel_then_rearm_once)
{
	k_sem_reset(&expired_sem);
	unsigned int key = irq_lock();

	k_timer_start(&oneshot, K_TICKS(3), K_NO_WAIT);
	k_timer_stop(&oneshot);
	irq_unlock(key);
	zassert_equal(k_sem_take(&expired_sem, K_TICKS(5)), -EAGAIN,
		      "Cancelled timeout delivered an IRQ callback");

	k_timer_start(&oneshot, K_TICKS(1), K_NO_WAIT);
	zassert_ok(k_sem_take(&expired_sem, K_SECONDS(1)));
	zassert_true(expiry_isr);
	zassert_equal(expiry_el, MODE_EL2);
	zassert_equal(k_sem_take(&expired_sem, K_TICKS(3)), -EAGAIN);
	zassert_equal(k_timer_status_get(&oneshot), 1U);
}

struct offload_result {
	unsigned int calls;
	unsigned int el;
	unsigned int cpu;
	uint64_t spsel;
	bool in_isr;
};

static void el2_offload_cb(const void *arg)
{
	struct offload_result *res = (struct offload_result *)arg;

	res->calls++;
	res->el = GET_EL(read_currentel());
	res->cpu = arch_curr_cpu()->id;
	res->spsel = read_spsel();
	res->in_isr = k_is_in_isr();
}

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
static void offload_worker(void *p1, void *p2, void *p3)
{
	struct offload_result *res = p1;

	ARG_UNUSED(p2);
	ARG_UNUSED(p3);
	irq_offload(el2_offload_cb, res);
}
#endif

ZTEST(el2_runtime, test_irq_offload_runs_at_el2)
{
	struct offload_result primary = {0};

	irq_offload(el2_offload_cb, &primary);
	zassert_equal(primary.calls, 1U);
	zassert_true(primary.in_isr);
	zassert_equal(primary.el, MODE_EL2);
	zassert_equal(primary.spsel & 1U, 1U);

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	int target = pick_remote_cpu();
	struct offload_result remote = {0};
	k_tid_t tid = k_thread_create(&worker, worker_stack,
				      K_THREAD_STACK_SIZEOF(worker_stack),
				      offload_worker, &remote, NULL, NULL,
				      K_PRIO_PREEMPT(1), 0, K_FOREVER);

	zassert_not_equal((unsigned int)target, primary.cpu);
	zassert_ok(k_thread_cpu_pin(tid, target));
	k_thread_start(tid);
	zassert_ok(k_thread_join(tid, K_SECONDS(1)));
	zassert_equal(remote.calls, 1U);
	zassert_true(remote.in_isr);
	zassert_equal(remote.el, MODE_EL2);
	zassert_equal(remote.spsel & 1U, 1U);
	zassert_equal(remote.cpu, (unsigned int)target);
#endif
}

ZTEST(el2_runtime, test_psci_smc_conduit_and_invalid_targets)
{
	uint32_t version = psci_version();
	uint32_t major = PSCI_VERSION_MAJOR(version);
	uint32_t minor = PSCI_VERSION_MINOR(version);
	uintptr_t entry_phys = 0U;
	int invalid_ret;

	zassert_equal(version & BIT(31), 0U, "PSCI version is an error: %#x", version);
	zassert_true(major > 0U || minor >= 2U, "PSCI version < 0.2: %#x", version);
	zassert_ok(arch_page_phys_get((void *)el2_exec_code, &entry_phys));

	/* Negative: non-existent MPIDR must fail cleanly over SMC. */
	invalid_ret = pm_cpu_on(0x00dead00UL, entry_phys);
	zassert_true(invalid_ret == -EINVAL || invalid_ret == -ENOTSUP,
		     "Unexpected pm_cpu_on(invalid) return %d", invalid_ret);

	/* Negative: requesting CPU_ON for an already-online CPU must fail cleanly. */
	unsigned long self_mpidr = (unsigned long)(read_mpidr_el1() & MPIDR_AFF_MASK);

	zassert_true(pm_cpu_on(self_mpidr, entry_phys) < 0,
		     "PSCI CPU_ON on already-online CPU succeeded unexpectedly");
}

static K_SEM_DEFINE(pin_worker_ready, 0, 1);
static K_SEM_DEFINE(pin_worker_release, 0, 1);
static unsigned int worker_cpu_before;
static unsigned int worker_cpu_after;
static unsigned int worker_el;
static uint64_t worker_hcr;

static void sample_after_wakeup(void *a, void *b, void *c)
{
	ARG_UNUSED(a);
	ARG_UNUSED(b);
	ARG_UNUSED(c);

	k_sleep(K_TICKS(1));
	worker_cpu_before = arch_curr_cpu()->id;
	k_sem_give(&pin_worker_ready);
	(void)k_sem_take(&pin_worker_release, K_FOREVER);
	k_sleep(K_TICKS(1));
	worker_cpu_after = arch_curr_cpu()->id;
	worker_el = GET_EL(read_currentel());
	worker_hcr = read_hcr_el2();
}

ZTEST(el2_runtime, test_thread_wakeup_and_pin_bounds)
{
#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	int count = arch_num_cpus();
	int first_cpu = pick_remote_cpu();
	int second_cpu = (first_cpu == 0) ? (count - 1) : 0;
#endif

	k_sem_reset(&pin_worker_ready);
	k_sem_reset(&pin_worker_release);
	k_tid_t tid = k_thread_create(&worker, worker_stack, K_THREAD_STACK_SIZEOF(worker_stack),
				      sample_after_wakeup, NULL, NULL, NULL,
				      K_PRIO_PREEMPT(1), 0, K_FOREVER);

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	/* Neither out-of-range request may disturb the last valid pin. */
	zassert_ok(k_thread_cpu_pin(tid, first_cpu));
	zassert_equal(k_thread_cpu_pin(tid, -1), -EINVAL);
	zassert_equal(k_thread_cpu_pin(tid, count), -EINVAL);
#endif
	k_thread_start(tid);
	zassert_ok(k_sem_take(&pin_worker_ready, K_SECONDS(1)));

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	zassert_equal(worker_cpu_before, (unsigned int)first_cpu);
	/* Suspend synchronously halts worker off-CPU before repinning. */
	k_thread_suspend(tid);
	zassert_equal(k_thread_cpu_pin(tid, -1), -EINVAL);
	zassert_equal(k_thread_cpu_pin(tid, count), -EINVAL);
	zassert_ok(k_thread_cpu_pin(tid, second_cpu));
	k_thread_resume(tid);
#endif
	k_sem_give(&pin_worker_release);
	zassert_ok(k_thread_join(tid, K_SECONDS(1)));
#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	zassert_equal(worker_cpu_after, (unsigned int)second_cpu);
#endif
	zassert_equal(worker_el, MODE_EL2);
	zassert_equal(worker_hcr & HCR_REQUIRED, HCR_REQUIRED);
	zassert_equal(worker_hcr & HCR_FORBIDDEN, 0U);
}

ZTEST(el2_runtime, test_el2_mmu_translation_and_map_bounds)
{
	uintptr_t phys_a = 0U;
	uintptr_t phys_b = 0U;
	uintptr_t unmapped_phys = 0U;

	page_a[0] = 0x13579bdfU;
	page_b[0] = 0x2468ace0U;
	zassert_ok(arch_page_phys_get(page_a, &phys_a));
	zassert_ok(arch_page_phys_get(page_b, &phys_b));
	zassert_not_equal(phys_a, 0U);
	zassert_not_equal(phys_a, phys_b);

	/* Negative: AT S1E2R on an unmapped VA must return -EFAULT. */
	zassert_equal(arch_page_phys_get((void *)el2_never_mapped_va, &unmapped_phys), -EFAULT);

	/* Negative: unsupported cache attribute must fail with -ENOTSUP. */
	zassert_equal(arch_mem_map((void *)el2_scratch_va, phys_a, EL2_PAGE_SIZE,
				   K_MEM_CACHE_MASK | K_MEM_PERM_RW), -ENOTSUP);

	/* Positive map + negative duplicate mapping (MT_NO_OVERWRITE -> -EBUSY). */
	zassert_ok(arch_mem_map((void *)el2_scratch_va, phys_a, EL2_PAGE_SIZE,
				K_MEM_CACHE_WB | K_MEM_PERM_RW));
	scratch_mapped = true;
	zassert_equal(*(volatile uint32_t *)el2_scratch_va, 0x13579bdfU);
	zassert_equal(arch_mem_map((void *)el2_scratch_va, phys_b, EL2_PAGE_SIZE,
				   K_MEM_CACHE_WB | K_MEM_PERM_RW), -EBUSY);
	zassert_equal(*(volatile uint32_t *)el2_scratch_va, 0x13579bdfU);

	zassert_ok(arch_mem_unmap((void *)el2_scratch_va, EL2_PAGE_SIZE));
	scratch_mapped = false;
	zassert_equal(arch_page_phys_get((void *)el2_scratch_va, &unmapped_phys), -EFAULT);
}

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
static K_SEM_DEFINE(tlbi_req, 0, 1);
static K_SEM_DEFINE(tlbi_ack, 0, 1);
static uint32_t tlbi_observed;
static unsigned int tlbi_reader_cpu;

static void tlbi_reader_worker(void *p1, void *p2, void *p3)
{
	uintptr_t va = (uintptr_t)p1;

	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	for (int round = 0; round < 2; ++round) {
		(void)k_sem_take(&tlbi_req, K_FOREVER);
		tlbi_reader_cpu = arch_curr_cpu()->id;
		tlbi_observed = *(const volatile uint32_t *)va;
		k_sem_give(&tlbi_ack);
	}
}
#endif

ZTEST(el2_runtime, test_el2_tlb_remap_shootdown)
{
	uintptr_t phys_a = 0U;
	uintptr_t phys_b = 0U;

	page_a[0] = 0xaaaa5555U;
	page_b[0] = 0x5555aaaaU;
	zassert_ok(arch_page_phys_get(page_a, &phys_a));
	zassert_ok(arch_page_phys_get(page_b, &phys_b));

	zassert_ok(arch_mem_map((void *)el2_scratch_va, phys_a, EL2_PAGE_SIZE, K_MEM_CACHE_WB));
	scratch_mapped = true;

#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	unsigned int local_cpu = arch_curr_cpu()->id;
	int target = pick_remote_cpu();

	zassert_not_equal((unsigned int)target, local_cpu);
	k_sem_reset(&tlbi_req);
	k_sem_reset(&tlbi_ack);
	k_tid_t tid = k_thread_create(&worker, worker_stack,
				      K_THREAD_STACK_SIZEOF(worker_stack),
				      tlbi_reader_worker, (void *)el2_scratch_va, NULL, NULL,
				      K_PRIO_PREEMPT(1), 0, K_FOREVER);

	zassert_ok(k_thread_cpu_pin(tid, target));
	k_thread_start(tid);

	/* Warm remote CPU's EL2 TLB with page_a (crosses A55<->A76 on RK3588). */
	k_sem_give(&tlbi_req);
	zassert_ok(k_sem_take(&tlbi_ack, K_SECONDS(1)));
	zassert_equal(tlbi_reader_cpu, (unsigned int)target);
	zassert_equal(tlbi_observed, 0xaaaa5555U);

	/* Remap exact same VA to page_b on local CPU; tlbi alle2is must shoot down remote TLB. */
	zassert_ok(arch_mem_unmap((void *)el2_scratch_va, EL2_PAGE_SIZE));
	scratch_mapped = false;
	zassert_ok(arch_mem_map((void *)el2_scratch_va, phys_b, EL2_PAGE_SIZE, K_MEM_CACHE_WB));
	scratch_mapped = true;

	k_sem_give(&tlbi_req);
	zassert_ok(k_sem_take(&tlbi_ack, K_SECONDS(1)));
	zassert_equal(tlbi_reader_cpu, (unsigned int)target);
	zassert_equal(tlbi_observed, 0x5555aaaaU,
		      "Remote CPU observed stale EL2 TLB entry after remap");
	zassert_ok(k_thread_join(tid, K_SECONDS(1)));
#else
	zassert_equal(*(const volatile uint32_t *)el2_scratch_va, 0xaaaa5555U);
	zassert_ok(arch_mem_unmap((void *)el2_scratch_va, EL2_PAGE_SIZE));
	scratch_mapped = false;
	zassert_ok(arch_mem_map((void *)el2_scratch_va, phys_b, EL2_PAGE_SIZE, K_MEM_CACHE_WB));
	scratch_mapped = true;
	zassert_equal(*(const volatile uint32_t *)el2_scratch_va, 0x5555aaaaU);
#endif
	zassert_ok(arch_mem_unmap((void *)el2_scratch_va, EL2_PAGE_SIZE));
	scratch_mapped = false;
}

ZTEST(el2_runtime, test_el2_ro_write_faults)
{
	uintptr_t phys_a = 0U;

	page_a[0] = 0xfeedfaceU;
	zassert_ok(arch_page_phys_get(page_a, &phys_a));
	k_mem_map_phys_bare(&ro_alias, phys_a, EL2_PAGE_SIZE, K_MEM_CACHE_WB);
	zassert_not_null(ro_alias);
	zassert_equal(*(const volatile uint32_t *)ro_alias, 0xfeedfaceU);

#ifdef CONFIG_FPU_SHARING
	/* Activate FPU ownership before faulting to cover fatal.c EL2 ESR_EL2 restoration. */
	__asm__ volatile("fmov d0, xzr" ::: "d0", "memory");
#endif

	expected_fault_far = (uintptr_t)ro_alias;
	expected_fault_elr = (uintptr_t)el2_ro_write_fault_pc;
	expected_fault = EL2_FAULT_RO_WRITE;
	trigger_ro_write((volatile uint32_t *)ro_alias, 0xbad00badU);
	ztest_test_fail();
}

ZTEST(el2_runtime, test_el2_device_exec_faults)
{
	int (*dev_code)(void);
	uintptr_t phys_code = 0U;

	zassert_ok(arch_page_phys_get((void *)el2_exec_code, &phys_code));
	/* Device memory must remain XN at EL2 even if K_MEM_PERM_EXEC is requested. */
	k_mem_map_phys_bare(&dev_exec_alias, phys_code, EL2_PAGE_SIZE,
			    K_MEM_CACHE_NONE | K_MEM_PERM_EXEC);
	zassert_not_null(dev_exec_alias);
	dev_code = (int (*)(void))dev_exec_alias;

	expected_fault_far = (uintptr_t)dev_exec_alias;
	expected_fault_elr = (uintptr_t)dev_exec_alias;
	expected_fault = EL2_FAULT_DEV_EXEC;
	(void)dev_code();
	ztest_test_fail();
}

ZTEST(el2_runtime, test_el2_unmapped_read_faults)
{
	uintptr_t phys_a = 0U;

	page_a[0] = 0x31415926U;
	zassert_ok(arch_page_phys_get(page_a, &phys_a));
	zassert_ok(arch_mem_map((void *)el2_scratch_va, phys_a, EL2_PAGE_SIZE,
				K_MEM_CACHE_WB | K_MEM_PERM_RW));
	scratch_mapped = true;
	zassert_equal(*(const volatile uint32_t *)el2_scratch_va, 0x31415926U);

	zassert_ok(arch_mem_unmap((void *)el2_scratch_va, EL2_PAGE_SIZE));
	scratch_mapped = false;

	expected_fault_far = el2_scratch_va;
	expected_fault_elr = (uintptr_t)el2_unmapped_read_fault_pc;
	expected_fault = EL2_FAULT_UNMAPPED_READ;
	(void)trigger_unmapped_read((const volatile uint32_t *)el2_scratch_va);
	ztest_test_fail();
}

ZTEST(el2_runtime, test_el2_hvc_traps_to_el2)
{
	/*
	 * Executing HVC from an EL2 kernel cannot reach EL3 PSCI: with HCE=1 it
	 * traps back to EL2 (EC=0x16, ELR=PC+4); with HCE=0 it traps UNDEFINED
	 * (EC=0x00, ELR=PC). Either way it is a synchronous EL2 exception.
	 */
	expected_fault_far = 0U;
	expected_fault_elr = (uintptr_t)el2_hvc_fault_pc;
	expected_fault = EL2_FAULT_HVC_UNDEF;
	trigger_hvc_from_el2();
	ztest_test_fail();
}

ZTEST(el2_runtime, test_el2_kernel_oops_faults)
{
	/*
	 * Software-triggered k_oops() issues SVC #_SVC_CALL_RUNTIME_EXCEPT from
	 * EL2h and must reach k_sys_fatal_error_handler() with K_ERR_KERNEL_OOPS.
	 */
	expected_fault_far = 0U;
	expected_fault_elr = 0U;
	expected_fault = EL2_FAULT_KERNEL_OOPS;
	k_oops();
	ztest_test_fail();
}

#ifdef CONFIG_FPU_SHARING
#define EL2_FP_WORDS_FULL 66U /* 32 x 128-bit Q regs + FPCR + FPSR */
#define EL2_FP_WORDS_CALLEE 8U /* d8..d15 */

extern void el2_fp_hold_during_irq(volatile uint32_t *done_flag,
				   const uint64_t *in_66,
				   uint64_t *out_66,
				   uint64_t deadline_cntpct);
extern void el2_fp_isr_clobber_all(uint64_t pattern);
extern void el2_fp_touch_v0(void);
extern void el2_fp_hold_d8_d15_across_call(void (*fn)(void *),
					   void *arg,
					   const uint64_t *in_8,
					   uint64_t *out_8);

static uint64_t fp_full_in[EL2_FP_WORDS_FULL] __aligned(16);
static uint64_t fp_full_out[EL2_FP_WORDS_FULL] __aligned(16);
static volatile uint32_t fp_async_irq_done;
static uint64_t fp_async_isr_cptr;
static unsigned int fp_async_isr_el;
static bool fp_async_isr_in_isr;

static void fp_async_timer_cb(struct k_timer *timer)
{
	ARG_UNUSED(timer);

	fp_async_isr_cptr = read_cptr_el2();
	fp_async_isr_el = GET_EL(read_currentel());
	fp_async_isr_in_isr = k_is_in_isr();
	/* Exercise va_start STR Qn simulation and full FP register clobber in EL2 IRQ. */
	printk("EL2 async IRQ FPU probe cpu=%u\n", arch_curr_cpu()->id);
	el2_fp_isr_clobber_all(0x5a5a5a5a5a5a5a5aULL);
	barrier_dmem_fence_full();
	fp_async_irq_done = 1U;
}

static K_TIMER_DEFINE(fp_async_timer, fp_async_timer_cb, NULL);

static uint64_t fp_offload_isr_cptr;

static void fpu_offload_clobber_cb(const void *arg)
{
	ARG_UNUSED(arg);
	fp_offload_isr_cptr = read_cptr_el2();
	printk("EL2 offload FPU probe cpu=%u\n", arch_curr_cpu()->id);
	el2_fp_isr_clobber_all(0xa5a5a5a5a5a5a5a5ULL);
}

static void fpu_offload_call_wrapper(void *arg)
{
	ARG_UNUSED(arg);
	irq_offload(fpu_offload_clobber_cb, NULL);
}

static K_SEM_DEFINE(fpu_step_ready, 0, 1);
static K_SEM_DEFINE(fpu_step_go, 0, 1);
static uint64_t fpu_worker_in[EL2_FP_WORDS_CALLEE] __aligned(16);
static uint64_t fpu_worker_out[EL2_FP_WORDS_CALLEE] __aligned(16);
static unsigned int fpu_hop_cpus[CONFIG_MP_MAX_NUM_CPUS + 1U];
static unsigned int fpu_hop_total;

static void fpu_migrate_hops_cb(void *arg)
{
	unsigned int hops = (unsigned int)(uintptr_t)arg;

	for (unsigned int i = 0U; i < hops; ++i) {
		/* Touch FP on every destination CPU to force cross-CPU arch_flush_fpu_ipi(). */
		el2_fp_touch_v0();
		fpu_hop_cpus[i] = arch_curr_cpu()->id;
		k_sem_give(&fpu_step_ready);
		(void)k_sem_take(&fpu_step_go, K_FOREVER);
	}
	el2_fp_touch_v0();
	fpu_hop_cpus[hops] = arch_curr_cpu()->id;
}

static void fpu_sharing_worker(void *p1, void *p2, void *p3)
{
	ARG_UNUSED(p2);
	ARG_UNUSED(p3);
	el2_fp_hold_d8_d15_across_call(fpu_migrate_hops_cb, p1,
				       fpu_worker_in, fpu_worker_out);
}

struct fpu_main_driver_ctx {
	unsigned int count;
	unsigned int hops;
	int err;
};

static void fpu_main_driver_cb(void *arg)
{
	struct fpu_main_driver_ctx *ctx = arg;
	k_tid_t tid;

	ctx->err = 0;
	tid = k_thread_create(&worker, worker_stack,
			      K_THREAD_STACK_SIZEOF(worker_stack),
			      fpu_sharing_worker, (void *)(uintptr_t)ctx->hops,
			      NULL, NULL, K_PRIO_COOP(1), 0, K_FOREVER);
#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	ctx->err = k_thread_cpu_pin(tid, 0);
	if (ctx->err != 0) {
		k_thread_abort(tid);
		return;
	}
#endif
	k_thread_start(tid);

	for (unsigned int i = 0U; i < ctx->hops; ++i) {
		ctx->err = k_sem_take(&fpu_step_ready, K_SECONDS(1));
		if (ctx->err != 0) {
			k_thread_abort(tid);
			return;
		}
#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
		unsigned int next_cpu = (i + 1U) % ctx->count;

		k_thread_suspend(tid);
		ctx->err = k_thread_cpu_pin(tid, (int)next_cpu);
		k_thread_resume(tid);
		if (ctx->err != 0) {
			k_sem_give(&fpu_step_go);
			k_thread_abort(tid);
			return;
		}
#endif
		/* Exercise local FPU ownership on main between worker migrations. */
		el2_fp_touch_v0();
		k_sem_give(&fpu_step_go);
	}

	ctx->err = k_thread_join(tid, K_SECONDS(2));
}

ZTEST(el2_runtime, test_el2_fpu_sharing_isr_and_migration)
{
	uint64_t main_in[EL2_FP_WORDS_CALLEE];
	uint64_t main_out[EL2_FP_WORDS_CALLEE];
	uint64_t freq = read_cntfrq_el0();
	uint64_t deadline;

	/*
	 * Part 1: Real asynchronous CNTHP_EL2 timer IRQ interrupting live
	 * q0..q31 + FPCR/FPSR in pure assembly; ISR asserts CPTR_EL2.TFP=1,
	 * runs printk() (va_start simulation), and clobbers all vector regs.
	 */
	for (size_t i = 0U; i < 64U; ++i) {
		fp_full_in[i] = 0x13579bdf02468aceULL ^
				((uint64_t)(i + 1U) * 0x0102030405060708ULL);
	}
	fp_full_in[64] = BIT64(22);               /* FPCR RMode */
	fp_full_in[65] = BIT64(0) | BIT64(2);     /* FPSR IOC | OFC */
	fp_async_irq_done = 0U;
	fp_async_isr_cptr = 0U;
	fp_async_isr_el = 0U;
	fp_async_isr_in_isr = false;

	deadline = read_cntpct_ordered() + freq;
	k_timer_start(&fp_async_timer, K_MSEC(2), K_NO_WAIT);
	el2_fp_hold_during_irq(&fp_async_irq_done, fp_full_in, fp_full_out, deadline);
	k_timer_stop(&fp_async_timer);

	zassert_equal(fp_async_irq_done, 1U, "Asynchronous EL2 timer IRQ did not fire");
	zassert_true(fp_async_isr_in_isr);
	zassert_equal(fp_async_isr_el, MODE_EL2);
	zassert_not_equal(fp_async_isr_cptr & CPTR_TFP_BIT, 0U,
			  "CPTR_EL2.TFP was not set upon EL2 IRQ entry");
	for (size_t i = 0U; i < EL2_FP_WORDS_FULL; ++i) {
		zassert_equal(fp_full_out[i], fp_full_in[i],
			      "Async IRQ clobbered EL2 FP word %zu (%#llx != %#llx)",
			      i, (unsigned long long)fp_full_out[i],
			      (unsigned long long)fp_full_in[i]);
	}

	/* Part 2: Synchronous EL2 irq_offload exception preserving callee-saved d8..d15. */
	for (size_t i = 0U; i < EL2_FP_WORDS_CALLEE; ++i) {
		main_in[i] = 0x1122334455667788ULL ^ ((uint64_t)(i + 1U) * 0x0f1e2d3c4b5a6978ULL);
		fpu_worker_in[i] = 0xdeadbeefcafebabeULL ^ ((uint64_t)(i + 1U) * 0x1021324354657687ULL);
	}
	fp_offload_isr_cptr = 0U;
	el2_fp_hold_d8_d15_across_call(fpu_offload_call_wrapper, NULL, main_in, main_out);
	zassert_not_equal(fp_offload_isr_cptr & CPTR_TFP_BIT, 0U,
			  "CPTR_EL2.TFP was not set upon EL2 irq_offload entry");
	for (size_t i = 0U; i < EL2_FP_WORDS_CALLEE; ++i) {
		zassert_equal(main_out[i], main_in[i],
			      "irq_offload clobbered main d%zu", i + 8U);
	}

	/*
	 * Part 3: Round-robin FPU migration across every CPU (0 -> 1 -> ... -> N-1 -> 0)
	 * while both main and worker hold distinct live d8..d15 registers.
	 */
	struct fpu_main_driver_ctx driver = {
		.count = (unsigned int)arch_num_cpus(),
#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
		.hops = (unsigned int)arch_num_cpus(),
#else
		.hops = 1U,
#endif
		.err = -EIO,
	};

	fpu_hop_total = driver.hops;
	k_sem_reset(&fpu_step_ready);
	k_sem_reset(&fpu_step_go);
	el2_fp_hold_d8_d15_across_call(fpu_main_driver_cb, &driver, main_in, main_out);
	zassert_ok(driver.err);

	for (size_t i = 0U; i < EL2_FP_WORDS_CALLEE; ++i) {
		zassert_equal(main_out[i], main_in[i],
			      "Main d%zu corrupted during FPU sharing", i + 8U);
		zassert_equal(fpu_worker_out[i], fpu_worker_in[i],
			      "Worker d%zu corrupted across %u CPU migrations",
			      i + 8U, fpu_hop_total);
	}
#if defined(CONFIG_SMP) && defined(CONFIG_SCHED_CPU_MASK)
	for (unsigned int i = 0U; i <= driver.hops; ++i) {
		zassert_equal(fpu_hop_cpus[i], i % driver.count,
			      "Worker hop %u ran on CPU %u instead of %u",
			      i, fpu_hop_cpus[i], i % driver.count);
	}
#endif
}
#endif

ZTEST_SUITE(el2_runtime, NULL, el2_setup, NULL, el2_after, NULL);
