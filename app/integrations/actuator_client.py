"""Physical actuation boundary: RGB LED + buzzer, console-simulated or a
real Arduino UNO Q over serial. Console mode is the default and what
every test exercises; Arduino mode sends the same two-word command
protocol the hand-written sketch understands (see
`arduino/labmate_sensor_node/labmate_sensor_node.ino`).
"""

from __future__ import annotations

import logging
from typing import Protocol

from app.config import Settings

logger = logging.getLogger("labmate.actuator")

VALID_LED_COLORS = {"green", "yellow", "red"}


class ActuatorProvider(Protocol):
    name: str

    def set_led(self, color: str) -> dict: ...
    def set_buzzer(self, on: bool) -> dict: ...


class ConsoleActuatorProvider:
    """Logs the state change and mirrors it on the dashboard -- this is
    the 'physical' output for every simulated demo run."""

    name = "console"

    def __init__(self) -> None:
        self.led_color = "green"
        self.buzzer_on = False

    def set_led(self, color: str) -> dict:
        if color not in VALID_LED_COLORS:
            raise ValueError(f"invalid LED color: {color!r}")
        self.led_color = color
        logger.info("actuator LED=%s (console)", color)
        return {"status": "triggered", "color": color}

    def set_buzzer(self, on: bool) -> dict:
        self.buzzer_on = on
        logger.info("actuator buzzer=%s (console)", "on" if on else "off")
        return {"status": "triggered", "buzzer": "on" if on else "off"}


class ArduinoActuatorProvider:
    """Sends `LED <COLOR>` / `BUZZER <ON|OFF>` commands over serial,
    matching the command grammar the UNO Q sketch parses."""

    name = "arduino"

    def __init__(self, port: str, baud_rate: int) -> None:
        try:
            import serial  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover - exercised only with real hardware
            raise RuntimeError(
                "ArduinoActuatorProvider requires pyserial ('pip install pyserial') and a "
                "connected Arduino UNO Q. Set ACTUATOR_MODE=simulated to run without hardware."
            ) from exc
        self._serial = serial.Serial(port, baud_rate, timeout=1)

    def set_led(self, color: str) -> dict:
        if color not in VALID_LED_COLORS:
            raise ValueError(f"invalid LED color: {color!r}")
        self._serial.write(f"LED {color.upper()}\n".encode("utf-8"))
        return {"status": "triggered", "color": color}

    def set_buzzer(self, on: bool) -> dict:
        self._serial.write(f"BUZZER {'ON' if on else 'OFF'}\n".encode("utf-8"))
        return {"status": "triggered", "buzzer": "on" if on else "off"}


def get_actuator_provider(settings: Settings) -> ActuatorProvider:
    if settings.actuator_mode == "real":
        return ArduinoActuatorProvider(settings.arduino_serial_port, settings.arduino_baud_rate)
    return ConsoleActuatorProvider()


class ActuatorClient:
    def __init__(self, settings: Settings) -> None:
        try:
            self._primary: ActuatorProvider = get_actuator_provider(settings)
        except Exception as exc:
            logger.warning("primary actuator provider unavailable (%s); using console", exc)
            self._primary = ConsoleActuatorProvider()
        self._fallback = ConsoleActuatorProvider()

    def set_led(self, color: str) -> dict:
        try:
            return self._primary.set_led(color)
        except ValueError:
            raise
        except Exception as exc:
            logger.warning("actuator provider=%s set_led failed (%s); falling back to console", self._primary.name, exc)
            return self._fallback.set_led(color)

    def set_buzzer(self, on: bool) -> dict:
        try:
            return self._primary.set_buzzer(on)
        except Exception as exc:
            logger.warning("actuator provider=%s set_buzzer failed (%s); falling back to console", self._primary.name, exc)
            return self._fallback.set_buzzer(on)
