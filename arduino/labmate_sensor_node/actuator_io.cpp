#include "actuator_io.h"

namespace labmate {

ActuatorIO::ActuatorIO()
    : ledState_(LedState::Off),
      buzzerState_(false)
#if LABMATE_ENABLE_BUZZER
      ,
      buzzerDetected_(false)
#endif
{
}

void ActuatorIO::begin() {
  // Establish the buzzer's safe state before any other output.
#if LABMATE_ENABLE_BUZZER
  // Modulino.begin() selects Wire1 automatically when compiled for
  // ARDUINO_UNO_Q -- that's the I2C peripheral the Qwiic/Modulino
  // connector is actually wired to (confirmed in the library's own
  // source and Arduino's forum). buzzer_.begin() then discovers the
  // module's address by scanning its known pinstrap address and returns
  // false if nothing answers -- real "is it actually connected"
  // evidence, not just this compile flag.
  Modulino.begin();
  buzzerDetected_ = buzzer_.begin();
  buzzer_.tone(0, 0);  // silence (frequency 0 stops the tone, same convention as noTone())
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
  // duration=0 is untested in the library's own examples (they always
  // pair a real frequency with a real duration, e.g. tone(440, 1000), and
  // only ever use frequency=0 -- never duration=0 -- to stop). It's
  // plausible the module's onboard firmware reads duration=0 as "play for
  // zero ms" rather than "forever", which would explain an "applied" ack
  // with no audible sound. A long explicit duration sidesteps the
  // ambiguity entirely; turning off still uses the documented frequency=0
  // idiom, which doesn't depend on duration semantics at all.
  constexpr size_t kBuzzerOnDurationMs = 3600000;  // 1 hour
  buzzer_.tone(enabled ? LABMATE_BUZZER_TONE_HZ : 0, enabled ? kBuzzerOnDurationMs : 0);
  buzzerState_ = enabled;
  // The library's tone()/write() don't expose a live per-call bus ACK
  // (they return void/always-true internally), so this reflects whether
  // the module was found at boot rather than this specific command --
  // coarser than the hand-rolled version this replaced, but still real
  // signal instead of blindly reporting success.
  return buzzerDetected_;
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
#if LABMATE_ENABLE_BUZZER
  return buzzerDetected_;
#else
  return false;
#endif
}

}  // namespace labmate
