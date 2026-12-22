#pragma once

#include <unity.h>

// Shared by the tests of the frame queue and of the code that fills or drains it.
// Include it after runtime_queue.cpp.

using vibesensor::runtime::DataFrame;
using vibesensor::runtime::FrameQueueState;
using vibesensor::runtime::PendingSample;
using vibesensor::runtime::RuntimeStatus;

inline FrameQueueState make_queue_state(DataFrame* frames, size_t capacity) {
  FrameQueueState state{};
  state.queue = frames;
  state.capacity = capacity;
  return state;
}

// XYZ = base, base + 1, base + 2.
inline PendingSample make_sample(uint64_t sample_us, int16_t base) {
  PendingSample sample{};
  sample.sample_us = sample_us;
  for (int axis = 0; axis < 3; ++axis) {
    sample.xyz[axis] = static_cast<int16_t>(base + axis);
  }
  return sample;
}

// kFrameSamples samples 1 us apart, their bases counting up from sample_base.
inline void append_full_frame(FrameQueueState& state,
                              RuntimeStatus& status,
                              int16_t sample_base,
                              uint64_t first_sample_us,
                              int64_t clock_offset_us) {
  for (uint16_t i = 0; i < vibesensor::runtime::kFrameSamples; ++i) {
    vibesensor::runtime::append_sample(
        state,
        status,
        make_sample(first_sample_us + i, static_cast<int16_t>(sample_base + i)),
        clock_offset_us);
  }
}

inline void expect_xyz_sample(const DataFrame& frame,
                              uint16_t sample_index,
                              int16_t expected_x,
                              int16_t expected_y,
                              int16_t expected_z) {
  const int16_t* xyz = frame.xyz + static_cast<size_t>(sample_index) * 3;
  TEST_ASSERT_EQUAL_INT16(expected_x, xyz[0]);
  TEST_ASSERT_EQUAL_INT16(expected_y, xyz[1]);
  TEST_ASSERT_EQUAL_INT16(expected_z, xyz[2]);
}
