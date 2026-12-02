# Bring-up tools

Helpers used while putting the assembled v0.7 board into service. Nothing here
is part of the shipped firmware.

The ordinary way to flash the board is the one on the **Firmware** page of the
repository wiki, over USB-C with PlatformIO. Everything in this directory exists for when that path is
unavailable or when it does not say enough.

| Item | What it is | When it is used |
|---|---|---|
| `elm327/` | Scripts that drive a commercial ELM327 adapter against the simulator and print what comes back, from a one-line link check to the endurance, scenario and latency runs. How the test cases were executed on the assembled board. Has its own [`README.md`](elm327/README.md) | after the board answers at all, to prove that it answers *correctly* |
| `uart_console.py` | Logs the UART0 console on header J6 to a file and can send characters to it | whenever a USB-serial converter on J6 is the link to the board |
| `flash_jtag.py` | Flashes over USB-C without letting esptool reconfigure the port. On USB-Serial-JTAG the DTR and RTS lines drive the internal reset and IO0, and esptool's own open sequence knocks the chip back out of download mode | whenever the USB-C path is the one in use. See the last section of this file |
| `capture_boot.py` | Waits for the board's USB CDC port to appear and logs everything it says, reopening the port as often as needed | USB-C only. Run it **first**, then power-cycle. A chip rebooting in a loop is captured too, which a plain monitor misses |

## Why go through J6 at all

The board can be flashed over USB-C through the ESP32-S3's own USB-Serial-JTAG,
and that is the documented path in `platformio.ini`. Two things make J6 the
better place to stand during bring-up, and the only one on a board whose USB-C
data path does not work:

1. **The panic text never arrives over USB-C.** The Arduino ESP32 SDK sets
   `CONFIG_ESP_CONSOLE_UART_DEFAULT=y` with USB-Serial-JTAG only as the
   *secondary* console. The panic handler writes to the **primary** one, so the
   Guru Meditation line and the backtrace go out on UART0, header J6. Over
   USB-C only whatever fits the 64-byte FIFO between host polls survives, which
   is how a boot log ends in a meaningless fragment like `fcebc50`.
   (`src/hal/crash_report.cpp` is the other half of the answer: it reads the
   core dump back out of flash on the next boot, and needs no adapter.)
2. **The USB-C data path depends on the mux U9.** If that part is not fitted
   or does not conduct, the PC does not see the board at all.

J6 sidesteps both. It carries `TXD0`, `RXD0` and `GND` and nothing else.

## Pinout of J6

| Pin | Net | GPIO | Direction |
|---|---|---|---|
| 1 (square pad) | `TXD0` | 43 | board → PC |
| 2 | `RXD0` | 44 | PC → board |
| 3 | `GND` | - | - |

Any 3,3 V USB-serial converter will do: a CP2102, a CH340 or an FT232 module.
Converter RX to J6 pin 1, converter TX to J6 pin 2, grounds together. Do not
connect the converter's supply pin.

**Check the converter's logic level first.** The ESP32-S3 is a 3,3 V part and
is not 5 V tolerant. Pin 2 is an input into it, so a 5 V converter needs a
divider on that line, or a converter with a 3,3 V / 5 V switch set to 3,3 V.
Pin 1 is an output from the board and is safe either way, since a 5 V receiver
reads 3,3 V as a high. Many cheap modules are labelled 3,3 V but drive 5 V on
TX, so measure it rather than trusting the silkscreen.

### An Arduino Nano as the converter

A Nano V3 works, with two things to know.

**It cannot run a pass-through sketch.** The board has one hardware UART,
shared between the ATmega328P and the on-board USB chip, so there is nothing
left to bridge to. Use the USB chip directly instead: tie the Nano's `RST` pin
to `GND`. That holds the microcontroller in reset with its pins floating, and
the USB chip owns `RX0` and `TX1` alone.

With the microcontroller in reset the pin labels read from *its* point of
view, so the wiring is straight, not crossed:

| J6 | Nano |
|---|---|
| pin 1, `TXD0` | `TX1` |
| pin 2, `RXD0` | `RX0`, **through a divider** |
| pin 3, `GND` | `GND` |

**It is a 5 V board.** Measure `RX0` against GND with the Nano plugged in and
`RST` tied low: about 5 V. Most Nano boards have 1 kΩ in series between the USB
chip and `RX0`, so a single 2 kΩ resistor from that line to GND brings it to
about 3,3 V. Measure again at the point the wire to J6 starts and connect only
when it reads between 3,0 and 3,4 V. If it reads near 5 V or near 0 V, the
series resistor is not there: build the whole divider, 1 kΩ in series and 2 kΩ
to GND.

## Entering download mode

J6 has no DTR and no RTS, so nothing can put the chip into download mode for
you. By hand, in order of reliability:

1. **Power-up entry (best).** Unplug USB-C, wait 5 s, hold **BOOT (SW4)**, plug
   USB-C back in, count to two, release BOOT. The IO0 level is sampled at
   startup, so this cannot miss the moment.
2. **Button entry.** Hold **BOOT (SW4)**, tap **RESET (SW5)**, release BOOT.

The board stays in download mode until it is reset, so there is no rush. The
console shows `waiting for download`.

## Back up before the first write

The module's whole flash can be read out and written back, which makes any
experiment reversible. Do it before flashing anything onto a board whose
current firmware matters. `COMx` is the **converter's** port.

```
python -m esptool --chip esp32s3 --port COMx --baud 115200 --before no_reset --after no_reset flash_id
python -m esptool --chip esp32s3 --port COMx --baud 115200 --before no_reset --after no_reset read_flash 0x0 0x800000 backup-A.bin
python -m esptool --chip esp32s3 --port COMx --baud 115200 --before no_reset --after no_reset read_flash 0x0 0x800000 backup-B.bin
```

`0x800000` is 8 MB. Use the size `flash_id` reports. Each read takes about
twelve minutes at 115200. Two reads, because two identical files are the proof
that the link does not corrupt bytes:

```
certutil -hashfile backup-A.bin SHA256
certutil -hashfile backup-B.bin SHA256
python -m esptool --chip esp32s3 --port COMx --baud 115200 --before no_reset --after no_reset verify_flash --flash_mode keep --flash_freq keep --flash_size keep 0x0 backup-A.bin
```

The hashes must match and the last command must end in `verify OK`. Keep the
file, its hash and a second copy somewhere else.

**Restoring it** is one command, then the same verification:

```
python -m esptool --chip esp32s3 --port COMx --baud 115200 --before no_reset --after no_reset write_flash --flash_mode keep --flash_freq keep --flash_size keep 0x0 backup-A.bin
```

The three `keep` options stop esptool from rewriting the image header, so the
chip ends up byte for byte as it was. The image covers the bootloader, the
partition table, NVS and the application. It does not cover the external NOR
flash U7, which holds the scenario filesystem.

## Which environment to flash through J6

| Environment | Where `Serial` goes | Use it for |
|---|---|---|
| `custom-board` | UART0, J6 | what stays on the board |
| `custom-board-uart` | UART0, J6 | diagnostics: reset reason, SPI probe, filesystem summary, and a console that can dump and reformat the flash volume |
| `custom-board-latency` | UART0, J6 | the response-latency measurement |
| `custom-board-bringup` | USB-C | a board whose USB-C data path works. **Through J6 it uploads fine and then prints nothing**, because its output goes to USB-C |

## Flashing over J6

From `firmware/`, in download mode, with nothing else holding the port:

```
python -m platformio run -e custom-board-uart -t upload --upload-port COMx
```

`--before default_reset` and `--after hard_reset` are harmless here: they toggle
DTR and RTS, which a plain three-wire connection does not carry. Reset the
board by hand afterwards, or just power-cycle it.

If PlatformIO's own reset handling gets in the way, esptool does the same job
directly:

```
python -m esptool --chip esp32s3 --port COMx --baud 115200 \
    --before no_reset --after no_reset write_flash -z \
    0x0     .pio/build/custom-board-uart/bootloader.bin \
    0x8000  .pio/build/custom-board-uart/partitions.bin \
    0x10000 .pio/build/custom-board-uart/firmware.bin
```

Neither touches NVS, so stored settings survive.

Then the console, on the same port:

```
python tools/uart_console.py COMx --log boot.txt
```

## The diagnostic console (`custom-board-uart`)

Every three seconds the build prints

```
[probe] jedec 01 60 18   cnf1 00   miso_idle 0
[fs] bs eb 3c 90  bps 512  fats 2  spc 4  sig 55aa  wants_format 0  format_res 0  mount_res 0
```

`jedec 01 60 18` is the flash answering. `cnf1` is the CAN controller reading
back a write of `55`, which it accepts only in configuration mode: before the
CAN task has started it reads `55`, and once the controller runs in normal
mode the write is ignored and the line shows the configured value, `00`. Both
mean the controller answers. `miso_idle` is read while the pin still belongs
to the SPI peripheral and means little. The boot-time `[bitbang]` line with
`pullup=1 pulldown=0` is the reliable check for a free MISO line. In the
`[fs]` line `mount_res 0` is a mounted volume and `13` is "no filesystem".
The boot sector it describes is read **before** any formatting, so `bs ff ff
ff` on every boot means no earlier format ever stayed written.

It also listens. Send single characters, for example with
`python tools/uart_console.py COMx --log x.txt --send x --until "[dump] end"`:

| Key | Does |
|---|---|
| `m` | prints the mount summary once |
| `x` | hex dump of the first four 512-byte sectors of the flash volume |
| `F` `F` | reformats the flash volume and mounts it. Two capital F within five seconds. **Erases all stored scenarios.** Power-cycle afterwards |
| `W` `W` | flash chip self-test, below the filesystem: status and configuration registers, whether WRITE ENABLE latches, block locks, then four writes in the **last four 4 KB sectors** of the chip (16 bytes, a page of `a5`, a page of `00`, a whole sector of `00`), each erased first, read back and counted, to tell a size limit from a data dependence. The 4 KB write is then repeated at 8, 2 and 1 MHz and at 20 MHz with the weakest pad drive on SCK and MOSI, to tell a timing problem from ringing. Ends with `[chip] end`. Two capital W within five seconds |
| `T` `T` | flash bus test: erases the **last 4 KB sector** and programs it as 16 pages of `a5`, while the pulse counter counts both edges of `CS_FLASH` (2 expected per transaction) and the `SCK` rising edges while it is low (2080 per page). Runs with the bus lock held throughout and without it, at 20 and 1 MHz, and with the strongest drive on `CS_FLASH`. A shorter set also runs at boot, before the display is initialised, next to `[spi]` register dumps taken after `SPI.begin` and after the display. Ends with `[bus] end`. Diagnostic build only. Two capital T within five seconds |

`mount()` on its own never formats over a volume that carries two FAT copies,
because that is what a PC writes and destroying it would eat the user's files.
The price is that a damaged volume of that kind stays damaged. `FF` is the
deliberate way out: dump with `x` first, to keep a record of what was there.

## The latency probe (`custom-board-latency`)

Stamps every request in the CAN interrupt and every response when it has been
handed to the controller, and keeps up to 10 000 intervals in RAM. Nothing is
printed while it measures.

| Key | Does |
|---|---|
| `s` | one status line with the counters |
| `r` | clears the samples |
| `d` | prints all samples, then resumes |
| `m` `x` `F F` `W W` | the storage keys of the diagnostic console above. They act only when pressed, so they do not disturb a measurement |

A run, with the adapter on `COM7` and the converter on `COM9`:

```
python tools/uart_console.py COM9 --log x.txt --send r --seconds 3
python tools/elm327/latency_run.py COM7 --count 10000
python tools/uart_console.py COM9 --log probe.txt --send d --until "# end" --seconds 90
python tools/elm327/latency_stats.py probe.txt --kind 0 --png probe
```

The interval runs from the end of the request frame to the transmit request
for the response. It is the device's processing time, without the CAN
controller's own delays at either end, and it comes from an instrumented
build, which is worth saying wherever the number is quoted.

## Flashing over USB-C instead

If the USB-C path is the one in use, the wrapper that works around esptool's
handling of USB-Serial-JTAG on Windows is `flash_jtag.py`. Its rule is
absolute: **one entry into download mode, one port session.** Closing the port
makes Windows drop DTR and RTS, and on USB-Serial-JTAG those drive the internal
reset and IO0, so every stray `device list` or connection check costs another
entry by hand.
