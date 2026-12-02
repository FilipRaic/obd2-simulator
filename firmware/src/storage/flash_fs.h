// flash_fs.h
// FAT filesystem on the W25Q128 (v0.5 primary storage): FatFs volume "0:"
// with a custom diskio over the raw driver, registered in the VFS at
// /flash. No wear levelling - scenario writes are rare (documented
// trade-off in the design spec). Formatted automatically on first use.
#pragma once
#include <cstdint>

class Print;

namespace flash_fs {

constexpr const char* BASE_PATH = "/flash";

// Probe the chip, register diskio + VFS, mount (formatting if needed).
// False when the chip is absent (breadboard setup) or the mount/format fails.
bool mount();

// Unmount and unregister (used before exposing the raw medium over MSC).
void unmount();

bool mounted();

// What the last mount() actually did. Plain ints so this header does not have
// to drag ff.h along - the values are FRESULT codes (0 = FR_OK,
// 13 = FR_NO_FILESYSTEM). Added 21.08.2026. as the instrument for the "a PC
// asks to format a disk the board formatted itself" hunt: in USB disk mode
// there is no serial console, so the screen has to say whether the volume on
// the chip was accepted or thrown away.
struct Report {
    int  mount_res    = 0;   // f_mount() on whatever was already there
    bool formatted    = false;
    int  format_res   = 0;
    int  remount_res  = 0;
};

const Report& last_report();

// One line describing what mount() found and decided, kept so a bring-up build
// can repeat it from loop(). The boot log over USB-C loses its first seconds
// every time RESET takes the USB device down with it, and this line is written
// exactly once, at boot. Added 22.08.2026.
const char* mount_summary();

// Lay down a fresh volume and mount it, whatever is on the chip now. This is
// the one path that erases a volume mount() would have left alone, so it is
// reachable only from the diagnostic console and never runs on its own.
// Returns the result of the final mount.
bool reformat();

// Hex dump of `count` 512-byte sectors starting at `first`, through the same
// block layer the filesystem reads with. For recording what is on the chip
// before changing it.
void dump_sectors(Print& out, uint32_t first, uint8_t count);

// Talks to the flash chip directly, below the block layer, to find out why a
// write does not stay written. Prints the status and configuration registers,
// whether WRITE ENABLE latches and the block locks, then runs four writes in
// the LAST four 4 KB sectors of the chip: 16 bytes, one page of 0xa5, one
// page of 0x00 and a whole sector of 0x00. Each is erased first, read back and
// counted. The 4 KB write is repeated at 8, 2 and 1 MHz and at full clock
// with the weakest pad drive on SCK and MOSI. Destroys whatever is in those
// four sectors.
void chip_selftest(Print& out);

} // namespace flash_fs
