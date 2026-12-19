/* SPDX-License-Identifier: Apache-2.0 */

#include <zephyr/toolchain.h>
#include <zephyr/linker/sections.h>

	.arch armv8-a+simd
_ASM_FILE_PROLOGUE

/*
 * void el2_fp_hold_during_irq(volatile uint32_t *done_flag,
 *                             const uint64_t *in_66,
 *                             uint64_t *out_66,
 *                             uint64_t deadline_cntpct)
 *
 * Loads all 32 128-bit vector registers q0..q31 plus FPCR and FPSR, spins in
 * pure assembly with zero C calls until *done_flag becomes non-zero (set by an
 * asynchronous EL2 hardware timer IRQ) or CNTPCT_EL0 reaches deadline_cntpct,
 * then captures q0..q31, FPCR and FPSR into out_66.
 */
GTEXT(el2_fp_hold_during_irq)
SECTION_FUNC(TEXT, el2_fp_hold_during_irq)
	sub	sp, sp, #176
	stp	q8, q9, [sp, #0]
	stp	q10, q11, [sp, #32]
	stp	q12, q13, [sp, #64]
	stp	q14, q15, [sp, #96]
	mrs	x4, fpcr
	mrs	x5, fpsr
	stp	x4, x5, [sp, #128]
	stp	x19, x20, [sp, #144]
	stp	x21, x22, [sp, #160]

	mov	x19, x0
	mov	x20, x1
	mov	x21, x2
	mov	x22, x3

	ldp	q0, q1, [x20, #0]
	ldp	q2, q3, [x20, #32]
	ldp	q4, q5, [x20, #64]
	ldp	q6, q7, [x20, #96]
	ldp	q8, q9, [x20, #128]
	ldp	q10, q11, [x20, #160]
	ldp	q12, q13, [x20, #192]
	ldp	q14, q15, [x20, #224]
	ldp	q16, q17, [x20, #256]
	ldp	q18, q19, [x20, #288]
	ldp	q20, q21, [x20, #320]
	ldp	q22, q23, [x20, #352]
	ldp	q24, q25, [x20, #384]
	ldp	q26, q27, [x20, #416]
	ldp	q28, q29, [x20, #448]
	ldp	q30, q31, [x20, #480]
	ldr	x4, [x20, #512]
	ldr	x5, [x20, #520]
	msr	fpcr, x4
	msr	fpsr, x5

1:
	ldar	w6, [x19]
	cbnz	w6, 2f
	isb
	mrs	x7, cntpct_el0
	cmp	x7, x22
	b.lo	1b
2:

	stp	q0, q1, [x21, #0]
	stp	q2, q3, [x21, #32]
	stp	q4, q5, [x21, #64]
	stp	q6, q7, [x21, #96]
	stp	q8, q9, [x21, #128]
	stp	q10, q11, [x21, #160]
	stp	q12, q13, [x21, #192]
	stp	q14, q15, [x21, #224]
	stp	q16, q17, [x21, #256]
	stp	q18, q19, [x21, #288]
	stp	q20, q21, [x21, #320]
	stp	q22, q23, [x21, #352]
	stp	q24, q25, [x21, #384]
	stp	q26, q27, [x21, #416]
	stp	q28, q29, [x21, #448]
	stp	q30, q31, [x21, #480]
	mrs	x4, fpcr
	mrs	x5, fpsr
	str	x4, [x21, #512]
	str	x5, [x21, #520]

	ldp	x4, x5, [sp, #128]
	msr	fpcr, x4
	msr	fpsr, x5
	ldp	q8, q9, [sp, #0]
	ldp	q10, q11, [sp, #32]
	ldp	q12, q13, [sp, #64]
	ldp	q14, q15, [sp, #96]
	ldp	x19, x20, [sp, #144]
	ldp	x21, x22, [sp, #160]
	add	sp, sp, #176
	ret

/*
 * void el2_fp_isr_clobber_all(uint64_t pattern)
 *
 * Overwrites caller-saved SIMD/FP registers q0..q7, q16..q31 and FPSR, and
 * physically dirties q8..q15 (preserving AAPCS callee-saved d8..d15 for the
 * C ISR caller) so broken EL2 lazy FPU trap handling is guaranteed to fail.
 */
GTEXT(el2_fp_isr_clobber_all)
SECTION_FUNC(TEXT, el2_fp_isr_clobber_all)
	sub	sp, sp, #128
	stp	q8, q9, [sp, #0]
	stp	q10, q11, [sp, #32]
	stp	q12, q13, [sp, #64]
	stp	q14, q15, [sp, #96]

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
	mov	x1, #0x1f
	msr	fpsr, x1

	ldp	q8, q9, [sp, #0]
	ldp	q10, q11, [sp, #32]
	ldp	q12, q13, [sp, #64]
	ldp	q14, q15, [sp, #96]
	add	sp, sp, #128
	ret

/*
 * void el2_fp_touch_v0(void)
 *
 * Touches a single caller-saved FP register to trigger EL2 lazy FPU trapping
 * and cross-CPU FPU flush IPI ownership acquisition without disturbing d8..d15.
 */
GTEXT(el2_fp_touch_v0)
SECTION_FUNC(TEXT, el2_fp_touch_v0)
	fmov	d0, xzr
	ret

/*
 * void el2_fp_hold_d8_d15_across_call(void (*fn)(void *),
 *                                     void *arg,
 *                                     const uint64_t *in_8,
 *                                     uint64_t *out_8)
 *
 * Loads AAPCS callee-saved d8..d15 from in_8, invokes fn(arg), then stores
 * d8..d15 into out_8 while preserving the caller's d8..d15.
 */
GTEXT(el2_fp_hold_d8_d15_across_call)
SECTION_FUNC(TEXT, el2_fp_hold_d8_d15_across_call)
	sub	sp, sp, #112
	stp	x29, x30, [sp, #0]
	mov	x29, sp
	stp	x19, x20, [sp, #16]
	stp	x21, x22, [sp, #32]
	stp	d8, d9, [sp, #48]
	stp	d10, d11, [sp, #64]
	stp	d12, d13, [sp, #80]
	stp	d14, d15, [sp, #96]

	mov	x19, x0
	mov	x20, x1
	mov	x21, x2
	mov	x22, x3

	ldp	d8, d9, [x21, #0]
	ldp	d10, d11, [x21, #16]
	ldp	d12, d13, [x21, #32]
	ldp	d14, d15, [x21, #48]

	mov	x0, x20
	blr	x19

	stp	d8, d9, [x22, #0]
	stp	d10, d11, [x22, #16]
	stp	d12, d13, [x22, #32]
	stp	d14, d15, [x22, #48]

	ldp	d8, d9, [sp, #48]
	ldp	d10, d11, [sp, #64]
	ldp	d12, d13, [sp, #80]
	ldp	d14, d15, [sp, #96]
	ldp	x19, x20, [sp, #16]
	ldp	x21, x22, [sp, #32]
	ldp	x29, x30, [sp, #0]
	add	sp, sp, #112
	ret
