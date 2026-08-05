#pragma once

#include <Arduino.h>

#include "config.h"
#include "firmware_types.h"

namespace labmate {

class ActuatorIO {
 public:
  ActuatorIO();
  void begin();
  void setLed(LedState state);
  bool setBuzzer(bool enabled);
  ActuatorState state() const;
  bool ledAvailable() const;
  bool buzzerAvailable() const;

 private:
  void writeLedChannel(uint8_t pin, bool enabled);
  LedState ledState_;
  bool buzzerState_;
};

}  // namespace labmate
