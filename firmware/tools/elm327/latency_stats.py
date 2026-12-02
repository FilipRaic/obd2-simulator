"""Statistics over a set of response times, and the two figures that go with it.

Reads either of two inputs and tells them apart by content:

  a latency-probe dump   printed by the custom-board-latency firmware over the
                         UART console, one interval per line in microseconds
  a CSV                  written by latency_run.py or soak_test.py, with the
                         time each request took as seen from the PC

The two measure different things and must not be mixed. The dump is the time
the device needs to turn a request into a response. The CSV is the time a
diagnostic tool waits, which the adapter dominates.

    python latency_stats.py probe.txt --kind 0 --unit us --png idle
    python latency_stats.py latency_pc.csv --unit ms

Definitions, fixed so that two people get the same numbers:
  sd           sample standard deviation
  percentiles  nearest rank: sort ascending, take element ceil(p/100 * n) - 1
"""

import argparse
import csv
import math
import re
import statistics
import sys

PROBE_MARKER = "# latency-probe v1"
KIND_NAMES = {0: "single frame", 1: "first frame",
              2: "consecutive frame after flow control", 3: "other"}

_SAMPLE = re.compile(r"^(\d),(\d+)$")
_COUNTS = re.compile(r"(\w+) (\d+)")
# uart_console.py puts the PC's time in front of every logged line.
_TIME_PREFIX = re.compile(r"^\d\d:\d\d:\d\d\s+")


def percentile(ordered, p):
    """Nearest-rank percentile of an already sorted list."""
    index = max(0, math.ceil(p / 100.0 * len(ordered)) - 1)
    return ordered[index]


def summarize(values):
    """n, mean, median, sd, min, max, p95 and p99 of a list of numbers."""
    if not values:
        raise ValueError("no samples")
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "mean": statistics.fmean(ordered),
        "median": statistics.median(ordered),
        "sd": statistics.stdev(ordered) if len(ordered) > 1 else 0.0,
        "min": ordered[0],
        "max": ordered[-1],
        "p95": percentile(ordered, 95),
        "p99": percentile(ordered, 99),
    }


def parse_probe_dump(text):
    """Header fields and (kind, microseconds) pairs out of a console capture.

    Everything before the marker is ignored, so a whole boot log can be passed
    in. A capture that was cut short, or that lost a line on the way, is
    refused: the header says how many samples were sent and the count has to
    match.
    """
    lines = [_TIME_PREFIX.sub("", line.strip())
             for line in text.replace("\r", "\n").split("\n")]
    start = None
    for i, line in enumerate(lines):
        if PROBE_MARKER in line:
            start = i
    if start is None:
        raise ValueError("no latency-probe dump in this file")

    meta = {}
    samples = []
    ended = False
    for line in lines[start + 1:]:
        if line.startswith("# build"):
            meta["build"] = line[len("# build"):].strip()
        elif line.startswith("# samples"):
            for key, value in _COUNTS.findall(line[1:]):
                meta[key] = int(value)
        elif line.startswith("# end"):
            ended = True
            break
        else:
            match = _SAMPLE.match(line)
            if match:
                samples.append((int(match.group(1)), int(match.group(2))))
    if not ended:
        raise ValueError("dump has no '# end' line, the capture was cut short")
    if "samples" not in meta:
        raise ValueError("dump has no '# samples' header line")
    if len(samples) != meta["samples"]:
        raise ValueError("header announces %d samples, %d arrived"
                         % (meta["samples"], len(samples)))
    return meta, samples


def read_csv_column(path, column, where=None):
    """One numeric column of a CSV, optionally only rows matching `where`."""
    out = []
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if where and any(row.get(k) != v for k, v in where.items()):
                continue
            try:
                out.append(float(row[column]))
            except (KeyError, ValueError):
                continue
    return out


def format_summary(stats, unit):
    rows = (("samples", "%d" % stats["n"]),
            ("mean", "%.1f %s" % (stats["mean"], unit)),
            ("median", "%.1f %s" % (stats["median"], unit)),
            ("std deviation", "%.1f %s" % (stats["sd"], unit)),
            ("minimum", "%.1f %s" % (stats["min"], unit)),
            ("maximum", "%.1f %s" % (stats["max"], unit)),
            ("95th percentile", "%.1f %s" % (stats["p95"], unit)),
            ("99th percentile", "%.1f %s" % (stats["p99"], unit)))
    return "\n".join("%-16s %s" % row for row in rows)


def write_figures(values, unit, prefix, title):
    """Histogram and cumulative distribution. matplotlib is needed only here."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ordered = sorted(values)
    # A handful of outliers would squeeze the whole histogram into one bin, so
    # the axis stops at the 99.9th percentile and the title says how many
    # samples lie beyond it. The cumulative plot shows all of them.
    limit = percentile(ordered, 99.9)
    shown = [v for v in ordered if v <= limit]
    beyond = len(ordered) - len(shown)

    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.hist(shown, bins=100, color="#2f6f9f")
    ax.set_xlabel("response time [%s]" % unit)
    ax.set_ylabel("number of responses")
    note = ", %d beyond the axis" % beyond if beyond else ""
    ax.set_title("%s, n = %d%s" % (title, len(ordered), note))
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(prefix + "-hist.png", dpi=200)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 4.5))
    share = [(i + 1) / len(ordered) * 100 for i in range(len(ordered))]
    ax.plot(ordered, share, color="#2f6f9f")
    for p in (50, 95, 99):
        ax.axhline(p, color="#999999", linewidth=0.6, linestyle="--")
    ax.set_xlabel("response time [%s]" % unit)
    ax.set_ylabel("share of responses [%]")
    ax.set_title("%s, cumulative distribution" % title)
    ax.set_xscale("log")
    ax.grid(True, which="both", alpha=0.3)
    fig.tight_layout()
    fig.savefig(prefix + "-cdf.png", dpi=200)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("path")
    parser.add_argument("--kind", type=int, default=0,
                        help="probe dump only: 0 single, 1 first, 2 consecutive, 3 other")
    parser.add_argument("--column", default="ms", help="CSV only: column to read")
    parser.add_argument("--outcome", default="data",
                        help="CSV only: keep rows with this outcome, '' for all")
    parser.add_argument("--unit", default=None, help="unit to print, us or ms")
    parser.add_argument("--png", default=None, metavar="PREFIX",
                        help="write PREFIX-hist.png and PREFIX-cdf.png")
    args = parser.parse_args()

    with open(args.path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()

    try:
        if PROBE_MARKER in text:
            meta, samples = parse_probe_dump(text)
            values = [float(us) for kind, us in samples if kind == args.kind]
            unit = args.unit or "us"
            title = "Device processing time, %s" % KIND_NAMES.get(args.kind, "?")
            print("source           latency probe, build %s" % meta.get("build", "?"))
            print("in the dump      %d samples, %d dropped, %d saturated, %d unstamped"
                  % (meta["samples"], meta.get("dropped", 0),
                     meta.get("saturated", 0), meta.get("unstamped", 0)))
            print("kind             %d, %s" % (args.kind, KIND_NAMES.get(args.kind, "?")))
        else:
            where = {"outcome": args.outcome} if args.outcome else None
            values = read_csv_column(args.path, args.column, where)
            unit = args.unit or "ms"
            title = "Time seen by the diagnostic tool"
            print("source           CSV column '%s'%s"
                  % (args.column, ", outcome '%s'" % args.outcome if args.outcome else ""))
        stats = summarize(values)
    except ValueError as error:
        print("cannot use %s: %s" % (args.path, error))
        return 1

    print(format_summary(stats, unit))
    if args.png:
        try:
            write_figures(values, unit, args.png, title)
        except ImportError:
            print("figures need matplotlib: python -m pip install matplotlib")
            return 1
        print("figures          %s-hist.png, %s-cdf.png" % (args.png, args.png))
    return 0


if __name__ == "__main__":
    sys.exit(main())
