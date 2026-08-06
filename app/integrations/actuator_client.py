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
    """Sends set_actuator JSON commands to the UNO Q firmware and waits
    for the command_ack response. Uses the shared ArduinoConnection so
    sensor reads and actuator writes share one serial port."""

    name = "arduino"

    def __init__(self, port: str, baud_rate: int) -> None:
        try:
            import serial  # type: ignore[import-untyped]
            _ = serial
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "ArduinoActuatorProvider requires pyserial ('pip install pyserial') and a "
                "connected Arduino UNO Q. Set ACTUATOR_MODE=simulated to run without hardware."
            ) from exc
        from app.sources.arduino_connection import get_connection
        self._conn = get_connection(port, baud_rate)

    def set_led(self, color: str) -> dict:
        if color not in VALID_LED_COLORS:
            raise ValueError(f"invalid LED color: {color!r}")
        ack = self._conn.send_set_actuator(led=color)
        status = "triggered" if ack.get("status") == "applied" else ack.get("status", "error")
        return {"status": status, "color": color, "ack": ack}

    def set_buzzer(self, on: bool) -> dict:
        ack = self._conn.send_set_actuator(buzzer=on)
        status = "triggered" if ack.get("status") == "applied" else ack.get("status", "error")
        return {"status": status, "buzzer": "on" if on else "off", "ack": ack}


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

    @property
    def active_provider_name(self) -> str:
        """What actually got constructed ("arduino" or "console") -- not
        what `ACTUATOR_MODE` was configured to. Used by the dashboard's
        device-status card so it reflects reality, not just the config
        flag, when the real provider fails to construct (e.g. hardware
        disconnected at startup)."""
        return self._primary.name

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
