// test_latency_probe.cpp
// Host-side test of the latency sample buffer. No hardware and no Arduino
// headers: hal/latency_probe.h is plain C++ on purpose.
//
// Built by the top-level CMakeLists.txt as latency_probe_test and run by
// ctest next to sim_test. The exit code is the number of failed checks.
#include "hal/latency_probe.h"

#include <cstdio>

static int g_pass = 0, g_fail = 0;

#define CHECK(name, cond)                                              \
    do {                                                               \
        if (cond) { printf("[PASS] %s\n", name); ++g_pass; }           \
        else      { printf("[FAIL] %s (line %d)\n", name, __LINE__);   \
                    ++g_fail; }                                        \
    } while (0)

// 20 kB, so not on the stack.
static latency::Probe p;

int main() {
    p.add(412, 0x04);
    CHECK("one sample stored", p.count() == 1);
    CHECK("single frame kind", p.kind(0) == latency::Single);
    CHECK("interval kept", p.micros(0) == 412);

    p.add(655, 0x10);
    p.add(301, 0x21);
    p.add(100, 0x30);
    CHECK("first frame kind", p.kind(1) == latency::First);
    CHECK("consecutive frame kind", p.kind(2) == latency::Consecutive);
    CHECK("anything else is other", p.kind(3) == latency::Other);
    CHECK("kind does not disturb the interval", p.micros(1) == 655);

    // Longer than the 14-bit field: must clamp and be counted, never wrap.
    p.add(20000, 0x04);
    CHECK("long interval clamps to the maximum", p.micros(4) == latency::MAX_US);
    CHECK("long interval keeps its kind", p.kind(4) == latency::Single);
    CHECK("long interval is counted", p.saturated() == 1);
    p.add(latency::MAX_US, 0x04);
    CHECK("the maximum itself is not saturation", p.saturated() == 1);

    p.freeze(true);
    p.add(500, 0x04);
    p.note_unstamped();
    CHECK("frozen probe ignores samples", p.count() == 6);
    CHECK("frozen probe does not count them as dropped", p.dropped() == 0);
    CHECK("frozen probe ignores unstamped notes", p.unstamped() == 0);
    p.freeze(false);
    p.add(500, 0x04);
    CHECK("unfrozen probe takes samples again", p.count() == 7);

    p.reset();
    CHECK("reset clears samples", p.count() == 0);
    CHECK("reset clears counters", p.saturated() == 0);

    for (uint32_t i = 0; i < latency::CAPACITY + 3u; ++i) p.add(100, 0x04);
    CHECK("buffer stops at its capacity", p.count() == latency::CAPACITY);
    CHECK("overflow is counted", p.dropped() == 3);
    CHECK("last slot holds a real sample", p.micros(latency::CAPACITY - 1) == 100);

    p.note_unstamped();
    CHECK("unstamped responses are counted", p.unstamped() == 1);

    p.freeze(true);
    p.reset();
    p.add(1, 0x04);
    CHECK("reset also unfreezes", p.count() == 1);

    printf("\n%d passed, %d failed\n", g_pass, g_fail);
    return g_fail;
}
