# LabMate sensor node firmware

This sketch is LabMate's deterministic hardware boundary for Bench B3. It reads
a DHT22 and HC-SR501 PIR, drives separate red, green, and yellow status LEDs (and
an optional buzzer), and exchanges newline-delimited JSON with the host. Incident
thresholds, correlation, recovery policy, networking, and wall-clock timestamps
remain host responsibilities.

## Target and transport note

The draft PRD names an STM32H5. [Current Arduino UNO Q documentation](https://docs.arduino.cc/hardware/uno-q/)
identifies the board MCU as an **STM32U585** running Arduino sketches over Zephyr. This code
therefore uses portable Arduino APIs and logical UNO header pin names; do not
select a generic STM32H5 board target for an UNO Q.

The exact MCU-to-MPU transport remains an integration decision in the PRD.
`LABMATE_SERIAL` defaults to `Serial` for bring-up. Override it in `config.h` (or
as a build definition) after confirming the UNO Q bridge Stream. JSON framing
and payloads stay unchanged.

## Dependencies and build

- ArduinoJson 7.x
- DHT sensor library by Adafruit 1.4.x
- Adafruit Unified Sensor, pulled in by most library managers

Use the current Arduino App Lab/Arduino IDE UNO Q support, add the dependencies,
open `labmate_sensor_node.ino`, select the UNO Q target, then build and deploy the
MCU sketch. This repository intentionally does not pin a generic STM32 FQBN
because the UNO Q MCU application is managed by its App Lab/Zephyr board package.

## Default wiring

All assignments are centralized in `config.h` and must be verified before the
first power-up.

| Device | Signal | Logical pin | Notes |
|---|---|---:|---|
| DHT22 | data | D2 | Add a 4.7-10 kOhm pull-up to 3.3 V if absent on the module. |
| HC-SR501 | output | D3 | Confirm the module output does not exceed 3.3 V. |
| Red LED | anode (long leg) | D5 | Use a separate 220-330 Ohm resistor; cathode goes to GND. |
| Green LED | anode (long leg) | D6 | Use a separate 220-330 Ohm resistor; cathode goes to GND. |
| Yellow LED | anode (long leg) | D9 | Use a separate 220-330 Ohm resistor; cathode goes to GND. |
| Buzzer | signal | D10 | Disabled by default; add a driver transistor if required. |

UNO Q GPIO uses 3.3 V logic. Verify sensor supply and signal levels, LED
polarity, resistor values, and buzzer current before wiring. The default is
active-high for separate LEDs: each long leg connects to its configured pin
through its own resistor and each short leg connects to GND.

## Configuration

Edit `config.h` for normal board configuration:

- identity: `LABMATE_BENCH_ID`, `LABMATE_DEVICE_ID`;
- pins: the `LABMATE_PIN_*` definitions;
- capabilities: DHT22, PIR, status LEDs, buzzer, and JSON debug flags;
- polarity, serial baud, sample intervals, debounce, and protocol limits.

The buzzer is set safe/off before other outputs. Debug output is disabled by
default; enabling it still emits valid JSON records with `type: "debug"`.

## Runtime behavior

- The boot indicator blinks yellow without blocking, then defaults to green.
- PIR is sampled every 25 ms and requires 75 ms of stable input.
- DHT22 is read every 2 seconds; failed values are reported as JSON `null`.
- DHT failure does not stop PIR polling, serial parsing, or actuator commands.
- Health changes set the default LED green/yellow only until a host LED command
  takes ownership. A sensor failure never overrides a host-selected red LED.
- Serial work is bounded per loop iteration and all `millis()` comparisons are
  safe across timer wraparound.

## Serial protocol

The default transport is 115200 baud, 8-N-1. Every frame is one minified JSON
object terminated by `\n`; no plain-text production logs are emitted. Complete
machine-readable examples are in `protocol_examples.ndjson`.

Normal telemetry:

```json
{"v":1,"type":"sensor_reading","device_id":"labmate-b3-stm32-01","bench_id":"B3","seq":0,"uptime_ms":2000,"temperature_c":24.6,"humidity_pct":43.1,"motion":false,"status":"ok","errors":[]}
```

DHT failure never reuses a stale sample:

```json
{"v":1,"type":"sensor_reading","device_id":"labmate-b3-stm32-01","bench_id":"B3","seq":1,"uptime_ms":4000,"temperature_c":null,"humidity_pct":null,"motion":false,"status":"degraded","errors":["DHT_READ_FAILED"]}
```

Send a command as one line:

```json
{"v":1,"type":"set_actuator","command_id":"resp-inc-0007-01","led":"red"}
```

Successful acknowledgement:

```json
{"v":1,"type":"command_ack","device_id":"labmate-b3-stm32-01","bench_id":"B3","command_id":"resp-inc-0007-01","status":"applied","led":"red","buzzer":false,"error":null}
```

`led` accepts `off`, `green`, `yellow`, or `red`; `buzzer` is optional. Commands
are transactional: if any requested capability is unavailable, nothing in that
command changes and the acknowledgement is `unsupported`. Malformed/overlong
input receives a rejected acknowledgement with `command_id: null`.

The eight most recent identified acknowledgements are cached. Reusing one of
those command IDs returns the original acknowledgement without reapplying the
outputs. Unknown fields are ignored for forward compatibility.

## Bring-up and verification

1. Build with the buzzer disabled and inspect the selected board/pin map.
2. Flash, reset, and confirm boot status appears within five seconds.
3. Confirm every serial-monitor line parses as JSON.
4. Observe at least ten DHT cycles at roughly two-second intervals.
5. Trigger/clear PIR and confirm the debounced state appears within 250 ms.
6. Exercise LED `off`, `green`, `yellow`, and `red` commands.
7. Send an invalid color, malformed JSON, and a line over 256 bytes; then verify
   a valid command still succeeds.
8. Disconnect/reconnect DHT data and verify degraded/null telemetry followed by
   automatic recovery.
9. Replay a recent command ID and confirm the output is not applied twice.
10. Run the PRD's 24-hour endurance test on the final hardware.

## Troubleshooting

- No JSON: confirm the selected Stream and 115200 baud, then verify whether the
  deployment uses `Serial` or a different MCU-to-MPU bridge endpoint.
- Always-degraded DHT: verify the data pin, shared ground, supply, pull-up, and
  that `DHT22` (not DHT11) is selected by the firmware.
- Wrong LED colors: verify per-channel wiring and change the polarity flag.
- No motion: allow the HC-SR501 warm-up period and verify its output voltage.
- Buzzer command unsupported: expected while `LABMATE_ENABLE_BUZZER` is `0`.

Known limitations match the PRD: a low PIR signal cannot prove physical
connection, the bridge endpoint and final pins require hardware confirmation,
and firmware has no network, persistence, anomaly policy, or wall clock.
