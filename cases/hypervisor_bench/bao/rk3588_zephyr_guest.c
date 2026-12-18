/**
 * SPDX-License-Identifier: Apache-2.0
 * Copyright (c) Bao Project and Contributors. All rights reserved.
 */

#include <config.h>

#ifndef BAO_GUEST_CPUS
#define BAO_GUEST_CPUS 1
#endif

#ifndef BAO_GUEST_AFFINITY
#define BAO_GUEST_AFFINITY 0x2
#endif

VM_IMAGE(zephyr_image, XSTR(BAO_GUEST_BIN))

struct config config = {
    CONFIG_HEADER

    .vmlist_size = 1,
    .vmlist = (struct vm_config[]) {
        {
            .image = VM_IMAGE_BUILTIN(zephyr_image, 0x40000000),
            .entry = 0x40000000,
            .cpu_affinity = BAO_GUEST_AFFINITY,

            .platform = {
                .cpu_num = BAO_GUEST_CPUS,

                .region_num = 1,
                .regions = (struct vm_mem_region[]) {
                    {
                        .base = 0x40000000,
                        .size = 0x02000000,
                    },
                },

                .dev_num = 2,
                .devs = (struct vm_dev_region[]) {
                    {
                        /* RK3588 UART2 passthrough mapped to zvisor_vm UART0 IPA 0x09000000 */
                        .pa = 0xfeb50000,
                        .va = 0x09000000,
                        .size = 0x1000,
                        .interrupt_num = 1,
                        .interrupts = (irqid_t[]) { 365 },
                    },
                    {
                        /* Armv8 Virtual Timer PPI 11 (INTID 27) */
                        .interrupt_num = 1,
                        .interrupts = (irqid_t[]) { 27 },
                    },
                },

                .arch = {
                    .gic = {
                        .gicd_addr = 0x08000000,
                        .gicr_addr = 0x080a0000,
                    },
                },
            },
        },
    },
};
