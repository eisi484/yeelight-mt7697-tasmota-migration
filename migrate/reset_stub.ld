ENTRY(_start)
SECTIONS { . = 0x10071000; .text : { KEEP(*(.text.entry)) *(.text*) } /DISCARD/ : { *(.ARM.attributes) *(.comment) } }
