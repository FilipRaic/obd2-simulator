"""Log the board's UART0 console, header J6, and optionally send characters.

For a USB-serial converter wired to J6. Unlike capture_boot.py, which waits
for the board's own USB port to come and go, a converter stays enumerated the
whole time, so one open is enough.

    python uart_console.py COM9 --log boot.txt
    python uart_console.py COM9 --log boot.txt --seconds 30
    python uart_console.py COM9 --log probe.txt --send d --until "# end" --seconds 60

Start it first, then power the board, to catch the boot log from its first
line. Ctrl+C stops it. Lines go to the screen as they are, and to the log with
the PC's time in front of each.
"""

import argparse
import sys
import time

import serial


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("port")
    parser.add_argument("--log", required=True)
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--send", default=None,
                        help="characters to send one second after opening")
    parser.add_argument("--until", default=None,
                        help="stop when a line contains this text")
    parser.add_argument("--seconds", type=float, default=None,
                        help="stop after this long")
    parser.add_argument("--raw", action="store_true",
                        help="no time prefix in the log, for files other tools parse")
    args = parser.parse_args()

    # Opened without toggling DTR or RTS. A bare three-wire link does not
    # carry them, but a converter module might, and nothing here should reset
    # anything.
    port = serial.Serial()
    port.port = args.port
    port.baudrate = args.baud
    port.timeout = 0.1
    port.dtr = False
    port.rts = False
    try:
        port.open()
    except (serial.SerialException, OSError) as error:
        print("cannot open %s: %s" % (args.port, error))
        return 1

    start = time.perf_counter()
    sent = args.send is None
    found = False
    pending = b""
    with open(args.log, "w", encoding="utf-8", newline="\n") as log:
        try:
            while True:
                elapsed = time.perf_counter() - start
                if args.seconds is not None and elapsed >= args.seconds:
                    break
                if not sent and elapsed >= 1.0:
                    port.write(args.send.encode("ascii"))
                    sent = True
                chunk = port.read(4096)
                if not chunk:
                    continue
                pending += chunk
                while b"\n" in pending:
                    raw, pending = pending.split(b"\n", 1)
                    line = raw.decode("utf-8", "replace").rstrip("\r")
                    print(line)
                    if args.raw:
                        log.write(line + "\n")
                    else:
                        log.write("%s  %s\n" % (time.strftime("%H:%M:%S"), line))
                    log.flush()
                    if args.until and args.until in line:
                        found = True
                if found:
                    break
        except KeyboardInterrupt:
            pass
        if pending:
            line = pending.decode("utf-8", "replace")
            print(line)
            log.write(line + "\n")
    port.close()

    if args.until and not found:
        print("'%s' was not seen" % args.until)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
