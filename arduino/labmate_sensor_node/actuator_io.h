#pragma once

#include <Arduino.h>

#include "config.h"
#include "firmware_types.h"

#if LABMATE_ENABLE_BUZZER
#include <Arduino_Modulino.h>
#endif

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
#if LABMATE_ENABLE_BUZZER
  ModulinoBuzzer buzzer_;
  // Set by begin() from buzzer_.begin()'s own I2C discovery -- real
  // "was the module found on the bus" evidence, not just the compile flag.
  bool buzzerDetected_;
#endif
};

}  // namespace labmate
