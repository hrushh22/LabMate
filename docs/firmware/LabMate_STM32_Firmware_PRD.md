# LabMate — STM32H5 Sensor & Actuator Firmware PRD

**Version:** 1.0  
**Status:** Draft for implementation  
**Date:** August 4, 2026  
**Project:** Qualcomm Hackathon — LabMate  
**Target:** STM32H5 microcontroller on Arduino Uno Q

---

## 1. Executive Summary

The STM32H5 firmware is LabMate's deterministic edge I/O layer. It reads physical bench signals from a DHT22 temperature/humidity sensor and an HC-SR501 PIR motion sensor, controls an RGB status LED, and exchanges small newline-delimited JSON messages with the Arduino Uno Q's MPU-side bridge.

The firmware must remain intentionally narrow. It does **not** run the incident-detection agents, apply business anomaly thresholds, correlate sensor data with CI/test logs, call an LLM, access Jira, calculate bench health, or execute recovery policy. Those responsibilities remain on the QRB2210/Linux and FastAPI side. The STM32 validates hardware readings, reports device health, applies explicit actuator commands, and continues operating predictably when one peripheral fails.

This PRD turns the current project plan and prior design discussion into an implementation contract for the STM32 portion of `arduino/labmate_sensor_node/`.

## 2. Source Basis and Decisions

### 2.1 Source-derived requirements

The current LabMate plan requires a hand-written Arduino Uno Q sketch that:

- reads temperature and humidity when a sensor is available;
- reads PIR motion when a sensor is available;
- drives an RGB LED and, if present, a buzzer;
- sends `SensorReading` JSON over a serial boundary;
- receives simple LED and buzzer commands over the same boundary;
- keeps pin constants and wiring assumptions explicit; and
- can replace the simulated sensor/actuator boundary without changes to agent logic.

### 2.2 Decisions resolved by this PRD

| Decision | PRD choice |
|---|---|
| MCU language | C++ using the Arduino-compatible STM32 firmware environment |
| Default bench identity | `B3` to align with the deterministic LabMate demo |
| Default device identity | `labmate-b3-stm32-01` |
| Primary hardware | DHT22, HC-SR501 PIR, RGB LED |
| Buzzer | Optional, compile-time enabled only when hardware is available |
| Transport contract | Newline-delimited JSON over a serial stream; default 115200 baud |
| Time model | STM32 emits sequence number and uptime; the MPU/backend adds UTC receive time |
| Anomaly thresholds | Not owned by STM32; Agent 1/backend owns threshold and correlation policy |
| Pin mapping | Named constants in one configuration section; exact GPIO values finalized during wiring |
| Runtime model | Non-blocking loop; no long `delay()` calls in steady state |

### 2.3 Items not yet confirmed

The exact Uno Q MCU-to-MPU bridge API/port, final GPIO assignments, RGB LED common-anode versus common-cathode wiring, and physical buzzer availability are not established by the current source material. This PRD isolates each as configuration rather than embedding it in business logic.

## 3. Product Context

### 3.1 Problem statement

LabMate needs real physical telemetry and visible bench actuation without coupling backend agents to board-specific GPIO or sensor libraries. A small STM32 firmware layer provides a stable hardware abstraction and lets the FastAPI application switch from simulated to real boundaries through configuration rather than a rewrite.

### 3.2 Product objective

Implement a reliable STM32 sensor-and-actuator node that:

1. produces valid, versioned telemetry from the selected sensors;
2. accepts explicit actuator commands from the host;
3. reports failures without blocking unaffected functions;
4. exposes no AI, incident-policy, or network responsibilities; and
5. supports the LabMate Bench B3 demo and later real-hardware integration.

### 3.3 Primary users

- **Backend/integration developer:** consumes stable telemetry and sends actuator commands.
- **Firmware developer:** configures pins, builds, flashes, and diagnoses the sensor node.
- **Demo operator:** observes sensor values and visible LED state during the incident story.

### 3.4 Success measures

- The real STM32 source can replace the simulated source behind the existing application boundary.
- Valid telemetry is emitted continuously even when one sensor is degraded.
- Motion changes and LED commands are visible within the latency targets in this document.
- No backend agent depends on pin numbers, sensor libraries, or MCU-specific details.
- Firmware runs continuously for 24 hours without reset, parser lockup, or progressive memory growth.

## 4. System Boundary and Responsibility Split

```text
DHT22 ─┐
       ├─> STM32H5 firmware ── serial JSON ──> QRB2210/Linux bridge ──> FastAPI/Agents
PIR ───┘           ^                                  |
                   |                                  |
RGB LED <── actuator command JSON <───────────────────┘
(optional buzzer)
```

| Capability | STM32H5 | QRB2210/Linux bridge | FastAPI / Agents |
|---|---:|---:|---:|
| Read DHT22 and PIR pins | Owns | No | No |
| Normalize readings and report sensor errors | Owns | Forwards | Consumes |
| Maintain sequence and MCU uptime | Owns | Forwards | Consumes |
| Add synchronized UTC receive timestamp | No | Owns | Persists/uses |
| Apply incident thresholds | No | No | Agent 1 owns |
| Correlate with logs | No | No | Agent 1 owns |
| RAG/LLM investigation | No | No | Agent 2 owns |
| Select response/recovery policy | No | No | Agents 3–4 own |
| Drive RGB LED / optional buzzer | Executes command | Relays command | Decides command |
| Persist incidents or learning feedback | No | No | Backend owns |
| Network, HTTP, Jira, Slack | No | Bridge/backend only | Backend owns |

### Boundary rule

The STM32 may determine whether a hardware reading is structurally valid, but it must not decide that a valid temperature, humidity, or motion value constitutes a LabMate incident. For example, `41.2°C` is reported as data; the backend decides whether it is anomalous.

## 5. Scope

### 5.1 MVP in scope

- Hand-written C++ firmware for the STM32H5 side of Arduino Uno Q.
- DHT22 temperature and humidity acquisition.
- HC-SR501 PIR digital motion acquisition.
- RGB LED control for `off`, `green`, `yellow`, and `red`.
- Optional buzzer Boolean output behind a compile-time feature flag.
- Versioned newline-delimited JSON telemetry, command, acknowledgement, and status messages.
- Configurable `bench_id`, `device_id`, pins, LED polarity, serial rate, and sample intervals.
- Non-blocking scheduling, input bounds checks, malformed-command recovery, and sensor error reporting.
- Wiring and protocol documentation sufficient for the MPU/backend integrator.

### 5.2 Explicitly out of scope

- Python execution on the STM32.
- Wi-Fi, HTTP, FastAPI, database access, or cloud communication from the MCU.
- Physical/digital anomaly thresholding and incident correlation.
- LLM inference, RAG retrieval, Jira/Slack integration, or bench health scoring.
- Autonomous control of bench equipment or pipeline processes.
- Recovery actions other than the RGB LED and optional buzzer.
- Calibration-grade environmental measurement.
- Over-the-air firmware updates.
- Persistent storage of telemetry on the STM32.

## 6. Hardware and Configuration Assumptions

| Item | Requirement / assumption |
|---|---|
| Controller | STM32H5 microcontroller on Arduino Uno Q |
| Temperature/humidity | DHT22 connected directly to an STM32-accessible digital GPIO |
| Motion | HC-SR501 PIR digital output connected to an STM32-accessible GPIO |
| Visible actuator | RGB LED with one current-limiting resistor per color channel |
| Optional actuator | Buzzer, disabled by default unless present and electrically compatible |
| Breadboard | Used for the first implementation and demo wiring |
| DHT pull-up | Required when the selected DHT22 breakout does not already include it |
| LED polarity | Configurable as common-cathode or common-anode |
| Voltage compatibility | Must be verified against the final selected board pins and sensor modules before power-up |

### 6.1 Identity defaults

```cpp
constexpr char BENCH_ID[]  = "B3";
constexpr char DEVICE_ID[] = "labmate-b3-stm32-01";
constexpr char FIRMWARE_VERSION[] = "0.1.0";
```

Identity must be configurable in one location. Backend logic must not infer bench identity from a USB/serial port name.

### 6.2 Pin configuration

All hardware pins must be declared together at the top of the sketch or in a single `config.h`. The initial code must use logical names such as:

```cpp
PIN_DHT22_DATA
PIN_PIR_INPUT
PIN_LED_RED
PIN_LED_GREEN
PIN_LED_BLUE
PIN_BUZZER            // optional
```

Exact numeric pin values are a wiring deliverable, not an implicit firmware assumption.

## 7. Operational Flows

### 7.1 Boot and initialization

1. Configure serial transport.
2. Initialize GPIO directions and safe output states.
3. Keep buzzer off.
4. Indicate booting with a yellow blink when LED wiring is valid.
5. Initialize DHT22 and PIR abstractions.
6. Emit a `device_status` message with firmware version, identity, and sensor enablement.
7. Enter the non-blocking steady-state loop.

A DHT22 initialization/read failure must not prevent PIR polling, command processing, or LED control.

### 7.2 Normal telemetry

1. Poll PIR frequently enough to reflect a state change within 250 ms.
2. Read DHT22 on the configured 2-second cadence.
3. Emit a complete `sensor_reading` after each DHT cycle.
4. Emit an additional `sensor_reading` when the stable PIR state changes, subject to debounce/rate limiting.
5. Increment `seq` for every telemetry message.

### 7.3 Host response command

1. The backend selects an actuator state, such as red LED for an incident.
2. The MPU bridge writes a single JSON command line to the STM32.
3. STM32 validates the schema version, type, command ID, and field values.
4. STM32 applies supported outputs.
5. STM32 emits a `command_ack` with the resulting state or a rejection reason.

### 7.4 Sensor degradation

1. A DHT read returns invalid or non-finite data.
2. STM32 emits telemetry with `temperature_c` and `humidity_pct` set to `null`, `status` set to `degraded`, and an error code.
3. STM32 continues processing PIR and actuator commands.
4. A later valid DHT reading automatically returns the device to `ok` without a reset.

### 7.5 Reset behavior

- Buzzer is always off during reset/startup.
- LED enters the boot indication, then defaults to green when initialization completes unless the device is degraded.
- Sequence restarts at zero and `uptime_ms` restarts at zero.
- The first post-reset status message makes the reset observable to the bridge/backend.

## 8. Functional Requirements

| ID | Priority | Requirement | Acceptance condition |
|---|---|---|---|
| FR-001 | P0 | Initialize serial, sensors, and outputs without blocking the device when one sensor fails. | Firmware reaches the main loop and emits status even with the DHT data line disconnected. |
| FR-002 | P0 | Read DHT22 temperature and humidity every 2 seconds by default. | Valid readings appear in periodic telemetry at `2000 ms ± 250 ms` in normal operation. |
| FR-003 | P0 | Poll and debounce the HC-SR501 motion signal. | A stable PIR transition is reflected in emitted telemetry within 250 ms. |
| FR-004 | P0 | Emit one valid JSON object per line; never mix unstructured text into the production stream. | Every complete output line parses as JSON and includes `v` and `type`. |
| FR-005 | P0 | Include configurable device and bench identity in all telemetry/status messages. | `device_id` and `bench_id` match configured values. |
| FR-006 | P0 | Include monotonically increasing `seq` and `uptime_ms` in telemetry. | Bridge can detect reset and dropped messages without an MCU wall clock. |
| FR-007 | P0 | Accept `set_actuator` commands for LED `off/green/yellow/red`. | Valid command changes the physical LED and produces an acknowledgement. |
| FR-008 | P1 | Support buzzer on/off when `ENABLE_BUZZER` is enabled. | Buzzer is off at boot and follows valid commands; field is rejected or reported unsupported when disabled. |
| FR-009 | P0 | Acknowledge every well-formed command with `applied`, `rejected`, or `unsupported`. | Host receives an acknowledgement containing the same `command_id`. |
| FR-010 | P0 | Reject malformed, oversized, unknown-version, and unknown-type input without reset or parser lockup. | Subsequent valid command is processed normally after invalid input. |
| FR-011 | P0 | Report DHT read failures without reusing stale values as current data. | Failed fields are `null`, status is degraded, and error code is present. |
| FR-012 | P0 | Keep serial receive, PIR polling, DHT scheduling, telemetry, and actuation non-blocking in steady state. | No steady-state `delay()` long enough to violate latency requirements. |
| FR-013 | P0 | Centralize pin, polarity, identity, and timing configuration. | No pin numbers or identity strings are duplicated in runtime logic. |
| FR-014 | P1 | Treat duplicate command IDs idempotently. | Duplicate command does not toggle or compound state and is re-acknowledged consistently. |
| FR-015 | P1 | Emit a status record on boot and whenever device status changes between `ok` and `degraded`. | Host can observe firmware version, reset, enabled peripherals, and current status. |
| FR-016 | P1 | Support a compile-time debug mode without corrupting the production protocol. | Debug output is either disabled or emitted as valid JSON with `type: debug`. |

## 9. Serial Data Contract

### 9.1 Transport

| Property | Requirement |
|---|---|
| Framing | One UTF-8/ASCII JSON object per line, terminated by `\n` |
| Default rate | 115200 baud, 8 data bits, no parity, 1 stop bit |
| Maximum inbound line | 256 bytes unless changed by one configuration constant |
| Maximum outbound line | 512 bytes unless changed by one configuration constant |
| Schema version | Integer field `v`, initially `1` |
| Numeric formatting | Celsius and percent as JSON numbers; one decimal place is sufficient |
| Missing reading | JSON `null`, never a stale value presented as current |
| Wall-clock time | Added by the MPU/backend; not generated by STM32 |

The exact Uno Q internal/USB serial endpoint is an integration item. The framing and payload contract must remain the same regardless of the selected physical serial path.

### 9.2 Sensor telemetry

```json
{
  "v": 1,
  "type": "sensor_reading",
  "device_id": "labmate-b3-stm32-01",
  "bench_id": "B3",
  "seq": 42,
  "uptime_ms": 84210,
  "temperature_c": 24.6,
  "humidity_pct": 43.1,
  "motion": false,
  "status": "ok",
  "errors": []
}
```

Required fields:

| Field | Type | Notes |
|---|---|---|
| `v` | integer | Protocol version; initially `1` |
| `type` | string | Always `sensor_reading` for telemetry |
| `device_id` | string | Configured node identity |
| `bench_id` | string | Configured bench identity |
| `seq` | unsigned integer | Incremented per telemetry message; wraps naturally if required |
| `uptime_ms` | unsigned integer | MCU uptime from monotonic timer |
| `temperature_c` | number or null | Current valid DHT22 reading or null on failure |
| `humidity_pct` | number or null | Current valid DHT22 reading or null on failure |
| `motion` | boolean | Current debounced PIR state |
| `status` | string | `ok` or `degraded` |
| `errors` | array of strings | Empty on success; stable machine-readable codes on failure |

Proposed error codes:

- `DHT_READ_FAILED`
- `DHT_VALUE_INVALID`
- `COMMAND_LINE_TOO_LONG`
- `COMMAND_JSON_INVALID`
- `COMMAND_VERSION_UNSUPPORTED`
- `COMMAND_TYPE_UNSUPPORTED`
- `ACTUATOR_VALUE_INVALID`
- `BUZZER_UNAVAILABLE`

### 9.3 Device status

```json
{
  "v": 1,
  "type": "device_status",
  "device_id": "labmate-b3-stm32-01",
  "bench_id": "B3",
  "uptime_ms": 2150,
  "firmware_version": "0.1.0",
  "state": "ready",
  "enabled": {
    "dht22": true,
    "pir": true,
    "rgb_led": true,
    "buzzer": false
  },
  "status": "ok",
  "errors": []
}
```

### 9.4 Actuator command

```json
{
  "v": 1,
  "type": "set_actuator",
  "command_id": "resp-inc-0007-01",
  "led": "red",
  "buzzer": false
}
```

- `command_id` is required and unique from the host's perspective.
- `led` accepts only `off`, `green`, `yellow`, or `red`.
- `buzzer` is optional. If omitted, its current state is unchanged. If the feature is disabled, the command is acknowledged as partially unsupported or rejected according to the implementation rule selected during integration.
- Unknown fields may be ignored for forward compatibility, but unknown required values must not be silently accepted.

### 9.5 Command acknowledgement

```json
{
  "v": 1,
  "type": "command_ack",
  "device_id": "labmate-b3-stm32-01",
  "bench_id": "B3",
  "command_id": "resp-inc-0007-01",
  "status": "applied",
  "led": "red",
  "buzzer": false,
  "error": null
}
```

Acknowledgement `status` values:

- `applied`: all requested supported fields were applied;
- `rejected`: command could not be applied because it was invalid; or
- `unsupported`: command was valid but requested a disabled capability.

### 9.6 Backend enrichment

The MPU bridge converts the MCU message into the application's `SensorReading` representation by adding a synchronized UTC receive timestamp and preserving `device_id`, `bench_id`, `seq`, and `uptime_ms`. The bridge must not silently replace an MCU-reported `null` with an old reading.

## 10. Firmware Runtime Model

### 10.1 Scheduling

| Task | Default cadence | Behavior |
|---|---:|---|
| Serial receive and line assembly | Every loop iteration | Consume available bytes without blocking |
| PIR sample/debounce | 50 ms | Update stable state and mark transition |
| DHT22 read | 2000 ms | Read once per cadence; validate result |
| Periodic telemetry | 2000 ms | Emit latest complete snapshot after DHT cycle |
| Motion-change telemetry | On stable transition | Emit snapshot, rate limited to prevent flooding |
| Status telemetry | Boot and status transition | Emit only when operational state changes |
| LED/buzzer output | Immediately after valid command | Apply and acknowledge within latency target |

### 10.2 Main-loop pseudocode

```cpp
void setup() {
  loadConfiguration();
  initializeSerial();
  initializeSafeOutputs();
  initializeSensors();
  emitDeviceStatus();
}

void loop() {
  processSerialInput();
  pollPirIfDue();
  readDhtIfDue();
  emitTelemetryIfDueOrMotionChanged();
  emitStatusIfChanged();
}
```

### 10.3 State model

The implementation should keep device health and actuator state separate.

**Device health:**

- `booting`: hardware is initializing;
- `ready`: enabled sensors are producing valid readings; and
- `degraded`: one or more enabled sensor operations are failing.

**Actuator state:**

- LED: `off`, `green`, `yellow`, or `red`;
- buzzer: `off` or `on` when enabled.

A sensor failure does not automatically override a host-selected red incident LED. The MCU reports degradation; the host remains the policy owner.

## 11. Error Handling and Safety

### 11.1 Sensor failures

- Validate readings for finite numeric values and structurally valid humidity.
- Do not report cached values as if they were newly sampled.
- Continue unaffected tasks after a sensor error.
- Automatically recover when valid readings resume.
- Keep an internal consecutive-failure counter for diagnostics; exposing the counter is optional in v1.

The HC-SR501's normal low output cannot, by itself, prove that the sensor is physically connected. Detecting a disconnected PIR would require additional electrical diagnostics and is outside MVP scope.

### 11.2 Serial failures

- Use a fixed maximum input buffer.
- Discard an overlong line through the next newline and report a stable error code.
- Clear parser state after each complete line, valid or invalid.
- Never block waiting for a complete command.
- Never execute a partially parsed actuator command.

### 11.3 Output safety

- Buzzer defaults to off before any other initialization.
- LED channels initialize to off before boot indication.
- Unsupported commands never modify current outputs.
- On MCU reset, outputs return to safe defaults; the host may reassert the desired state after the boot status message.
- MVP does not infer a host disconnect or change outputs on communication timeout. A later lease/watchdog policy may be added if required.

### 11.4 Electrical safety gates

Before first power-up, confirm:

- selected GPIO voltage compatibility;
- DHT22 module supply and pull-up arrangement;
- PIR output compatibility;
- RGB LED polarity and current-limiting resistors; and
- buzzer drive current or need for a transistor driver, if a buzzer is added.

## 12. Non-Functional Requirements

| ID | Requirement | Target |
|---|---|---|
| NFR-001 | Boot readiness | First `device_status` within 5 seconds of reset under normal hardware conditions |
| NFR-002 | Motion latency | Stable PIR transition represented within 250 ms |
| NFR-003 | Actuation latency | Valid command applied and acknowledged within 200 ms after full line receipt |
| NFR-004 | Telemetry cadence | 2 seconds ± 250 ms during normal operation |
| NFR-005 | Availability | One failed sensor does not stop other I/O or command handling |
| NFR-006 | Stability | 24-hour run with no unexpected reset, deadlock, parser stall, or progressive memory growth |
| NFR-007 | Determinism | No network calls, file I/O, or variable-latency AI work on the MCU |
| NFR-008 | Maintainability | Hardware-specific settings centralized; protocol fields documented and versioned |
| NFR-009 | Memory discipline | Fixed-size receive buffer and no unbounded allocations in steady state |
| NFR-010 | Security | No credentials or secrets stored in firmware; only local serial command surface in MVP |
| NFR-011 | Compatibility | Backend sees the same conceptual `SensorReading` regardless of simulated or real source |

## 13. Observability and Diagnostics

- Every production serial output line must be valid JSON.
- `device_status` exposes firmware version, reset/boot, enabled devices, and health.
- `seq` and `uptime_ms` let the host identify resets, duplicates, and gaps.
- Stable error codes are preferred over free-form text.
- A compile-time debug flag may add `debug` JSON records, but production defaults to debug off.
- The README must include a serial monitor example and expected messages for boot, normal readings, sensor failure, and LED command acknowledgement.

## 14. Verification Plan

### 14.1 Firmware/component checks

| Test | Procedure | Pass condition |
|---|---|---|
| Build/flash | Compile and flash the target STM32 configuration | No compile errors; firmware boots |
| Boot status | Reset with all hardware connected | Status message arrives within 5 seconds |
| DHT normal | Observe at least 10 read cycles | Numeric temperature/humidity; cadence within target |
| DHT failure | Disconnect data line or substitute test failure | Null environmental fields; degraded status; no reset |
| DHT recovery | Restore sensor connection | Valid values resume and status returns to ok |
| PIR transition | Trigger and clear motion | Boolean state change reported within 250 ms |
| LED commands | Send off/green/yellow/red commands | Correct physical color and matching ack |
| Invalid LED | Send unsupported color | Rejected ack; current output unchanged |
| Malformed JSON | Send truncated/invalid command | No output change; later valid command succeeds |
| Oversized line | Exceed configured input length | Line discarded; parser recovers at next newline |
| Duplicate command | Resend same command ID | Same state; consistent acknowledgement |
| Optional buzzer disabled | Send buzzer command | Unsupported/rejected ack; firmware remains healthy |
| Reset behavior | Reset while LED is red | Buzzer off, boot indication, status emitted, sequence reset |
| Endurance | Run continuous telemetry and periodic commands for 24 hours | No unexpected reset, stall, or increasing resource use |

### 14.2 MPU/backend integration checks

1. MPU bridge opens the selected serial endpoint.
2. Every STM32 message is parsed without board-specific logic in the agents.
3. Bridge adds UTC receive time and forwards a valid real `SensorReading`.
4. `SENSOR_SOURCE=real` produces live data through the existing source interface.
5. Agent 3/actuator client sends red/yellow/green commands through the bridge.
6. STM32 acknowledgement is visible in integration logs or device status.
7. The Bench B3 incident flow can visibly set red, then return to green after simulated recovery.

### 14.3 Traceability to the LabMate demo

| Demo step | STM32 contribution |
|---|---|
| Bench reports rising temperature | Emits current DHT22 reading; no local threshold decision |
| Unexpected motion is observed | Emits current debounced PIR state |
| Agent 1 creates incident | No MCU action; backend responsibility |
| Agent 3 responds | Applies red LED and optional buzzer command |
| Recovery is authorized | Continues telemetry during cooldown/recovery simulation |
| Recovery succeeds | Applies green LED command |

## 15. Acceptance Criteria / Definition of Done

The STM32 implementation is complete when all of the following are true:

- `arduino/labmate_sensor_node/` contains a hand-written, buildable firmware implementation.
- The implementation is C++ and does not require Python on the MCU.
- DHT22, HC-SR501, and RGB LED pin assumptions are documented.
- Identity, pins, LED polarity, sample cadence, serial rate, and optional buzzer are centrally configurable.
- Boot status, telemetry, commands, and acknowledgements follow the v1 JSON contract.
- Periodic telemetry includes `device_id`, `bench_id`, `seq`, `uptime_ms`, temperature, humidity, motion, status, and errors.
- DHT failures produce null values and do not block PIR or actuator control.
- Valid LED commands are applied and acknowledged within 200 ms.
- Malformed and oversized serial input does not crash or wedge the parser.
- Production serial output contains no non-JSON diagnostic text.
- The MPU bridge can consume real telemetry and relay commands without changes to Agent 1–4 code.
- All P0 verification tests pass, and the 24-hour endurance test completes successfully.
- README documentation includes wiring, build/flash steps, serial protocol, configuration, and troubleshooting.

## 16. Implementation Work Breakdown

### Milestone 0 — Contract and wiring lock

- Confirm STM32-accessible pins for DHT22, PIR, and three LED channels.
- Confirm RGB LED polarity and required resistors.
- Confirm the serial endpoint used by the MPU bridge.
- Commit v1 JSON examples and identity defaults.

### Milestone 1 — Sensor and actuator bring-up

- Create central configuration constants.
- Bring up RGB LED safe states and color mapping.
- Read DHT22 on the required cadence.
- Poll/debounce PIR without blocking.
- Add optional buzzer feature flag, with hardware disabled by default.

### Milestone 2 — Protocol implementation

- Add fixed-size line receiver.
- Add JSON serialization for status and telemetry.
- Add strict command validation and acknowledgements.
- Add sequence, uptime, and stable error codes.

### Milestone 3 — Reliability hardening

- Remove steady-state blocking delays.
- Add DHT failure/recovery behavior.
- Add overlong/malformed command recovery.
- Add duplicate command handling.
- Run component and endurance tests.

### Milestone 4 — LabMate integration

- Implement or finalize the MPU serial bridge.
- Map MCU telemetry to the backend `SensorReading` contract.
- Map backend actuator requests to `set_actuator` commands.
- Validate the real-source configuration switch.
- Run the Bench B3 LED response/recovery flow.

### Milestone 5 — Documentation and handoff

- Document wiring and electrical assumptions.
- Document build/flash/monitor commands.
- Add protocol examples and troubleshooting.
- Record known limitations and deferred items.

## 17. Proposed Firmware Structure

The MVP may remain a single readable sketch, consistent with the current plan. If the file becomes difficult to maintain, use small helper files without introducing framework complexity.

```text
arduino/labmate_sensor_node/
├── labmate_sensor_node.ino     # setup, loop, scheduling, integration
├── config.h                    # identity, pins, polarity, timing, feature flags
├── sensor_io.h/.cpp            # optional: DHT22 and PIR abstraction
├── actuator_io.h/.cpp          # optional: RGB LED and buzzer abstraction
└── serial_protocol.h/.cpp      # optional: line parser and JSON messages
```

Recommended internal responsibilities:

- `config`: compile-time product configuration;
- `sensor_io`: raw acquisition and structural validation only;
- `actuator_io`: map logical states to GPIO considering LED polarity;
- `serial_protocol`: framing, parsing, validation, serialization; and
- main controller: non-blocking schedule and state coordination.

## 18. Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Exact Uno Q MCU–MPU serial path is not confirmed | Real integration may stall despite working firmware | Lock the bridge endpoint in Milestone 0; keep payload/framing transport-independent |
| Wrong GPIO or voltage assumption | Hardware damage or nonfunctional sensor | Verify board pin map and voltage before wiring/power-up |
| DHT22 intermittent read failures | False gaps or stale telemetry | Enforce cadence, null failed values, report errors, and auto-recover |
| PIR false triggers or long hold time | Noisy motion telemetry | Debounce, report state rather than infer incidents, and let backend policy handle significance |
| RGB LED polarity mismatch | Incorrect colors or always-on channels | Add common-anode/common-cathode configuration and a color self-test |
| Serial parser desynchronization | Commands stop working | Newline framing, fixed buffer, discard-overlong-line behavior, and recovery tests |
| Protocol drift between MCU and bridge | Integration breakage | Version every message and keep contract examples in shared documentation/tests |
| Buzzer hardware unavailable | Acceptance ambiguity | Treat buzzer as P1 optional; disable by default; RGB LED remains the P0 actuator |
| MCU is assigned backend policy | Duplicate or inconsistent incident behavior | Enforce the boundary rule: MCU validates data but never applies incident thresholds |

## 19. Deferred Enhancements

- Host heartbeat and actuator lease/failsafe behavior.
- Runtime configuration of bench/device identity.
- Firmware update mechanism.
- Additional sensors or analog inputs.
- Local ring buffer for temporary transport outages.
- Cryptographic command authentication if the command surface becomes network-reachable.
- Calibration workflow and sensor replacement metadata.
- Hardware watchdog policy after MVP stability is established.
- Rich LED patterns driven by an explicit host pattern command.

## 20. Final Open Decisions Before Wiring

These do not change the PRD boundary but must be recorded in the implementation README:

1. Exact STM32 pin numbers for DHT22, PIR, and RGB channels.
2. Whether the RGB LED is common-anode or common-cathode.
3. Whether the DHT22 is a bare sensor or a breakout with an onboard pull-up.
4. Exact MPU-visible serial endpoint and ownership model.
5. Whether a buzzer is physically included in the first demo.
6. Whether the bridge wants `unsupported` or `rejected` for a disabled optional buzzer field.

---

## Appendix A — Recommended Initial Configuration

```cpp
#define ENABLE_DHT22   1
#define ENABLE_PIR     1
#define ENABLE_RGB_LED 1
#define ENABLE_BUZZER  0

constexpr uint32_t SERIAL_BAUD = 115200;
constexpr uint32_t DHT_SAMPLE_INTERVAL_MS = 2000;
constexpr uint32_t PIR_POLL_INTERVAL_MS = 50;
constexpr uint32_t PIR_DEBOUNCE_MS = 100;
constexpr uint32_t MOTION_EVENT_MIN_INTERVAL_MS = 250;
constexpr size_t SERIAL_INPUT_MAX_BYTES = 256;

constexpr char BENCH_ID[] = "B3";
constexpr char DEVICE_ID[] = "labmate-b3-stm32-01";
```

These values are product defaults for the first implementation, not statements about the final electrical pin map.

## Appendix B — Responsibility Checklist

**STM32 does:**

- read sensors;
- validate reading shape;
- report values/errors;
- maintain sequence and uptime;
- parse explicit local commands;
- drive LED/buzzer; and
- acknowledge applied state.

**STM32 does not:**

- decide an incident threshold;
- correlate with logs;
- call an LLM or RAG index;
- create tickets or alerts;
- calculate bench health;
- authorize recovery; or
- control bench equipment beyond the approved indicator outputs.
