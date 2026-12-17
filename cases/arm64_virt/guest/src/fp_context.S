/* SPDX-License-Identifier: Apache-2.0 */

#include <zephyr/toolchain.h>
#include <zephyr/linker/sections.h>

	.arch armv8-a+simd
_ASM_FILE_PROLOGUE

/*
 * void verify_fp_capture(uint64_t *out_66)
 *
 * Captures raw q0..q31, FPCR and FPSR without modifying them (used at Guest
 * boot before any Guest FP writes to confirm clean zeroing across resets).
 */
GTEXT(verify_fp_capture)
SECTION_FUNC(TEXT, verify_fp_capture)
	stp	q0, q1, [x0, #0]
	stp	q2, q3, [x0, #32]
	stp	q4, q5, [x0, #64]
	stp	q6, q7, [x0, #96]
	stp	q8, q9, [x0, #128]
	stp	q10, q11, [x0, #160]
	stp	q12, q13, [x0, #192]
	stp	q14, q15, [x0, #224]
	stp	q16, q17, [x0, #256]
	stp	q18, q19, [x0, #288]
	stp	q20, q21, [x0, #320]
	stp	q22, q23, [x0, #352]
	stp	q24, q25, [x0, #384]
	stp	q26, q27, [x0, #416]
	stp	q28, q29, [x0, #448]
	stp	q30, q31, [x0, #480]
	mrs	x1, fpcr
	mrs	x2, fpsr
	str	x1, [x0, #512]
	str	x2, [x0, #520]
	ret

/*
 * void verify_fp_dirty_all(uint64_t pattern)
 *
 * Dirties all 32 vector registers plus FPCR/FPSR before a PSCI SYSTEM_RESET
 * so the subsequent boot proves no stale FP/SIMD state leaks across reset.
 */
GTEXT(verify_fp_dirty_all)
SECTION_FUNC(TEXT, verify_fp_dirty_all)
	dup	v0.2d, x0
	dup	v1.2d, x0
	dup	v2.2d, x0
	dup	v3.2d, x0
	dup	v4.2d, x0
	dup	v5.2d, x0
	dup	v6.2d, x0
	dup	v7.2d, x0
	dup	v8.2d, x0
	dup	v9.2d, x0
	dup	v10.2d, x0
	dup	v11.2d, x0
	dup	v12.2d, x0
	dup	v13.2d, x0
	dup	v14.2d, x0
	dup	v15.2d, x0
	dup	v16.2d, x0
	dup	v17.2d, x0
	dup	v18.2d, x0
	dup	v19.2d, x0
	dup	v20.2d, x0
	dup	v21.2d, x0
	dup	v22.2d, x0
	dup	v23.2d, x0
	dup	v24.2d, x0
	dup	v25.2d, x0
	dup	v26.2d, x0
	dup	v27.2d, x0
	dup	v28.2d, x0
	dup	v29.2d, x0
	dup	v30.2d, x0
	dup	v31.2d, x0
	mov	x1, #(1 << 22)
	msr	fpcr, x1
	mov	x2, #0x1f
	msr	fpsr, x2
	ret

/*
 * Bare-metal entry trampoline for secondary vCPU 1 PSCI CPU_ON verification.
 * Runs at EL1 with MMU off: verifies x0 == VERIFY_PSCI_CTX_MAGIC and issues
 * PSCI SYSTEM_RESET (0x84000009) from the secondary vCPU.
 */
GTEXT(psci_sec_reentry_trampoline)
SECTION_FUNC(TEXT, psci_sec_reentry_trampoline)
	movz	x1, #0xdef0
	movk	x1, #0x9abc, lsl #16
	movk	x1, #0x5678, lsl #32
	movk	x1, #0x1234, lsl #48
	cmp	x0, x1
	b.ne	1f
	movz	x0, #0x0009
	movk	x0, #0x8400, lsl #16
	mov	x1, xzr
	mov	x2, xzr
	mov	x3, xzr
	hvc	#0
1:
	wfi
	b	1b

/*
 * x0 = GICD_CTLR (emulated MMIO address)
 * x1 = input  (66 x uint64_t: q0..q31 [0..511], fpcr [512], fpsr [520])
 * x2 = output (66 x uint64_t: q0..q31 [0..511], fpcr [512], fpsr [520])
 *
 * Preserves AAPCS callee-saved x19-x21 and q8-q15 (d8-d15), exercises all 32
 * 128-bit vector registers plus FPCR/FPSR across two emulated GICD MMIO exits
 * and one PSCI_VERSION HVC exit so lazy FP save/restore and intervening
 * non-FP entries are verified end-to-end.
 */
GTEXT(verify_fp_context)
SECTION_FUNC(TEXT, verify_fp_context)
	sub	sp, sp, #176
	stp	q8, q9, [sp, #0]
	stp	q10, q11, [sp, #32]
	stp	q12, q13, [sp, #64]
	stp	q14, q15, [sp, #96]
	mrs	x3, fpcr
	mrs	x4, fpsr
	stp	x3, x4, [sp, #128]
	stp	x19, x20, [sp, #144]
	str	x21, [sp, #160]

	mov	x21, x0
	mov	x19, x1
	mov	x20, x2

	ldp	q0, q1, [x19, #0]
	ldp	q2, q3, [x19, #32]
	ldp	q4, q5, [x19, #64]
	ldp	q6, q7, [x19, #96]
	ldp	q8, q9, [x19, #128]
	ldp	q10, q11, [x19, #160]
	ldp	q12, q13, [x19, #192]
	ldp	q14, q15, [x19, #224]
	ldp	q16, q17, [x19, #256]
	ldp	q18, q19, [x19, #288]
	ldp	q20, q21, [x19, #320]
	ldp	q22, q23, [x19, #352]
	ldp	q24, q25, [x19, #384]
	ldp	q26, q27, [x19, #416]
	ldp	q28, q29, [x19, #448]
	ldp	q30, q31, [x19, #480]
	ldr	x5, [x19, #512]
	ldr	x6, [x19, #520]
	msr	fpcr, x5
	msr	fpsr, x6

	/*
	 * 1st MMIO exit saves Guest FP lazily; 2nd MMIO exit and PSCI HVC
	 * exercise intervening Guest entries with no FP use before reloading.
	 */
	ldr	w7, [x21]
	ldr	w7, [x21]
	movz	x0, #0x0000
	movk	x0, #0x8400, lsl #16
	mov	x1, xzr
	mov	x2, xzr
	mov	x3, xzr
	hvc	#0

	stp	q0, q1, [x20, #0]
	stp	q2, q3, [x20, #32]
	stp	q4, q5, [x20, #64]
	stp	q6, q7, [x20, #96]
	stp	q8, q9, [x20, #128]
	stp	q10, q11, [x20, #160]
	stp	q12, q13, [x20, #192]
	stp	q14, q15, [x20, #224]
	stp	q16, q17, [x20, #256]
	stp	q18, q19, [x20, #288]
	stp	q20, q21, [x20, #320]
	stp	q22, q23, [x20, #352]
	stp	q24, q25, [x20, #384]
	stp	q26, q27, [x20, #416]
	stp	q28, q29, [x20, #448]
	stp	q30, q31, [x20, #480]
	mrs	x5, fpcr
	mrs	x6, fpsr
	str	x5, [x20, #512]
	str	x6, [x20, #520]

	ldp	x3, x4, [sp, #128]
	msr	fpcr, x3
	msr	fpsr, x4
	ldp	q8, q9, [sp, #0]
	ldp	q10, q11, [sp, #32]
	ldp	q12, q13, [sp, #64]
	ldp	q14, q15, [sp, #96]
	ldp	x19, x20, [sp, #144]
	ldr	x21, [sp, #160]
	add	sp, sp, #176
	ret
