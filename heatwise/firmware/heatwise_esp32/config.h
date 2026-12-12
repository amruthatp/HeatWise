#pragma once
// ---------------- WiFi / ThingSpeak (optional) ----------------
#define USE_THINGSPEAK 0                 // set to 1 after filling the three lines below
#define WIFI_SSID      "your-wifi-name"
#define WIFI_PASS      "your-wifi-password"
#define TS_API_KEY     "YOUR_WRITE_API_KEY"
#define TS_PERIOD_MS   20000UL           // ThingSpeak free tier needs >= 15000

// ---------------- Pins ----------------
#define PIN_MAX_SCK    18
#define PIN_MAX_SO     19
#define PIN_MAX_CS      5                // GPIO5 is a boot strapping pin but works as a chip-select (idles high)
#define PIN_DS18B20     4                // both probes on one wire, 4.7k pull-up to 3.3V
#define PIN_SDA        21
#define PIN_SCL        22
#define PIN_VCAP       34                // ADC input for the supercapacitor divider (input-only pin)
#define PIN_BUZZER     32                // optional ACTIVE buzzer via a transistor (not part of the current wiring)
#define PIN_LOAD1      25                // BC548 base through 1k -> load LED 1 (powered from the boost rail)
#define PIN_LOAD2      26                // BC548 base through 1k -> load LED 2
#define PIN_LOAD3      27                // BC548 base through 1k -> load LED 3
#define ENABLE_LOADS    1                // send '0'..'3' over serial to switch that many load LEDs on

// ---------------- Behaviour ----------------
#define SAMPLE_MS      1000UL            // MAX6675 needs >= 250 ms between reads
#define ALARM_C        100.0f            // keep equal to ALARM_C in software/config.py
#define FORECAST_H_S   120.0f            // keep equal to FORECAST_HORIZON_S in software/config.py
#define TAU_S          245.0f            // replace with the value printed by software/train.py
#define FORECAST_WINDOW 30               // samples used for the slope
#define SWAP_DS18B20   0                 // set to 1 if cold side and ambient readings are swapped

// ---------------- Supercapacitor voltage monitor (optional) ----------------
// Wire: supercap+ -> R1 -> GPIO34 -> R2 -> GND, with R1 = R2 (for example 47k + 47k).
// The ESP32 pin must NEVER see more than 3.3 V, so a 5.5 V supercap needs at least a 1:2 divider.
#define ENABLE_VCAP    0                 // set to 1 after building the divider
#define VCAP_DIV       2.0f              // (R1 + R2) / R2
#define VCAP_CAL       1.00f             // trim so the OLED matches your multimeter
