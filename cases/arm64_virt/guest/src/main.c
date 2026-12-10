/*
 * SPDX-License-Identifier: Apache-2.0
 */

#include <zephyr/cache.h>
#include <zephyr/devicetree.h>
#include <zephyr/irq.h>
#include <zephyr/kernel.h>
#include <zephyr/kernel/internal/mm.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/poweroff.h>
#include <zephyr/sys/reboot.h>
#include <zephyr/sys/sys_io.h>
#include <zephyr/sys/util.h>

#include "verify_mailbox.h"

#define GICD_BASE       DT_REG_ADDR_BY_IDX(DT_NODELABEL(gic), 0)
#define GICD_CTLR       (GICD_BASE + 0x0000U)
#define GICD_ISPENDR(n) (GICD_BASE + 0x0200U + ((n) * 4U))
#define GICD_ICPENDR(n) (GICD_BASE + 0x0280U + ((n) * 4U))
#define GICD_IPRIORITYR(irq) (GICD_BASE + 0x0400U + (irq))
#define GICD_IROUTER(irq)    (GICD_BASE + 0x6000U + ((irq) * 8U))

#define VERIFY_SPI_INTID DT_IRQN(DT_NODELABEL(verify_spi))

static volatile struct verify_mailbox *mb;
static uint8_t *mb_raw;
static atomic_t test_phase;
static atomic_t path1_hits;
static atomic_t vcpu0_in_isr;
static atomic_t vcpu1_migrated;
static atomic_t vcpu1_loops;
static atomic_t path2_vcpu1_hits;

static K_THREAD_STACK_DEFINE(vcpu1_stack, 2048);
static struct k_thread vcpu1_thread;
static K_SEM_DEFINE(vcpu1_go, 0, 1);
static K_SEM_DEFINE(vcpu1_done, 0, 1);

static void mb_flush(void)
{
	(void)sys_cache_data_flush_range(
		mb_raw, ROUND_UP(sizeof(*mb), CONFIG_DCACHE_LINE_SIZE));
}

static void mb_invd(void)
{
	(void)sys_cache_data_invd_range(
		mb_raw, ROUND_UP(sizeof(*mb), CONFIG_DCACHE_LINE_SIZE));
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
			atomic_set(&vcpu0_in_isr, 1);
			for (uint32_t spin = 0U; spin < 5000000U; spin++) {
				if (atomic_get(&vcpu1_migrated) != 0) {
					break;
				}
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

		for (uint32_t spin = 0U; spin < 5000000U; spin++) {
			if (atomic_get(&vcpu0_in_isr) != 0) {
				break;
			}
			k_busy_wait(1);
		}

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
	k_sem_give(&vcpu1_go);
	sys_write32(reg_bit, GICD_ISPENDR(reg_idx));

	if (k_sem_take(&vcpu1_done, K_MSEC(1500)) != 0) {
		return 2U;
	}
	deadline = k_uptime_get() + 1000;
	while (atomic_get(&path2_vcpu1_hits) == 0 && k_uptime_get() < deadline) {
		k_msleep(1);
	}
	atomic_set(&test_phase, 0);
	sys_write32(reg_bit, GICD_ICPENDR(reg_idx));
	sys_write64(0ULL, GICD_IROUTER(intid));

	mb->path1_hits = (uint32_t)atomic_get(&path1_hits);
	mb->path2_vcpu1_loops = (uint32_t)atomic_get(&vcpu1_loops);
	mb->path2_vcpu1_hits = (uint32_t)atomic_get(&path2_vcpu1_hits);

	if (mb->path2_vcpu1_loops < 4U || mb->path2_vcpu1_hits == 0U) {
		return 3U;
	}
	return 0U;
}

int main(void)
{
	uint32_t last_seq = 0U;
	k_tid_t tid;

	k_mem_map_phys_bare(&mb_raw, VERIFY_MAILBOX_GPA, CONFIG_MMU_PAGE_SIZE,
			    K_MEM_CACHE_WB | K_MEM_PERM_RW);
	mb = (volatile struct verify_mailbox *)mb_raw;

	/* Pin main loop to CPU 0 and worker thread to CPU 1. */
	(void)k_thread_cpu_pin(k_current_get(), 0);
	tid = k_thread_create(&vcpu1_thread, vcpu1_stack,
			      K_THREAD_STACK_SIZEOF(vcpu1_stack),
			      vcpu1_worker, NULL, NULL, NULL,
			      K_PRIO_PREEMPT(1), 0, K_FOREVER);
	(void)k_thread_cpu_pin(tid, 1);
	k_thread_start(tid);

	irq_connect_dynamic(VERIFY_SPI_INTID, 0x80U, verify_spi_isr, NULL, 0U);
	irq_enable(VERIFY_SPI_INTID);

	mb->guest_spi_intid = VERIFY_SPI_INTID;
	mb->magic = VERIFY_MAILBOX_MAGIC;
	mb->boot_ready = 1U;
	mb_flush();

	for (;;) {
		uint32_t seq;
		uint32_t cmd;

		mb_invd();
		seq = mb->cmd_seq;
		if (seq == last_seq) {
			k_msleep(1);
			continue;
		}
		cmd = mb->cmd;
		last_seq = seq;

		switch (cmd) {
		case VERIFY_CMD_SET_SPI_PRIO_ZERO:
			sys_write8(0x00U, GICD_IPRIORITYR(VERIFY_SPI_INTID));
			mb->guest_spi_prio = sys_read8(GICD_IPRIORITYR(VERIFY_SPI_INTID));
			mb->status = 0U;
			mb->ack_seq = seq;
			mb_flush();
			break;
		case VERIFY_CMD_UIE_MIGRATION:
			mb->status = run_uie_migration_test();
			mb->ack_seq = seq;
			mb_flush();
			break;
		case VERIFY_CMD_MARK_DIRTY:
			mb->dirty = VERIFY_DIRTY_SENTINEL;
			mb->status = 0U;
			mb->ack_seq = seq;
			mb_flush();
			break;
		case VERIFY_CMD_SYSTEM_RESET:
			mb->status = 0U;
			mb->ack_seq = seq;
			mb_flush();
			sys_reboot(SYS_REBOOT_COLD);
			break;
		case VERIFY_CMD_SYSTEM_OFF:
			mb->status = 0U;
			mb->ack_seq = seq;
			mb_flush();
			sys_poweroff();
			break;
		default:
			mb->status = 0xffU;
			mb->ack_seq = seq;
			mb_flush();
			break;
		}
	}
	return 0;
}
