#pragma once

#include <Arduino.h>

namespace vibesensor::runtime {

struct RuntimeStatus {
  uint32_t last_status_report_ms = 0;
  uint32_t queue_overflow_drops = 0;
  uint32_t tx_stale_frame_drops = 0;
  uint32_t tx_retransmit_limit_drops = 0;
  uint32_t tx_pack_failures = 0;
  uint32_t tx_begin_failures = 0;
  uint32_t tx_end_failures = 0;
  uint32_t control_parse_errors = 0;
  uint32_t data_ack_parse_errors = 0;
  uint32_t wifi_reconnect_attempts = 0;
  uint32_t wifi_connect_failures = 0;
  uint32_t sync_round_trip_us = 0;
  int64_t sync_offset_us = 0;
  uint8_t last_error_code = 0;
  uint32_t last_error_ms = 0;
};

struct SamplingStatusSnapshot {
  uint32_t sensor_read_errors = 0;
  uint32_t sensor_fifo_status_failures = 0;
  uint32_t sensor_fifo_data_failures = 0;
  // Polls that found the ADXL345 FIFO full: it may have discarded samples.
  uint32_t sensor_fifo_overflows = 0;
  uint32_t sensor_bus_recovery_attempts = 0;
  uint32_t sensor_bus_recovery_success = 0;
  uint32_t sensor_reinit_attempts = 0;
  uint32_t sensor_reinit_success = 0;
  // Re-inits forced because the sensor answered but made no samples.
  uint32_t sensor_no_data_reinits = 0;
  // Samples the sensor produced that were never read, and timeline restarts
  // (see SampleClock in sample_timing.h).
  uint32_t sampling_lost_samples = 0;
  uint32_t sampling_clock_resyncs = 0;
  uint32_t sampling_handoff_overflow_drops = 0;
  // Samples read from the sensor, and resampled samples published.
  uint32_t sensor_samples_total = 0;
  uint32_t samples_total = 0;
  // The sensor's measured output data rate (mHz) and the last clock error.
  uint32_t sensor_rate_mhz = 0;
  int32_t sample_clock_error_us = 0;
  uint16_t sample_handoff_size = 0;
  uint16_t sample_handoff_capacity = 0;
  uint16_t last_fifo_entries = 0;
  uint8_t last_error_code = 0;
  uint32_t last_error_ms = 0;
};

void set_last_error(RuntimeStatus& status, uint8_t error_code);
void report_runtime_status(RuntimeStatus& status,
                           const SamplingStatusSnapshot& sampling,
                           size_t queue_size,
                           size_t queue_capacity,
                           uint32_t now_ms);

}  // namespace vibesensor::runtime
