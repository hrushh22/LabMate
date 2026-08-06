#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>

#include "actuator_io.h"
#include "config.h"
#include "firmware_types.h"

namespace labmate {

class SerialProtocol {
 public:
  SerialProtocol(Stream& stream, ActuatorIO& actuators);

  void poll();
  void emitTelemetry(const SensorSnapshot& sensors, DeviceHealth health,
                     uint32_t uptimeMs);
  void emitDeviceStatus(DeviceState state, DeviceHealth health,
                        const SensorSnapshot& sensors, uint32_t uptimeMs);
  void emitDebug(const char* event, uint32_t uptimeMs);
  bool hostOwnsLed() const;

 private:
  enum class AckStatus : uint8_t { Applied, Rejected, Unsupported };
  enum class ErrorCode : uint8_t {
    None,
    CommandLineTooLong,
    CommandJsonInvalid,
    CommandVersionUnsupported,
    CommandTypeUnsupported,
    ActuatorValueInvalid,
    RgbLedUnavailable,
    BuzzerUnavailable,
    BuzzerCommError,
  };

  struct CachedAck {
    bool used;
    char commandId[config::kMaxCommandIdBytes + 1U];
    AckStatus status;
    LedState led;
    bool buzzer;
    ErrorCode error;
  };

  void consumeByte(char value);
  void processLine(char* line);
  void emitUnidentifiedRejection(ErrorCode error);
  void emitAck(const char* commandId, AckStatus status, LedState led,
               bool buzzer, ErrorCode error);
  void rememberAck(const char* commandId, AckStatus status, LedState led,
                   bool buzzer, ErrorCode error);
  const CachedAck* findCachedAck(const char* commandId) const;
  void writeDocument();

  static const char* ledName(LedState value);
  static const char* stateName(DeviceState value);
  static const char* healthName(DeviceHealth value);
  static const char* ackStatusName(AckStatus value);
  static const char* errorName(ErrorCode value);
  static const char* dhtErrorName(DhtError value);
  static bool parseLed(const char* value, size_t length, LedState& result);

  Stream& stream_;
  ActuatorIO& actuators_;
  JsonDocument document_;
  char input_[config::kMaxInboundLineBytes + 1U];
  size_t inputLength_;
  ErrorCode discardedLineError_;
  uint32_t telemetrySequence_;
  bool hostOwnsLed_;
  CachedAck cache_[config::kCommandCacheEntries];
  size_t nextCacheEntry_;
};

}  // namespace labmate
