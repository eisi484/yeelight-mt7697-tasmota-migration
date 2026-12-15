/* Ceiling 3 (yeelink.light.ceiling3 2.0.2_0048): stock functions flash_read_rpc calls
   (from klarnet2009/yeelight-ceiling3-firmware-patch firmware/ld/ceiling3_symbols.ld). */
jsmi_compose_start       = 0x100a97d5;
jsmi_compose_finish      = 0x100a97f1;
jsmi_set_object_begin    = 0x100a9811;
jsmi_set_object_end      = 0x100a9849;
FUN_100a9af0             = 0x100a9af1;
jsmi_set_key_value_uint  = 0x100a9b91;
jsmi_set_key_array_begin = 0x100a9d8d;
jsmi_set_key_array_end   = 0x100a9dc5;
pvPortMalloc             = 0x1009c19b;
vPortFree                = 0x100c5325;
memset                   = 0x100b9fa7;
MEMORY { EXT (rx) : ORIGIN = 0x10150650, LENGTH = 0x1000 }
OUTPUT_FORMAT("elf32-littlearm")
OUTPUT_ARCH(arm)
ENTRY(flash_read_rpc)
SECTIONS
{
    .ext : ALIGN(4) { KEEP(*(.text.flash_read_rpc)) *(.text*) *(.rodata*) } > EXT
    .bad_data (NOLOAD) : { *(.data*) *(.bss*) *(COMMON) } > EXT
    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) *(.comment) *(.note*) }
}
ASSERT(SIZEOF(.bad_data) == 0, "no .data/.bss allowed in appended code")
