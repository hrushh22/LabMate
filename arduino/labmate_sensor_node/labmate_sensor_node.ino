#include "actuator_io.h"
#include "config.h"
#include "firmware_types.h"
#include "sensor_io.h"
#include "serial_protocol.h"

namespace {

labmate::ActuatorIO actuators;
labmate::SensorIO sensors;
labmate::SerialProtocol protocol(LABMATE_SERIAL, actuators);

uint32_t bootStartedMs = 0U;
uint32_t lastBootBlinkMs = 0U;
uint32_t lastTelemetryMs = 0U;
bool bootComplete = false;
bool bootLedOn = true;
bool motionTelemetryPending = false;
labmate::DeviceHealth reportedHealth = labmate::DeviceHealth::Ok;

bool elapsed(uint32_t nowMs, uint32_t sinceMs, uint32_t intervalMs) {
  return static_cast<uint32_t>(nowMs - sinceMs) >= intervalMs;
}

labmate::DeviceState deviceState(labmate::DeviceHealth health) {
  if (!bootComplete) {
    return labmate::DeviceState::Booting;
  }
  return health == labmate::DeviceHealth::Degraded
             ? labmate::DeviceState::Degraded
             : labmate::DeviceState::Ready;
}

void applyDefaultHealthLed(labmate::DeviceHealth health) {
  if (protocol.hostOwnsLed()) {
    return;
  }
  actuators.setLed(health == labmate::DeviceHealth::Degraded
                       ? labmate::LedState::Yellow
                       : labmate::LedState::Green);
}

void updateBootIndicator(uint32_t nowMs, labmate::DeviceHealth health) {
  if (bootComplete) {
    return;
  }

  if (elapsed(nowMs, bootStartedMs, labmate::config::kBootIndicationMs)) {
    bootComplete = true;
    applyDefaultHealthLed(health);
    reportedHealth = health;
    protocol.emitDeviceStatus(deviceState(health), health, sensors.snapshot(),
                              nowMs);
    protocol.emitDebug("boot_complete", nowMs);
    return;
  }

  if (!protocol.hostOwnsLed() &&
      elapsed(nowMs, lastBootBlinkMs,
              labmate::config::kBootBlinkIntervalMs)) {
    lastBootBlinkMs = nowMs;
    bootLedOn = !bootLedOn;
    actuators.setLed(bootLedOn ? labmate::LedState::Yellow
                               : labmate::LedState::Off);
  }
}

}  // namespace

void setup() {
  LABMATE_SERIAL.begin(labmate::config::kSerialBaud);

  actuators.begin();
  actuators.setLed(labmate::LedState::Yellow);

  bootStartedMs = millis();
  lastBootBlinkMs = bootStartedMs;
  lastTelemetryMs = bootStartedMs;
  sensors.begin(bootStartedMs);

  const uint32_t nowMs = millis();
  reportedHealth = sensors.health();
  protocol.emitDeviceStatus(labmate::DeviceState::Booting, reportedHealth,
                            sensors.snapshot(), nowMs);
}

void loop() {
  const uint32_t nowMs = millis();

  protocol.poll();
  if (sensors.pollPir(nowMs)) {
    motionTelemetryPending = true;
  }

  const bool dhtCycleCompleted = sensors.readDhtIfDue(nowMs);
  const labmate::DeviceHealth currentHealth = sensors.health();
  updateBootIndicator(nowMs, currentHealth);

  if (dhtCycleCompleted) {
    protocol.emitTelemetry(sensors.snapshot(), currentHealth, nowMs);
    lastTelemetryMs = nowMs;
    motionTelemetryPending = false;
  } else if (motionTelemetryPending &&
             elapsed(nowMs, lastTelemetryMs,
                     labmate::config::kMotionTelemetryRateLimitMs)) {
    protocol.emitTelemetry(sensors.snapshot(), currentHealth, nowMs);
    lastTelemetryMs = nowMs;
    motionTelemetryPending = false;
  }

  if (bootComplete && currentHealth != reportedHealth) {
    reportedHealth = currentHealth;
    applyDefaultHealthLed(currentHealth);
    protocol.emitDeviceStatus(deviceState(currentHealth), currentHealth,
                              sensors.snapshot(), nowMs);
  }
}
