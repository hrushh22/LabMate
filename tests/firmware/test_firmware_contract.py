import json
import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
FIRMWARE = ROOT / "arduino" / "labmate_sensor_node"


class FirmwareContractTests(unittest.TestCase):
    def test_expected_sources_exist(self):
        expected = {
            "labmate_sensor_node.ino",
            "config.h",
            "firmware_types.h",
            "sensor_io.h",
            "sensor_io.cpp",
            "actuator_io.h",
            "actuator_io.cpp",
            "serial_protocol.h",
            "serial_protocol.cpp",
            "README.md",
            "protocol_examples.ndjson",
        }
        self.assertTrue(expected.issubset({path.name for path in FIRMWARE.iterdir()}))

    def test_protocol_examples_are_valid_and_versioned(self):
        examples = []
        for line in (FIRMWARE / "protocol_examples.ndjson").read_text().splitlines():
            examples.append(json.loads(line))
        self.assertGreaterEqual(len(examples), 5)
        self.assertTrue(all(item["v"] == 1 and item["type"] for item in examples))
        self.assertIn("sensor_reading", {item["type"] for item in examples})
        self.assertIn("set_actuator", {item["type"] for item in examples})
        self.assertIn("command_ack", {item["type"] for item in examples})

    def test_telemetry_examples_have_required_fields(self):
        required = {
            "device_id",
            "bench_id",
            "seq",
            "uptime_ms",
            "temperature_c",
            "humidity_pct",
            "motion",
            "status",
            "errors",
        }
        records = [
            json.loads(line)
            for line in (FIRMWARE / "protocol_examples.ndjson").read_text().splitlines()
            if '"type":"sensor_reading"' in line
        ]
        self.assertTrue(records)
        for record in records:
            self.assertTrue(required.issubset(record))

    def test_degraded_example_uses_null_not_stale_values(self):
        records = [
            json.loads(line)
            for line in (FIRMWARE / "protocol_examples.ndjson").read_text().splitlines()
        ]
        degraded = next(item for item in records if item.get("status") == "degraded")
        self.assertIsNone(degraded["temperature_c"])
        self.assertIsNone(degraded["humidity_pct"])
        self.assertIn("DHT_READ_FAILED", degraded["errors"])

    def test_runtime_has_no_delay_calls(self):
        runtime = "\n".join(
            path.read_text()
            for path in FIRMWARE.iterdir()
            if path.suffix in {".ino", ".cpp", ".h"}
        )
        self.assertIsNone(re.search(r"\bdelay\s*\(", runtime))

    def test_hardware_configuration_is_centralized(self):
        config = (FIRMWARE / "config.h").read_text()
        for name in (
            "LABMATE_PIN_DHT22_DATA",
            "LABMATE_PIN_PIR_INPUT",
            "LABMATE_PIN_LED_RED",
            "LABMATE_PIN_LED_GREEN",
            "LABMATE_PIN_LED_YELLOW",
            "LABMATE_BUZZER_I2C_ADDRESS",
        ):
            self.assertIn(name, config)
        self.assertNotIn("LABMATE_PIN_LED_BLUE", config)
        self.assertIn("kMaxInboundLineBytes = 256U", config)
        self.assertIn("LABMATE_ENABLE_BUZZER 1", config)

    def test_yellow_state_uses_the_physical_yellow_led(self):
        actuator = (FIRMWARE / "actuator_io.cpp").read_text()
        self.assertIn(
            "writeLedChannel(LABMATE_PIN_LED_YELLOW, state == LedState::Yellow)",
            actuator,
        )
        self.assertNotIn("LABMATE_PIN_LED_BLUE", actuator)
        self.assertNotRegex(
            actuator,
            r"LedState::Red\s*\|\|\s*state\s*==\s*LedState::Yellow",
        )
        self.assertNotRegex(
            actuator,
            r"LedState::Green\s*\|\|\s*state\s*==\s*LedState::Yellow",
        )


if __name__ == "__main__":
    unittest.main()
