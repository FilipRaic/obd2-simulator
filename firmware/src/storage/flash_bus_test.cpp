// flash_bus_test.cpp
// See flash_bus_test.h. Compiled into the diagnostic build only.
#if defined(BRINGUP_DIAG)

#include "flash_bus_test.h"
#include "w25q128.h"
#include "board_config.h"
#include "hal/spi_bus.h"
#include <Arduino.h>
#include <driver/gpio.h>
#include <driver/pcnt.h>
#include <esp_rom_gpio.h>
#include <soc/gpio_periph.h>
#include <soc/gpio_reg.h>
#include <soc/io_mux_reg.h>
#include <soc/pcnt_periph.h>
#include <soc/spi_reg.h>

namespace flash_bus_test {

namespace {

constexpr pcnt_unit_t CS_UNIT  = PCNT_UNIT_0;
constexpr pcnt_unit_t SCK_UNIT = PCNT_UNIT_1;
constexpr uint32_t    ADDR     = W25Q128::CAPACITY - W25Q128::SECTOR_SIZE;
constexpr size_t      PAGES    = W25Q128::SECTOR_SIZE / 256;
constexpr uint8_t     FILL     = 0xa5;
constexpr int         SCK_PER_PAGE = (4 + 256) * 8;

bool s_pcnt_ready = false;

// Routes a pad into a PCNT input through the GPIO matrix without touching the
// pad's output. pcnt_set_pin() would switch the pad to input only, which
// would take the chip select and the clock away from the flash.
void route_in(int pin, uint32_t signal) {
    PIN_INPUT_ENABLE(GPIO_PIN_MUX_REG[pin]);
    esp_rom_gpio_connect_in_signal(pin, signal, false);
}

void pcnt_setup() {
    if (s_pcnt_ready) return;
    pcnt_config_t cs = {};
    cs.pulse_gpio_num = PCNT_PIN_NOT_USED;
    cs.ctrl_gpio_num  = PCNT_PIN_NOT_USED;
    cs.channel        = PCNT_CHANNEL_0;
    cs.unit           = CS_UNIT;
    cs.pos_mode       = PCNT_COUNT_INC;   // rising edge
    cs.neg_mode       = PCNT_COUNT_INC;   // and falling edge
    cs.lctrl_mode     = PCNT_MODE_KEEP;
    cs.hctrl_mode     = PCNT_MODE_KEEP;
    cs.counter_h_lim  = 32767;
    cs.counter_l_lim  = -32768;
    pcnt_unit_config(&cs);

    pcnt_config_t sck = cs;
    sck.unit       = SCK_UNIT;
    sck.neg_mode   = PCNT_COUNT_DIS;      // rising edges only
    sck.lctrl_mode = PCNT_MODE_KEEP;      // count while CS is low
    sck.hctrl_mode = PCNT_MODE_DISABLE;   // and not while it is high
    pcnt_unit_config(&sck);

    const auto& u = pcnt_periph_signals.groups[0].units;
    route_in(PIN_CS_FLASH, u[CS_UNIT].channels[0].pulse_sig);
    route_in(PIN_SPI_SCK,  u[SCK_UNIT].channels[0].pulse_sig);
    route_in(PIN_CS_FLASH, u[SCK_UNIT].channels[0].control_sig);

    // No glitch filter: the whole point is to count the short ones.
    pcnt_filter_disable(CS_UNIT);
    pcnt_filter_disable(SCK_UNIT);
    pcnt_counter_pause(CS_UNIT);
    pcnt_counter_pause(SCK_UNIT);
    pcnt_counter_clear(CS_UNIT);
    pcnt_counter_clear(SCK_UNIT);
    pcnt_counter_resume(CS_UNIT);
    pcnt_counter_resume(SCK_UNIT);
    s_pcnt_ready = true;
}

void counters_clear() {
    pcnt_counter_clear(CS_UNIT);
    pcnt_counter_clear(SCK_UNIT);
}

void counters_read(int16_t& cs, int16_t& sck) {
    pcnt_get_counter_value(CS_UNIT, &cs);
    pcnt_get_counter_value(SCK_UNIT, &sck);
}

uint8_t status() {
    const uint8_t cmd = 0x05;
    uint8_t v = 0;
    flash_chip().raw(&cmd, 1, &v, 1);
    return v;
}

// Returns true when WIP was seen at least once, false when the chip was idle
// at the first poll, which means it never started the operation.
bool wait_idle(uint32_t timeout_ms) {
    const uint32_t start = millis();
    bool seen = false;
    for (;;) {
        const uint8_t sr1 = status();
        if (!(sr1 & 0x01)) return seen;
        seen = true;
        if (millis() - start > timeout_ms) return seen;
        delayMicroseconds(50);
    }
}

struct Result {
    unsigned ok_pages   = 0;
    unsigned cs_bad     = 0;   // transactions with other than 2 CS edges
    unsigned sck_bad    = 0;   // transactions with other than 2080 clocks
    unsigned wip_missed = 0;   // program never started
    int      cs_max     = 0;
    int      sck_min    = 32767;
    int      sck_max    = 0;
    int      erase_cs   = 0;
    int      erase_sck  = 0;
    bool     erase_wip  = false;
};

void variant(Print& out, const char* name, uint32_t hz, bool exclusive,
             gpio_drive_cap_t cs_drive) {
    const uint32_t full = W25Q128::clock();
    W25Q128::set_clock(hz);
    gpio_drive_cap_t cs_was;
    gpio_get_drive_capability(static_cast<gpio_num_t>(PIN_CS_FLASH), &cs_was);
    gpio_set_drive_capability(static_cast<gpio_num_t>(PIN_CS_FLASH), cs_drive);

    // Exclusive: the bus lock is held from the erase to the last readback, so
    // neither the display nor the CAN task touches the bus in between. The
    // lock is recursive, so raw() can still take it inside.
    if (exclusive) hal::spi_lock();

    Result r;
    const uint8_t wren = 0x06;
    flash_chip().raw(&wren, 1, nullptr, 0);
    const uint8_t erase[4] = {0x20, uint8_t(ADDR >> 16), uint8_t(ADDR >> 8), uint8_t(ADDR)};
    counters_clear();
    flash_chip().raw(erase, sizeof(erase), nullptr, 0);
    int16_t cs, sck;
    counters_read(cs, sck);
    r.erase_cs  = cs;
    r.erase_sck = sck;
    r.erase_wip = wait_idle(1000);

    static uint8_t page[4 + 256];
    static uint8_t back[256];
    for (size_t p = 0; p < PAGES; ++p) {
        const uint32_t a = ADDR + p * 256;
        flash_chip().raw(&wren, 1, nullptr, 0);
        const bool wel = status() & 0x02;
        page[0] = 0x02;
        page[1] = uint8_t(a >> 16);
        page[2] = uint8_t(a >> 8);
        page[3] = uint8_t(a);
        memset(page + 4, FILL, 256);
        counters_clear();
        flash_chip().raw(page, sizeof(page), nullptr, 0);
        counters_read(cs, sck);
        const bool wip = wait_idle(50);

        flash_chip().read(a, back, sizeof(back));
        unsigned bad = 0;
        for (uint8_t b : back) bad += (b != FILL);

        if (bad == 0) ++r.ok_pages;
        if (cs != 2) ++r.cs_bad;
        if (sck != SCK_PER_PAGE) ++r.sck_bad;
        if (!wip) ++r.wip_missed;
        if (cs > r.cs_max) r.cs_max = cs;
        if (sck < r.sck_min) r.sck_min = sck;
        if (sck > r.sck_max) r.sck_max = sck;
        if (bad || cs != 2 || sck != SCK_PER_PAGE || !wip || !wel) {
            out.printf("[bus]   page %2u  cs %d  sck %d  wel %d  wip %d  bad %3u  first %02x %02x %02x %02x\n",
                       unsigned(p), cs, sck, wel, wip, bad,
                       back[0], back[1], back[2], back[3]);
        }
    }

    if (exclusive) hal::spi_unlock();
    gpio_set_drive_capability(static_cast<gpio_num_t>(PIN_CS_FLASH), cs_was);
    W25Q128::set_clock(full);

    out.printf("[bus] %-22s ok %2u/%u  cs!=2 %2u (max %d)  sck!=%d %2u (%d..%d)  "
               "no-wip %2u  erase cs %d sck %d wip %d\n",
               name, r.ok_pages, unsigned(PAGES), r.cs_bad, r.cs_max,
               SCK_PER_PAGE, r.sck_bad, r.sck_min, r.sck_max, r.wip_missed,
               r.erase_cs, r.erase_sck, r.erase_wip);
    out.flush();
}

} // namespace

void print_spi_regs(Print& out, const char* label) {
    out.printf("[spi] %-12s user %08lx user1 %08lx user2 %08lx ctrl %08lx clock %08lx "
               "misc %08lx dlen %08lx dma %08lx gate %08lx\n",
               label,
               (unsigned long)READ_PERI_REG(SPI_USER_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_USER1_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_USER2_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_CTRL_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_CLOCK_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_MISC_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_MS_DLEN_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_DMA_CONF_REG(2)),
               (unsigned long)READ_PERI_REG(SPI_CLK_GATE_REG(2)));
    // Output routing of the pins the flash uses: 0x100 is plain GPIO, anything
    // lower is a peripheral signal driving the pad. And the pad's own config.
    const int pins[] = {PIN_CS_FLASH, PIN_SPI_SCK, PIN_SPI_MOSI, PIN_SPI_MISO};
    out.printf("[spi] %-12s", label);
    for (int p : pins) {
        out.printf(" gpio%d out_sel %03lx mux %04lx", p,
                   (unsigned long)(READ_PERI_REG(GPIO_FUNC0_OUT_SEL_CFG_REG + 4 * p) & 0x1ff),
                   (unsigned long)READ_PERI_REG(GPIO_PIN_MUX_REG[p]));
    }
    out.println();
    out.flush();
}

void run(Print& out, bool boot) {
    if (!flash_chip().present() && !flash_chip().begin(PIN_CS_FLASH)) {
        out.println("[bus] chip not detected");
        out.println("[bus] end");
        return;
    }
    pcnt_setup();
    print_spi_regs(out, boot ? "test (boot)" : "test");
    out.printf("[bus] sector 0x%06lx, %u pages of %02x, expected cs 2, sck %d per page\n",
               (unsigned long)ADDR, unsigned(PAGES), FILL, SCK_PER_PAGE);

    variant(out, "20 MHz exclusive", 20000000, true,  GPIO_DRIVE_CAP_2);
    variant(out, "1 MHz exclusive",   1000000, true,  GPIO_DRIVE_CAP_2);
    if (!boot) {
        variant(out, "20 MHz shared",      20000000, false, GPIO_DRIVE_CAP_2);
        variant(out, "20 MHz cs drive 3",  20000000, true,  GPIO_DRIVE_CAP_3);
        variant(out, "1 MHz cs drive 3",    1000000, true,  GPIO_DRIVE_CAP_3);
    }
    out.println("[bus] end");
    out.flush();
}

} // namespace flash_bus_test

#endif // BRINGUP_DIAG
