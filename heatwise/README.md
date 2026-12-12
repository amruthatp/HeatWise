# HeatWise: AI-Powered Waste Heat Monitoring, Prediction and Recovery (textile industries)

Software package: ESP32 firmware, logger, AI models and dashboard.  Needs **Python 3.9 or newer**.

ESP32 firmware, data logger, AI models and dashboard for the HeatWise waste-heat prototype.
Everything under `data/sample/` is **synthetic** (made by `simulate.py`) so you can test the software before the hardware is ready. Never present it as a measurement.

```
firmware/heatwise_esp32/   ESP32 sketch (+ config.h)
software/
  heatwise_ai.py           the AI: heat-loss learning, fault detection, forecast, ranking, report
  logger.py                saves the ESP32 serial stream to CSV
  train.py                 trains the fault model and prints honest evaluation numbers
  dashboard.py             Streamlit dashboard (6 tabs)
  simulate.py              synthetic demo data
  selftest.py              run before the demo: checks the software against data with known answers
  config.py                plate mass, area, alarm limit, tariff
data/runs/                 your REAL logged runs go here
data/sample/               synthetic demo runs
```

## 1. Try it now (no hardware)
```
pip install -r requirements.txt
python software/selftest.py
python software/train.py --evaluate
streamlit run software/dashboard.py
```

## 2. Flash the ESP32
1. Arduino IDE with the ESP32 board package (core 2.x or 3.x), board **ESP32 Dev Module**. Install via Library Manager: *MAX6675 library* (Adafruit), *OneWire*, *DallasTemperature*, *Adafruit INA219* (recent version, so `begin()` returns a bool), *Adafruit SSD1306*, *Adafruit GFX* and *Adafruit BusIO* (accept the dependency prompt).
2. Open `firmware/heatwise_esp32/heatwise_esp32.ino`, check `config.h`, upload.
3. Serial Monitor at 115200 should show `ms,t_hot,t_cold,t_amb,v,i_ma,p_mw` lines every second.

| Device | ESP32 pins |
|---|---|
| MAX6675 | SCK 18, SO 19, **CS 5** (VCC 3.3 V) |
| DS18B20 x2 (cold side + ambient) | GPIO 4, pull-up (4.7 kΩ best, 10 kΩ usually works) to 3.3 V. **Both probes share the same three wires** |
| OLED + INA219 | SDA 21, SCL 22 (3.3 V, common GND) |
| Load LED 1, 2, 3 | GPIO 25, 26, 27 → 1 kΩ → BC548 base. Collector → LED negative, emitter → GND, 330 Ω on each LED positive |
| Buzzer (optional, not in the current wiring) | GPIO 32 via a transistor |
| Supercap monitor (optional) | GPIO 34 through a 47 kΩ + 47 kΩ divider, then set `ENABLE_VCAP 1` |

Switch the load LEDs from the laptop: `python software/logger.py --port COM5 --label normal --loads 2`, or type `0` to `3` into the Arduino Serial Monitor.

**Put the INA219 on the TEG side**, so the AI sees what the TEG produces: TEG+ → INA219 VIN+ → VIN− → (1N5819) → boost converter IN+, with the converter IN−/OUT−, the TEG− and the ESP32 GND all common. Do **not** put it after the boost converter: its readings would then be converter output power, which depends on the LEDs and the capacitor, and the fault detector would give meaningless results.

**Use a boost module whose input range starts below 1 V (the 0.9–5 V to 5 V type). An XL6009 module normally needs about 5 V or more to start and will not run from a TEG.** Wire the two TEGs in **parallel** for that module.

For clean AI data, log runs with a 10 Ω 2 W resistor across the INA219 output instead of the converter, with the load LEDs off.
The two DS18B20 probes have no fixed order: warm one with your finger. The first one is meant to be the **cold side (heat sink)** and the second the **ambient** probe. If they are swapped, set `SWAP_DS18B20 1` in `config.h`.
Power the MAX6675, INA219, OLED and DS18B20 from the ESP32's **3.3 V**, never 5 V (a 5 V sensor output can damage the ESP32 pins). Keep the 12 V fan and adapter on their own circuit.

**Supercap monitor:** supercap+ → 47 kΩ → GPIO 34 → 47 kΩ → GND. The ESP32 pin must never see more than 3.3 V. After enabling it, compare the OLED `Vcap` with your multimeter and trim `VCAP_CAL` in `config.h`.

**What is and is not measured:** the INA219 sits on the 10 Ω test load, so it only reads in test-load mode. In harvest and motor modes the only electrical measurement is the supercap voltage (if the monitor is enabled). ThingSpeak is upload-only; the Streamlit dashboard reads the CSV files from the logger, not ThingSpeak.

## 3. Collect data (this is what makes the AI real)
```
python software/logger.py --port COM5 --label normal
```
Press Ctrl+C to stop. Each run: heat the plate with the soldering gun to about 90 °C (never above 100 °C), switch the heat off, and keep logging while it cools for at least 10 minutes. The cooling part is what the heat-loss fit uses.

Record, in this order:
1. 8-10 runs labelled `normal` (paste on, bolts tight, fan on).
2. 2-3 runs each: `loose_clamp` (loosen the bolts), `no_paste`, `fan_off`.

Delete `data/sample` (or leave it, real runs are preferred automatically).

## 4. Train and evaluate
```
python software/train.py --evaluate
```
It prints the fitted time constant τ, the TEG model, faults caught, false alarms and forecast errors. **Quote these numbers, not the synthetic ones.** Then copy the printed τ into `TAU_S` in `firmware/heatwise_esp32/config.h` and `DEFAULT_TAU_S` in `software/config.py`, and re-flash.

## 5. Dashboard
```
streamlit run software/dashboard.py
```
Tabs: Overview, Heat-loss learning, Fault detection, Forecast, Opportunity ranking, Report.
Tick **Live mode** to follow the newest run while the logger is running.
Set the plate mass, exposed area and tariff in the sidebar to match your hardware.
Optional: `pip install anthropic`, set `ANTHROPIC_API_KEY`, and the Report tab can rewrite the report for a plant manager (numbers always come from the code).

## What the AI does
1. **Heat-loss learning:** fits the cooling curve T = Ta + (T0−Ta)·e^(−t/τ), giving τ, loss conductance hA = m·cp/τ and effective h. Replaces the assumed h = 10.
2. **Fault detection:** learns normal ΔT → TEG power (quadratic fit on a lagged ΔT, because the TEG's real ΔT trails the measured one) and judges each sample by the ratio of measured to expected power, inside a tolerance band learned from your normal runs. An Isolation Forest adds a multivariate check and a cold-side check catches a heat sink that is not cooling. It says which kind of fault.
3. **Forecast:** T(t+H) = T + slope·τ·(1−e^(−H/τ)) using the learned τ. The same formula runs on the ESP32 for the early-warning buzzer.
4. **Ranking:** loss = h·A·(Ts−Ta), recoverable = loss × measured conversion, then ₹/year and payback, by priority band (<50 low, 50-100 medium, >100 high).

## Be honest in the pitch
- "Effective h" includes heat leaving through the TEG and heat sink, so it describes this setup, not a generic surface.
- Prototype conversion is tiny (a fraction of a percent to a few percent). Scale-up savings are estimates from scenario inputs, and the example assets in the Ranking tab are placeholders.
- The forecast cannot know when you switch the heat source off, so it is less accurate while heating than while cooling. The backtest shows this.
- Fault detection learns only from your normal runs, so the more your runs vary (re-clamping, paste thickness), the wider the tolerance band and the subtler the fault it can catch. In stress tests with large run-to-run variation it missed a mild missing-paste fault. Record several clamp-and-paste setups as normal.
- It has not seen a real industrial asset. Textile sources such as stenters, boilers, dyeing machines and dryers are the intended targets, and the ranking table holds placeholders for them.
- Surfaces hotter than about 130 °C need a high-temperature TEG module, not the SP1848.
- The ESP32 sketch passed a syntax check against stand-in headers only. It has not been compiled with the real libraries or run on an ESP32. If a library version complains, fix the include or constructor and re-upload.

## Safety
Keep the TEG hot side at or below 120 °C and the plate under the 100 °C alarm. Heat only the aluminium plate, never the TEG. Clamp the soldering gun firmly, never leave it unattended, and switch it off when the buzzer sounds. Check the TEG open-circuit voltage with the multimeter before connecting the boost module.
