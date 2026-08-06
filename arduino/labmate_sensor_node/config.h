#pragma once

#include <Arduino.h>
#include <Arduino_RouterBridge.h>

// Product identity. The host must not infer these values from a port name.
#define LABMATE_BENCH_ID "B3"
#define LABMATE_DEVICE_ID "labmate-b3-stm32-01"
#define LABMATE_FIRMWARE_VERSION "0.1.0"

// Compile-time hardware and diagnostics switches.
#define LABMATE_ENABLE_DHT22 1
#define LABMATE_ENABLE_PIR 1
#define LABMATE_ENABLE_RGB_LED 1
#define LABMATE_ENABLE_BUZZER 1
#define LABMATE_DEBUG_JSON 0

// Default UNO-header wiring. Verify these logical pins against the final wiring.
#define LABMATE_PIN_DHT22_DATA D2
#define LABMATE_PIN_PIR_INPUT D3
#define LABMATE_PIN_LED_RED D5
#define LABMATE_PIN_LED_GREEN D6
#define LABMATE_PIN_LED_YELLOW D9

// The buzzer is an Arduino Modulino Buzzer (I2C, not a plain GPIO piezo)
// -- it's driven over the board's I2C bus (SDA/SCL), not a digital pin,
// so there's no LABMATE_PIN_BUZZER. See actuator_io.cpp for the wire
// protocol. 0x1E is the module's fixed I2C address (its 0x3C pinstrap
// address, halved, per the official Arduino_Modulino library).
#define LABMATE_BUZZER_I2C_ADDRESS 0x1E
#define LABMATE_BUZZER_TONE_HZ 2000  // a clearly audible alarm tone

// 0: active-high LEDs (long leg through resistor to pin, short leg to GND).
// 1: active-low outputs. The default is correct for separate status LEDs.
#define LABMATE_LED_COMMON_ANODE 0

// UNO Q's plain `Serial` is wired to the STM32's physical D0/D1 UART pins,
// not USB -- confirmed via Arduino's own forum/RouterBridge docs. `Monitor`
// (Arduino_RouterBridge) is the object that actually bridges MCU -> Linux
// co-processor -> USB -> host PC, and implements the same Stream interface
// SerialProtocol already depends on (available/read/print/write).
#ifndef LABMATE_SERIAL
#define LABMATE_SERIAL Monitor
#endif

namespace labmate {
namespace config {

constexpr char kBenchId[] = LABMATE_BENCH_ID;
constexpr char kDeviceId[] = LABMATE_DEVICE_ID;
constexpr char kFirmwareVersion[] = LABMATE_FIRMWARE_VERSION;

constexpr uint32_t kSerialBaud = 115200UL;
constexpr uint32_t kDhtIntervalMs = 2000UL;
constexpr uint32_t kPirSampleIntervalMs = 25UL;
constexpr uint32_t kPirDebounceMs = 75UL;
constexpr uint32_t kMotionTelemetryRateLimitMs = 100UL;
constexpr uint32_t kBootIndicationMs = 500UL;
constexpr uint32_t kBootBlinkIntervalMs = 125UL;

constexpr float kDhtMinTemperatureC = -40.0F;
constexpr float kDhtMaxTemperatureC = 80.0F;
constexpr float kDhtMinHumidityPct = 0.0F;
constexpr float kDhtMaxHumidityPct = 100.0F;

constexpr size_t kMaxInboundLineBytes = 256U;
constexpr size_t kMaxOutboundLineBytes = 512U;
constexpr size_t kMaxCommandIdBytes = 64U;
constexpr size_t kCommandCacheEntries = 8U;
constexpr size_t kMaxSerialBytesPerLoop = 64U;
constexpr uint8_t kJsonNestingLimit = 4U;

static_assert(sizeof(kBenchId) <= 33U, "bench_id must be 32 bytes or fewer");
static_assert(sizeof(kDeviceId) <= 65U, "device_id must be 64 bytes or fewer");
static_assert(kPirSampleIntervalMs + kPirDebounceMs <= 250UL,
              "PIR timing must meet the 250 ms latency requirement");

}  // namespace config
}  // namespace labmate
