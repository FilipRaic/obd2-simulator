"""Send the same request many times and time each one from the PC.

Two uses. The CSV it writes is the time a diagnostic tool waits for an answer,
which the adapter dominates: about 200 ms over Bluetooth, 5 to 20 ms wired.
And it is the traffic source for the firmware's own latency probe (the
custom-board-latency build), which timestamps the same requests from inside
the device.

    python latency_run.py COM7 --count 10000
    python latency_run.py COM7 --count 1000 --request 0902 --csv vin.csv

Feed the CSV to latency_stats.py.
"""

import argparse
import csv
import sys
import time

import serial

import elm327


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("port", nargs="?", default=elm327.DEFAULT_PORT)
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--request", default="010C",
                        help="hex request without spaces, e.g. 010C, 0902, 03")
    parser.add_argument("--csv", default="latency_pc.csv")
    parser.add_argument("--gap-ms", type=float, default=0.0,
                        help="pause between requests")
    args = parser.parse_args()

    try:
        elm = elm327.connect(args.port)
    except (serial.SerialException, OSError) as error:
        print("cannot open %s: %s" % (args.port, error))
        return 1

    print("request %s, %d times, writing %s" % (args.request, args.count, args.csv))
    counts = {}
    begin = time.perf_counter()
    with open(args.csv, "w", newline="", encoding="utf-8") as table:
        rows = csv.writer(table)
        rows.writerow(("i", "ms", "outcome"))
        try:
            for i in range(args.count):
                response, ms = elm.command(args.request, wait=5.0)
                outcome = elm327.classify(response)
                counts[outcome] = counts.get(outcome, 0) + 1
                rows.writerow((i, "%.2f" % ms, outcome))
                if (i + 1) % 100 == 0:
                    table.flush()
                if (i + 1) % 500 == 0:
                    print("  %6d / %d, %.0f s" % (i + 1, args.count,
                                                 time.perf_counter() - begin))
                if args.gap_ms:
                    time.sleep(args.gap_ms / 1000.0)
        except KeyboardInterrupt:
            print("stopped by the operator, rows so far are kept")
        except (serial.SerialException, OSError) as error:
            print("link lost: %s, rows so far are kept" % error)

    try:
        elm.close()
    except Exception:
        pass

    elapsed = time.perf_counter() - begin
    total = sum(counts.values())
    print("-" * 40)
    print("sent      %d in %.0f s, %.2f requests/s"
          % (total, elapsed, total / elapsed if elapsed else 0))
    for outcome in sorted(counts):
        print("%-9s %d" % (outcome, counts[outcome]))
    return 0 if total and counts.get("data", 0) == total else 1


if __name__ == "__main__":
    sys.exit(main())
