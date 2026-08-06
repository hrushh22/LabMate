#include "actuator_io.h"

#if LABMATE_ENABLE_BUZZER
#include <Wire.h>
#endif

namespace labmate {

#if LABMATE_ENABLE_BUZZER
namespace {
// Arduino Modulino Buzzer protocol (see the official Arduino_Modulino
// library's ModulinoBuzzer::tone()/noTone()): unlike a register-mapped
// device, each I2C write is exactly 8 raw bytes -- a little-endian
// uint32 tone frequency in Hz, followed by a little-endian uint32
// duration in ms. A frequency of 0 stops the tone (that's what
// noTone() sends: 8 zero bytes).
void writeLittleEndianU32(uint8_t* dest, uint32_t value) {
  dest[0] = static_cast<uint8_t>(value & 0xFF);
  dest[1] = static_cast<uint8_t>((value >> 8) & 0xFF);
  dest[2] = static_cast<uint8_t>((value >> 16) & 0xFF);
  dest[3] = static_cast<uint8_t>((value >> 24) & 0xFF);
}

// Returns Wire1's endTransmission() result: 0 means the device actually
// ACKed on the bus; a nonzero value (2 = NACK on address, 3 = NACK on
// data, 4 = other bus error) means nothing physically responded, even
// though the STM32 side of the transaction completed without a crash.
// Surfacing this (instead of unconditionally reporting success) is what
// lets the host tell "wrong bus/address/no device present" apart from
// "wired correctly but still silent."
uint8_t writeBuzzerTone(uint32_t freqHz, uint32_t durationMs) {
  uint8_t payload[8];
  writeLittleEndianU32(&payload[0], freqHz);
  writeLittleEndianU32(&payload[4], durationMs);
  // UNO Q routes its Qwiic/Modulino connector to the second I2C
  // peripheral (Wire1), not the default Wire bus -- confirmed in the
  // official Arduino_Modulino library, which begin()s on Wire1
  // specifically when compiled for ARDUINO_UNO_Q.
  Wire1.beginTransmission(LABMATE_BUZZER_I2C_ADDRESS);
  Wire1.write(payload, sizeof(payload));
  return Wire1.endTransmission();
}
}  // namespace
#endif

ActuatorIO::ActuatorIO() : ledState_(LedState::Off), buzzerState_(false) {}

void ActuatorIO::begin() {
  // Establish the buzzer's safe state before any other output.
#if LABMATE_ENABLE_BUZZER
  Wire1.begin();
  writeBuzzerTone(0, 0);  // silence (equivalent to noTone())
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
  const uint8_t i2cResult =
      writeBuzzerTone(enabled ? LABMATE_BUZZER_TONE_HZ : 0, 0);
  buzzerState_ = enabled;
  return i2cResult == 0;  // false = command sent, but nothing ACKed on the bus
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
