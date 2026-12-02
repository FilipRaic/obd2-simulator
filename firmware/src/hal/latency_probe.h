// latency_probe.h
// Sample buffer for the response-latency measurement.
//
// Only the custom-board-latency build uses it. The CAN interrupt stamps the
// moment a request frame has arrived, the CAN task stamps the moment the
// response has been handed to the controller, and the difference lands here.
// Nothing is printed while samples are being taken: they sit in RAM until the
// console asks for them, because a print in the middle of a run would itself
// be the largest delay in the system.
//
// Header-only and free of any Arduino or IDF include, so the host test in
// firmware/test_host/ compiles it as it is.
//
// One sample is 16 bits: the kind of response frame in the top two, the
// interval in microseconds in the low fourteen. 16383 us is far above anything
// the device should produce (the standard allows 50 ms, the measured bound is
// 8 ms), and a longer interval is stored as the maximum and counted, never
// wrapped into a small number that would look like a good result.
#pragma once
#include <cstdint>

namespace latency {

constexpr uint16_t CAPACITY = 10000;      // 20 kB of RAM
constexpr uint16_t MAX_US   = 0x3FFF;     // 14 bits, 16383 us

// From the high nibble of the first data byte of the response frame, which is
// the ISO 15765-2 frame type.
enum Kind : uint8_t {
    Single      = 0,   // the whole answer in one frame
    First       = 1,   // first frame of a segmented answer
    Consecutive = 2,   // the consecutive frame that follows a flow control
    Other       = 3,
};

class Probe {
public:
    // delta_us: interval to store. pci: first data byte of the response frame.
    void add(uint32_t delta_us, uint8_t pci) {
        if (frozen_) return;
        if (count_ >= CAPACITY) { ++dropped_; return; }
        if (delta_us > MAX_US) { delta_us = MAX_US; ++saturated_; }
        const uint8_t type = pci >> 4;
        const Kind kind = type == 0 ? Single
                        : type == 1 ? First
                        : type == 2 ? Consecutive
                                    : Other;
        samples_[count_++] = static_cast<uint16_t>((kind << 14) | delta_us);
    }

    // A response went out with no receive stamp to measure from. Happens when
    // two requests arrive on one interrupt edge, and for the consecutive
    // frames after the first one of a block.
    void note_unstamped() { if (!frozen_) ++unstamped_; }

    // While frozen, add() and note_unstamped() do nothing, so the buffer can be
    // read from another task without a lock.
    void freeze(bool on) { frozen_ = on; }

    void reset() {
        count_ = 0;
        dropped_ = saturated_ = unstamped_ = 0;
        frozen_ = false;
    }

    uint16_t count()     const { return count_; }
    uint32_t dropped()   const { return dropped_; }
    uint32_t saturated() const { return saturated_; }
    uint32_t unstamped() const { return unstamped_; }

    Kind     kind(uint16_t i)   const { return static_cast<Kind>(samples_[i] >> 14); }
    uint16_t micros(uint16_t i) const { return samples_[i] & MAX_US; }

private:
    uint16_t      samples_[CAPACITY] = {};
    uint16_t      count_     = 0;
    uint32_t      dropped_   = 0;
    uint32_t      saturated_ = 0;
    uint32_t      unstamped_ = 0;
    volatile bool frozen_    = false;
};

} // namespace latency
