#include "runtime_queue.h"

#include <esp_heap_caps.h>
#include <string.h>

namespace vibesensor::runtime {
namespace {

bool seq_less_or_equal(uint32_t lhs, uint32_t rhs) {
  return static_cast<int32_t>(lhs - rhs) <= 0;
}

void enqueue_frame(FrameQueueState& state,
                   RuntimeStatus& status,
                   int64_t clock_offset_us) {
  if (state.build_count == 0) {
    return;
  }
  if (state.size == state.capacity) {
    status.queue_overflow_drops++;
    if (state.capacity == 0) {
      state.build_count = 0;
      return;
    }
    drop_front_frame(state);
  }

  DataFrame& frame = state.queue[state.head];
  frame.seq = state.next_seq++;
  frame.t0_us = static_cast<uint64_t>(static_cast<int64_t>(state.build_t0_us) + clock_offset_us);
  frame.sample_count = state.build_count;
  frame.tx_attempts = 0;
  frame.queued_ms = millis();
  frame.last_tx_ms = 0;
  memcpy(frame.xyz,
         state.build_xyz,
         static_cast<size_t>(state.build_count) * kAxesPerSample * sizeof(int16_t));

  state.head = (state.head + 1) % state.capacity;
  state.size++;
  state.build_count = 0;
}

}  // namespace

void allocate_frame_queue(FrameQueueState& state) {
  for (size_t capacity = kFrameQueueLenTarget; capacity >= kFrameQueueLenMin; --capacity) {
    state.queue = static_cast<DataFrame*>(
        heap_caps_malloc(capacity * sizeof(DataFrame), MALLOC_CAP_8BIT));
    if (state.queue != nullptr) {
      state.capacity = capacity;
      return;
    }
  }
}

void append_sample(FrameQueueState& state,
                   RuntimeStatus& status,
                   const PendingSample& sample,
                   int64_t clock_offset_us) {
  if (sample.gap_before) {
    enqueue_frame(state, status, clock_offset_us);
  }
  if (state.build_count == 0) {
    state.build_t0_us = sample.sample_us;
  }
  memcpy(&state.build_xyz[static_cast<size_t>(state.build_count) * kAxesPerSample],
         sample.xyz,
         sizeof(sample.xyz));
  state.build_count++;

  if (state.build_count >= kFrameSamples) {
    enqueue_frame(state, status, clock_offset_us);
  }
}

DataFrame* peek_frame(FrameQueueState& state) {
  return state.size == 0 ? nullptr : &state.queue[state.tail];
}

void drop_front_frame(FrameQueueState& state) {
  if (state.size == 0) {
    return;
  }
  state.tail = (state.tail + 1) % state.capacity;
  state.size--;
}

void ack_data_frames(FrameQueueState& state, uint32_t last_seq_received) {
  while (state.size > 0 && seq_less_or_equal(state.queue[state.tail].seq, last_seq_received)) {
    drop_front_frame(state);
  }
}

}  // namespace vibesensor::runtime
