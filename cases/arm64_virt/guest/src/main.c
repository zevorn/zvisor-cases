/*
 * SPDX-License-Identifier: Apache-2.0
 */

#include <errno.h>
#include <stdint.h>

#include <zephyr/arch/arm64/cpu.h>
#include <zephyr/arch/arm64/lib_helpers.h>
#include <zephyr/devicetree.h>
#include <zephyr/irq.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/barrier.h>
#include <zephyr/sys/poweroff.h>
#include <zephyr/sys/reboot.h>
#include <zephyr/sys/sys_io.h>
#include <zephyr/sys/util.h>

#include "verify_mailbox.h"

#define GICD_BASE            DT_REG_ADDR_BY_IDX(DT_NODELABEL(gic), 0)
#define GICD_CTLR            (GICD_BASE + 0x0000U)
#define GICD_TYPER           (GICD_BASE + 0x0004U)
#define GICD_STATUSR         (GICD_BASE + 0x0010U)
#define GICD_ISPENDR(n)      (GICD_BASE + 0x0200U + ((n) * 4U))
#define GICD_ICPENDR(n)      (GICD_BASE + 0x0280U + ((n) * 4U))
#define GICD_IPRIORITYR(irq) (GICD_BASE + 0x0400U + (irq))
#define GICD_IROUTER(irq)    (GICD_BASE + 0x6000U + ((irq) * 8U))

#define VERIFY_SPI_INTID     DT_IRQN(DT_NODELABEL(verify_spi))
#define PASSTHROUGH_SPI_GPA  DT_REG_ADDR(DT_NODELABEL(verify_spi))

#define UNMAPPED_STAGE2_DABT_GPA 0x60000000ULL
#define UNMAPPED_STAGE2_IABT_GPA 0x60001000ULL

#define FP_WORDS_COUNT 66U /* 32 x 128-bit Q regs (64 uint64_t) + FPCR + FPSR */

#define PSCI_FN_VERSION       0x84000000ULL
#define PSCI_FN_CPU_OFF       0x84000002ULL
#define PSCI_FN_MIGRATE_TYPE  0x84000006ULL
#define PSCI_FN_UNKNOWN       0x840000ffULL
#define PSCI_FN_CPU_SUSPEND64 0xc4000001ULL
#define PSCI_FN_CPU_ON64      0xc4000003ULL
#define PSCI_FN_AFFINITY64    0xc4000004ULL

enum vcpu1_job {
	VCPU1_JOB_NONE = 0,
	VCPU1_JOB_UIE_MIGRATION = 1,
	VCPU1_JOB_FP_CONTEXT = 2,
	VCPU1_JOB_WFE_SEV = 3,
	VCPU1_JOB_CPU_OFF = 4,
};

static volatile struct verify_mailbox *mb;
static uint8_t *mb_raw;
static atomic_t test_phase;
static atomic_t path1_hits;
static atomic_t vcpu0_in_isr;
static atomic_t vcpu1_migrated;
static atomic_t vcpu1_loops;
static atomic_t path2_vcpu1_hits;

static K_THREAD_STACK_DEFINE(vcpu1_stack, 4096);
static struct k_thread vcpu1_thread;
static K_SEM_DEFINE(vcpu1_go, 0, 1);
static K_SEM_DEFINE(vcpu1_done, 0, 1);
static atomic_t vcpu1_job_kind;
static atomic_t vcpu1_fp_result;

static atomic_t wfe_token;
static atomic_t wfe_abort;
static uint64_t wfe_deadline;

static uint64_t fp_boot_snap[FP_WORDS_COUNT] __aligned(16);
static uint64_t fp_in[2][FP_WORDS_COUNT] __aligned(16);
static uint64_t fp_out[2][FP_WORDS_COUNT] __aligned(16);

extern int arch_page_phys_get(void *virt, uintptr_t *phys);
extern void verify_fp_capture(uint64_t *out_66);
extern void verify_fp_dirty_all(uint64_t pattern);
extern void verify_fp_context(uintptr_t gicd, const uint64_t *input, uint64_t *output);
extern char psci_sec_reentry_trampoline[];

static inline uint64_t read_cntvct_ordered(void)
{
	barrier_isync_fence_full();
	return read_cntvct_el0();
}

static inline uint64_t read_cntpct_ordered(void)
{
	barrier_isync_fence_full();
	return read_cntpct_el0();
}

static int64_t invoke_hvc0(uint64_t fn, uint64_t a1, uint64_t a2, uint64_t a3)
{
	register uint64_t x0 __asm__("x0") = fn;
	register uint64_t x1 __asm__("x1") = a1;
	register uint64_t x2 __asm__("x2") = a2;
	register uint64_t x3 __asm__("x3") = a3;

	__asm__ volatile("hvc #0"
			 : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3)
			 :
			 : "memory");
	return (int64_t)x0;
}

static int64_t invoke_smc0(uint64_t fn, uint64_t a1, uint64_t a2, uint64_t a3)
{
	register uint64_t x0 __asm__("x0") = fn;
	register uint64_t x1 __asm__("x1") = a1;
	register uint64_t x2 __asm__("x2") = a2;
	register uint64_t x3 __asm__("x3") = a3;

	__asm__ volatile("smc #0"
			 : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3)
			 :
			 : "memory");
	return (int64_t)x0;
}

static int64_t invoke_hvc1(uint64_t fn)
{
	register uint64_t x0 __asm__("x0") = fn;
	register uint64_t x1 __asm__("x1") = 0ULL;
	register uint64_t x2 __asm__("x2") = 0ULL;
	register uint64_t x3 __asm__("x3") = 0ULL;

	__asm__ volatile("hvc #1"
			 : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3)
			 :
			 : "memory");
	return (int64_t)x0;
}

static void publish_ack(uint32_t seq, uint32_t status)
{
	mb->guest.status = status;
	verify_mb_release();
	mb->guest.ack_seq = seq;
	verify_mb_release();
}

static void publish_fault_attempt(uint32_t seq)
{
	mb->guest.fault_attempt_seq = seq;
	verify_mb_release();
}

static uint32_t run_fp_context_on_slot(unsigned int slot, uint64_t seed)
{
	uint64_t *input = fp_in[slot];
	uint64_t *output = fp_out[slot];

	for (size_t j = 0; j < 64U; ++j) {
		input[j] = seed ^ ((uint64_t)(j + 1U) * 0x0123456789abcdefULL);
	}
	input[64] = (slot == 0U) ? BIT64(22) : BIT64(23);
	input[65] = (slot == 0U) ? (BIT64(0) | BIT64(2)) : (BIT64(1) | BIT64(4));

	for (unsigned int round = 0U; round < 16U; ++round) {
		verify_fp_context(GICD_CTLR, input, output);
		for (size_t j = 0; j < FP_WORDS_COUNT; ++j) {
			if (output[j] != input[j]) {
				return (uint32_t)(j + 1U);
			}
		}
		for (size_t j = 0; j < 64U; ++j) {
			input[j] = ~input[j];
		}
		input[64] ^= BIT64(22);
		input[65] ^= BIT64(0);
	}
	return 0U;
}

static void run_vcpu1_wfe_sev(void)
{
	for (uint32_t r = 0U; r < VERIFY_WFE_ROUNDS; ++r) {
		atomic_val_t want = (atomic_val_t)(r * 2U + 1U);

		__asm__ volatile("sevl\n\twfe" ::: "memory");
		while (atomic_get(&wfe_token) != want && atomic_get(&wfe_abort) == 0) {
			if (read_cntvct_ordered() >= wfe_deadline) {
				atomic_set(&wfe_abort, 1);
				return;
			}
			__asm__ volatile("dmb ish\n\twfe" ::: "memory");
		}
		if (atomic_get(&wfe_abort) != 0) {
			return;
		}
		atomic_set(&wfe_token, (atomic_val_t)(r * 2U + 2U));
		__asm__ volatile("dsb ish\n\tsev" ::: "memory");
	}
}

static void verify_spi_isr(const void *arg)
{
	uint32_t intid = VERIFY_SPI_INTID;
	uint32_t reg_idx = intid / 32U;
	uint32_t reg_bit = BIT(intid % 32U);
	atomic_val_t phase = atomic_get(&test_phase);

	ARG_UNUSED(arg);

	if (phase == 1) {
		/*
		 * Path 1: HW=1 SPI is ACTIVE in LR0 (valid_lrs == 1). Re-pend it
		 * in GICD shadow and perform trapped MMIO accesses to force EL2
		 * exit and inject_pending() re-entry without UIE livelock.
		 */
		if (atomic_inc(&path1_hits) == 0) {
			sys_write32(reg_bit, GICD_ISPENDR(reg_idx));
			for (uint32_t i = 0U; i < 4U; i++) {
				(void)sys_read32(GICD_CTLR);
			}
			sys_write32(reg_bit, GICD_ICPENDR(reg_idx));
		} else {
			sys_write32(reg_bit, GICD_ICPENDR(reg_idx));
		}
		return;
	}

	if (phase == 2) {
		unsigned int cpu = arch_curr_cpu()->id;

		if (cpu == 0U) {
			/*
			 * Path 2: keep SPI ACTIVE in vCPU 0's LR while vCPU 1
			 * pends and migrates it to vCPU 1 via GICD_IROUTER.
			 */
			uint64_t deadline = read_cntvct_ordered() + read_cntfrq_el0();

			atomic_set(&vcpu0_in_isr, 1);
			while (atomic_get(&vcpu1_migrated) == 0 &&
			       read_cntvct_ordered() < deadline) {
				arch_nop();
			}
		} else {
			sys_write32(reg_bit, GICD_ICPENDR(reg_idx));
			atomic_inc(&path2_vcpu1_hits);
		}
		return;
	}

	sys_write32(reg_bit, GICD_ICPENDR(reg_idx));
}

static void vcpu1_worker(void *p1, void *p2, void *p3)
{
	uint32_t intid = VERIFY_SPI_INTID;
	uint32_t reg_idx = intid / 32U;
	uint32_t reg_bit = BIT(intid % 32U);

	ARG_UNUSED(p1);
	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	for (;;) {
		(void)k_sem_take(&vcpu1_go, K_FOREVER);

		switch ((enum vcpu1_job)atomic_get(&vcpu1_job_kind)) {
		case VCPU1_JOB_UIE_MIGRATION: {
			uint64_t deadline = read_cntvct_ordered() + read_cntfrq_el0();

			while (atomic_get(&vcpu0_in_isr) == 0 &&
			       read_cntvct_ordered() < deadline) {
				k_busy_wait(1);
			}
			if (atomic_get(&vcpu0_in_isr) != 0) {
				/*
				 * While SPI is ACTIVE on vCPU 0, pend and reroute it to vCPU 1.
				 * Repeated trapped MMIO reads force EL2 exits and re-entries on
				 * vCPU 1 with valid_lrs == 0; UIE must stay clear.
				 */
				sys_write32(reg_bit, GICD_ISPENDR(reg_idx));
				sys_write64(1ULL, GICD_IROUTER(intid));
				for (uint32_t i = 0U; i < 4U; i++) {
					(void)sys_read32(GICD_CTLR);
					atomic_inc(&vcpu1_loops);
				}
				atomic_set(&vcpu1_migrated, 1);
			}
			break;
		}
		case VCPU1_JOB_FP_CONTEXT:
			atomic_set(&vcpu1_fp_result,
				   (atomic_val_t)run_fp_context_on_slot(1U, 0x5a5a5a5a5a5a5a5aULL));
			break;
		case VCPU1_JOB_WFE_SEV:
			run_vcpu1_wfe_sev();
			break;
		case VCPU1_JOB_CPU_OFF:
			(void)arch_irq_lock();
			(void)invoke_hvc0(PSCI_FN_CPU_OFF, 0ULL, 0ULL, 0ULL);
			for (;;) {
				__asm__ volatile("wfi" ::: "memory");
			}
		default:
			break;
		}
		k_sem_give(&vcpu1_done);
	}
}

static uint32_t run_uie_migration_test(void)
{
	uint32_t intid = VERIFY_SPI_INTID;
	uint32_t reg_idx = intid / 32U;
	uint32_t reg_bit = BIT(intid % 32U);
	int64_t deadline;

	atomic_set(&path1_hits, 0);
	atomic_set(&vcpu0_in_isr, 0);
	atomic_set(&vcpu1_migrated, 0);
	atomic_set(&vcpu1_loops, 0);
	atomic_set(&path2_vcpu1_hits, 0);

	/* Path 1 on vCPU 0 */
	atomic_set(&test_phase, 1);
	sys_write64(0ULL, GICD_IROUTER(intid));
	sys_write32(reg_bit, GICD_ISPENDR(reg_idx));

	deadline = k_uptime_get() + 1000;
	while (atomic_get(&path1_hits) == 0 && k_uptime_get() < deadline) {
		k_msleep(1);
	}
	if (atomic_get(&path1_hits) == 0) {
		return 1U;
	}

	/* Path 2 across vCPU 0 -> vCPU 1 */
	atomic_set(&test_phase, 2);
	sys_write64(0ULL, GICD_IROUTER(intid));
	atomic_set(&vcpu1_job_kind, VCPU1_JOB_UIE_MIGRATION);
	k_sem_give(&vcpu1_go);
	sys_write32(reg_bit, GICD_ISPENDR(reg_idx));

	if (k_sem_take(&vcpu1_done, K_MSEC(1500)) != 0) {
		return 2U;
	}
	if (atomic_get(&vcpu1_migrated) == 0) {
		return 4U;
	}
	deadline = k_uptime_get() + 1000;
	while (atomic_get(&path2_vcpu1_hits) == 0 && k_uptime_get() < deadline) {
		k_msleep(1);
	}
	atomic_set(&test_phase, 0);
	sys_write32(reg_bit, GICD_ICPENDR(reg_idx));
	sys_write64(0ULL, GICD_IROUTER(intid));

	mb->guest.path1_hits = (uint32_t)atomic_get(&path1_hits);
	mb->guest.path2_vcpu1_loops = (uint32_t)atomic_get(&vcpu1_loops);
	mb->guest.path2_vcpu1_hits = (uint32_t)atomic_get(&path2_vcpu1_hits);

	if (mb->guest.path2_vcpu1_loops < 4U || mb->guest.path2_vcpu1_hits == 0U) {
		return 3U;
	}
	return 0U;
}

/*
 * The deadline is local to this vCPU. Keep IRQ delivery masked while borrowing
 * CNTV, then restore the kernel compare before letting its timer ISR run.
 */
static uint32_t wait_for_compare(int64_t delta, uint64_t hz)
{
	unsigned int key = arch_irq_lock();
	uint64_t ctl = read_cntv_ctl_el0();
	uint64_t cval = read_cntv_cval_el0();
	uint64_t base = read_cntvct_ordered();
	uint64_t deadline = (delta < 0)
				    ? ((base > (uint64_t)(-delta)) ? (base - (uint64_t)(-delta)) : 0ULL)
				    : (base + (uint64_t)delta);
	uint64_t after;
	uint64_t now;

	write_cntv_ctl_el0(0U);
	write_cntv_cval_el0(deadline);
	write_cntv_ctl_el0(CNTV_CTL_ENABLE_BIT);
	barrier_isync_fence_full();

	/* WFI can return early. The Host also bounds a vCPU stuck in WFI. */
	do {
		__asm__ volatile("dsb sy\n\twfi" ::: "memory");
		barrier_isync_fence_full();
		after = read_cntv_ctl_el0();
		now = read_cntvct_ordered();
	} while ((after & CNTV_CTL_ISTATUS_BIT) == 0U && now < deadline + hz);
	uint64_t compare = read_cntv_cval_el0();

	write_cntv_ctl_el0(0U);
	write_cntv_cval_el0(cval);
	write_cntv_ctl_el0(ctl);
	barrier_isync_fence_full();
	arch_irq_unlock(key);
	if ((after & CNTV_CTL_ISTATUS_BIT) == 0U) {
		return 2U;
	}
	if (compare != deadline || now < deadline) {
		return 4U;
	}
	return (after & (CNTV_CTL_ENABLE_BIT | CNTV_CTL_IMASK_BIT)) == CNTV_CTL_ENABLE_BIT
		       ? 0U : 5U;
}

static uint32_t check_masked_timer_cancel(uint64_t hz)
{
	unsigned int key = arch_irq_lock();
	uint64_t ctl = read_cntv_ctl_el0();
	uint64_t cval = read_cntv_cval_el0();
	uint64_t now = read_cntvct_ordered();
	uint64_t masked = CNTV_CTL_ENABLE_BIT | CNTV_CTL_IMASK_BIT;
	uint64_t st_expired;
	uint64_t st_rearmed;
	uint64_t st_unmasked;

	/* Arm already-expired compare while masked -> ISTATUS must assert. */
	write_cntv_ctl_el0(CNTV_CTL_IMASK_BIT);
	write_cntv_cval_el0(now);
	write_cntv_ctl_el0(masked);
	barrier_isync_fence_full();
	do {
		st_expired = read_cntv_ctl_el0();
	} while ((st_expired & CNTV_CTL_ISTATUS_BIT) == 0U && read_cntvct_ordered() < now + hz);

	/* Reprogram far into the future while masked -> ISTATUS must clear. */
	write_cntv_cval_el0(UINT64_MAX);
	barrier_isync_fence_full();
	st_rearmed = read_cntv_ctl_el0();

	/* Unmask with far-future CVAL -> line stays deasserted. */
	write_cntv_ctl_el0(CNTV_CTL_ENABLE_BIT);
	barrier_isync_fence_full();
	st_unmasked = read_cntv_ctl_el0();

	write_cntv_ctl_el0(0U);
	write_cntv_cval_el0(cval);
	write_cntv_ctl_el0(ctl);
	barrier_isync_fence_full();
	arch_irq_unlock(key);

	if ((st_expired & (masked | CNTV_CTL_ISTATUS_BIT)) != (masked | CNTV_CTL_ISTATUS_BIT)) {
		return 7U;
	}
	if ((st_rearmed & (masked | CNTV_CTL_ISTATUS_BIT)) != masked) {
		return 8U;
	}
	if ((st_unmasked & (masked | CNTV_CTL_ISTATUS_BIT)) != CNTV_CTL_ENABLE_BIT) {
		return 9U;
	}
	return 0U;
}

static uint32_t run_timer_wait(uint32_t seq)
{
	uint64_t hz = read_cntfrq_el0();
	uint32_t status;

	mb->guest.wait_rounds = 0U;
	mb->guest.wait_seq = seq;
	verify_mb_release();
	if (hz < 1000U) {
		return 1U;
	}

	status = check_masked_timer_cancel(hz);
	if (status != 0U) {
		return status;
	}

	for (uint32_t i = 0; i < VERIFY_WAIT_ROUNDS; ++i) {
		uint64_t before = read_cntpct_ordered();
		int64_t delta;

		/* Consume a local event, then retry without explicitly posting one. */
		__asm__ volatile("sevl\n\twfe\n\twfe" ::: "memory");
		if (i == 2U) {
			delta = -100; /* Strictly overdue compare deadline. */
		} else {
			delta = (i % 2U == 0U) ? 0 : (int64_t)(hz / 1000U);
		}
		status = wait_for_compare(delta, hz);
		if (status != 0U) {
			return status;
		}
		k_sleep(K_TICKS(1));
		if (read_cntpct_ordered() <= before) {
			return 3U;
		}
		mb->guest.wait_rounds = i + 1U;
		verify_mb_release();
		if (i == 0U) {
			/* Ensure the Host worker executes between two Guest waits. */
			if (!WAIT_FOR((verify_mb_acquire(), mb->host.work_seq == seq),
				      2000000U, k_msleep(1))) {
				return 6U;
			}
		}
	}
	return 0U;
}

static uint32_t run_fp_context(void)
{
	uint32_t vcpu0_status;
	uint32_t vcpu1_status;

	atomic_set(&vcpu1_fp_result, 0);
	atomic_set(&vcpu1_job_kind, VCPU1_JOB_FP_CONTEXT);
	k_sem_give(&vcpu1_go);

	vcpu0_status = run_fp_context_on_slot(0U, 0xa5a5a5a5a5a5a5a5ULL);
	if (k_sem_take(&vcpu1_done, K_MSEC(2000)) != 0) {
		mb->guest.vcpu1_fp_status = 0xffU;
		return 0x100U;
	}
	vcpu1_status = (uint32_t)atomic_get(&vcpu1_fp_result);
	mb->guest.vcpu1_fp_status = vcpu1_status;
	if (vcpu0_status != 0U) {
		return vcpu0_status;
	}
	if (vcpu1_status != 0U) {
		return 0x1000U | vcpu1_status;
	}
	return 0U;
}

static uint32_t run_wfe_sev_pingpong(void)
{
	uint64_t hz = read_cntfrq_el0();

	mb->guest.wfe_rounds = 0U;
	if (hz < 1000U) {
		return 1U;
	}

	atomic_set(&wfe_token, 0);
	atomic_set(&wfe_abort, 0);
	wfe_deadline = read_cntvct_ordered() + (hz * 2ULL);
	barrier_dmem_fence_full();

	atomic_set(&vcpu1_job_kind, VCPU1_JOB_WFE_SEV);
	k_sem_give(&vcpu1_go);

	for (uint32_t r = 0U; r < VERIFY_WFE_ROUNDS; ++r) {
		atomic_val_t want = (atomic_val_t)(r * 2U + 2U);

		atomic_set(&wfe_token, (atomic_val_t)(r * 2U + 1U));
		__asm__ volatile("dsb ish\n\tsev" ::: "memory");

		__asm__ volatile("sevl\n\twfe" ::: "memory");
		while (atomic_get(&wfe_token) != want && atomic_get(&wfe_abort) == 0) {
			if (read_cntvct_ordered() >= wfe_deadline) {
				atomic_set(&wfe_abort, 1);
				__asm__ volatile("dsb ish\n\tsev" ::: "memory");
				break;
			}
			__asm__ volatile("dmb ish\n\twfe" ::: "memory");
		}
		if (atomic_get(&wfe_abort) != 0) {
			break;
		}
		mb->guest.wfe_rounds++;
	}

	if (k_sem_take(&vcpu1_done, K_MSEC(2000)) != 0) {
		return 2U;
	}
	if (atomic_get(&wfe_abort) != 0 || mb->guest.wfe_rounds != VERIFY_WFE_ROUNDS) {
		return 3U;
	}
	return 0U;
}

static uint32_t run_sysreg_positive(void)
{
	uint64_t pfr0 = read_id_aa64pfr0_el1();
	uint64_t dfr0;
	uint64_t isar0 = read_id_aa64isar0_el1();
	uint64_t isar1 = read_id_aa64isar1_el1();
	uint64_t mmfr0 = read_id_aa64mmfr0_el1();
	uint64_t unimpl_id;
	uint64_t val;

	__asm__ volatile("mrs %0, s3_0_c0_c5_0" : "=r"(dfr0)); /* ID_AA64DFR0_EL1 */
	/* Boundary: rt=31 (XZR) read of trapped ID register must not OOB ctx->regs[]. */
	__asm__ volatile("mrs xzr, id_aa64pfr0_el1" ::: "memory");
	/* Boundary: unimplemented ID register in crm 1..7 reads as zero (RAZ). */
	__asm__ volatile("mrs %0, s3_0_c0_c4_7" : "=r"(unimpl_id));
	if (unimpl_id != 0ULL) {
		mb->guest.detail = (uint32_t)unimpl_id;
		return 10U;
	}

	/* AArch64-only EL0/EL1 (0x11); EL2, EL3 and SVE must be hidden. */
	if ((pfr0 & 0xffULL) != 0x11ULL ||
	    ((pfr0 >> 8) & 0xffULL) != 0ULL ||
	    ((pfr0 >> 32) & 0xfULL) != 0ULL) {
		mb->guest.detail = (uint32_t)pfr0;
		return 1U;
	}
	/* Debug architecture v8 (6), no PMU/trace, 1 reset-only BRP/WRP. */
	if (dfr0 != 6ULL) {
		mb->guest.detail = (uint32_t)dfr0;
		return 2U;
	}
	/* RNDR (bits 63:60) hidden from Guest. */
	if ((isar0 >> 60) != 0ULL) {
		mb->guest.detail = (uint32_t)(isar0 >> 60);
		return 3U;
	}
	/* PAC feature fields hidden because Guest PAC keys are not context-switched. */
	if ((isar1 & (GENMASK64(11, 4) | GENMASK64(31, 24))) != 0ULL) {
		mb->guest.detail = (uint32_t)isar1;
		return 4U;
	}
	if (mmfr0 == 0ULL) {
		return 5U;
	}

	/* Reset-only debug registers must accept reset values cleanly. */
	val = BIT64(12);
	__asm__ volatile("msr s2_0_c0_c2_2, %0" : : "r"(val) : "memory"); /* MDSCR_EL1 */
	__asm__ volatile("mrs %0, s2_0_c0_c2_2" : "=r"(val));
	if (val != BIT64(12)) {
		return 6U;
	}

	val = 0ULL;
	__asm__ volatile("msr s2_0_c1_c0_4, %0" : : "r"(val) : "memory"); /* OSLAR_EL1 */
	__asm__ volatile("mrs %0, s2_0_c1_c1_4" : "=r"(val));             /* OSLSR_EL1 */
	if (val != 0ULL) {
		return 7U;
	}

	__asm__ volatile("msr s2_0_c1_c3_4, %0" : : "r"(val) : "memory"); /* OSDLR_EL1 */
	__asm__ volatile("mrs %0, s2_0_c1_c3_4" : "=r"(val));
	if (val != 0ULL) {
		return 8U;
	}

	__asm__ volatile(
		"msr s2_0_c0_c0_4, %0\n\t" /* DBGBVR0_EL1 */
		"msr s2_0_c0_c0_5, %0\n\t" /* DBGBCR0_EL1 */
		"msr s2_0_c0_c0_6, %0\n\t" /* DBGWVR0_EL1 */
		"msr s2_0_c0_c0_7, %0"     /* DBGWCR0_EL1 */
		:
		: "r"(val)
		: "memory");
	__asm__ volatile("mrs %0, s2_0_c0_c0_5" : "=r"(val));
	if (val != 0ULL) {
		return 9U;
	}

	/* Group-0 SGI registers are RAZ/WI and must neither fault nor affect Host. */
	val = 0x0000000001000001ULL;
	__asm__ volatile("msr s3_0_c12_c11_6, %0" : : "r"(val) : "memory"); /* ICC_ASGI1R_EL1 */
	__asm__ volatile("msr s3_0_c12_c11_7, %0" : : "r"(val) : "memory"); /* ICC_SGI0R_EL1 */
	barrier_isync_fence_full();

	return 0U;
}

static uint32_t run_mmio_decode_positive(void)
{
	uintptr_t prio_addr = GICD_IPRIORITYR(VERIFY_SPI_INTID);
	uintptr_t prio_addr16 = GICD_IPRIORITYR(VERIFY_SPI_INTID & ~1U);
	uintptr_t prio_addr32 = GICD_IPRIORITYR(VERIFY_SPI_INTID & ~3U);
	uint8_t saved_prio = sys_read8(prio_addr);
	uint64_t u8_val = 0ULL;
	uint64_t s8_32 = 0ULL;
	uint64_t s8_64 = 0ULL;
	uint64_t s16_32 = 0ULL;
	uint64_t s16_64 = 0ULL;
	uint64_t s32_64 = 0ULL;
	uint32_t err = 0U;

	/* Write 0x80 (MSB=1) so sign-extension paths are strictly exercised. */
	sys_write8(0x80U, prio_addr);

	__asm__ volatile("ldrb %w0, [%1]" : "=r"(u8_val) : "r"(prio_addr) : "memory");
	__asm__ volatile("ldrsb %w0, [%1]" : "=r"(s8_32) : "r"(prio_addr) : "memory");
	__asm__ volatile("ldrsb %0, [%1]" : "=r"(s8_64) : "r"(prio_addr) : "memory");

	if (u8_val != 0x80ULL) {
		mb->guest.detail = (uint32_t)u8_val;
		err = 1U;
		goto restore;
	}
	if (s8_32 != 0x00000000ffffff80ULL) {
		mb->guest.detail = (uint32_t)s8_32;
		err = 2U;
		goto restore;
	}
	if (s8_64 != 0xffffffffffffff80ULL) {
		mb->guest.detail = (uint32_t)(s8_64 >> 32);
		err = 3U;
		goto restore;
	}

	if ((VERIFY_SPI_INTID & 1U) == 1U) {
		__asm__ volatile("ldrsh %w0, [%1]" : "=r"(s16_32) : "r"(prio_addr16) : "memory");
		__asm__ volatile("ldrsh %0, [%1]" : "=r"(s16_64) : "r"(prio_addr16) : "memory");
		if (s16_32 != 0x00000000ffff8000ULL) {
			mb->guest.detail = (uint32_t)s16_32;
			err = 4U;
			goto restore;
		}
		if (s16_64 != 0xffffffffffff8000ULL) {
			mb->guest.detail = (uint32_t)(s16_64 >> 32);
			err = 5U;
			goto restore;
		}
	}

	if ((VERIFY_SPI_INTID & 3U) == 3U) {
		__asm__ volatile("ldrsw %0, [%1]" : "=r"(s32_64) : "r"(prio_addr32) : "memory");
		if (s32_64 != 0xffffffff80000000ULL) {
			mb->guest.detail = (uint32_t)(s32_64 >> 32);
			err = 6U;
			goto restore;
		}
	}

	/* Boundary: SRT=31 (WZR) load and RAZ/WI store must not OOB ctx->regs[]. */
	__asm__ volatile("ldr wzr, [%0]" : : "r"(GICD_TYPER) : "memory");
	__asm__ volatile("str wzr, [%0]" : : "r"(GICD_STATUSR) : "memory");

restore:
	sys_write8(saved_prio, prio_addr);
	return err;
}

static uint32_t run_psci_bounds(void)
{
	int64_t ret;
	uint64_t hz = read_cntfrq_el0();

	/* Positive: PSCI_VERSION over both HVC #0 and trapped SMC #0 -> 0.2 (2). */
	ret = invoke_hvc0(PSCI_FN_VERSION, 0ULL, 0ULL, 0ULL);
	if (ret != 2) {
		mb->guest.detail = (uint32_t)ret;
		return 1U;
	}
	ret = invoke_smc0(PSCI_FN_VERSION, 0ULL, 0ULL, 0ULL);
	if (ret != 2) {
		mb->guest.detail = (uint32_t)ret;
		return 2U;
	}
	ret = invoke_hvc0(PSCI_FN_MIGRATE_TYPE, 0ULL, 0ULL, 0ULL);
	if (ret != 2) {
		mb->guest.detail = (uint32_t)ret;
		return 3U;
	}

	/* Negative: non-zero HVC immediate -> PSCI_NOT_SUPPORTED (-1). */
	ret = invoke_hvc1(PSCI_FN_VERSION);
	if (ret != -1) {
		mb->guest.detail = (uint32_t)ret;
		return 4U;
	}

	/* Negative: unknown PSCI function ID -> PSCI_NOT_SUPPORTED (-1). */
	ret = invoke_hvc0(PSCI_FN_UNKNOWN, 0ULL, 0ULL, 0ULL);
	if (ret != -1) {
		mb->guest.detail = (uint32_t)ret;
		return 5U;
	}

	/* Negative: boot vCPU CPU_OFF -> PSCI_DENIED (-3). */
	ret = invoke_hvc0(PSCI_FN_CPU_OFF, 0ULL, 0ULL, 0ULL);
	if (ret != -3) {
		mb->guest.detail = (uint32_t)ret;
		return 6U;
	}

	/* Negative: CPU_ON invalid affinity -> PSCI_INVALID_PARAMS (-2). */
	ret = invoke_hvc0(PSCI_FN_CPU_ON64, 0xdeadULL, 0x40000000ULL, 0ULL);
	if (ret != -2) {
		mb->guest.detail = (uint32_t)ret;
		return 7U;
	}

	/* Negative: CPU_ON unaligned entry -> PSCI_INVALID_PARAMS (-2). */
	ret = invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, 0x40000001ULL, 0ULL);
	if (ret != -2) {
		mb->guest.detail = (uint32_t)ret;
		return 8U;
	}

	/* Negative: CPU_ON non-RAM entry GPAs (unmapped / GICD / passthrough) -> -2. */
	ret = invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, UNMAPPED_STAGE2_DABT_GPA, 0ULL);
	if (ret != -2) {
		mb->guest.detail = (uint32_t)ret;
		return 13U;
	}
	ret = invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, GICD_BASE, 0ULL);
	if (ret != -2) {
		mb->guest.detail = (uint32_t)ret;
		return 14U;
	}
	ret = invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, PASSTHROUGH_SPI_GPA, 0ULL);
	if (ret != -2) {
		mb->guest.detail = (uint32_t)ret;
		return 15U;
	}

	/* Negative: CPU_ON already-online vCPU 1 -> PSCI_ALREADY_ON (-4). */
	ret = invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, 0x40000000ULL, 0ULL);
	if (ret != -4) {
		mb->guest.detail = (uint32_t)ret;
		return 9U;
	}

	/* Positive + Negative: AFFINITY_INFO valid vCPUs (ON=0) and invalid level (-2). */
	if (invoke_hvc0(PSCI_FN_AFFINITY64, 0ULL, 0ULL, 0ULL) != 0 ||
	    invoke_hvc0(PSCI_FN_AFFINITY64, 1ULL, 0ULL, 0ULL) != 0) {
		return 10U;
	}
	ret = invoke_hvc0(PSCI_FN_AFFINITY64, 0ULL, 4ULL, 0ULL);
	if (ret != -2) {
		mb->guest.detail = (uint32_t)ret;
		return 11U;
	}

	/* Negative: CPU_SUSPEND non-zero state -> PSCI_INVALID_PARAMS (-2). */
	ret = invoke_hvc0(PSCI_FN_CPU_SUSPEND64, 1ULL, 0ULL, 0ULL);
	if (ret != -2) {
		mb->guest.detail = (uint32_t)ret;
		return 12U;
	}

	/* Positive: CPU_SUSPEND(0) retentive standby woken by virtual timer -> 0. */
	unsigned int key = arch_irq_lock();
	uint64_t ctl = read_cntv_ctl_el0();
	uint64_t cval = read_cntv_cval_el0();
	uint64_t target = read_cntvct_ordered() + (hz / 500U);

	write_cntv_ctl_el0(0U);
	write_cntv_cval_el0(target);
	write_cntv_ctl_el0(CNTV_CTL_ENABLE_BIT);
	barrier_isync_fence_full();
	ret = invoke_hvc0(PSCI_FN_CPU_SUSPEND64, 0ULL, 0ULL, 0ULL);
	write_cntv_ctl_el0(0U);
	write_cntv_cval_el0(cval);
	write_cntv_ctl_el0(ctl);
	barrier_isync_fence_full();
	arch_irq_unlock(key);

	if (ret != 0) {
		mb->guest.detail = (uint32_t)ret;
		return 16U;
	}

	return 0U;
}

static uint32_t run_psci_sec_lifecycle(void)
{
	uintptr_t page_phys = 0U;
	uint64_t entry_gpa;
	uint64_t deadline;
	int64_t ret;

	if (arch_page_phys_get((void *)psci_sec_reentry_trampoline, &page_phys) != 0) {
		return 1U;
	}
	entry_gpa = page_phys |
		    ((uintptr_t)psci_sec_reentry_trampoline & (CONFIG_MMU_PAGE_SIZE - 1U));

	/* Ask secondary vCPU 1 to power itself off via PSCI CPU_OFF. */
	atomic_set(&vcpu1_job_kind, VCPU1_JOB_CPU_OFF);
	k_sem_give(&vcpu1_go);

	deadline = read_cntvct_ordered() + read_cntfrq_el0();
	do {
		ret = invoke_hvc0(PSCI_FN_AFFINITY64, 1ULL, 0ULL, 0ULL);
	} while (ret != 1 && read_cntvct_ordered() < deadline);
	if (ret != 1) {
		mb->guest.detail = (uint32_t)ret;
		return 2U;
	}

	/* While vCPU 1 is OFF, invalid entry GPAs must be rejected without powering it on. */
	if (invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, UNMAPPED_STAGE2_DABT_GPA,
			VERIFY_PSCI_CTX_MAGIC) != -2 ||
	    invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, GICD_BASE,
			VERIFY_PSCI_CTX_MAGIC) != -2 ||
	    invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, PASSTHROUGH_SPI_GPA,
			VERIFY_PSCI_CTX_MAGIC) != -2 ||
	    invoke_hvc0(PSCI_FN_AFFINITY64, 1ULL, 0ULL, 0ULL) != 1) {
		return 3U;
	}

	/*
	 * Boot vCPU 1 onto psci_sec_reentry_trampoline with VERIFY_PSCI_CTX_MAGIC
	 * in x0. The trampoline verifies x0 and issues PSCI SYSTEM_RESET from vCPU 1.
	 */
	ret = invoke_hvc0(PSCI_FN_CPU_ON64, 1ULL, entry_gpa, VERIFY_PSCI_CTX_MAGIC);
	if (ret != 0) {
		mb->guest.detail = (uint32_t)ret;
		return 4U;
	}

	/* Wait quietly for secondary vCPU 1 to trigger SYSTEM_RESET. */
	for (;;) {
		__asm__ volatile("wfi" ::: "memory");
	}
}

static void trigger_stage2_dabt(uint32_t seq)
{
	uint8_t *va = NULL;

	k_mem_map_phys_bare(&va, UNMAPPED_STAGE2_DABT_GPA, CONFIG_MMU_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	publish_fault_attempt(seq);
	(void)*(volatile uint32_t *)va;
}

static void trigger_stage2_iabt(uint32_t seq)
{
	uint8_t *va = NULL;
	void (*fn)(void);

	k_mem_map_phys_bare(&va, UNMAPPED_STAGE2_IABT_GPA, CONFIG_MMU_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_EXEC);
	fn = (void (*)(void))va;
	publish_fault_attempt(seq);
	fn();
}

static void trigger_stage2_dev_iabt(uint32_t seq)
{
	uint8_t *va = NULL;
	void (*fn)(void);

	/*
	 * Map passthrough Device MMIO as Stage-1 Normal RO+EXEC so Stage-1
	 * permits fetch and Stage-2 Device+XN enforces instruction abort.
	 */
	k_mem_map_phys_bare(&va, PASSTHROUGH_SPI_GPA, CONFIG_MMU_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_EXEC);
	fn = (void (*)(void))va;
	publish_fault_attempt(seq);
	fn();
}

int main(void)
{
	uint32_t last_seq = 0U;
	uint32_t fp_nonzero = 0U;
	k_tid_t tid;

	/*
	 * Capture raw FP/SIMD registers before any Guest FP use so post-reset
	 * tests verify clean zeroing across PSCI SYSTEM_RESET / VM reset.
	 */
	verify_fp_capture(fp_boot_snap);
	for (size_t i = 0U; i < FP_WORDS_COUNT; ++i) {
		if (fp_boot_snap[i] != 0ULL) {
			fp_nonzero++;
		}
	}

	k_mem_map_phys_bare(&mb_raw, VERIFY_MAILBOX_GPA, CONFIG_MMU_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	mb = (volatile struct verify_mailbox *)mb_raw;

	/* PIN_ONLY starts main on vCPU 0. Pin the worker before making it runnable. */
	tid = k_thread_create(&vcpu1_thread, vcpu1_stack,
			      K_THREAD_STACK_SIZEOF(vcpu1_stack),
			      vcpu1_worker, NULL, NULL, NULL,
			      K_PRIO_PREEMPT(1), 0, K_FOREVER);
	if (arch_curr_cpu()->id != 0U || k_thread_cpu_pin(tid, 1) != 0) {
		return -EINVAL;
	}
	k_thread_start(tid);

	irq_connect_dynamic(VERIFY_SPI_INTID, 0x80U, verify_spi_isr, NULL, 0U);
	irq_enable(VERIFY_SPI_INTID);

	mb->guest.guest_spi_intid = VERIFY_SPI_INTID;
	mb->guest.guest_el = GET_EL(read_currentel());
	mb->guest.fp_boot_nonzero = fp_nonzero;
	mb->guest.magic = VERIFY_MAILBOX_MAGIC;
	verify_mb_release();
	mb->guest.boot_ready = 1U;
	verify_mb_release();

	for (;;) {
		uint32_t seq;
		uint32_t cmd;

		seq = mb->host.cmd_seq;
		verify_mb_acquire();
		if (seq == last_seq) {
			k_msleep(1);
			continue;
		}
		cmd = mb->host.cmd;
		last_seq = seq;

		switch (cmd) {
		case VERIFY_CMD_SET_SPI_PRIO_ZERO:
			sys_write8(0x00U, GICD_IPRIORITYR(VERIFY_SPI_INTID));
			mb->guest.guest_spi_prio = sys_read8(GICD_IPRIORITYR(VERIFY_SPI_INTID));
			publish_ack(seq, 0U);
			break;
		case VERIFY_CMD_UIE_MIGRATION:
			publish_ack(seq, run_uie_migration_test());
			break;
		case VERIFY_CMD_MARK_DIRTY:
			mb->guest.dirty = VERIFY_DIRTY_SENTINEL;
			verify_fp_dirty_all(0xdeadbeefcafebabeULL);
			publish_ack(seq, 0U);
			break;
		case VERIFY_CMD_TIMER_WAIT:
			publish_ack(seq, run_timer_wait(seq));
			break;
		case VERIFY_CMD_FP_CONTEXT:
			publish_ack(seq, run_fp_context());
			break;
		case VERIFY_CMD_WFE_SEV_PINGPONG:
			publish_ack(seq, run_wfe_sev_pingpong());
			break;
		case VERIFY_CMD_SYSREG_POSITIVE:
			publish_ack(seq, run_sysreg_positive());
			break;
		case VERIFY_CMD_READ_CNTP:
			/* Only the bootstrap disarm is allowed. This read must fault. */
			mb->guest.cntp_attempt_seq = seq;
			publish_fault_attempt(seq);
			(void)read_cntp_cval_el0();
			publish_ack(seq, 1U);
			break;
		case VERIFY_CMD_WRITE_CNTP_MAX:
			/* Bootstrap disarm was already consumed during EL1 reset; repeat must fault. */
			publish_fault_attempt(seq);
			write_cntp_cval_el0(UINT64_MAX);
			publish_ack(seq, 1U);
			break;
		case VERIFY_CMD_CNTP_XZR_FAULT:
			publish_fault_attempt(seq);
			__asm__ volatile("msr cntp_cval_el0, xzr" ::: "memory");
			publish_ack(seq, 1U);
			break;
		case VERIFY_CMD_DEBUG_ENABLE_FAULT: {
			uint64_t enable_bp = 1ULL;

			publish_fault_attempt(seq);
			__asm__ volatile("msr s2_0_c0_c0_5, %0" : : "r"(enable_bp) : "memory");
			publish_ack(seq, 1U);
			break;
		}
		case VERIFY_CMD_PMU_READ_FAULT: {
			uint64_t pmcr;

			publish_fault_attempt(seq);
			__asm__ volatile("mrs %0, s3_3_c9_c12_0" : "=r"(pmcr));
			mb->guest.detail = (uint32_t)pmcr;
			publish_ack(seq, 1U);
			break;
		}
		case VERIFY_CMD_ACTLR_FAULT: {
			uint64_t actlr;

			publish_fault_attempt(seq);
			__asm__ volatile("mrs %0, actlr_el1" : "=r"(actlr));
			mb->guest.detail = (uint32_t)actlr;
			publish_ack(seq, 1U);
			break;
		}
		case VERIFY_CMD_DC_CISW_FAULT:
			publish_fault_attempt(seq);
			__asm__ volatile("dc cisw, xzr" ::: "memory");
			publish_ack(seq, 1U);
			break;
		case VERIFY_CMD_MMIO_DECODE_POS:
			publish_ack(seq, run_mmio_decode_positive());
			break;
		case VERIFY_CMD_MMIO_ISV0_FAULT: {
			uintptr_t addr = GICD_TYPER;
			uint32_t tmp;

			/* Post-indexed load produces ESR.ISV=0 -> fail-closed VM fault. */
			publish_fault_attempt(seq);
			__asm__ volatile("ldr %w0, [%1], #4"
					 : "=r"(tmp), "+r"(addr)
					 :
					 : "memory");
			mb->guest.detail = tmp;
			publish_ack(seq, 1U);
			break;
		}
		case VERIFY_CMD_MMIO_BAD_WIDTH_FAULT: {
			uint32_t tmp;

			/* 8-bit load on 32-bit-only GICD_CTLR -> -ENOTSUP -> VM fault. */
			publish_fault_attempt(seq);
			__asm__ volatile("ldrb %w0, [%1]"
					 : "=r"(tmp)
					 : "r"(GICD_CTLR)
					 : "memory");
			mb->guest.detail = tmp;
			publish_ack(seq, 1U);
			break;
		}
		case VERIFY_CMD_PSCI_BOUNDS:
			publish_ack(seq, run_psci_bounds());
			break;
		case VERIFY_CMD_PSCI_SEC_LIFECYCLE:
			publish_ack(seq, run_psci_sec_lifecycle());
			break;
		case VERIFY_CMD_STAGE2_DABT:
			trigger_stage2_dabt(seq);
			publish_ack(seq, 1U);
			break;
		case VERIFY_CMD_STAGE2_IABT:
			trigger_stage2_iabt(seq);
			publish_ack(seq, 1U);
			break;
		case VERIFY_CMD_STAGE2_DEV_IABT:
			trigger_stage2_dev_iabt(seq);
			publish_ack(seq, 1U);
			break;
		case VERIFY_CMD_SYSTEM_RESET:
			publish_ack(seq, 0U);
			sys_reboot(SYS_REBOOT_COLD);
			break;
		case VERIFY_CMD_SYSTEM_OFF:
			publish_ack(seq, 0U);
			sys_poweroff();
			break;
		default:
			publish_ack(seq, 0xffU);
			break;
		}
	}
	return 0;
}
