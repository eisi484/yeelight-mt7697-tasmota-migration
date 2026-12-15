/* Ceiling 4 (yeelink.light.ceiling4 2.0.2_0056) addresses of the stock functions flash_read_rpc
   calls, matched from the Ceiling 3 symbols (masked byte patterns; jsmi block +0x460). */
jsmi_compose_start       = 0x100a9c35;
jsmi_compose_finish      = 0x100a9c51;
jsmi_set_object_begin    = 0x100a9c71;
jsmi_set_object_end      = 0x100a9ca9;
FUN_100a9af0             = 0x100a9f51;
jsmi_set_key_value_uint  = 0x100a9ff1;
jsmi_set_key_array_begin = 0x100aa1ed;
jsmi_set_key_array_end   = 0x100aa225;
pvPortMalloc             = 0x1009c5fb;
vPortFree                = 0x100c752d;
memset                   = 0x100ba407;
MEMORY { EXT (rx) : ORIGIN = 0x101544c0, LENGTH = 0x1000 }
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
