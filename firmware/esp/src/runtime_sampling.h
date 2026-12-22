#pragma once

#include <Arduino.h>

#include "adxl345.h"
#include "runtime_config.h"
#include "runtime_queue.h"
#include "runtime_status.h"
#include "sample_timing.h"

namespace vibesensor::runtime {

// Ring of samples from the sampling task to the loop task; both sides use it
// under the sampling lock.
struct SampleHandoff {
  PendingSample samples[kSampleHandoffQueueSamples] = {};
  size_t head = 0;
  size_t tail = 0;
  size_t size = 0;
};

struct SamplingState {
  SamplingState();

  ADXL345 adxl;
  bool sensor_ok = false;
  int16_t sensor_batch_xyz[ADXL345::kMaxFifoEntries * kAxesPerSample] = {};
  uint32_t sensor_consecutive_errors = 0;
  uint32_t last_sensor_reinit_ms = 0;
  vibesensor::sample_timing::SampleClock sample_clock = {};
  vibesensor::sample_timing::Resampler resampler = {};
  uint32_t poll_rng_state = 1;
  // The sampling task is enrolled in the task watchdog (see run_sampling_poll).
  bool watchdog_subscribed = false;
  // When FIFO_STATUS was last read (esp_timer us), and when it last showed
  // samples or the sensor was last (re)started; see kSensorNoDataTimeoutUs.
  int64_t last_fifo_poll_us = 0;
  int64_t last_fifo_data_us = 0;
  // The next published sample follows missing samples (lost or dropped).
  bool pending_gap = false;
  SampleHandoff handoff;
  SamplingStatusSnapshot status = {};
};

// False when the sampling task could not be started; the caller restarts the sensor.
bool begin_sampling(SamplingState& state);
// Moves the samples taken so far into frames (loop task).
void service_sample_handoff(SamplingState& state,
                            FrameQueueState& queue_state,
                            RuntimeStatus& status,
                            int64_t clock_offset_us);
SamplingStatusSnapshot snapshot_sampling_status(SamplingState& state);

}  // namespace vibesensor::runtime
