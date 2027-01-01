# OBD-II Simulator

Open-source OBD-II simulator board that answers a diagnostic tool over CAN
exactly as a vehicle ECU does. The repository has three parts:

- the **protocol core** (`include/`, `src/`, `tests/`) - portable,
  host-testable protocol and simulation layers with no external
  dependencies, described below,
- the **firmware** (`firmware/`) - PlatformIO project for the device
  itself (FreeRTOS tasks, MCP2515 SPI driver, TFT_eSPI user interface,
  16 MB SPI NOR flash storage with USB-C MSC / USB-A stick transfer), which
  compiles the core unchanged and plugs into it through the small set of
  `extern` platform hooks listed below. See `firmware/README.md`,
- the **board** (`hardware/`) - the KiCad project, gerbers, bill of
  materials and the scripts that generate the board, at revision **v0.7**
  (130 x 115 mm, two-layer FR4, ESP32-S3-WROOM-1). See `hardware/README.md`.

![Block diagram of the OBD-II simulator, five functional blocks](hardware/blok.svg)

The simulator answers a diagnostic tool over CAN and, like a real vehicle, powers
it from pin 16 of the J1962 connector. The protocol core described below is what
runs inside the "Microcontroller" block, and everything around it is documented
in [`hardware/README.md`](hardware/README.md), which walks through the same
schematics one design decision at a time.

Everything in the repository is in English. The project also keeps a set of
Croatian working documents, which live outside it.

The **v0.7 board has been fabricated and assembled** in one unit. A commercial
ELM327 adapter connects to it, reads all 21 parameters and the fault codes, and
draws its own 12 V from pin 16 while doing so.

## The website

The project has a landing page at **<https://filipraic.github.io/obd2-simulator/>**,
which is the short version of everything below: what the device does, what it is
built from and where to get the files. Two things on it are worth opening even if
the page itself is skipped, because neither can be shown in a README:

| Page | What it is |
|---|---|
| [The user interface demo](https://filipraic.github.io/obd2-simulator/UI-demo/) | the screens `firmware/src/ui/screens/` draws on the display, redrawn in a browser and walked with the same encoder and joystick controls the device has, so the interface can be tried before anything is built |
| [The interactive board view](https://filipraic.github.io/obd2-simulator/OBD2-board-v0.7/) | the v0.7 board drawn in the browser, with the tracks, the ground pour, the vias, the pads and the components as five layers that switch on and off, and a tooltip on every part. Generated from `obd2-simulator.kicad_pcb` by `hardware/kicad/scripts/generate_pcb_html.py` |
| [Feedback](https://filipraic.github.io/obd2-simulator/feedback.html) | a form for bug reports, ideas, questions and tool compatibility reports. It opens the message in your own email app or as a pre-filled GitHub issue, and sends nothing by itself |
| [Privacy policy](https://filipraic.github.io/obd2-simulator/privacy.html) | what data the website and its author receive, why and for how long |

The pages live in [`web/`](web/) and go live through
[`.github/workflows/pages.yml`](.github/workflows/pages.yml) whenever a change to
that folder reaches `master`.

The website sets no cookies, stores nothing in the browser and loads everything,
fonts included, from its own address. Keep it that way: a page that contacts
another company needs a change in `web/privacy.html` first.

The feedback form also has code for sending a message straight from the page
through [Forminit](https://forminit.com). It is turned off while `FB_FORM_ID` in
[`web/feedback.html`](web/feedback.html) is empty, and the comment next to it
lists the steps to turn it on.

## Where to read what

The wiki is written for someone using or rebuilding the device. The files in
this repository are the record of how it was built and why. Its pages are kept
in [`wiki/`](wiki/) and copied to the repository wiki by
[`.github/workflows/wiki.yml`](.github/workflows/wiki.yml), so a fix to a wiki
page is an ordinary pull request. The wiki is in English, which is the
language of the project.

| Question | Wiki page | In this repository |
|---|---|---|
| What is this and what can it do | [Home](../../wiki/Home) | this file |
| How do I build one | [Building the device](../../wiki/Building-the-device) | [`hardware/README.md`](hardware/README.md), and [`hardware/gerber/README.md`](hardware/gerber/README.md) before ordering |
| How do I compile and flash it | [Firmware](../../wiki/Firmware) | [`firmware/README.md`](firmware/README.md), and [`firmware/tools/README.md`](firmware/tools/README.md) when the ordinary upload path is unavailable |
| How do I drive it | [Usage](../../wiki/Usage) | [`scenarios/README.md`](scenarios/README.md) for the JSON format |
| How do I contribute | [Contributing](../../wiki/Contributing) | the conventions below |
| How is the board generated | - | [`hardware/kicad/scripts/README.md`](hardware/kicad/scripts/README.md) |

Two internal documents govern changes to this project, and neither is published
here: `docs/MAPA-POVEZANIH-DATOTEKA.md` is an "if you change X, check Y" table,
because the same fact is written down in up to six places, and
`docs/combined/DNEVNIK-IZMJENA.md` is the chronological record of every decision.
Both are in Croatian and are working notes rather than product documentation, so
`docs/` is deliberately left out of the repository.

## Modules

| File | Purpose |
|------|---------|
| `include/obd2_pids.h` | Mode/PID constants per SAE J1979 / ISO 15031-5 |
| `include/sensor_table.h` | 21 simulated parameters with ranges and noise |
| `src/pid_encoder.cpp` | Value → raw bytes codec + supported-PID bitmasks |
| `include/dtc_bank.h` | DTC bank (pending/confirmed, MIL, freeze frame) |
| `src/iso_tp.cpp` | ISO 15765-2 transmit path (SF, FF/FC/CF) |
| `src/can_handler.cpp` | Request dispatcher, modes 0x01-0x09 |
| `src/simulator_core.cpp` | Simulation profiles (Manual / Idle / Drive) |
| `tests/test_simulator.cpp` | Host-side unit tests |

Implemented services: 0x01 (current data, 21 PIDs), 0x02 (freeze frame),
0x03/0x07 (stored/pending DTCs), 0x04 (clear DTCs), 0x09 (VIN).
Unsupported services receive the negative response `7F <mode> 11`.
Requests are accepted on 0x7DF (functional) and 0x7E0 (physical), while
responses are sent on 0x7E8. Frames are padded to 8 bytes with 0x55
per ISO 15765-4.

## Platform hooks (implement on target, stubbed in tests)

```cpp
uint32_t millis();                                // ms since boot
void     can_send_frame(const CanFrame& frame);   // MCP2515 transmit
bool     iso_tp_wait_flow_control(FlowControl&);  // wait for FC frame
void     iso_tp_delay_us(uint32_t us);            // STmin pacing
```

## Building and running the tests

```sh
cmake -B build
cmake --build build
ctest --test-dir build --output-on-failure
```

The same tests also run through PlatformIO (`pio test -e native` inside
`firmware/`). Firmware build: `pio run -e custom-board` (the dedicated
ESP32-S3 board, also used on the breadboard adapter during development).

## Regenerating the board

The board is generated rather than drawn: there is no `.kicad_sch`, and the
`.kicad_pcb` is an output. Two entry points, and picking the wrong one costs
work:

```powershell
# a part, a net or the placement changed - rebuilds and re-routes from nothing
powershell -ExecutionPolicy Bypass -File hardware\kicad\scripts\route_board.ps1

# the board file is already right, only the derived files are stale
powershell -ExecutionPolicy Bypass -File hardware\kicad\scripts\regen_outputs.ps1
```

`route_board.ps1` ends by recomputing all 103 reference designator positions and
so **discards the hand-tuned silkscreen**. If no copper moved, run only
`regen_outputs.ps1`. Every step of the chain, what it writes and where, is in
[`hardware/kicad/scripts/README.md`](hardware/kicad/scripts/README.md).

## Licences

The project is under the [MIT licence](LICENSE). Some files in it come from
others and keep their own licence:

| What | Where | Licence |
|---|---|---|
| Barlow, Saira Condensed and IBM Plex Mono fonts | `web/fonts/` | SIL Open Font License 1.1, the full text is next to each font in `*-OFL.txt` |
| CH224K footprint, which closely follows `SSOP-10-1EP_3.9x4.9mm_P1mm_EP2.1x3.3mm` from the KiCad libraries | `hardware/kicad/footprints/obd2.pretty/` | [CC-BY-SA 4.0 with the KiCad exception](https://www.kicad.org/libraries/license/) |
| Stock KiCad footprints used on the board | inside `hardware/kicad/obd2-simulator.kicad_pcb` | the same, and the exception allows their use in a design without further conditions |

The firmware libraries (TFT_eSPI, ArduinoJson and the Arduino core for ESP32)
are downloaded by PlatformIO and are not part of the repository. Anyone who
publishes a compiled firmware image has to include their licence texts.
