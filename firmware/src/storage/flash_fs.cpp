// flash_fs.cpp
#include "flash_fs.h"
#include "flash_block.h"
#include "fat16_format.h"
#include "w25q128.h"
#include "board_config.h"
#include <Arduino.h>
#include <esp_vfs_fat.h>
#include <diskio_impl.h>
#include <ff.h>
#include <cstring>
#include <driver/gpio.h>

static W25Q128 s_chip;
W25Q128& flash_chip() { return s_chip; }

namespace flash_fs {

static constexpr BYTE PDRV = 0;   // FatFs physical drive / volume "0:"
static FATFS* s_fs      = nullptr;
static bool   s_mounted = false;
static Report s_report;

const Report& last_report() { return s_report; }

static char s_summary[192] = "mount not run";
const char* mount_summary() { return s_summary; }

// ── FatFs diskio over the shared 512-byte block layer ─────────────────
// FatFs sector = 512 bytes, the same unit the USB MSC device mode exposes to
// a PC. It used to be the 4 KB NOR erase sector, which made f_mkfs write
// BPB_BytsPerSec = 4096 into a volume the host then addressed in 512-byte
// blocks, and Windows answered by asking to format the disk. flash_block
// turns the 512-byte writes back into whole-sector erase+program, and caches
// one sector so that eight consecutive blocks cost one erase instead of
// eight. See flash_block.h.

static DSTATUS ff_init(BYTE) {
    return s_chip.present() ? 0 : STA_NOINIT;
}

static DSTATUS ff_status(BYTE) {
    return s_chip.present() ? 0 : STA_NOINIT;
}

static DRESULT ff_read(BYTE, BYTE* buff, DWORD sector, UINT count) {
    flash_block::read(sector * flash_block::BLOCK_SIZE, buff,
                      static_cast<size_t>(count) * flash_block::BLOCK_SIZE);
    return RES_OK;
}

static DRESULT ff_write(BYTE, const BYTE* buff, DWORD sector, UINT count) {
    flash_block::write(sector * flash_block::BLOCK_SIZE, buff,
                       static_cast<size_t>(count) * flash_block::BLOCK_SIZE);
    return RES_OK;
}

static DRESULT ff_ioctl(BYTE, BYTE cmd, void* buff) {
    switch (cmd) {
    case CTRL_SYNC:
        // f_close() and f_sync() land here, so a closed file is on the chip.
        flash_block::sync();
        return RES_OK;
    case GET_SECTOR_COUNT:
        *reinterpret_cast<DWORD*>(buff) = flash_block::BLOCK_COUNT;
        return RES_OK;
    case GET_SECTOR_SIZE:
        *reinterpret_cast<WORD*>(buff) = flash_block::BLOCK_SIZE;
        return RES_OK;
    case GET_BLOCK_SIZE:
        // In sectors, so f_mkfs aligns the data area to the 4 KB erase unit.
        *reinterpret_cast<DWORD*>(buff) = flash_block::BLOCKS_PER_SECTOR;
        return RES_OK;
    default:
        return RES_PARERR;
    }
}

static const ff_diskio_impl_t kDiskio = {
    .init   = ff_init,
    .status = ff_status,
    .read   = ff_read,
    .write  = ff_write,
    .ioctl  = ff_ioctl,
};

bool mount() {
    if (s_mounted) return true;
    if (!s_chip.begin(PIN_CS_FLASH)) {
        Serial.println("[flash_fs] W25Q128 not detected");
        Serial.flush();
        snprintf(s_summary, sizeof(s_summary), "chip not detected");
        return false;
    }

    flash_block::begin();
    ff_diskio_register(PDRV, &kDiskio);
    if (esp_vfs_fat_register(BASE_PATH, "0:", 5, &s_fs) != ESP_OK) {
        Serial.println("[flash_fs] VFS registration failed");
        Serial.flush();
        return false;
    }

    // The decision is taken from the boot sector, BEFORE mounting, because
    // this firmware's own old volume mounts perfectly well and still has to
    // go: f_mkfs wrote a single FAT copy, and a PC refuses such a volume.
    // Mountability is therefore no test of whether the medium may stay.
    //
    // What must NOT be touched is a volume a PC wrote. Until 21.08.2026. any
    // volume that failed to mount was formatted over, which is what silently
    // ate the scenario copied onto the disk: the PC wrote its volume, the
    // board could not read it on the next boot, replaced it, and the next
    // connection was offered a disk the PC in turn refused. Proven on the
    // board - a volume Windows had formatted with 16 KB clusters came back
    // with 2 KB clusters and one FAT, which is ours. See fat16::needs_format().
    static uint8_t bs[flash_block::BLOCK_SIZE];
    flash_block::read(0, bs, sizeof(bs));
    s_report = Report{};
    const bool wants = fat16::needs_format(bs);
    if (wants) {
        Serial.println("[flash_fs] blank or old single-FAT volume, formatting FAT16");
        Serial.flush();
        s_report.formatted  = true;
        s_report.format_res = fat16::write_volume() ? 0 : -1;
    }

    FRESULT res = f_mount(s_fs, "0:", 1);
    s_report.mount_res = static_cast<int>(res);
    // The whole decision on one line: what the boot sector says, what
    // needs_format() made of it, and what f_mount() then answered. bps is
    // BPB_BytsPerSec, fats is BPB_NumFATs - the byte needs_format() judges by -
    // and sig is the 55AA at the end of the sector.
    snprintf(s_summary, sizeof(s_summary),
             "bs %02x %02x %02x  bps %u  fats %u  spc %u  sig %02x%02x  "
             "wants_format %d  format_res %d  mount_res %d",
             bs[0], bs[1], bs[2],
             static_cast<unsigned>(bs[0x0B] | (bs[0x0C] << 8)),
             static_cast<unsigned>(bs[0x10]),
             static_cast<unsigned>(bs[0x0D]),
             bs[510], bs[511],
             wants ? 1 : 0, s_report.format_res, static_cast<int>(res));
    Serial.print("[flash_fs] f_mount -> ");
    Serial.println(res);
    Serial.flush();
    if (res != FR_OK && !s_report.formatted) {
        // Someone else's volume that this board cannot read. It stays where
        // it is, and the board runs without persistence, which is recoverable.
        // Formatting over it is not.
        Serial.println("[flash_fs] unreadable foreign volume, LEFT AS IT IS");
        Serial.flush();
    }
    if (res != FR_OK) {
        Serial.printf("[flash_fs] mount failed (%d)\n", res);
        Serial.flush();
        esp_vfs_fat_unregister_path(BASE_PATH);
        s_fs = nullptr;
        return false;
    }

    s_mounted = true;
    Serial.println("[flash_fs] mounted at /flash (16 MB FAT)");
    Serial.flush();
    return true;
}

void unmount() {
    if (!s_mounted) return;
    f_mount(nullptr, "0:", 0);
    flash_block::sync();
    esp_vfs_fat_unregister_path(BASE_PATH);
    s_fs      = nullptr;
    s_mounted = false;
}

bool mounted() { return s_mounted; }

bool reformat() {
    unmount();
    if (!s_chip.begin(PIN_CS_FLASH)) {
        snprintf(s_summary, sizeof(s_summary), "chip not detected");
        return false;
    }
    flash_block::begin();
    const bool written = fat16::write_volume();
    flash_block::sync();
    Serial.printf("[flash_fs] reformat: volume %s, %u verify failures so far\n",
                  written ? "written" : "NOT written",
                  static_cast<unsigned>(flash_block::verify_failures()));
    Serial.flush();
    if (!written) {
        snprintf(s_summary, sizeof(s_summary), "reformat: write_volume failed");
        return false;
    }
    // mount() reads the boot sector again, finds the two-FAT volume just
    // written, leaves it alone and mounts it.
    return mount();
}

void dump_sectors(Print& out, uint32_t first, uint8_t count) {
    if (!s_chip.present() && !s_chip.begin(PIN_CS_FLASH)) {
        out.println("[dump] chip not detected");
        return;
    }
    flash_block::begin();
    static uint8_t buf[flash_block::BLOCK_SIZE];
    for (uint8_t s = 0; s < count; ++s) {
        const uint32_t sector = first + s;
        flash_block::read(sector * flash_block::BLOCK_SIZE, buf, sizeof(buf));
        out.printf("[dump] sector %u\n", static_cast<unsigned>(sector));
        for (uint32_t off = 0; off < sizeof(buf); off += 16) {
            out.printf("[dump] %03x ", static_cast<unsigned>(off));
            for (uint32_t i = 0; i < 16; ++i) out.printf(" %02x", buf[off + i]);
            out.println();
        }
        out.flush();
    }
    out.println("[dump] end");
}

// ── chip_selftest ──────────────────────────────────────────────────────────
// Register map of the fitted Infineon S25FL128L. On a Winbond part the 0x07,
// 0x65 and 0x3D answers mean nothing, the 0x05, 0x35 and 0x15 ones still do.
//   0x05 SR1   bit0 WIP, bit1 WEL, bits 2-4 BP0-BP2, bit5 TBPROT, bit7 SRP0
//   0x07 SR2   bit5 P_ERR, bit6 E_ERR (S25FL-L)
//   0x35 CR1   bit1 QUAD, bit6 CMP
//   0x65 RDAR  any register by address, non-volatile 0x00000x and volatile
//              0x80000x: SR1, SR2, CR1, CR2, CR3 at x = 0..4. CR2 bit1 is ADP
//              (4-byte addresses), CR2 bit2 WPS (individual block locks)
//   0x3D IBLRD individual block lock of the sector at an address,
//              00 = locked, ff = unlocked
namespace {

uint8_t reg(uint8_t cmd) {
    uint8_t v = 0;
    flash_chip().raw(&cmd, 1, &v, 1);
    return v;
}

uint8_t reg_at(uint8_t cmd, uint32_t addr, size_t dummy) {
    uint8_t tx[5] = {cmd, static_cast<uint8_t>(addr >> 16),
                     static_cast<uint8_t>(addr >> 8),
                     static_cast<uint8_t>(addr), 0x00};
    uint8_t v = 0;
    flash_chip().raw(tx, 4 + dummy, &v, 1);
    return v;
}

void print_regs(Print& out, const char* when) {
    out.printf("[chip] %-9s sr1 %02x  sr2 %02x  cr1 %02x  sr3 %02x\n",
               when, reg(0x05), reg(0x07), reg(0x35), reg(0x15));
}

void print_rdar(Print& out) {
    out.printf("[chip] rdar nv      ");
    for (uint32_t i = 0; i < 5; ++i) out.printf(" %02x", reg_at(0x65, i, 1));
    out.printf("\n[chip] rdar v       ");
    for (uint32_t i = 0; i < 5; ++i) out.printf(" %02x", reg_at(0x65, 0x800000 + i, 1));
    out.println("   (sr1 sr2 cr1 cr2 cr3)");
}

void print_bytes(Print& out, const char* what, uint32_t addr) {
    uint8_t buf[16];
    flash_chip().read(addr, buf, sizeof(buf));
    out.printf("[chip] %-9s", what);
    for (uint8_t b : buf) out.printf(" %02x", b);
    out.println();
}

// Polls WIP with a deadline instead of waitReady(), which would hang forever
// on a chip that stays busy.
void wait_and_report(Print& out, const char* what, uint32_t timeout_ms) {
    const uint32_t start = millis();
    uint32_t polls = 0;
    uint8_t sr1;
    do {
        sr1 = reg(0x05);
        ++polls;
        if (!(sr1 & 0x01)) break;
        delay(1);
    } while (millis() - start < timeout_ms);
    out.printf("[chip] %-9s %s after %u ms, %u polls, sr1 %02x  sr2 %02x\n",
               what, (sr1 & 0x01) ? "STILL BUSY" : "ready",
               static_cast<unsigned>(millis() - start),
               static_cast<unsigned>(polls), sr1, reg(0x07));
}

void write_enable(Print& out, const char* what) {
    const uint8_t wren = 0x06;
    flash_chip().raw(&wren, 1, nullptr, 0);
    const uint8_t sr1 = reg(0x05);
    out.printf("[chip] %-9s sr1 %02x, WEL %s\n", what, sr1,
               (sr1 & 0x02) ? "set" : "NOT SET");
}

// Erase the sector at addr, program len bytes of fill page by page with the
// status after every page, then read everything back and count the bytes
// that differ. A fill of 0x5a with len 16 also varies the low byte, so a
// shifted write shows up as a mismatch rather than as the right value.
void program_test(Print& out, const char* name, uint32_t addr, size_t len,
                  uint8_t fill) {
    out.printf("[chip] --- %s at 0x%06x\n", name, static_cast<unsigned>(addr));
    write_enable(out, "wren");
    const uint8_t erase[4] = {0x20, static_cast<uint8_t>(addr >> 16),
                              static_cast<uint8_t>(addr >> 8),
                              static_cast<uint8_t>(addr)};
    flash_chip().raw(erase, sizeof(erase), nullptr, 0);
    wait_and_report(out, "erase", 2000);

    static uint8_t page[4 + 256];
    uint32_t worst_ms = 0;
    unsigned wel_missing = 0, still_busy = 0;
    uint8_t sr2_or = 0;
    for (size_t done = 0; done < len; done += 256) {
        const size_t n = (len - done) < 256 ? (len - done) : 256;
        const uint32_t a = addr + done;
        const uint8_t wren = 0x06;
        flash_chip().raw(&wren, 1, nullptr, 0);
        if (!(reg(0x05) & 0x02)) ++wel_missing;
        page[0] = 0x02;
        page[1] = static_cast<uint8_t>(a >> 16);
        page[2] = static_cast<uint8_t>(a >> 8);
        page[3] = static_cast<uint8_t>(a);
        for (size_t i = 0; i < n; ++i)
            page[4 + i] = (len == 16) ? static_cast<uint8_t>(fill + i) : fill;
        flash_chip().raw(page, 4 + n, nullptr, 0);
        const uint32_t start = millis();
        uint8_t sr1;
        do {
            sr1 = reg(0x05);
            if (!(sr1 & 0x01)) break;
            delay(1);
        } while (millis() - start < 100);
        if (sr1 & 0x01) ++still_busy;
        if (millis() - start > worst_ms) worst_ms = millis() - start;
        sr2_or |= reg(0x07);
    }

    static uint8_t back[256];
    size_t bad = 0, first_bad = SIZE_MAX;
    for (size_t done = 0; done < len; done += 256) {
        const size_t n = (len - done) < 256 ? (len - done) : 256;
        flash_chip().read(addr + done, back, n);
        for (size_t i = 0; i < n; ++i) {
            const uint8_t want = (len == 16) ? static_cast<uint8_t>(fill + i) : fill;
            if (back[i] != want) {
                if (first_bad == SIZE_MAX) first_bad = done + i;
                ++bad;
            }
        }
    }
    out.printf("[chip] pages %u  wel missing %u  still busy %u  worst %u ms  sr2 seen %02x\n",
               static_cast<unsigned>((len + 255) / 256), wel_missing, still_busy,
               static_cast<unsigned>(worst_ms), sr2_or);
    if (bad == 0) {
        out.printf("[chip] %s verify OK\n", name);
    } else {
        out.printf("[chip] %s verify FAILED, %u of %u bytes wrong, first at +0x%03x\n",
                   name, static_cast<unsigned>(bad), static_cast<unsigned>(len),
                   static_cast<unsigned>(first_bad));
        print_bytes(out, "at first", addr + (first_bad & ~0x0Fu));
    }
}

} // namespace

void chip_selftest(Print& out) {
    if (!s_chip.present() && !s_chip.begin(PIN_CS_FLASH)) {
        out.println("[chip] chip not detected");
        out.println("[chip] end");
        return;
    }
    const uint32_t addr = W25Q128::CAPACITY - W25Q128::SECTOR_SIZE;
    uint8_t id[3];
    const uint8_t jedec = 0x9F;
    s_chip.raw(&jedec, 1, id, 3);
    out.printf("[chip] jedec %02x %02x %02x, test sector at 0x%06x\n",
               id[0], id[1], id[2], static_cast<unsigned>(addr));

    print_regs(out, "before");
    print_rdar(out);
    out.printf("[chip] iblrd     sector 0: %02x   test sector: %02x\n",
               reg_at(0x3D, 0, 0), reg_at(0x3D, addr, 0));
    print_bytes(out, "start", addr);

    // Four writes, each into its own sector at the top of the chip, to tell
    // a size limit from a data dependence. The format that keeps failing
    // writes whole 4 KB sectors of mostly 0x00, page after page.
    program_test(out, "16 B 5a", addr,                              16,  0x5a);
    program_test(out, "256 B a5", addr - 1 * W25Q128::SECTOR_SIZE, 256,  0xa5);
    program_test(out, "256 B 00", addr - 2 * W25Q128::SECTOR_SIZE, 256,  0x00);
    program_test(out, "4 KB 00", addr - 3 * W25Q128::SECTOR_SIZE,
                 W25Q128::SECTOR_SIZE, 0x00);

    // The same 4 KB write at lower clocks, then at full clock with the
    // weakest pad drive on SCK and MOSI. A lower clock helps a timing
    // problem, a weaker drive helps ringing on the edges.
    const uint32_t full = W25Q128::clock();
    static const uint32_t clocks[] = {8000000, 2000000, 1000000};
    for (uint32_t hz : clocks) {
        W25Q128::set_clock(hz);
        char name[24];
        snprintf(name, sizeof(name), "4 KB 00 %u MHz", static_cast<unsigned>(hz / 1000000));
        program_test(out, name, addr - 3 * W25Q128::SECTOR_SIZE,
                     W25Q128::SECTOR_SIZE, 0x00);
    }
    W25Q128::set_clock(full);

    gpio_drive_cap_t sck_cap, mosi_cap;
    gpio_get_drive_capability(static_cast<gpio_num_t>(PIN_SPI_SCK), &sck_cap);
    gpio_get_drive_capability(static_cast<gpio_num_t>(PIN_SPI_MOSI), &mosi_cap);
    gpio_set_drive_capability(static_cast<gpio_num_t>(PIN_SPI_SCK), GPIO_DRIVE_CAP_0);
    gpio_set_drive_capability(static_cast<gpio_num_t>(PIN_SPI_MOSI), GPIO_DRIVE_CAP_0);
    out.printf("[chip] pad drive was sck %d mosi %d, now 0 for one test\n",
               static_cast<int>(sck_cap), static_cast<int>(mosi_cap));
    program_test(out, "4 KB 00 weak drive", addr - 3 * W25Q128::SECTOR_SIZE,
                 W25Q128::SECTOR_SIZE, 0x00);
    gpio_set_drive_capability(static_cast<gpio_num_t>(PIN_SPI_SCK), sck_cap);
    gpio_set_drive_capability(static_cast<gpio_num_t>(PIN_SPI_MOSI), mosi_cap);

    print_regs(out, "after");
    out.println("[chip] end");
}

} // namespace flash_fs
