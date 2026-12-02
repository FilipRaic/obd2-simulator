// flash_bus_test.h
// Diagnostic build only (BRINGUP_DIAG). Finds out what happens on the wires
// while a page program to the external flash fails to stay written.
//
// The chip self-test (flash_fs::chip_selftest) showed that erases, which are
// four bytes long, always work, that a 260-byte page program is rejected far
// more often than a 20-byte one, and that neither the clock nor the pad drive
// changes that. A volume formatted at boot, before the display and the CAN
// task run, did mount. That points at something that breaks a transaction
// part of the way through, and the cheapest candidate is a short pulse on
// the chip select: the chip drops the command, and if it comes back low the
// following data bytes are read as a new command. 0x20 is SECTOR ERASE and
// is also an ASCII space, which a FAT boot sector is full of.
//
// The test counts edges in hardware with the pulse counter (PCNT), so a
// pulse too short for software to see is still counted:
//   unit 0  both edges of CS_FLASH        expected 2 per transaction
//   unit 1  rising edges of SCK while     expected 8 per byte
//           CS_FLASH is low
// Every variant erases the last 4 KB sector of the chip, programs it as 16
// pages of 0xa5 (not a command byte, so a broken transaction cannot erase
// anything else) and reads it back.
#pragma once

class Print;

namespace flash_bus_test {

// Register dump of the SPI2 peripheral and the GPIO matrix routing of the
// three pins the flash shares with the display. `label` says when it was taken.
void print_spi_regs(Print& out, const char* label);

// Runs every variant and prints one summary line each, plus one line per
// page that deviates from the expected edge counts or the expected data.
// Ends with "[bus] end". `boot` runs the short set used from setup().
void run(Print& out, bool boot);

} // namespace flash_bus_test
