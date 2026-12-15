# Builds the appended flash-read handler for both lamps and the migration reset stub.
# Needs an arm-none-eabi toolchain (tested: xPack GCC 13.3.1). CROSS=<prefix> to override.
CROSS ?= arm-none-eabi-
CFLAGS = -mcpu=cortex-m4 -mthumb -mfloat-abi=soft -std=c11 -Os -ffreestanding -fno-builtin \
         -fno-tree-loop-distribute-patterns -ffunction-sections -fdata-sections -Wall -Wextra -Werror

all: xfer/xfer_ceiling3.bin xfer/xfer_ceiling4.bin migrate/reset_stub.bin

xfer/flash_read_rpc.o: xfer/flash_read_rpc.c
	$(CROSS)gcc $(CFLAGS) -c $< -o $@

xfer/xfer_%.elf: xfer/flash_read_rpc.o xfer/xfer_%.ld
	$(CROSS)ld -T xfer/xfer_$*.ld --gc-sections -o $@ $<

xfer/xfer_%.bin: xfer/xfer_%.elf
	$(CROSS)objcopy -O binary -j .ext $< $@

migrate/reset_stub.elf: migrate/reset_stub.S migrate/reset_stub.ld
	$(CROSS)gcc -mcpu=cortex-m4 -mthumb -nostdlib -T migrate/reset_stub.ld $< -o $@

migrate/reset_stub.bin: migrate/reset_stub.elf
	$(CROSS)objcopy -O binary $< $@

clean:
	rm -f xfer/*.o xfer/*.elf xfer/*.bin migrate/*.elf migrate/*.bin

.PHONY: all clean
.SECONDARY:
