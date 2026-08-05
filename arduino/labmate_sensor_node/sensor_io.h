#pragma once

#include <Arduino.h>

#include "config.h"
#include "firmware_types.h"

#if LABMATE_ENABLE_DHT22
#include <DHT.h>
#endif

namespace labmate {

class SensorIO {
 public:
  SensorIO();
  void begin(uint32_t nowMs);
  bool pollPir(uint32_t nowMs);
  bool readDhtIfDue(uint32_t nowMs);
  SensorSnapshot snapshot() const;
  DeviceHealth health() const;

 private:
#if LABMATE_ENABLE_DHT22
  DHT dht_;
#endif
  uint32_t lastPirSampleMs_;
  uint32_t pirCandidateSinceMs_;
  uint32_t lastDhtAttemptMs_;
  bool pirCandidate_;
  bool pirStable_;
  bool dhtHasSample_;
  bool dhtValid_;
  float temperatureC_;
  float humidityPct_;
  DhtError dhtError_;
};

}  // namespace labmate
