"""Scripted scenario: idle, acceleration, fault, MIL, freeze frame, clearing.

The script polls the simulator the way a scan tool would and writes down the
moment each stage becomes visible on the bus. Two stages need a hand on the
device, and the script says when:

  1. selecting the Drive profile in Settings
  2. raising P0301 to Confirmed on the DTC screen

Everything else is observed, not commanded, except the two mode 0x04 requests
that clear the fault memory at the start and at the end. The first one is
there because the device boots into its factory scenario, which already has
three confirmed codes and the MIL on.

Confirm the code while the speed is still climbing, inside the first thirty
seconds of the drive cycle. Then the frozen speed visibly differs from the
live one, which is the point of a freeze frame.

    python scenario_test.py COM7

Writes scenario_test.txt. The exit code is the number of failed steps.
"""

import sys
import time
from collections import namedtuple

import serial

import elm327

LOG = "scenario_test.txt"

Obs = namedtuple("Obs", "t rpm speed mil confirmed pending ff_dtc ff_rpm ff_speed")

# (name, timeout in seconds). The order is the expected sequence.
STEPS = (
    ("clean", 10.0),
    ("idle", 30.0),
    ("accelerate", 180.0),
    ("fault", 180.0),
    ("mil", 10.0),
    ("freeze", 10.0),
    ("frozen_holds", 30.0),
    ("cleared", 10.0),
)

PROMPTS = {
    "accelerate": "ON THE DEVICE: Settings -> Profile -> Drive",
    "fault": "ON THE DEVICE: DTC screen -> raise P0301 to Confirmed, now, "
             "while the speed is still rising",
}

ROUNDS_IN_A_ROW = 3
MIN_ACCEL_SPEED = 10
LIVE_MOVE_NEEDED = 3


def _is_clean(obs):
    return (not obs.confirmed and not obs.pending and not obs.mil
            and obs.ff_rpm is None)


class Sequencer:
    """Walks the expected sequence, fed one observation per polling round.

    No I/O in here, so it can be checked against made-up observations.
    """

    def __init__(self, start):
        self.results = {}
        self.notes = []
        self._index = 0
        self._entered = start
        self._streak = 0
        self._last = None
        self._before_fault = None
        self._at_fault = None
        self._frozen = None
        self._live_seen = []
        self.fault_code = None

    @property
    def current(self):
        return STEPS[self._index][0] if self._index < len(STEPS) else "done"

    @property
    def done(self):
        return self._index >= len(STEPS)

    def _pass(self, t):
        self.results[self.current] = ("pass", t)
        self._index += 1
        self._entered = t
        self._streak = 0

    def expire(self, now):
        """Fail the current step if its time is up. Returns its name, or None."""
        if self.done:
            return None
        name, timeout = STEPS[self._index]
        if now - self._entered <= timeout:
            return None
        self.results[name] = ("FAIL", now)
        for later, _ in STEPS[self._index + 1:]:
            # The final clearing is still attempted by the caller.
            self.results[later] = ("skipped", now)
        self._index = len(STEPS)
        return name

    def feed(self, obs):
        """Returns the names of the steps this observation completed."""
        passed = []
        if obs.pending and (self._last is None or obs.pending != self._last.pending):
            self.notes.append((obs.t, "pending list is now %s" % ", ".join(obs.pending)))

        advancing = True
        while advancing and not self.done:
            advancing = False
            name = self.current

            if name in ("clean", "cleared"):
                ok = _is_clean(obs)

            elif name == "idle":
                self._streak = self._streak + 1 if (
                    obs.speed == 0 and obs.rpm is not None
                    and 700 <= obs.rpm <= 900) else 0
                ok = self._streak >= ROUNDS_IN_A_ROW

            elif name == "accelerate":
                rising = (self._last is not None and obs.speed is not None
                          and self._last.speed is not None
                          and obs.speed > self._last.speed)
                self._streak = self._streak + 1 if rising else 0
                ok = self._streak >= ROUNDS_IN_A_ROW and obs.speed >= MIN_ACCEL_SPEED

            elif name == "fault":
                ok = bool(obs.confirmed)
                if ok:
                    self.fault_code = obs.confirmed[0]
                    self._before_fault = self._last
                    self._at_fault = obs

            elif name == "mil":
                ok = bool(obs.mil)

            elif name == "freeze":
                ok = (obs.ff_dtc == self.fault_code and obs.ff_rpm is not None
                      and obs.ff_speed is not None)
                if ok:
                    self._frozen = (obs.ff_rpm, obs.ff_speed)
                    self._live_seen = [obs.speed]
                    self._streak = 0

            elif name == "frozen_holds":
                if (obs.ff_rpm, obs.ff_speed) == self._frozen:
                    self._streak += 1
                    self._live_seen.append(obs.speed)
                else:
                    self._streak = 0
                    self.notes.append((obs.t, "FROZEN VALUES CHANGED: rpm %s, speed %s"
                                       % (obs.ff_rpm, obs.ff_speed)))
                ok = self._streak >= ROUNDS_IN_A_ROW

            else:
                ok = False

            if ok:
                passed.append(name)
                self._pass(obs.t)
                # A confirmed code, the MIL and the freeze frame all show up
                # in the same round, so those three chain. Every other step
                # counts rounds or waits for the script, and starts on the
                # next observation.
                advancing = name in ("fault", "mil")

        self._last = obs
        return passed

    def bracket_check(self):
        """Was the frozen speed taken at the moment of confirmation?"""
        if self._frozen is None or self._at_fault is None:
            return "not checked"
        frozen_speed = self._frozen[1]
        after = self._at_fault.speed
        before = self._before_fault.speed if self._before_fault else after
        if before is None or after is None:
            return "not checked"
        low, high = min(before, after) - 1, max(before, after) + 1
        if low <= frozen_speed <= high:
            return "ok, frozen %s km/h lies between live %s and %s" % (frozen_speed, before, after)
        return "FAIL, frozen %s km/h is outside live %s to %s" % (frozen_speed, before, after)

    def constancy_check(self):
        """Did the live value move while the frozen one stood still?"""
        live = [v for v in self._live_seen if v is not None]
        if self._frozen is None or len(live) < 2:
            return "not checked"
        moved = max(live) - min(live)
        if moved >= LIVE_MOVE_NEEDED:
            return "ok, live speed moved by %s km/h while the frozen one held" % moved
        return "not demonstrated: live value did not move"


def _number(elm, pid, mode=0x01, frame=None):
    data, _, _ = elm327.read_pid(elm, pid, mode=mode, frame=frame)
    if not data:
        return None
    return elm327.value_of(elm327.SENSOR_BY_PID[pid], data)


def observe(elm, start):
    """One polling round: eight requests."""
    rpm = _number(elm, 0x0C)
    speed = _number(elm, 0x0D)
    status, _, _ = elm327.read_pid(elm, 0x01)
    mil = bool(status and status[0] & 0x80)
    confirmed = elm327.decode_dtc_list(elm.command("03", wait=6.0)[0])
    pending = elm327.decode_dtc_list(elm.command("07", wait=6.0)[0])
    cause, _, _ = elm327.read_pid(elm, 0x02, mode=0x02, frame=0)
    ff_dtc = None
    if len(cause) >= 2 and (cause[0] or cause[1]):
        ff_dtc = elm327.decode_dtc(cause[0], cause[1])
    ff_rpm = _number(elm, 0x0C, mode=0x02, frame=0)
    ff_speed = _number(elm, 0x0D, mode=0x02, frame=0)
    if speed is not None:
        speed = int(speed)
    if ff_speed is not None:
        ff_speed = int(ff_speed)
    return Obs(time.perf_counter() - start, rpm, speed, mil, confirmed, pending,
               ff_dtc, ff_rpm, ff_speed)


def main():
    port = elm327.port_from_argv(sys.argv)
    try:
        elm = elm327.connect(port)
    except (serial.SerialException, OSError) as error:
        print("cannot open %s: %s" % (port, error))
        return 1

    log = open(LOG, "w", encoding="utf-8")

    def record(text=""):
        print(text)
        log.write(text + "\n")
        log.flush()

    record("scenario test started %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    for name, answer in elm327.identify(elm).items():
        record("  %-5s %s" % (name, answer.replace("\n", " | ")))
    record("-" * 64)

    start = time.perf_counter()
    answer, _ = elm.command("04", wait=6.0)
    record("%7.1f s  sent mode 0x04 to start from an empty fault memory -> %s"
           % (0.0, answer.replace("\n", " | ")))

    seq = Sequencer(start=0.0)
    prompted = set()
    cleared_sent = False
    try:
        while not seq.done:
            name = seq.current
            if name in PROMPTS and name not in prompted:
                prompted.add(name)
                record()
                record(">>> %s" % PROMPTS[name])
                record()
            if name == "cleared" and not cleared_sent:
                cleared_sent = True
                answer, _ = elm.command("04", wait=6.0)
                record("%7.1f s  sent mode 0x04 -> %s"
                       % (time.perf_counter() - start, answer.replace("\n", " | ")))

            obs = observe(elm, start)
            record("%7.1f s  rpm %-7s speed %-4s MIL %-3s confirmed %-18s frozen %s"
                   % (obs.t, obs.rpm, obs.speed, "on" if obs.mil else "off",
                      ",".join(obs.confirmed) or "-",
                      "-" if obs.ff_speed is None
                      else "%s rpm, %s km/h (%s)" % (obs.ff_rpm, obs.ff_speed, obs.ff_dtc)))
            for done in seq.feed(obs):
                record("%7.1f s  ==> %s" % (obs.t, done))
            late = seq.expire(obs.t)
            if late:
                record("%7.1f s  ==> %s TIMED OUT" % (obs.t, late))
    except KeyboardInterrupt:
        record("stopped by the operator")
    except (serial.SerialException, OSError) as error:
        record("link lost: %s" % error)

    # Leave the device with an empty fault memory whatever happened above.
    if not cleared_sent:
        try:
            elm.command("04", wait=6.0)
            record("sent mode 0x04 to leave the fault memory empty")
        except Exception:
            pass
    try:
        elm.close()
    except Exception:
        pass

    record("-" * 64)
    record("%-14s %-10s %s" % ("step", "result", "at"))
    failed = 0
    for name, _ in STEPS:
        result, at = seq.results.get(name, ("not reached", None))
        if result != "pass":
            failed += 1
        record("%-14s %-10s %s" % (name, result, "" if at is None else "%.1f s" % at))
    record()
    record("freeze frame taken at confirmation   %s" % seq.bracket_check())
    record("freeze frame holds while live moves  %s" % seq.constancy_check())
    if seq.bracket_check().startswith("FAIL"):
        failed += 1
    for at, note in seq.notes:
        record("note %7.1f s  %s" % (at, note))
    record()
    record("RESULT: %s" % ("pass" if failed == 0 else "FAIL, %d step(s)" % failed))
    log.close()
    return failed


if __name__ == "__main__":
    sys.exit(main())
