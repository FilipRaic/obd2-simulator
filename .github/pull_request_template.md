## What changed


## Why


## Checklist

- [ ] Updated every place that repeats the changed fact (code, READMEs, wiki, website), because it is written down in up to six places
- [ ] Any number quoted in documentation was re-measured from the board or the binary, not copied from an earlier version of the text
- [ ] `tests/test_simulator.cpp` updated if the codec, dispatcher, ISO-TP, DTC bank or simulation changed
- [ ] `firmware/include/sensor_meta.h` still index-aligned with `include/sensor_table.h`, if the sensor table changed
- [ ] `wiki/` updated if the change is user-facing, and the website in English and Croatian
- [ ] `web/privacy.html` updated if the change affects what data the website, the form or the device handles
- [ ] `pio run -e custom-board` still builds, if the firmware changed
