"""Check the decoders against responses actually captured from the board.

No hardware needed. Every fixture below is a verbatim response recorded from
the assembled v0.7 board on 22.08.2026., so this doubles as a record of what
the device answers.

    python selftest.py
"""

import elm327
import latency_stats
import scenario_test
import soak_test

FAILURES = []


def check(what, got, want):
    ok = got == want
    print("%-46s %s" % (what, "ok" if ok else "FAIL  got %r, want %r" % (got, want)))
    if not ok:
        FAILURES.append(what)


def raises(function):
    try:
        function()
    except ValueError:
        return True
    return False


def check_classification():
    # Only "no_data" from a live adapter says anything about the simulator, so
    # a long run has to tell the four apart.
    check("classify data", elm327.classify("7E8 04 41 0C 0C 80"), "data")
    check("classify silence", elm327.classify("NO DATA"), "no_data")
    check("classify bus fault", elm327.classify("CAN ERROR"), "adapter_error")
    check("classify FB ERROR, which looks like a hex byte",
          elm327.classify("FB ERROR"), "adapter_error")
    check("classify unknown command", elm327.classify("?"), "adapter_error")
    check("classify stopped", elm327.classify("STOPPED"), "adapter_error")
    check("classify no link",
          elm327.classify("SEARCHING...\nUNABLE TO CONNECT"), "adapter_error")
    check("classify nothing at all", elm327.classify(""), "empty")


def check_statistics():
    stats = latency_stats.summarize([float(v) for v in range(1, 101)])
    check("stats n", stats["n"], 100)
    check("stats mean", stats["mean"], 50.5)
    check("stats median", stats["median"], 50.5)
    check("stats sd", round(stats["sd"], 4), 29.0115)
    check("stats min", stats["min"], 1.0)
    check("stats max", stats["max"], 100.0)
    check("stats p95", stats["p95"], 95.0)
    check("stats p99", stats["p99"], 99.0)
    check("stats of one value", latency_stats.summarize([7.0])["sd"], 0.0)
    check("empty sample set is refused",
          raises(lambda: latency_stats.summarize([])), True)

    dump = ("boot noise\n# latency-probe v1\n# build Nov 20 2026 18:02:11\n"
            "# samples 3 dropped 0 saturated 0 unstamped 1\nkind,us\n"
            "0,412\n1,655\n2,301\n# end\n")
    meta, samples = latency_stats.parse_probe_dump(dump)
    check("dump samples", samples, [(0, 412), (1, 655), (2, 301)])
    check("dump header", (meta["samples"], meta["unstamped"]), (3, 1))
    check("dump build", meta["build"], "Nov 20 2026 18:02:11")
    stamped = "\n".join("18:02:%02d  %s" % (i, line)
                        for i, line in enumerate(dump.split("\n")))
    check("dump logged with a time prefix",
          latency_stats.parse_probe_dump(stamped)[1], samples)
    check("dump without end marker is refused",
          raises(lambda: latency_stats.parse_probe_dump(dump.replace("# end\n", ""))),
          True)
    check("dump with a lost line is refused",
          raises(lambda: latency_stats.parse_probe_dump(dump.replace("1,655\n", ""))),
          True)
    check("file without a dump is refused",
          raises(lambda: latency_stats.parse_probe_dump("just a boot log")), True)


def check_runtime_watch():
    # PID 0x1F counts seconds since start, so a value that goes down is a
    # device that restarted, and 65535 is where it stops by design.
    watch = soak_test.RuntimeWatch()
    check("runtime first reading", watch.feed(0.0, 100), None)
    check("runtime prediction", watch.predicted_plateau_at, 65435.0)
    check("runtime steady", watch.feed(10.0, 110), None)
    check("runtime reset", watch.feed(20.0, 5), "reset")
    check("runtime reset counted", watch.resets, 1)

    watch = soak_test.RuntimeWatch()
    watch.feed(0.0, 65530)
    check("runtime plateau", watch.feed(5.0, 65535), "plateau")
    check("runtime stays on the plateau", watch.feed(15.0, 65535), None)
    check("runtime plateau time", watch.plateau_at, 5.0)

    watch = soak_test.RuntimeWatch()
    watch.feed(0.0, 100)
    check("runtime drift", watch.feed(10.0, 150), "drift")


def check_scenario_sequence():
    def obs(t, rpm=800, speed=0, mil=False, confirmed=(), pending=(),
            ff=None, ffr=None, ffs=None):
        return scenario_test.Obs(t, rpm, speed, mil, list(confirmed),
                                 list(pending), ff, ffr, ffs)

    seq = scenario_test.Sequencer(start=0.0)
    check("scenario clean", seq.feed(obs(1)), ["clean"])
    seq.feed(obs(2))
    seq.feed(obs(3))
    check("scenario idle after three rounds", seq.feed(obs(4)), ["idle"])
    seq.feed(obs(5, rpm=1200, speed=6))
    seq.feed(obs(6, rpm=1500, speed=11))
    check("scenario accelerate", seq.feed(obs(7, rpm=1900, speed=16)), ["accelerate"])
    got = seq.feed(obs(8, rpm=2100, speed=21, mil=True, confirmed=["P0301"],
                       ff="P0301", ffr=2050.0, ffs=20))
    check("scenario fault, MIL and freeze in one round", got, ["fault", "mil", "freeze"])
    frozen = dict(mil=True, confirmed=["P0301"], ff="P0301", ffr=2050.0, ffs=20)
    seq.feed(obs(9, rpm=2300, speed=26, **frozen))
    seq.feed(obs(10, rpm=2500, speed=31, **frozen))
    check("scenario frozen values hold",
          seq.feed(obs(11, rpm=2700, speed=36, **frozen)), ["frozen_holds"])
    check("scenario still waits for the clearing",
          seq.feed(obs(12, rpm=2700, speed=40, **frozen)), [])
    check("scenario cleared", seq.feed(obs(13, rpm=2700, speed=44)), ["cleared"])
    check("scenario finished", seq.done, True)
    check("scenario freeze taken at confirmation",
          seq.bracket_check().startswith("ok"), True)
    check("scenario live value moved",
          seq.constancy_check().startswith("ok"), True)

    late = scenario_test.Sequencer(start=0.0)
    late.feed(obs(1))
    check("scenario idle times out", late.expire(now=45.0), "idle")
    check("scenario records the failure", late.results["idle"][0], "FAIL")
    check("scenario skips what follows", late.results["cleared"][0], "skipped")


def main():
    # Single frame: supported PIDs, first block.
    check("payload of a single frame",
          elm327.payload("7E8 06 41 00 9E 7F 90 13"),
          [0x41, 0x00, 0x9E, 0x7F, 0x90, 0x13])

    # The three masks the device answered, against what the core builds.
    for base, response, want in (
            (0x00, "7E8 06 41 00 9E 7F 90 13", 0x9E7F9013),
            (0x20, "7E8 06 41 20 80 02 20 01", 0x80022001),
            (0x40, "7E8 06 41 40 44 00 00 10", 0x44000010)):
        data = elm327.payload(response)
        got = int.from_bytes(bytes(data[2:6]), "big")
        check("mask 0x%02X matches the device" % base, got, want)
        check("mask 0x%02X matches the core" % base, elm327.supported_mask(base), want)

    # Multi-frame: mode 0x03 with three confirmed DTCs, first frame plus one
    # consecutive frame, padded with 0x55 as ISO 15765-4 requires.
    mode_03 = "7E8 10 08 43 03 03 01 01 71\n7E8 21 04 20 55 55 55 55 55"
    check("payload of a multi-frame answer",
          elm327.payload(mode_03),
          [0x43, 0x03, 0x03, 0x01, 0x01, 0x71, 0x04, 0x20])
    check("confirmed DTC list", elm327.decode_dtc_list(mode_03),
          ["P0301", "P0171", "P0420"])
    check("pending DTC list",
          elm327.decode_dtc_list("7E8 06 47 02 01 28 05 00"),
          ["P0128", "P0500"])

    # The category lives in the top two bits of the high byte, so 0xC1 0x00 is
    # a network code and not a chassis one.
    check("U-category DTC", elm327.decode_dtc(0xC1, 0x00), "U0100")

    # VIN, first frame plus two consecutive frames.
    vin_response = ("7E8 10 14 49 02 01 57 56 57\n"
                    "7E8 21 5A 5A 5A 31 4B 5A 41\n"
                    "7E8 22 57 30 30 30 30 30 31")
    data = elm327.payload(vin_response)
    vin = "".join(chr(b) for b in data[3:] if 32 <= b < 127)
    check("VIN assembled from three frames", vin, "WVWZZZ1KZAW000001")

    # Conversion formulas, on bytes the device actually sent.
    check("coolant 0x96", elm327.value_of(elm327.SENSOR_BY_PID[0x05], [0x96]), 110)
    check("engine RPM 0x0C 0xA9",
          elm327.value_of(elm327.SENSOR_BY_PID[0x0C], [0x0C, 0xA9]), 810.25)
    check("module voltage 0x35 0xBC",
          elm327.value_of(elm327.SENSOR_BY_PID[0x42], [0x35, 0xBC]), 13.756)

    # A silent answer must decode to nothing rather than to a value.
    check("silent response", elm327.payload("NO DATA"), [])

    check("sensor table size", len(elm327.SENSORS), 21)

    check_classification()
    check_statistics()
    check_runtime_watch()
    check_scenario_sequence()

    print()
    if FAILURES:
        print("%d check(s) failed" % len(FAILURES))
        raise SystemExit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()
