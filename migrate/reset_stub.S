/* Ceiling 3/4 -> Tasmota migration: reset stub, flash 0x71000 (XIP 0x10071000).
 *
 * After the stock FOTA bootloader has copied all segments it writes "TMD" at 0x339000
 * and jumps to 0x10071001 with SP = 0x20040000 (Ceiling 3 loader: 0x200012a6..0x20001356). The old
 * application there is gone, so this stub only resets the chip; the boot ROM then starts
 * the new loader at 0x0, which jumps to Tasmota at 0x10079001.
 *
 * Same register sequence as the stock hal_wdt_software_reset (Ceiling 3: 0x10072141):
 *   0x830081c0 bit 9 clear  -> PMU reset (stock 0x10072041)
 *   otherwise               -> WDT software reset (0x83080044 = 0x1209) in reset mode,
 *                              then fall back to the PMU reset if still alive
 * Last fallback: SCB AIRCR SYSRESETREQ, then spin (power cycle needed).
 */
    .syntax unified
    .cpu cortex-m4
    .thumb
    .section .text.entry, "ax"
    .global _start
    .thumb_func
_start:
    cpsid   i
    ldr     r4, =0x830081c0
    ldr     r4, [r4]
    tst     r4, #(1 << 9)
    beq     pmu_reset

    /* hal_wdt_init(0, 0, 0, 1), reset branch: key 0x22, irq off, bits 1/2 cleared */
    ldr     r0, =0x83080030
    ldr     r1, [r0]
    bic     r1, r1, #0xff00
    bic     r1, r1, #0x0e
    orr     r1, r1, #0x2200
    str     r1, [r0]
    bl      delay
    ldr     r0, =0x8300917c
    ldr     r1, [r0]
    orr     r1, r1, #0x10000
    str     r1, [r0]
    bl      delay
    /* hal_wdt_software_reset */
    ldr     r0, =0x83080044
    movw    r1, #0x1209
    str     r1, [r0]
    bl      delay
    bl      delay
    bl      delay

pmu_reset:
    /* stock 0x10072041 */
    ldr     r3, =0xe000e180
    mov     r2, #0x400
    str     r2, [r3]
    ldr     r3, =0x81023020
    ldr     r2, [r3]
    bic     r2, r2, #0xf0
    str     r2, [r3]
    ldr     r2, [r3]
    orr     r2, r2, #0x80
    str     r2, [r3]
    ldr     r3, =0x8300b090
    ldr     r2, [r3]
    orr     r2, r2, #2
    str     r2, [r3]
    ldr     r2, [r3, #-0x30]
    bic     r2, r2, #2
    str     r2, [r3, #-0x30]
    bl      delay
    bl      delay
    bl      delay

    ldr     r0, =0xe000ed0c
    ldr     r1, =0x05fa0004
    dsb
    str     r1, [r0]
    dsb
spin:
    b       spin

    .thumb_func
delay:
    ldr     r0, =2000000
1:  subs    r0, r0, #1
    bne     1b
    bx      lr
    .ltorg
