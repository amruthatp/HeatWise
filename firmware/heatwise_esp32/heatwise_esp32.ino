/*
  HeatWise firmware (ESP32)
  Reads: MAX6675 + K-type (hot plate), 2x DS18B20 (cold side, ambient), INA219 (TEG output across the load)
  Does:  OLED display, buzzer alarm + early warning, serial CSV for software/logger.py, optional ThingSpeak.

  Serial output (115200), one line per second:
      ms,t_hot,t_cold,t_amb,v,i_ma,p_mw          (plus ,v_cap when ENABLE_VCAP is 1)
  Lines starting with '#' are status messages.

  Libraries (Arduino Library Manager):
      "MAX6675 library" by Adafruit, OneWire, DallasTemperature, Adafruit INA219,
      Adafruit SSD1306, Adafruit GFX
  Board: "ESP32 Dev Module"

  Wiring of the INA219 (measures the 10 ohm test load):  TEG+ -> VIN+ -> VIN- -> load -> TEG-
  and share GND between INA219, ESP32 and the TEG minus terminal.
*/
#include <Wire.h>
#include <max6675.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Adafruit_INA219.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include "config.h"

MAX6675 thermocouple(PIN_MAX_SCK, PIN_MAX_CS, PIN_MAX_SO);
OneWire oneWire(PIN_DS18B20);
DallasTemperature ds(&oneWire);
Adafruit_INA219 ina;
Adafruit_SSD1306 oled(128, 64, &Wire, -1);

bool oledOk = false, inaOk = false;
unsigned long lastSample = 0, lastUpload = 0;

// ring buffer of hot-plate temperature for the on-device forecast
float bufT[FORECAST_WINDOW];
float bufS[FORECAST_WINDOW];
int bufN = 0, bufHead = 0;

float tHot = NAN, tCold = NAN, tAmb = NAN, vBus = 0, iMa = 0, pMw = 0, fcst = NAN, vCap = 0;
uint8_t alarmState = 0;   // 0 ok, 1 early warning (forecast), 2 over limit, 3 sensor fault

// ---------------------------------------------------------------- forecast
// T(t+H) = T + slope * tau * (1 - exp(-H/tau)); slope from least squares on the last samples.
// Same formula as software/heatwise_ai.py forecast_point().
void pushSample(float t_s, float temp) {
  bufT[bufHead] = temp;
  bufS[bufHead] = t_s;
  bufHead = (bufHead + 1) % FORECAST_WINDOW;
  if (bufN < FORECAST_WINDOW) bufN++;
}

float forecastTemp() {
  if (bufN < 10) return NAN;
  float sx = 0, sy = 0, sxx = 0, sxy = 0;
  int start = (bufHead - bufN + FORECAST_WINDOW) % FORECAST_WINDOW;
  float t0 = bufS[start];
  for (int k = 0; k < bufN; k++) {
    int idx = (start + k) % FORECAST_WINDOW;
    float x = bufS[idx] - t0, y = bufT[idx];
    sx += x; sy += y; sxx += x * x; sxy += x * y;
  }
  float den = bufN * sxx - sx * sx;
  if (fabsf(den) < 1e-6f) return NAN;
  float slope = (bufN * sxy - sx * sy) / den;           // C per second
  float last = bufT[(bufHead - 1 + FORECAST_WINDOW) % FORECAST_WINDOW];
  return last + slope * TAU_S * (1.0f - expf(-FORECAST_H_S / TAU_S));
}

// ---------------------------------------------------------------- supercapacitor voltage
float readVcap() {
#if ENABLE_VCAP
  uint32_t mv = 0;
  for (int k = 0; k < 16; k++) mv += analogReadMilliVolts(PIN_VCAP);   // calibrated millivolts
  return (mv / 16.0f) / 1000.0f * VCAP_DIV * VCAP_CAL;
#else
  return 0.0f;
#endif
}

// ---------------------------------------------------------------- buzzer (non-blocking)
void updateBuzzer(unsigned long now) {
  bool on = false;
  switch (alarmState) {
    case 2: on = (now / 200) % 2 == 0; break;                 // fast beeping: over limit
    case 1: on = (now % 2000) < 100; break;                   // short chirp every 2 s: early warning
    case 3: on = (now % 1000) < 500; break;                   // slow beeping: sensor fault
    default: on = false;
  }
  digitalWrite(PIN_BUZZER, on ? HIGH : LOW);
}

// ---------------------------------------------------------------- display
void drawOled() {
  if (!oledOk) return;
  char l[32];
  oled.clearDisplay();
  oled.setTextSize(1);
  oled.setTextColor(SSD1306_WHITE);
  oled.setCursor(0, 0);
  snprintf(l, sizeof(l), "HOT %5.1fC COLD %4.1fC", tHot, tCold);  oled.println(l);
  snprintf(l, sizeof(l), "dT %5.1f  AMB %4.1fC", tHot - tCold, tAmb);  oled.println(l);
  snprintf(l, sizeof(l), "V %.2f  I %.0fmA", vBus, iMa);  oled.println(l);
#if ENABLE_VCAP
  snprintf(l, sizeof(l), "P %.0fmW Vcap %.2fV", pMw, vCap);  oled.println(l);
#else
  snprintf(l, sizeof(l), "P %.1f mW", pMw);  oled.println(l);
#endif
  if (isnan(fcst)) snprintf(l, sizeof(l), "Fcst %ds: --", (int)FORECAST_H_S);
  else snprintf(l, sizeof(l), "Fcst %ds: %.0fC", (int)FORECAST_H_S, fcst);
  oled.println(l);
  const char *msg[] = {"STATUS: OK", "WARN: will exceed", "ALARM: TOO HOT", "SENSOR FAULT"};
  oled.setCursor(0, 56);
  oled.print(msg[alarmState]);
  oled.display();
}

// ---------------------------------------------------------------- ThingSpeak
void uploadThingSpeak() {
#if USE_THINGSPEAK
  if (WiFi.status() != WL_CONNECTED) { WiFi.reconnect(); return; }
  HTTPClient http;
  char url[300];
  snprintf(url, sizeof(url),
    "http://api.thingspeak.com/update?api_key=%s&field1=%.2f&field2=%.2f&field3=%.2f&field4=%.3f&field5=%.1f&field6=%.1f&field7=%.1f&field8=%d",
    TS_API_KEY, tHot, tCold, tAmb, vBus, iMa, pMw, isnan(fcst) ? 0.0f : fcst, alarmState);
  http.begin(url);
  int code = http.GET();
  Serial.printf("# thingspeak http %d\n", code);
  http.end();
#endif
}

// ---------------------------------------------------------------- setup / loop
void setup() {
  Serial.begin(115200);
  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);
  Wire.begin(PIN_SDA, PIN_SCL);

  oledOk = oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  inaOk = ina.begin();
  if (inaOk) ina.setCalibration_32V_1A();
  ds.begin();
  ds.setResolution(11);
  Serial.printf("# oled %d ina219 %d ds18b20 count %d\n", oledOk, inaOk, ds.getDeviceCount());
  if (ds.getDeviceCount() < 2) Serial.println("# WARNING: expected 2 DS18B20 probes");

#if USE_THINGSPEAK
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 10000) delay(250);
  Serial.printf("# wifi %s\n", WiFi.status() == WL_CONNECTED ? "connected" : "not connected (serial only)");
#endif
#if ENABLE_VCAP
  Serial.println("# ms,t_hot,t_cold,t_amb,v,i_ma,p_mw,v_cap");
#else
  Serial.println("# ms,t_hot,t_cold,t_amb,v,i_ma,p_mw");
#endif
}

void sampleOnce() {
  unsigned long now = millis();
  tHot = thermocouple.readCelsius();            // NAN if the thermocouple is open / disconnected
  ds.requestTemperatures();
  float a = ds.getTempCByIndex(SWAP_DS18B20 ? 1 : 0);   // cold side (heat sink)
  float b = ds.getTempCByIndex(SWAP_DS18B20 ? 0 : 1);   // ambient
  tCold = (a == DEVICE_DISCONNECTED_C) ? NAN : a;
  tAmb  = (b == DEVICE_DISCONNECTED_C) ? NAN : b;
  if (inaOk) {
    vBus = ina.getBusVoltage_V();
    iMa = ina.getCurrent_mA();
    if (iMa < 0) iMa = 0;
  }
  pMw = vBus * iMa;
  vCap = readVcap();

  bool fault = isnan(tHot) || isnan(tCold) || isnan(tAmb);
  if (!isnan(tHot)) { pushSample(now / 1000.0f, tHot); fcst = forecastTemp(); }

  if (fault) alarmState = 3;
  else if (tHot >= ALARM_C) alarmState = 2;
  else if (!isnan(fcst) && fcst >= ALARM_C && tHot > 40.0f) alarmState = 1;
  else alarmState = 0;

#if ENABLE_VCAP
  Serial.printf("%lu,%.2f,%.2f,%.2f,%.3f,%.1f,%.1f,%.3f\n", now, tHot, tCold, tAmb, vBus, iMa, pMw, vCap);
#else
  Serial.printf("%lu,%.2f,%.2f,%.2f,%.3f,%.1f,%.1f\n", now, tHot, tCold, tAmb, vBus, iMa, pMw);
#endif
  if (alarmState == 2) Serial.println("# ALARM: plate over limit - switch the heat source OFF");
  drawOled();
}

void loop() {
  unsigned long now = millis();
  if (now - lastSample >= SAMPLE_MS) { lastSample = now; sampleOnce(); }
  if (USE_THINGSPEAK && now - lastUpload >= TS_PERIOD_MS) { lastUpload = now; uploadThingSpeak(); }
  updateBuzzer(now);
}
