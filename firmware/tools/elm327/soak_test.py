"""Test case T-03: read eight parameters in a loop, for half an hour or a day.

What is being looked for is a lost response, a device that reset on the way,
or a dropped link. The three are counted separately, because only the first
two say anything about the simulator:

  lost     the adapter was alive and the simulator did not answer
  reset    the run time since engine start (PID 0x1F) went backwards
  adapter  the adapter itself stopped answering, or the serial port failed

Every response goes to a CSV the moment it arrives, so a run that is cut short
keeps everything up to that point. A summary line is printed every hour.

    python soak_test.py COM7              half an hour
    python soak_test.py COM7 90           ninety minutes
    python soak_test.py COM7 --hours 24

PID 0x1F saturates at 65535 s, which is 18 h 12 min 15 s after power-up. From
then on it holds that value, which is the behaviour the standard asks for. The
script predicts the moment from the first reading and reports when it saw it.
"""

import argparse
import csv
import sys
import time

import serial

import elm327
import latency_stats

PIDS = (0x0C, 0x0D, 0x05, 0x04, 0x11, 0x10, 0x42, 0x1F)
RUNTIME_PID = 0x1F
RUNTIME_MAX = 65535
DRIFT_TOLERANCE_S = 5
REPORT_EVERY_S = 3600.0
RECONNECT_PAUSES = (2, 4, 8, 15, 30, 60)


class RuntimeWatch:
    """Follows PID 0x1F and reports what it does besides counting seconds.

    feed() returns None for an ordinary reading, or one of:
      "reset"    the value went down, so the device restarted
      "plateau"  the value reached 65535 for the first time
      "drift"    the value moved by a different amount than the clock did
    """

    def __init__(self):
        self.resets = 0
        self.plateau_at = None
        self.predicted_plateau_at = None
        self._t = None
        self._value = None

    def feed(self, t_s, value):
        if self._value is None:
            self._t, self._value = t_s, value
            self.predicted_plateau_at = t_s + (RUNTIME_MAX - value)
            if value == RUNTIME_MAX:
                self.plateau_at = t_s
            return None

        previous_t, previous = self._t, self._value
        self._t, self._value = t_s, value

        if value < previous:
            self.resets += 1
            # The clock starts over, so does the prediction.
            self.plateau_at = None
            self.predicted_plateau_at = t_s + (RUNTIME_MAX - value)
            return "reset"
        if value == RUNTIME_MAX:
            if self.plateau_at is None:
                self.plateau_at = t_s
                return "plateau"
            return None
        if abs((value - previous) - (t_s - previous_t)) > DRIFT_TOLERANCE_S:
            return "drift"
        return None


def hms(seconds):
    seconds = int(round(seconds))
    return "%d:%02d:%02d" % (seconds // 3600, seconds % 3600 // 60, seconds % 60)


def adapter_alive(elm):
    """Does the adapter still answer its own version query?"""
    try:
        answer, _ = elm.command("ATI", wait=3.0)
    except serial.SerialException:
        return False
    return bool(answer.strip())


def reconnect(port, deadline, record):
    """Reopen the adapter, pausing longer each time. None when time runs out."""
    attempt = 0
    while time.perf_counter() < deadline:
        pause = RECONNECT_PAUSES[min(attempt, len(RECONNECT_PAUSES) - 1)]
        time.sleep(pause)
        attempt += 1
        try:
            elm = elm327.connect(port)
            if adapter_alive(elm):
                return elm
            elm.close()
        except (serial.SerialException, OSError) as error:
            record("     reconnect attempt %d failed: %s" % (attempt, error))
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("port", nargs="?", default=elm327.DEFAULT_PORT)
    parser.add_argument("minutes", nargs="?", type=float, default=None)
    parser.add_argument("--hours", type=float, default=None)
    parser.add_argument("--csv", default="soak_test.csv")
    parser.add_argument("--log", default="soak_test.txt")
    args = parser.parse_args()

    if args.hours is not None:
        duration = args.hours * 3600
    elif args.minutes is not None:
        duration = args.minutes * 60
    else:
        duration = 30 * 60

    try:
        elm = elm327.connect(args.port)
    except (serial.SerialException, OSError) as error:
        print("cannot open %s: %s" % (args.port, error))
        return 1

    log = open(args.log, "w", encoding="utf-8")
    table = open(args.csv, "w", newline="", encoding="utf-8")
    rows = csv.writer(table)
    rows.writerow(("t_s", "pid", "ms", "outcome", "value"))

    def record(text):
        print(text)
        log.write(text + "\n")
        log.flush()

    record("T-03 started %s, running for %s"
           % (time.strftime("%Y-%m-%d %H:%M:%S"), hms(duration)))
    record("PIDs: %s" % ", ".join("0x%02X" % pid for pid in PIDS))
    for name, answer in elm327.identify(elm).items():
        record("  %-5s %s" % (name, answer.replace("\n", " | ")))
    record("-" * 60)

    watch = RuntimeWatch()
    requests = lost = gaps = cycles = 0
    gap_seconds = 0.0
    start = time.perf_counter()
    deadline = start + duration
    next_report = REPORT_EVERY_S
    aborted = False

    def link_down(reason):
        """Count the gap, reconnect, return the new client or None."""
        nonlocal gaps, gap_seconds
        gaps += 1
        began = time.perf_counter()
        record("  !! adapter gap at %s: %s" % (hms(began - start), reason))
        try:
            elm.close()
        except Exception:
            pass
        fresh = reconnect(args.port, deadline, record)
        length = time.perf_counter() - began
        gap_seconds += length
        if fresh:
            record("     link back after %.0f s" % length)
        return fresh

    try:
        while time.perf_counter() < deadline and not aborted:
            cycles += 1
            for pid in PIDS:
                now = time.perf_counter() - start
                try:
                    data, response, ms = elm327.read_pid(elm, pid)
                except (serial.SerialException, OSError) as error:
                    rows.writerow(("%.3f" % now, "%02X" % pid, "", "adapter", ""))
                    elm = link_down(str(error))
                    if elm is None:
                        aborted = True
                        break
                    continue

                requests += 1
                outcome = "data" if data else elm327.classify(response)
                value = ""
                if data:
                    value = elm327.value_of(elm327.SENSOR_BY_PID[pid], data)
                elif adapter_alive(elm):
                    # The adapter is fine and the simulator said nothing.
                    outcome = "lost"
                    lost += 1
                    record("  !! lost 01%02X at %s -> %r" % (pid, hms(now), response))
                else:
                    outcome = "adapter"
                rows.writerow(("%.3f" % now, "%02X" % pid, "%.1f" % ms, outcome, value))
                table.flush()

                if outcome == "adapter":
                    elm = link_down("no answer to ATI after %r" % response)
                    if elm is None:
                        aborted = True
                        break
                    continue

                if data and pid == RUNTIME_PID:
                    event = watch.feed(now, int(value))
                    if event == "reset":
                        record("  !! DEVICE RESET at %s, run time fell to %d s"
                               % (hms(now), int(value)))
                    elif event == "plateau":
                        record("  run time reached %d s at %s, predicted %s"
                               % (RUNTIME_MAX, hms(now), hms(watch.predicted_plateau_at)))
                    elif event == "drift":
                        record("  !! run time out of step with the clock at %s, now %d s"
                               % (hms(now), int(value)))

            elapsed = time.perf_counter() - start
            if elapsed >= next_report:
                record("  %s: %d cycles, %d requests, %d lost, %d resets, %d adapter gaps"
                       % (hms(elapsed), cycles, requests, lost, watch.resets, gaps))
                next_report += REPORT_EVERY_S
    except KeyboardInterrupt:
        record("  stopped by the operator")

    elapsed = time.perf_counter() - start
    try:
        if elm is not None:
            elm.close()
    except Exception:
        pass
    table.close()

    record("-" * 60)
    record("elapsed           %s" % hms(elapsed))
    record("cycles            %d" % cycles)
    record("requests          %d" % requests)
    record("lost responses    %d" % lost)
    record("device resets     %d" % watch.resets)
    record("adapter gaps      %d, %.0f s in total" % (gaps, gap_seconds))
    if watch.predicted_plateau_at is not None:
        if watch.plateau_at is not None:
            record("run time plateau  seen at %s, predicted %s"
                   % (hms(watch.plateau_at), hms(watch.predicted_plateau_at)))
        elif watch.predicted_plateau_at <= elapsed:
            record("run time plateau  NOT SEEN, predicted %s" % hms(watch.predicted_plateau_at))
        else:
            record("run time plateau  not reached in this run, predicted %s"
                   % hms(watch.predicted_plateau_at))
    try:
        stats = latency_stats.summarize(
            latency_stats.read_csv_column(args.csv, "ms", {"outcome": "data"}))
        record("time per request, as the tool sees it:")
        record(latency_stats.format_summary(stats, "ms"))
    except ValueError:
        pass
    if aborted:
        record("the adapter did not come back before the run time ended")
    passed = lost == 0 and watch.resets == 0 and requests > 0
    record("RESULT: %s" % ("pass" if passed else "FAIL, see above"))
    log.close()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
