/*
 * SPDX-License-Identifier: Apache-2.0
 */

#ifndef ZVISOR_VERIFY_MAILBOX_H_
#define ZVISOR_VERIFY_MAILBOX_H_

#include <stdint.h>

#define VERIFY_MAILBOX_GPA    0x50000000ULL
#define VERIFY_MAILBOX_MAGIC  0x5A564953U
#define VERIFY_DIRTY_SENTINEL 0x12345678U

enum verify_cmd {
	VERIFY_CMD_NONE = 0U,
	VERIFY_CMD_SET_SPI_PRIO_ZERO = 1U,
	VERIFY_CMD_UIE_MIGRATION = 2U,
	VERIFY_CMD_MARK_DIRTY = 3U,
	VERIFY_CMD_SYSTEM_RESET = 4U,
	VERIFY_CMD_SYSTEM_OFF = 5U,
};

struct verify_mailbox {
	uint32_t magic;
	uint32_t boot_ready;
	uint32_t cmd_seq;
	uint32_t cmd;
	uint32_t ack_seq;
	uint32_t status;
	uint32_t dirty;
	uint32_t guest_spi_intid;
	uint32_t guest_spi_prio;
	uint32_t path1_hits;
	uint32_t path2_vcpu1_loops;
	uint32_t path2_vcpu1_hits;
};

#endif /* ZVISOR_VERIFY_MAILBOX_H_ */
