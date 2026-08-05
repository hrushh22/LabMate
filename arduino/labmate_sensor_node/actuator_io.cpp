#include "actuator_io.h"

namespace labmate {

ActuatorIO::ActuatorIO() : ledState_(LedState::Off), buzzerState_(false) {}

void ActuatorIO::begin() {
  // Establish the buzzer's safe state before any other output.
#if LABMATE_ENABLE_BUZZER
  pinMode(LABMATE_PIN_BUZZER, OUTPUT);
  digitalWrite(LABMATE_PIN_BUZZER, LOW);
#endif
  buzzerState_ = false;

#if LABMATE_ENABLE_RGB_LED
  pinMode(LABMATE_PIN_LED_RED, OUTPUT);
  pinMode(LABMATE_PIN_LED_GREEN, OUTPUT);
  pinMode(LABMATE_PIN_LED_YELLOW, OUTPUT);
#endif
  setLed(LedState::Off);
}

void ActuatorIO::writeLedChannel(uint8_t pin, bool enabled) {
#if LABMATE_ENABLE_RGB_LED
  const bool outputHigh = LABMATE_LED_COMMON_ANODE ? !enabled : enabled;
  digitalWrite(pin, outputHigh ? HIGH : LOW);
#else
  (void)pin;
  (void)enabled;
#endif
}

void ActuatorIO::setLed(LedState state) {
#if LABMATE_ENABLE_RGB_LED
  writeLedChannel(LABMATE_PIN_LED_RED, state == LedState::Red);
  writeLedChannel(LABMATE_PIN_LED_GREEN, state == LedState::Green);
  writeLedChannel(LABMATE_PIN_LED_YELLOW, state == LedState::Yellow);
#endif
  ledState_ = state;
}

bool ActuatorIO::setBuzzer(bool enabled) {
#if LABMATE_ENABLE_BUZZER
  digitalWrite(LABMATE_PIN_BUZZER, enabled ? HIGH : LOW);
  buzzerState_ = enabled;
  return true;
#else
  (void)enabled;
  return false;
#endif
}

ActuatorState ActuatorIO::state() const {
  ActuatorState value;
  value.led = ledState_;
  value.buzzer = buzzerState_;
  return value;
}

bool ActuatorIO::ledAvailable() const { return LABMATE_ENABLE_RGB_LED != 0; }

bool ActuatorIO::buzzerAvailable() const {
  return LABMATE_ENABLE_BUZZER != 0;
}

}  // namespace labmate
