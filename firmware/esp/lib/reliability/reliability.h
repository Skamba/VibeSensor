#pragma once

#include <stddef.h>
#include <stdint.h>

namespace vibesensor::reliability {

constexpr size_t kBytesPerXyzSample = 6U;
constexpr uint8_t kMaxUint8Value = 0xFF;
constexpr uint16_t kMaxUint16Value = 0xFFFF;
constexpr uint8_t kRetryBackoffShiftCap = 6;
constexpr uint32_t kRetryJitterDivisor = 4U;

constexpr uint16_t clamp_sample_rate(uint16_t configured_hz,
                                     uint16_t min_hz,
                                     uint16_t max_hz) {
  return configured_hz < min_hz
             ? min_hz
             : (configured_hz > max_hz ? max_hz : configured_hz);
}

enum class SensorFailureClass : uint8_t {
  kNone = 0,
  kRegisterAccess = 1,
  kFifoData = 2,
  kPartialFifoDrain = 3,
  kRepeatedCommunication = 4,
  kSensorIdentity = 5,
  kSensorConfiguration = 6,
};

inline bool sensor_failure_is_communication(SensorFailureClass failure_class) {
  return failure_class == SensorFailureClass::kRegisterAccess ||
         failure_class == SensorFailureClass::kFifoData ||
         failure_class == SensorFailureClass::kPartialFifoDrain ||
         failure_class == SensorFailureClass::kRepeatedCommunication;
}

inline bool sensor_failure_requires_forced_reinit(SensorFailureClass failure_class) {
  return failure_class == SensorFailureClass::kSensorIdentity ||
         failure_class == SensorFailureClass::kSensorConfiguration;
}

struct SensorReadRetryStep {
  bool retry_read = false;
  bool recover_bus = false;
};

// A failed FIFO drain is retried once, then once more after a bus recovery.
inline SensorReadRetryStep sensor_read_retry_step(uint8_t exhausted_failures,
                                                  SensorFailureClass failure_class) {
  SensorReadRetryStep step{};
  if (!sensor_failure_is_communication(failure_class)) {
    return step;
  }
  if (exhausted_failures == 0U) {
    step.retry_read = true;
    return step;
  }
  if (exhausted_failures == 1U) {
    step.retry_read = true;
    step.recover_bus = true;
  }
  return step;
}

// Largest sample count whose DATA packet still fits one datagram.
constexpr uint16_t max_frame_samples(size_t max_datagram_bytes, size_t data_header_bytes) {
  return static_cast<uint16_t>(
      ((max_datagram_bytes - data_header_bytes) / kBytesPerXyzSample) > kMaxUint16Value
          ? kMaxUint16Value
          : ((max_datagram_bytes - data_header_bytes) / kBytesPerXyzSample));
}

constexpr uint16_t clamp_frame_samples(uint16_t configured_samples,
                                       size_t max_datagram_bytes,
                                       size_t data_header_bytes) {
  return configured_samples == 0
             ? 1
             : (configured_samples > max_frame_samples(max_datagram_bytes, data_header_bytes)
                    ? max_frame_samples(max_datagram_bytes, data_header_bytes)
                    : configured_samples);
}

inline uint8_t saturating_inc_u8(uint8_t value) {
  return value == kMaxUint8Value ? value : static_cast<uint8_t>(value + 1);
}

inline uint32_t compute_retry_delay_ms(uint32_t base_ms,
                                       uint32_t max_ms,
                                       uint8_t failure_count,
                                       uint32_t random_value) {
  const uint8_t shift =
      failure_count < kRetryBackoffShiftCap ? failure_count : kRetryBackoffShiftCap;
  uint32_t delay_ms = base_ms << shift;
  if (delay_ms > max_ms) {
    delay_ms = max_ms;
  }
  const uint32_t jitter_span = delay_ms / kRetryJitterDivisor;
  if (jitter_span == 0) {
    return delay_ms;
  }
  const uint32_t jittered = delay_ms - (jitter_span / 2U) + (random_value % jitter_span);
  return jittered > max_ms ? max_ms : jittered;
}

inline bool retry_due(uint32_t now_ms, uint32_t retry_at_ms) {
  return retry_at_ms == 0 || static_cast<int32_t>(now_ms - retry_at_ms) >= 0;
}

// Returns true when the sensor consecutive-error count has reached
// error_threshold AND the reinit cooldown has elapsed since the last attempt.
// Uses signed subtraction for millis() wrap-around safety (same idiom as
// retry_due).
inline bool sensor_should_reinit(uint8_t consecutive_errors,
                                  uint8_t error_threshold,
                                  uint32_t now_ms,
                                  uint32_t last_reinit_ms,
                                  uint32_t cooldown_ms) {
  return consecutive_errors >= error_threshold &&
         static_cast<int32_t>(now_ms - last_reinit_ms) >= static_cast<int32_t>(cooldown_ms);
}

}  // namespace vibesensor::reliability
