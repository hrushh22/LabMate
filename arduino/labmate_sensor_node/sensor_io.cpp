#include "sensor_io.h"

#include <math.h>

namespace labmate {
namespace {

bool elapsed(uint32_t nowMs, uint32_t sinceMs, uint32_t intervalMs) {
  return static_cast<uint32_t>(nowMs - sinceMs) >= intervalMs;
}

}  // namespace

SensorIO::SensorIO()
#if LABMATE_ENABLE_DHT22
    : dht_(LABMATE_PIN_DHT22_DATA, DHT22), lastPirSampleMs_(0),
#else
    : lastPirSampleMs_(0),
#endif
      pirCandidateSinceMs_(0),
      lastDhtAttemptMs_(0),
      pirCandidate_(false),
      pirStable_(false),
      dhtHasSample_(false),
      dhtValid_(false),
      temperatureC_(0.0F),
      humidityPct_(0.0F),
      dhtError_(DhtError::None) {}

void SensorIO::begin(uint32_t nowMs) {
#if LABMATE_ENABLE_PIR
  // INPUT_PULLDOWN, not plain INPUT: a floating digital pin has no
  // defined state when the PIR module isn't actively driving it, and
  // commonly settles HIGH from noise/capacitive coupling once a wire is
  // connected (exactly "always true when plugged in" with no real
  // motion behind it). The internal pull-down guarantees a clean LOW
  // (no motion) baseline; the PIR's own active-HIGH output on real
  // motion easily overrides a weak pull-down.
  pinMode(LABMATE_PIN_PIR_INPUT, INPUT_PULLDOWN);
  pirCandidate_ = digitalRead(LABMATE_PIN_PIR_INPUT) == HIGH;
  pirStable_ = pirCandidate_;
#endif
  lastPirSampleMs_ = nowMs;
  pirCandidateSinceMs_ = nowMs;
  lastDhtAttemptMs_ = nowMs;
#if LABMATE_ENABLE_DHT22
  dht_.begin();
#endif
}

bool SensorIO::pollPir(uint32_t nowMs) {
#if !LABMATE_ENABLE_PIR
  (void)nowMs;
  return false;
#else
  if (!elapsed(nowMs, lastPirSampleMs_, config::kPirSampleIntervalMs)) {
    return false;
  }
  lastPirSampleMs_ = nowMs;

  const bool rawMotion = digitalRead(LABMATE_PIN_PIR_INPUT) == HIGH;
  if (rawMotion != pirCandidate_) {
    pirCandidate_ = rawMotion;
    pirCandidateSinceMs_ = nowMs;
    return false;
  }
  if (pirCandidate_ != pirStable_ &&
      elapsed(nowMs, pirCandidateSinceMs_, config::kPirDebounceMs)) {
    pirStable_ = pirCandidate_;
    return true;
  }
  return false;
#endif
}

bool SensorIO::readDhtIfDue(uint32_t nowMs) {
  if (!elapsed(nowMs, lastDhtAttemptMs_, config::kDhtIntervalMs)) {
    return false;
  }
  lastDhtAttemptMs_ = nowMs;

#if !LABMATE_ENABLE_DHT22
  return true;
#else
  // The Adafruit driver caches the physical transaction when these two
  // accessors are called back-to-back.
  const float humidity = dht_.readHumidity();
  const float temperature = dht_.readTemperature();
  dhtHasSample_ = true;
  dhtValid_ = false;

  if (!isfinite(humidity) || !isfinite(temperature)) {
    dhtError_ = DhtError::ReadFailed;
    return true;
  }
  if (humidity < config::kDhtMinHumidityPct ||
      humidity > config::kDhtMaxHumidityPct ||
      temperature < config::kDhtMinTemperatureC ||
      temperature > config::kDhtMaxTemperatureC) {
    dhtError_ = DhtError::ValueInvalid;
    return true;
  }

  temperatureC_ = temperature;
  humidityPct_ = humidity;
  dhtValid_ = true;
  dhtError_ = DhtError::None;
  return true;
#endif
}

SensorSnapshot SensorIO::snapshot() const {
  SensorSnapshot value;
  value.dhtEnabled = LABMATE_ENABLE_DHT22 != 0;
  value.dhtHasSample = dhtHasSample_;
  value.dhtValid = dhtValid_;
  value.temperatureC = temperatureC_;
  value.humidityPct = humidityPct_;
  value.motion = pirStable_;
  value.dhtError = dhtError_;
  return value;
}

DeviceHealth SensorIO::health() const {
#if LABMATE_ENABLE_DHT22
  if (dhtHasSample_ && !dhtValid_) {
    return DeviceHealth::Degraded;
  }
#endif
  return DeviceHealth::Ok;
}

}  // namespace labmate
