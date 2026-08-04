/*
 * LabMate sensor node -- Arduino UNO Q (QCS2210)
 *
 * Hand-written, not QUAD-codegen'd: QUAD's Arduino GPIO code generator
 * (gap G6, see PLAN.md) has no UNO Q sample and known TODO bodies, so
 * this sketch is a small, well-scoped manual implementation instead of
 * a generated one.
 *
 * Responsibilities:
 *   1. Read temperature/humidity (DHT22) and PIR motion, if wired.
 *   2. Stream one SensorReading-shaped JSON line per SEND_INTERVAL_MS
 *      over serial, matching app/contracts.py::SensorReading exactly
 *      (bench_id, temperature_c, humidity_pct, motion). `timestamp` is
 *      deliberately omitted -- this board has no RTC, and
 *      SensorReading.timestamp defaults to the *host's* receipt time
 *      on the Python side (see app/contracts.py), which is a more
 *      honest timestamp than a millis()-since-boot guess would be.
 *   3. Accept single-line actuator commands over the same serial link:
 *        LED GREEN | LED YELLOW | LED RED
 *        BUZZER ON | BUZZER OFF
 *      matching app/integrations/actuator_client.py::ArduinoActuatorProvider.
 *
 * Wiring assumptions (adjust pin constants below to match your build):
 *   - DHT22 data pin       -> D2  (needs a 10k pull-up to 5V)
 *   - PIR motion OUT pin   -> D3  (tie to GND via the PIR module's own
 *                             pull-down if the module doesn't have one;
 *                             a floating pin will report spurious motion)
 *   - RGB LED (common cathode), each leg through a ~220 ohm resistor:
 *       Red   -> D5 (PWM)
 *       Green -> D6 (PWM)
 *       Blue  -> D9 (PWM)
 *   - Buzzer (active, 2-pin) -> D8
 *
 * If no DHT22/PIR is physically wired, the sketch still runs: sensor
 * reads fail closed to a safe baseline (24.0C / 40% / no motion) rather
 * than blocking, so the rest of the pipeline can still be exercised.
 *
 * Requires the "DHT sensor library" by Adafruit (Library Manager).
 */

#include <DHT.h>

// ---- Pin constants ---------------------------------------------------

const uint8_t DHT_PIN = 2;
const uint8_t DHT_TYPE = DHT22;
const uint8_t PIR_PIN = 3;
const uint8_t LED_RED_PIN = 5;
const uint8_t LED_GREEN_PIN = 6;
const uint8_t LED_BLUE_PIN = 9;
const uint8_t BUZZER_PIN = 8;

// ---- Configuration ----------------------------------------------------

const char *BENCH_ID = "B3"; // set per physical bench this board is mounted on
const unsigned long SEND_INTERVAL_MS = 2000;
const unsigned long BAUD_RATE = 115200;

// Fallback readings used only if the DHT22 read fails (unwired, or a
// transient read error -- DHT22 read failures are common and expected).
const float FALLBACK_TEMPERATURE_C = 24.0;
const float FALLBACK_HUMIDITY_PCT = 40.0;

DHT dht(DHT_PIN, DHT_TYPE);

unsigned long lastSendAt = 0;
String serialBuffer;

void setup() {
  Serial.begin(BAUD_RATE);
  dht.begin();

  pinMode(PIR_PIN, INPUT);
  pinMode(LED_RED_PIN, OUTPUT);
  pinMode(LED_GREEN_PIN, OUTPUT);
  pinMode(LED_BLUE_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);

  setLed("GREEN"); // healthy-by-default on boot
  setBuzzer(false);
}

void loop() {
  readIncomingCommands();

  unsigned long now = millis();
  if (now - lastSendAt >= SEND_INTERVAL_MS) {
    lastSendAt = now;
    sendSensorReading();
  }
}

// ---- Sensor reading -----------------------------------------------------

void sendSensorReading() {
  float temperatureC = dht.readTemperature();
  float humidityPct = dht.readHumidity();
  if (isnan(temperatureC)) temperatureC = FALLBACK_TEMPERATURE_C;
  if (isnan(humidityPct)) humidityPct = FALLBACK_HUMIDITY_PCT;

  bool motion = digitalRead(PIR_PIN) == HIGH;

  // Hand-built JSON (no ArduinoJson dependency needed for four flat
  // fields) -- must stay byte-for-byte compatible with
  // app/contracts.py::SensorReading's field names.
  Serial.print("{\"bench_id\":\"");
  Serial.print(BENCH_ID);
  Serial.print("\",\"temperature_c\":");
  Serial.print(temperatureC, 2);
  Serial.print(",\"humidity_pct\":");
  Serial.print(humidityPct, 2);
  Serial.print(",\"motion\":");
  Serial.print(motion ? "true" : "false");
  Serial.println("}");
}

// ---- Actuator command handling -------------------------------------------

void readIncomingCommands() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n') {
      handleCommandLine(serialBuffer);
      serialBuffer = "";
    } else if (c != '\r') {
      serialBuffer += c;
    }
  }
}

void handleCommandLine(const String &line) {
  String trimmed = line;
  trimmed.trim();
  trimmed.toUpperCase();

  if (trimmed.startsWith("LED ")) {
    setLed(trimmed.substring(4));
  } else if (trimmed == "BUZZER ON") {
    setBuzzer(true);
  } else if (trimmed == "BUZZER OFF") {
    setBuzzer(false);
  }
  // Unrecognized commands are silently ignored -- a noisy serial line
  // (partial reads, stray bytes) should never crash the sketch.
}

void setLed(const String &color) {
  if (color == "RED") {
    analogWrite(LED_RED_PIN, 255);
    analogWrite(LED_GREEN_PIN, 0);
    analogWrite(LED_BLUE_PIN, 0);
  } else if (color == "YELLOW") {
    analogWrite(LED_RED_PIN, 255);
    analogWrite(LED_GREEN_PIN, 180);
    analogWrite(LED_BLUE_PIN, 0);
  } else if (color == "GREEN") {
    analogWrite(LED_RED_PIN, 0);
    analogWrite(LED_GREEN_PIN, 255);
    analogWrite(LED_BLUE_PIN, 0);
  }
}

void setBuzzer(bool on) {
  digitalWrite(BUZZER_PIN, on ? HIGH : LOW);
}
