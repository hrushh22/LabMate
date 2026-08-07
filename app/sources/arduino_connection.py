"""Shared serial connection to the Arduino UNO Q.

Both `RealSensorSource` and `ArduinoActuatorProvider` talk to the same
physical board over the same serial port. This module holds a single
`ArduinoConnection` instance per (port, baud_rate) pair so they share
one `serial.Serial` object rather than fighting over the port.

The firmware speaks newline-delimited JSON in both directions:
  - Board -> Host: sensor_reading, device_status, command_ack, debug frames
  - Host -> Board: set_actuator commands
"""

from __future__ import annotations

import itertools
import json
import logging
import threading
import time
from typing import Callable

logger = logging.getLogger("labmate.arduino")

_instances: dict[tuple[str, int], "ArduinoConnection"] = {}
_instances_lock = threading.Lock()

_cmd_counter = itertools.count(1)

# Firmware sends telemetry roughly every 2s (DHT cycle) or on motion/health
# change; a few missed cycles is normal jitter, but silence past this is a
# genuine disconnect.
_STALE_AFTER_SECONDS = 8.0

# A brief USB/serial hiccup (the board resetting, a driver blip) can leave
# the open pyserial handle permanently broken on Windows even though the
# device re-enumerates fine -- every subsequent read/write raises the same
# error forever until something reopens the port. Rate-limited so a
# genuinely unplugged/missing device doesn't get hammered with retries.
_RECONNECT_COOLDOWN_SECONDS = 3.0


def get_connection(port: str, baud_rate: int) -> "ArduinoConnection":
    """Return the shared connection for this port, creating it if needed."""
    key = (port, baud_rate)
    with _instances_lock:
        if key not in _instances:
            _instances[key] = ArduinoConnection(port, baud_rate)
        return _instances[key]


class ArduinoConnection:
    """Thread-safe wrapper around a single serial.Serial to the UNO Q.

    Inbound frames are dispatched by type:
      - "sensor_reading"  -> registered sensor callbacks
      - "command_ack"     -> matched against pending command futures
      - "device_status"   -> logged, ignored for now
      - everything else   -> logged at DEBUG
    """

    def __init__(self, port: str, baud_rate: int) -> None:
        import serial  # type: ignore[import-untyped]
        self._serial_module = serial
        self._port = port
        self._baud_rate = baud_rate
        self._serial = serial.Serial(port, baud_rate, timeout=1)
        self._lock = threading.Lock()
        self._sensor_callbacks: list[Callable[[dict], None]] = []
        # pending ack futures: command_id -> threading.Event + result slot
        self._pending: dict[str, dict] = {}
        self._last_frame_monotonic: float | None = None
        self._last_reconnect_attempt: float | None = None
        logger.info("arduino_connection opened port=%s baud=%d", port, baud_rate)

    def _reconnect(self) -> bool:
        """Close and reopen the serial handle after a read/write failure.
        Returns True if a fresh handle was opened (not proof it's healthy
        yet -- the caller's next read/write is what actually confirms
        that), False if skipped by the cooldown or the reopen itself
        failed (e.g. the device really is gone)."""
        now = time.monotonic()
        if self._last_reconnect_attempt is not None and (now - self._last_reconnect_attempt) < _RECONNECT_COOLDOWN_SECONDS:
            return False
        self._last_reconnect_attempt = now
        try:
            self._serial.close()
        except Exception:
            pass  # already broken in whatever way got us here; nothing to salvage
        try:
            self._serial = self._serial_module.Serial(self._port, self._baud_rate, timeout=1)
            logger.info("arduino_connection reconnected port=%s baud=%d", self._port, self._baud_rate)
            return True
        except Exception as exc:
            logger.warning("arduino_connection reconnect failed: %s", exc)
            return False

    # -- registration -------------------------------------------------------

    def is_connected(self) -> bool:
        """Return True only if the serial handle is open AND we've heard a
        frame recently. `is_open`/`in_waiting` alone are not enough --
        unplugging a USB-serial adapter often leaves the pyserial handle
        reporting open right up until the next read/write raises, so a
        stale handle without recent traffic must count as disconnected."""
        try:
            if not (self._serial.is_open and self._serial.in_waiting >= 0):
                return False
        except Exception:
            return False
        if self._last_frame_monotonic is None:
            return False
        return (__import__("time").monotonic() - self._last_frame_monotonic) < _STALE_AFTER_SECONDS

    def add_sensor_callback(self, cb: Callable[[dict], None]) -> None:
        self._sensor_callbacks.append(cb)

    # -- reading ------------------------------------------------------------

    def drain(self) -> None:
        """Read all available bytes, parse complete JSON lines, dispatch."""
        with self._lock:
            try:
                while self._serial.in_waiting:
                    raw = self._serial.readline()
                    if not raw:
                        continue
                    line = raw.decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    try:
                        frame = json.loads(line)
                    except json.JSONDecodeError:
                        logger.debug("arduino non-json line: %r", line)
                        continue
                    self._dispatch(frame)
            except Exception as exc:
                logger.warning("arduino_connection read error (%s) -- attempting reconnect", exc)
                self._reconnect()

    def _dispatch(self, frame: dict) -> None:
        self._last_frame_monotonic = __import__("time").monotonic()
        ftype = frame.get("type", "")
        if ftype == "sensor_reading":
            for cb in self._sensor_callbacks:
                try:
                    cb(frame)
                except Exception as exc:
                    logger.warning("sensor callback error: %s", exc)
        elif ftype == "command_ack":
            cid = frame.get("command_id")
            if cid and cid in self._pending:
                self._pending[cid]["result"] = frame
                self._pending[cid]["event"].set()
        elif ftype == "device_status":
            logger.info("arduino device_status state=%s health=%s",
                        frame.get("state"), frame.get("status"))
        else:
            logger.debug("arduino frame type=%r", ftype)

    # -- writing ------------------------------------------------------------

    def send_set_actuator(self, led: str | None = None,
                          buzzer: bool | None = None,
                          timeout: float = 2.0) -> dict:
        """Send a set_actuator command and wait for its ack (up to timeout s)."""
        command_id = f"cmd-{next(_cmd_counter):06d}"
        payload: dict = {"v": 1, "type": "set_actuator", "command_id": command_id}
        if led is not None:
            payload["led"] = led
        if buzzer is not None:
            payload["buzzer"] = buzzer

        event = threading.Event()
        self._pending[command_id] = {"event": event, "result": None}

        line = json.dumps(payload, separators=(",", ":")) + "\n"
        with self._lock:
            try:
                self._serial.write(line.encode("utf-8"))
            except Exception as exc:
                logger.warning("arduino_connection write error (%s) -- attempting reconnect", exc)
                if not self._reconnect():
                    self._pending.pop(command_id, None)
                    return {"status": "error", "command_id": command_id, "error": str(exc)}
                try:
                    self._serial.write(line.encode("utf-8"))
                except Exception as retry_exc:
                    logger.warning("arduino_connection write retry failed: %s", retry_exc)
                    self._pending.pop(command_id, None)
                    return {"status": "error", "command_id": command_id, "error": str(retry_exc)}

        # drain inbound while waiting for ack
        deadline = __import__("time").monotonic() + timeout
        while not event.is_set():
            remaining = deadline - __import__("time").monotonic()
            if remaining <= 0:
                break
            self.drain()
            if not event.is_set():
                __import__("time").sleep(0.05)

        result = self._pending.pop(command_id, {}).get("result")
        if result is None:
            logger.warning("arduino ack timeout command_id=%s", command_id)
            return {"status": "timeout", "command_id": command_id}
        return result
