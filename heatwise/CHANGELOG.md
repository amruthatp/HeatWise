# Changes made during the technical audit

- heatwise_ai.py: TEG fault model now fits a first-order lag on dT and judges the power RATIO inside a learned band (the old absolute z-score false-alarmed when run-to-run TEG gain varied).
- heatwise_ai.py: prepare() keeps the time axis continuous after an ESP32 reboot and raises a clear error if a DS18B20 probe never produced data (it used to fill in 25 C silently).
- heatwise_ai.py: forecast slope window 45 s -> 30 s so it matches the firmware (30 samples).
- heatwise_ai.py: ranking adds a TEG-module feasibility column (standard vs high-temperature TEG).
- dashboard.py: warns when a synthetic-trained model is judging a real run; warns when no TEG output was recorded; forecast tab has a time slider; supercap voltage and stored energy chart; textile placeholder assets; honest labels on energy figures.
- firmware: optional supercapacitor voltage monitor (ENABLE_VCAP) printed as an 8th CSV column.
- logger.py: accepts 7 or 8 columns; CSV gains an optional v_cap column.
- New: software/selftest.py.

## Wiring alignment (after the user's wiring plan)
- firmware config.h: MAX6675 CS moved from GPIO 23 to GPIO 5 to match the wiring.
- firmware: GPIO 25/26/27 now drive three load LEDs (BC548) instead of the buzzer; buzzer moved to optional GPIO 32. Send 0-3 over serial to choose how many LEDs are on; OLED shows the count.
- logger.py: new --loads N option.
