#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <max6675.h>
#include <OneWire.h>
#include <math.h>

// OLED display
#define SCREEN_WIDTH 128
#define SCREEN_HEIGHT 64

Adafruit_SSD1306 display(
  SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, -1
);

// MAX6675 hot-side sensor
MAX6675 hotSensor(18, 5, 19);

// DS18B20 cold-side sensor
#define ONE_WIRE_PIN 4
OneWire oneWire(ONE_WIRE_PIN);

// LED pins
#define LED1 25
#define LED2 26
#define LED3 27

// LED states
bool led1State = false;
bool led2State = false;
bool led3State = false;

// Temperature values
float hotTemp = NAN;
float coldTemp = NAN;
float deltaT = NAN;

// Estimated LED energy
const float LED_CURRENT = 0.003; // Assumed 3mA per LED
const float LED_VOLTAGE = 3.3;

float energy_mWh = 0;
unsigned long lastEnergyTime = 0;

// Read DS18B20 using OneWire
float readColdTemperature() {
  byte data[9];

  if (!oneWire.reset()) return NAN;

  oneWire.skip();
  oneWire.write(0x44, 1);

  delay(750);

  if (!oneWire.reset()) return NAN;

  oneWire.skip();
  oneWire.write(0xBE);

  for (int i = 0; i < 9; i++) {
    data[i] = oneWire.read();
  }

  if (OneWire::crc8(data, 8) != data[8]) {
    return NAN;
  }

  int16_t raw = (data[1] << 8) | data[0];
  float temperature = raw / 16.0;

  if (temperature < -55 || temperature > 125) {
    return NAN;
  }

  return temperature;
}

// Control LEDs using temperature difference
void updateLEDs() {

  if (deltaT >= 15) led1State = true;
  else if (deltaT < 13) led1State = false;

  if (deltaT >= 25) led2State = true;
  else if (deltaT < 23) led2State = false;

  if (deltaT >= 35) led3State = true;
  else if (deltaT < 33) led3State = false;

  digitalWrite(LED1, led1State);
  digitalWrite(LED2, led2State);
  digitalWrite(LED3, led3State);
}

// Estimate energy consumed by LEDs
void updateEnergy() {
  unsigned long now = millis();

  if (lastEnergyTime != 0) {
    float hours =
      (now - lastEnergyTime) / 3600000.0;

    int activeLEDs =
      led1State + led2State + led3State;

    float power =
      activeLEDs * LED_VOLTAGE * LED_CURRENT;

    energy_mWh += power * hours * 1000.0;
  }

  lastEnergyTime = now;
}

void setup() {
  Serial.begin(115200);

  pinMode(LED1, OUTPUT);
  pinMode(LED2, OUTPUT);
  pinMode(LED3, OUTPUT);

  digitalWrite(LED1, LOW);
  digitalWrite(LED2, LOW);
  digitalWrite(LED3, LOW);

  Wire.begin(21, 22);

  if (!display.begin(
      SSD1306_SWITCHCAPVCC, 0x3C)) {
    Serial.println("OLED ERROR");
    while (true) delay(100);
  }

  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);
  display.setTextSize(1);
  display.setCursor(0, 0);
  display.println("HEATWISE");
  display.println("Initializing...");
  display.display();

  delay(1000);
}

void loop() {

  hotTemp = hotSensor.readCelsius();
  coldTemp = readColdTemperature();

  if (isnan(hotTemp) || hotTemp < 0 ||
      hotTemp > 1024) {
    Serial.println("HOT SENSOR ERROR");
    delay(1000);
    return;
  }

  if (isnan(coldTemp)) {
    Serial.println("COLD SENSOR ERROR");
    delay(1000);
    return;
  }

  deltaT = hotTemp - coldTemp;

  // Calculate energy using previous LED states
  updateEnergy();

  // Update LED states
  updateLEDs();

  // Serial monitor
  Serial.println("----------------------");

  Serial.print("Hot Temperature: ");
  Serial.print(hotTemp, 2);
  Serial.println(" C");

  Serial.print("Cold Temperature: ");
  Serial.print(coldTemp, 2);
  Serial.println(" C");

  Serial.print("Temperature Difference: ");
  Serial.print(deltaT, 2);
  Serial.println(" C");

  Serial.print("LED 1: ");
  Serial.println(led1State ? "ON" : "OFF");

  Serial.print("LED 2: ");
  Serial.println(led2State ? "ON" : "OFF");

  Serial.print("LED 3: ");
  Serial.println(led3State ? "ON" : "OFF");

  Serial.print("Estimated LED Energy: ");
  Serial.print(energy_mWh, 4);
  Serial.println(" mWh");

  // OLED display
  display.clearDisplay();
  display.setCursor(0, 0);

  display.println("HEATWISE MONITOR");

  display.print("Hot: ");
  display.print(hotTemp, 1);
  display.println(" C");

  display.print("Cold: ");
  display.print(coldTemp, 1);
  display.println(" C");

  display.print("Delta T: ");
  display.print(deltaT, 1);
  display.println(" C");

  display.print("LEDs: ");
  display.print(led1State ? "1 " : "- ");
  display.print(led2State ? "2 " : "- ");
  display.println(led3State ? "3" : "-");

  display.print("Energy: ");
  display.print(energy_mWh, 3);
  display.println(" mWh");

  display.display();

  delay(250);
}