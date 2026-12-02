# ELM327 test tools

Scripts that drive a commercial ELM327 diagnostic adapter against the simulator
and print what comes back. They are how the test cases were
actually executed on the assembled v0.7 board on 22.08.2026.

Nothing here is part of the firmware, and nothing here talks to the board
directly. The only link is the OBD-II connector: the PC drives the adapter, the
adapter drives the CAN bus, the simulator answers. Everything below therefore
measures the device the way a workshop would.

The one exception is `latency_stats.py`, which can also read the dump of the
firmware's own latency probe. That dump comes over the UART header J6 from the
`custom-board-latency` build, see [`../README.md`](../README.md).

## Requirements

- An ELM327 adapter, USB or Bluetooth. A Bluetooth one pairs as an **outgoing**
  COM port. Windows creates two ports per pairing, incoming and outgoing, and
  only the outgoing one reaches the adapter.
- `pyserial`. `matplotlib` only for the figures `latency_stats.py --png` draws.
- The adapter powers itself from pin 16 of the connector, so the board has to be
  running before the adapter can even be paired.

A wired adapter that does not answer at the default 38400 baud, typically one
with a genuine STN chip at 115200, is selected with an environment variable:
`set ELM327_BAUD=115200` in cmd, `$env:ELM327_BAUD = "115200"` in PowerShell.

Every script takes the port as its first argument and falls back to `COM5`:

```
python check_link.py COM7
```

## Before measuring anything

1. Power the board from a USB-C charger whose label **explicitly lists 12 V**.
   A charger without that profile leaves the board on 9 V or 5 V, where it
   resets periodically.
2. Check that the home screen says `CAN OK`.
3. Plug the adapter in and let the link come up.
4. For anything that compares values against the screen, switch the device to
   the **Manual** profile. In Idle the simulation model rewrites 11 of the 21
   parameters every 100 ms.

## The scripts

| Script | What it does | Test case |
|---|---|---|
| `elm327.py` | Shared library: adapter client, ISO-TP payload assembly, PID and DTC decoding, the 21-parameter table | - |
| `check_link.py` | Adapter version, negotiated protocol, supported-PID mask against what the protocol core builds | T-01 |
| `service_tests.py` | Supported-PID masks, reference trace, pending DTCs, VIN, unsupported mode. Writes `service_tests.txt` | T-01, T-05, T-07, T-08 |
| `read_sensors.py` | All 21 parameters decoded, formatted for line-by-line comparison with the sensor screen | T-02 |
| `read_dtcs.py` | MIL state, confirmed list, pending list. Run it after each step while walking a code up and down on the device | T-04 |
| `clear_dtcs.py` | Mode 0x04, then proof the bank is empty and the MIL is off. Also shows silence versus negative response | T-06 |
| `freeze_frame.py` | Live values against the frozen snapshot | T-09 |
| `soak_test.py` | Eight parameters in a loop, half an hour by default, `--hours 24` for a day. Counts lost responses, device resets and adapter gaps separately, and watches the run time counter reach its ceiling. Writes `soak_test.txt` and `soak_test.csv` | T-03 |
| `scenario_test.py` | Idle, acceleration, fault, MIL, freeze frame, clearing: logs the moment each stage becomes visible on the bus. Two stages need a hand on the device and the script says when. Writes `scenario_test.txt` | - |
| `latency_run.py` | The same request N times, each timed from the PC, to a CSV. Also the traffic source for the firmware's latency probe | - |
| `latency_stats.py` | Mean, median, standard deviation, minimum, maximum, 95th and 99th percentile, with a histogram and a cumulative plot. Reads the CSV above or the probe's dump. No hardware | - |
| `reconnect_test.py` | Watches the link fall and return while the tool is unplugged and plugged back in. Writes `reconnect_test.txt` | T-10 |
| `response_time.py` | Upper bound on the response time by tightening the adapter's own timeout. Writes `response_time.txt` | NZ-5 |
| `throughput.py` | Requests per second, bounded by the adapter rather than the device | - |
| `bus_traffic.py` | Keeps the bus busy while something else is being measured | T-11 and any bench measurement |
| `profile_check.py` | Proves the Manual profile freezes the values | - |
| `selftest.py` | Checks the decoders and every pure function above against recorded responses. No hardware | - |

## Order that works

```
python check_link.py            # link is up, mask matches the core
python service_tests.py         # T-01, T-05, T-07, T-08 and the reference trace
python read_sensors.py          # T-02, compare against the screen, Manual profile
python read_dtcs.py             # T-04, once per step while walking a code
python soak_test.py             # T-03, half an hour
python response_time.py         # NZ-5
python clear_dtcs.py            # T-06, this one clears the bank
python freeze_frame.py          # T-09, after re-confirming a DTC
python reconnect_test.py        # T-10
```

`clear_dtcs.py` changes the state of the device, and it has to run before
`freeze_frame.py`, because a freeze frame is captured only on the **first**
confirmation while no valid frame exists. Nothing is written to flash, so a
reset restores the factory scenario.

## The longer runs

```
python soak_test.py COM7 --hours 24
python scenario_test.py COM7
python latency_run.py COM7 --count 10000 --csv latency_pc.csv
python latency_stats.py latency_pc.csv --unit ms --png latency_pc
```

**`soak_test.py`** tells three failures apart, because only two of them are
the simulator's. A *lost* response is a request the simulator did not answer
while the adapter was demonstrably alive. A *reset* is the run time counter
going backwards. An *adapter gap* is the adapter or the serial port going
away, after which the script reconnects and carries on. The result is `pass`
when there are no lost responses and no resets.

The run time counter, PID 0x1F, stops at 65535 s, which is 18 h 12 min 15 s
after power-up, and holds that value. That is the behaviour the standard asks
for. Power-cycle the board right before a 24 hour run and the script will
report the plateau at the moment it predicted.

Before a long run, stop the PC from sleeping and turn off USB selective
suspend, otherwise the port disappears the first time the machine idles.

**`scenario_test.py`** clears the fault memory first, because the device boots
into a scenario that already has three confirmed codes. Confirm the fault
while the speed is still rising, in the first thirty seconds of the drive
cycle, so that the frozen speed visibly differs from the live one.

**`latency_run.py`** measures the time a tool waits. That is a property of the
adapter. The device's own figure comes from the latency probe.

## Two things worth knowing before reading the numbers

**The adapter, not the device, sets the pace.** Over Bluetooth every request
costs about 200 ms of link latency, and the spread over hundreds of requests is
a few milliseconds. Whatever `throughput.py` prints is a property of the
adapter. The device's own response time is two orders of magnitude smaller and
is measured by `response_time.py`, which tightens the adapter's timeout until
answers start to go missing.

**The screen rounds, the bus does not.** The device shows the internal
floating-point value to a fixed number of decimals, while the bus carries the
value quantised by the conversion formula of the standard. A coolant reading of
110.9 on the screen arrives as 110 on the bus, because the formula's resolution
is 1 °C. `read_sensors.py` prints that resolution next to every row, and a
difference of up to one step is the expected result, not a fault.

## What was measured with these on 22.08.2026.

All eleven test cases of table 14 passed. T-10 was stopped after three cycles
rather than ten, deliberately: J1962 is soldered straight to the board with no
enclosure to take the extraction force.

Highlights, with the raw bytes kept in the project notes rather than here:

- 8840 consecutive requests over 30 minutes, **zero lost responses, zero link
  drops**.
- The device's frame counters agreed with the count kept on the PC **to the
  frame**, once flow-control frames and consecutive frames were accounted for.
- Response time **under 8 ms**, against the 50 ms the standard allows.
- Segmentation moves between services as payload length changes, which is
  visible live by walking one DTC between pending and confirmed.
