# LabMate Sensor Node -- Arduino UNO Q

Hand-written sketch (see `labmate_sensor_node.ino` for why -- QUAD's
Arduino codegen has a known gap, tracked as G6). Streams bench telemetry
over serial and accepts LED/buzzer commands from the host.

## Wiring

| Component | Pin | Notes |
|---|---|---|
| DHT22 temperature/humidity | D2 | needs a 10k pull-up resistor to 5V on the data line |
| PIR motion sensor (OUT) | D3 | tie low via the module's own pull-down if unused, or a floating pin will report spurious motion |
| RGB LED, red leg | D5 (PWM) | through a ~220 ohm resistor |
| RGB LED, green leg | D6 (PWM) | through a ~220 ohm resistor |
| RGB LED, blue leg | D9 (PWM) | through a ~220 ohm resistor |
| Active buzzer | D8 | |

None of the sensors are strictly required to run the sketch -- if the
DHT22 isn't wired, reads fail closed to a safe baseline (24.0C / 40%)
rather than blocking, so the rest of the pipeline still works.

## Library dependency

Install **"DHT sensor library" by Adafruit** via the Arduino IDE's
Library Manager (also pulls in **Adafruit Unified Sensor**).

## Build / upload

```
arduino-cli compile --fqbn qualcomm:arm:unoq labmate_sensor_node
arduino-cli upload --fqbn qualcomm:arm:unoq -p /dev/ttyUSB0 labmate_sensor_node
```

## Protocol

**Board -> host**, one line every 2s:
```json
{"bench_id":"B3","temperature_c":24.10,"humidity_pct":40.30,"motion":false}
```
(No `timestamp` field -- this board has no RTC; the host stamps receipt
time instead. `app/contracts.py::SensorReading.timestamp` defaults to
"now" for exactly this reason.)

**Host -> board**, one command per line:
```
LED RED
LED YELLOW
LED GREEN
BUZZER ON
BUZZER OFF
```

To use this board for real (instead of the default simulator), set in
`.env`:
```
SENSOR_SOURCE=real
ACTUATOR_MODE=real
ARDUINO_SERIAL_PORT=COM3   # or /dev/ttyUSB0, etc.
ARDUINO_BAUD_RATE=115200
```
