#include "serial_protocol.h"

#include <math.h>
#include <string.h>

namespace labmate {
namespace {

size_t boundedLength(const char* value, size_t maximum) {
  if (value == nullptr) {
    return 0U;
  }
  size_t length = 0U;
  while (length <= maximum && value[length] != '\0') {
    ++length;
  }
  return length;
}

float roundToOneDecimal(float value) {
  return roundf(value * 10.0F) / 10.0F;
}

}  // namespace

SerialProtocol::SerialProtocol(Stream& stream, ActuatorIO& actuators)
    : stream_(stream),
      actuators_(actuators),
      inputLength_(0),
      discardedLineError_(ErrorCode::None),
      telemetrySequence_(0),
      hostOwnsLed_(false),
      nextCacheEntry_(0) {
  input_[0] = '\0';
  for (size_t index = 0; index < config::kCommandCacheEntries; ++index) {
    cache_[index].used = false;
    cache_[index].commandId[0] = '\0';
  }
}

void SerialProtocol::poll() {
  size_t processed = 0U;
  while (stream_.available() > 0 &&
         processed < config::kMaxSerialBytesPerLoop) {
    const int value = stream_.read();
    if (value < 0) {
      break;
    }
    consumeByte(static_cast<char>(value));
    ++processed;
  }
}

void SerialProtocol::consumeByte(char value) {
  if (value == '\n') {
    if (discardedLineError_ != ErrorCode::None) {
      emitUnidentifiedRejection(discardedLineError_);
    } else if (inputLength_ > 0U) {
      input_[inputLength_] = '\0';
      processLine(input_);
    }
    inputLength_ = 0U;
    input_[0] = '\0';
    discardedLineError_ = ErrorCode::None;
    return;
  }

  if (value == '\r') {
    return;
  }
  if (discardedLineError_ != ErrorCode::None) {
    return;
  }
  if (value == '\0') {
    inputLength_ = 0U;
    input_[0] = '\0';
    discardedLineError_ = ErrorCode::CommandJsonInvalid;
    return;
  }
  if (inputLength_ >= config::kMaxInboundLineBytes) {
    inputLength_ = 0U;
    input_[0] = '\0';
    discardedLineError_ = ErrorCode::CommandLineTooLong;
    return;
  }
  input_[inputLength_++] = value;
}

void SerialProtocol::processLine(char* line) {
  document_.clear();
  const DeserializationError parseError = deserializeJson(
      document_, line,
      DeserializationOption::NestingLimit(config::kJsonNestingLimit));
  if (parseError || !document_.is<JsonObject>()) {
    emitUnidentifiedRejection(ErrorCode::CommandJsonInvalid);
    return;
  }

  char commandId[config::kMaxCommandIdBytes + 1U];
  commandId[0] = '\0';
  bool validCommandId = false;
  if (document_["command_id"].is<const char*>()) {
    const JsonString rawCommandId = document_["command_id"].as<JsonString>();
    const size_t length = rawCommandId.size();
    if (length > 0U && length <= config::kMaxCommandIdBytes &&
        memchr(rawCommandId.c_str(), '\0', length) == nullptr) {
      memcpy(commandId, rawCommandId.c_str(), length);
      commandId[length] = '\0';
      validCommandId = true;
    }
  }

  if (!document_["v"].is<int>() || document_["v"].as<int>() != 1) {
    const ActuatorState current = actuators_.state();
    emitAck(validCommandId ? commandId : nullptr, AckStatus::Rejected,
            current.led, current.buzzer,
            ErrorCode::CommandVersionUnsupported);
    return;
  }
  const JsonString commandType = document_["type"].as<JsonString>();
  if (!document_["type"].is<const char*>() || commandType.size() != 12U ||
      memcmp(commandType.c_str(), "set_actuator", 12U) != 0) {
    const ActuatorState current = actuators_.state();
    emitAck(validCommandId ? commandId : nullptr, AckStatus::Unsupported,
            current.led, current.buzzer, ErrorCode::CommandTypeUnsupported);
    return;
  }
  if (!validCommandId) {
    emitUnidentifiedRejection(ErrorCode::CommandJsonInvalid);
    return;
  }

  const CachedAck* duplicate = findCachedAck(commandId);
  if (duplicate != nullptr) {
    emitAck(duplicate->commandId, duplicate->status, duplicate->led,
            duplicate->buzzer, duplicate->error);
    return;
  }

  const JsonVariantConst ledValue = document_["led"];
  const JsonVariantConst buzzerValue = document_["buzzer"];
  const bool hasLed = !ledValue.isNull();
  const bool hasBuzzer = !buzzerValue.isNull();
  if (!hasLed && !hasBuzzer) {
    const ActuatorState current = actuators_.state();
    emitAck(commandId, AckStatus::Rejected, current.led, current.buzzer,
            ErrorCode::ActuatorValueInvalid);
    rememberAck(commandId, AckStatus::Rejected, current.led, current.buzzer,
                ErrorCode::ActuatorValueInvalid);
    return;
  }

  LedState requestedLed = actuators_.state().led;
  const JsonString requestedLedName = ledValue.as<JsonString>();
  if (hasLed && (!ledValue.is<const char*>() ||
                 !parseLed(requestedLedName.c_str(), requestedLedName.size(),
                           requestedLed))) {
    const ActuatorState current = actuators_.state();
    emitAck(commandId, AckStatus::Rejected, current.led, current.buzzer,
            ErrorCode::ActuatorValueInvalid);
    rememberAck(commandId, AckStatus::Rejected, current.led, current.buzzer,
                ErrorCode::ActuatorValueInvalid);
    return;
  }
  if (hasBuzzer && !buzzerValue.is<bool>()) {
    const ActuatorState current = actuators_.state();
    emitAck(commandId, AckStatus::Rejected, current.led, current.buzzer,
            ErrorCode::ActuatorValueInvalid);
    rememberAck(commandId, AckStatus::Rejected, current.led, current.buzzer,
                ErrorCode::ActuatorValueInvalid);
    return;
  }

  // Commands are transactional: if any requested capability is unavailable,
  // none of the requested outputs are changed.
  if (hasLed && !actuators_.ledAvailable()) {
    const ActuatorState current = actuators_.state();
    emitAck(commandId, AckStatus::Unsupported, current.led, current.buzzer,
            ErrorCode::RgbLedUnavailable);
    rememberAck(commandId, AckStatus::Unsupported, current.led, current.buzzer,
                ErrorCode::RgbLedUnavailable);
    return;
  }
  if (hasBuzzer && !actuators_.buzzerAvailable()) {
    const ActuatorState current = actuators_.state();
    emitAck(commandId, AckStatus::Unsupported, current.led, current.buzzer,
            ErrorCode::BuzzerUnavailable);
    rememberAck(commandId, AckStatus::Unsupported, current.led, current.buzzer,
                ErrorCode::BuzzerUnavailable);
    return;
  }

  if (hasLed) {
    actuators_.setLed(requestedLed);
    hostOwnsLed_ = true;
  }
  bool buzzerAcked = true;
  if (hasBuzzer) {
    buzzerAcked = actuators_.setBuzzer(buzzerValue.as<bool>());
  }

  const ActuatorState applied = actuators_.state();
  // The buzzer command was sent regardless (buzzerState_/applied.buzzer
  // reflect what we asked for), but if nothing ACKed on the I2C bus,
  // tell the host that explicitly instead of falsely reporting success
  // -- this is what previously made a silently-unreachable buzzer look
  // identical to a working one from the host's point of view.
  const AckStatus status = buzzerAcked ? AckStatus::Applied : AckStatus::Rejected;
  const ErrorCode error = buzzerAcked ? ErrorCode::None : ErrorCode::BuzzerCommError;
  emitAck(commandId, status, applied.led, applied.buzzer, error);
  rememberAck(commandId, status, applied.led, applied.buzzer, error);
}

void SerialProtocol::emitTelemetry(const SensorSnapshot& sensors,
                                   DeviceHealth health, uint32_t uptimeMs) {
  document_.clear();
  document_["v"] = 1;
  document_["type"] = "sensor_reading";
  document_["device_id"] = config::kDeviceId;
  document_["bench_id"] = config::kBenchId;
  document_["seq"] = telemetrySequence_++;
  document_["uptime_ms"] = uptimeMs;
  if (sensors.dhtEnabled && sensors.dhtValid) {
    document_["temperature_c"] = roundToOneDecimal(sensors.temperatureC);
    document_["humidity_pct"] = roundToOneDecimal(sensors.humidityPct);
  } else {
    document_["temperature_c"] = nullptr;
    document_["humidity_pct"] = nullptr;
  }
  document_["motion"] = sensors.motion;
  document_["status"] = healthName(health);
  JsonArray errors = document_["errors"].to<JsonArray>();
  if (sensors.dhtError != DhtError::None) {
    errors.add(dhtErrorName(sensors.dhtError));
  }
  writeDocument();
}

void SerialProtocol::emitDeviceStatus(DeviceState state, DeviceHealth health,
                                      const SensorSnapshot& sensors,
                                      uint32_t uptimeMs) {
  document_.clear();
  document_["v"] = 1;
  document_["type"] = "device_status";
  document_["device_id"] = config::kDeviceId;
  document_["bench_id"] = config::kBenchId;
  document_["uptime_ms"] = uptimeMs;
  document_["firmware_version"] = config::kFirmwareVersion;
  document_["state"] = stateName(state);

  JsonObject enabled = document_["enabled"].to<JsonObject>();
  enabled["dht22"] = LABMATE_ENABLE_DHT22 != 0;
  enabled["pir"] = LABMATE_ENABLE_PIR != 0;
  enabled["rgb_led"] = LABMATE_ENABLE_RGB_LED != 0;
  enabled["buzzer"] = LABMATE_ENABLE_BUZZER != 0;

  document_["status"] = healthName(health);
  JsonArray errors = document_["errors"].to<JsonArray>();
  if (sensors.dhtError != DhtError::None) {
    errors.add(dhtErrorName(sensors.dhtError));
  }
  writeDocument();
}

void SerialProtocol::emitDebug(const char* event, uint32_t uptimeMs) {
#if LABMATE_DEBUG_JSON
  document_.clear();
  document_["v"] = 1;
  document_["type"] = "debug";
  document_["device_id"] = config::kDeviceId;
  document_["bench_id"] = config::kBenchId;
  document_["uptime_ms"] = uptimeMs;
  document_["event"] = event;
  writeDocument();
#else
  (void)event;
  (void)uptimeMs;
#endif
}

void SerialProtocol::emitUnidentifiedRejection(ErrorCode error) {
  const ActuatorState current = actuators_.state();
  emitAck(nullptr, AckStatus::Rejected, current.led, current.buzzer, error);
}

void SerialProtocol::emitAck(const char* commandId, AckStatus status,
                             LedState led, bool buzzer, ErrorCode error) {
  document_.clear();
  document_["v"] = 1;
  document_["type"] = "command_ack";
  document_["device_id"] = config::kDeviceId;
  document_["bench_id"] = config::kBenchId;
  document_["command_id"] = commandId;
  document_["status"] = ackStatusName(status);
  document_["led"] = ledName(led);
  document_["buzzer"] = buzzer;
  document_["error"] = error == ErrorCode::None ? nullptr : errorName(error);
  writeDocument();
}

void SerialProtocol::rememberAck(const char* commandId, AckStatus status,
                                 LedState led, bool buzzer, ErrorCode error) {
  CachedAck& entry = cache_[nextCacheEntry_];
  entry.used = true;
  const size_t length = boundedLength(commandId, config::kMaxCommandIdBytes);
  memcpy(entry.commandId, commandId, length);
  entry.commandId[length] = '\0';
  entry.status = status;
  entry.led = led;
  entry.buzzer = buzzer;
  entry.error = error;
  nextCacheEntry_ = (nextCacheEntry_ + 1U) % config::kCommandCacheEntries;
}

const SerialProtocol::CachedAck* SerialProtocol::findCachedAck(
    const char* commandId) const {
  for (size_t index = 0; index < config::kCommandCacheEntries; ++index) {
    if (cache_[index].used && strcmp(cache_[index].commandId, commandId) == 0) {
      return &cache_[index];
    }
  }
  return nullptr;
}

void SerialProtocol::writeDocument() {
  if (measureJson(document_) > config::kMaxOutboundLineBytes) {
    stream_.print(F("{\"v\":1,\"type\":\"protocol_error\","
                    "\"error\":\"OUTBOUND_LINE_TOO_LONG\"}\n"));
    return;
  }
  serializeJson(document_, stream_);
  stream_.write(static_cast<uint8_t>('\n'));
}

bool SerialProtocol::hostOwnsLed() const { return hostOwnsLed_; }

const char* SerialProtocol::ledName(LedState value) {
  switch (value) {
    case LedState::Green:
      return "green";
    case LedState::Yellow:
      return "yellow";
    case LedState::Red:
      return "red";
    case LedState::Off:
    default:
      return "off";
  }
}

const char* SerialProtocol::stateName(DeviceState value) {
  switch (value) {
    case DeviceState::Ready:
      return "ready";
    case DeviceState::Degraded:
      return "degraded";
    case DeviceState::Booting:
    default:
      return "booting";
  }
}

const char* SerialProtocol::healthName(DeviceHealth value) {
  return value == DeviceHealth::Degraded ? "degraded" : "ok";
}

const char* SerialProtocol::ackStatusName(AckStatus value) {
  switch (value) {
    case AckStatus::Applied:
      return "applied";
    case AckStatus::Unsupported:
      return "unsupported";
    case AckStatus::Rejected:
    default:
      return "rejected";
  }
}

const char* SerialProtocol::errorName(ErrorCode value) {
  switch (value) {
    case ErrorCode::CommandLineTooLong:
      return "COMMAND_LINE_TOO_LONG";
    case ErrorCode::CommandJsonInvalid:
      return "COMMAND_JSON_INVALID";
    case ErrorCode::CommandVersionUnsupported:
      return "COMMAND_VERSION_UNSUPPORTED";
    case ErrorCode::CommandTypeUnsupported:
      return "COMMAND_TYPE_UNSUPPORTED";
    case ErrorCode::ActuatorValueInvalid:
      return "ACTUATOR_VALUE_INVALID";
    case ErrorCode::RgbLedUnavailable:
      return "RGB_LED_UNAVAILABLE";
    case ErrorCode::BuzzerUnavailable:
      return "BUZZER_UNAVAILABLE";
    case ErrorCode::BuzzerCommError:
      return "BUZZER_COMM_ERROR";
    case ErrorCode::None:
    default:
      return nullptr;
  }
}

const char* SerialProtocol::dhtErrorName(DhtError value) {
  switch (value) {
    case DhtError::ReadFailed:
      return "DHT_READ_FAILED";
    case DhtError::ValueInvalid:
      return "DHT_VALUE_INVALID";
    case DhtError::None:
    default:
      return nullptr;
  }
}

bool SerialProtocol::parseLed(const char* value, size_t length,
                              LedState& result) {
  if (length == 3U && memcmp(value, "off", 3U) == 0) {
    result = LedState::Off;
    return true;
  }
  if (length == 5U && memcmp(value, "green", 5U) == 0) {
    result = LedState::Green;
    return true;
  }
  if (length == 6U && memcmp(value, "yellow", 6U) == 0) {
    result = LedState::Yellow;
    return true;
  }
  if (length == 3U && memcmp(value, "red", 3U) == 0) {
    result = LedState::Red;
    return true;
  }
  return false;
}

}  // namespace labmate
