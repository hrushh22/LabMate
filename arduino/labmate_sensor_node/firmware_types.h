#pragma once

#include <Arduino.h>

namespace labmate {

enum class LedState : uint8_t { Off, Green, Yellow, Red };
enum class DeviceHealth : uint8_t { Ok, Degraded };
enum class DeviceState : uint8_t { Booting, Ready, Degraded };
enum class DhtError : uint8_t { None, ReadFailed, ValueInvalid };

struct SensorSnapshot {
  bool dhtEnabled;
  bool dhtHasSample;
  bool dhtValid;
  float temperatureC;
  float humidityPct;
  bool motion;
  DhtError dhtError;
};

struct ActuatorState {
  LedState led;
  bool buzzer;
};

}  // namespace labmate
