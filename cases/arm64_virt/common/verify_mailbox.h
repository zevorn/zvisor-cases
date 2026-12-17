/*
 * SPDX-License-Identifier: Apache-2.0
 */

#ifndef ZVISOR_VERIFY_MAILBOX_H_
#define ZVISOR_VERIFY_MAILBOX_H_

#include <stdint.h>

#define VERIFY_MAILBOX_GPA    0x50000000ULL
#define VERIFY_MAILBOX_MAGIC  0x5A564953U
#define VERIFY_DIRTY_SENTINEL 0x12345678U
#define VERIFY_PSCI_CTX_MAGIC 0x123456789ABCDEF0ULL

#define VERIFY_WAIT_ROUNDS    8U
#define VERIFY_WFE_ROUNDS     16U

enum verify_cmd {
	VERIFY_CMD_NONE = 0U,
	VERIFY_CMD_SET_SPI_PRIO_ZERO = 1U,
	VERIFY_CMD_UIE_MIGRATION = 2U,
	VERIFY_CMD_MARK_DIRTY = 3U,
	VERIFY_CMD_SYSTEM_RESET = 4U,
	VERIFY_CMD_SYSTEM_OFF = 5U,
	VERIFY_CMD_TIMER_WAIT = 6U,
	VERIFY_CMD_FP_CONTEXT = 7U,
	VERIFY_CMD_READ_CNTP = 8U,
	VERIFY_CMD_WFE_SEV_PINGPONG = 9U,
	VERIFY_CMD_SYSREG_POSITIVE = 10U,
	VERIFY_CMD_WRITE_CNTP_MAX = 11U,
	VERIFY_CMD_DEBUG_ENABLE_FAULT = 12U,
	VERIFY_CMD_PMU_READ_FAULT = 13U,
	VERIFY_CMD_PSCI_BOUNDS = 14U,
	VERIFY_CMD_STAGE2_DABT = 15U,
	VERIFY_CMD_STAGE2_IABT = 16U,
	VERIFY_CMD_STAGE2_DEV_IABT = 17U,
	VERIFY_CMD_ACTLR_FAULT = 18U,
	VERIFY_CMD_DC_CISW_FAULT = 19U,
	VERIFY_CMD_CNTP_XZR_FAULT = 20U,
	VERIFY_CMD_MMIO_DECODE_POS = 21U,
	VERIFY_CMD_MMIO_ISV0_FAULT = 22U,
	VERIFY_CMD_MMIO_BAD_WIDTH_FAULT = 23U,
	VERIFY_CMD_PSCI_SEC_LIFECYCLE = 24U,
};

/*
 * Host-written and Guest-written fields live on separate 64-byte cache lines
 * inside Inner-Shareable Write-Back shared RAM, synchronized via explicit
 * dmb ishst / dmb ishld barriers (never broadcast DC IVAC).
 */
struct verify_mailbox_host {
	uint32_t cmd;
	uint32_t cmd_seq;
	uint32_t work_seq;
} __aligned(64);

struct verify_mailbox_guest {
	uint32_t magic;
	uint32_t boot_ready;
	uint32_t ack_seq;
	uint32_t status;
	uint32_t dirty;
	uint32_t guest_spi_intid;
	uint32_t guest_spi_prio;
	uint32_t path1_hits;
	uint32_t path2_vcpu1_loops;
	uint32_t path2_vcpu1_hits;
	uint32_t guest_el;
	uint32_t wait_seq;
	uint32_t wait_rounds;
	uint32_t cntp_attempt_seq;
	uint32_t fault_attempt_seq;
	uint32_t wfe_rounds;
	uint32_t vcpu1_fp_status;
	uint32_t fp_boot_nonzero;
	uint32_t detail;
} __aligned(64);

struct verify_mailbox {
	struct verify_mailbox_host host;
	struct verify_mailbox_guest guest;
};

static inline void verify_mb_release(void)
{
	__asm__ volatile("dmb ishst" ::: "memory");
}

static inline void verify_mb_acquire(void)
{
	__asm__ volatile("dmb ishld" ::: "memory");
}

#endif /* ZVISOR_VERIFY_MAILBOX_H_ */
