#pragma once

#include <Arduino.h>

#include "runtime_config.h"
#include "runtime_status.h"

namespace vibesensor::runtime {

// One resampled sample on its way from the sampling task into a frame.
struct PendingSample {
  // When the sensor took the sample, on the device clock (esp_timer).
  uint64_t sample_us = 0;
  int16_t xyz[kAxesPerSample] = {};
  // Samples are missing between the previous sample and this one.
  bool gap_before = false;
};

struct DataFrame {
  uint32_t seq = 0;
  uint64_t t0_us = 0;
  uint16_t sample_count = 0;
  int16_t xyz[static_cast<size_t>(kFrameSamples) * kAxesPerSample] = {};
  uint8_t tx_attempts = 0;
  // millis() when queued; kDataMaxFrameAgeMs counts from here.
  uint32_t queued_ms = 0;
  uint32_t last_tx_ms = 0;
};

struct FrameQueueState {
  DataFrame* queue = nullptr;
  size_t capacity = 0;
  size_t head = 0;
  size_t tail = 0;
  size_t size = 0;
  int16_t build_xyz[static_cast<size_t>(kFrameSamples) * kAxesPerSample] = {};
  uint16_t build_count = 0;
  uint64_t build_t0_us = 0;
  uint32_t next_seq = 0;
};

// Leaves the capacity 0 when the heap cannot hold even the smallest queue;
// every frame then counts as an overflow drop.
void allocate_frame_queue(FrameQueueState& state);
// Adds one sample to the frame being built. A sample after a gap starts a new
// frame, so every frame's samples are contiguous and its t0 stays exact; the
// frame before the gap goes out short.
void append_sample(FrameQueueState& state,
                   RuntimeStatus& status,
                   const PendingSample& sample,
                   int64_t clock_offset_us);
// The oldest queued frame, or nullptr.
DataFrame* peek_frame(FrameQueueState& state);
void drop_front_frame(FrameQueueState& state);
void ack_data_frames(FrameQueueState& state, uint32_t last_seq_received);

}  // namespace vibesensor::runtime
