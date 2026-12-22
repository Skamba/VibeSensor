#include "runtime_sampling.h"

#include <esp_err.h>
#include <esp_task_wdt.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <string.h>

namespace vibesensor::runtime {
namespace {

namespace timing = vibesensor::sample_timing;
using FailureKind = ADXL345::FailureKind;

constexpr uint32_t kSamplingTaskStackBytes = 6144;
// The FIFO holds 32 samples; a poll that finds it full may have lost some.
constexpr size_t kAdxlFifoFullEntries = 32;
// A FIFO_STATUS read that took longer than this (the task was preempted) does
// not tell when the samples were taken precisely enough to steer the clock.
constexpr int64_t kMaxClockObservationWindowUs = 500;
// Each input sample completes at most two output samples (rates within 10 %).
constexpr size_t kResampledPerInput = 4;

TaskHandle_t g_sampling_task_handle = nullptr;
esp_timer_handle_t g_sampling_timer_handle = nullptr;
// Guards SamplingState::handoff and SamplingState::status, which the loop task reads.
portMUX_TYPE g_sampling_lock = portMUX_INITIALIZER_UNLOCKED;

void count(uint32_t& status_counter) {
  portENTER_CRITICAL(&g_sampling_lock);
  status_counter++;
  portEXIT_CRITICAL(&g_sampling_lock);
}

void record_sampling_error_locked(SamplingState& state, ErrorCode error_code, uint32_t now_ms) {
  state.status.last_error_code = error_code;
  state.status.last_error_ms = now_ms;
}

void note_fifo_poll(SamplingState& state, size_t entries) {
  const uint32_t now_ms = millis();
  const int64_t clock_error_us = state.sample_clock.last_error_us;
  const uint32_t sensor_rate_mhz = timing::sample_clock_rate_mhz(state.sample_clock);
  portENTER_CRITICAL(&g_sampling_lock);
  state.status.last_fifo_entries = static_cast<uint16_t>(entries);
  state.status.sample_clock_error_us = static_cast<int32_t>(clock_error_us);
  state.status.sensor_rate_mhz = sensor_rate_mhz;
  if (entries >= kAdxlFifoFullEntries) {
    state.status.sensor_fifo_overflows++;
    record_sampling_error_locked(state, kErrorFifoOverflow, now_ms);
  }
  portEXIT_CRITICAL(&g_sampling_lock);
}

void note_clock_resync(SamplingState& state, uint32_t lost_samples) {
  const uint32_t now_ms = millis();
  portENTER_CRITICAL(&g_sampling_lock);
  state.status.sampling_clock_resyncs++;
  state.status.sampling_lost_samples += lost_samples;
  if (lost_samples > 0) {
    record_sampling_error_locked(state, kErrorLostSamples, now_ms);
  }
  portEXIT_CRITICAL(&g_sampling_lock);
}

void note_sensor_no_data(SamplingState& state) {
  const uint32_t now_ms = millis();
  portENTER_CRITICAL(&g_sampling_lock);
  state.status.sensor_no_data_reinits++;
  record_sampling_error_locked(state, kErrorSensorNoData, now_ms);
  portEXIT_CRITICAL(&g_sampling_lock);
}

void note_sensor_read_error(SamplingState& state, FailureKind failure) {
  const uint32_t now_ms = millis();
  portENTER_CRITICAL(&g_sampling_lock);
  state.status.sensor_read_errors++;
  if (failure == FailureKind::kFifoStatusRead) {
    state.status.sensor_fifo_status_failures++;
  } else if (failure == FailureKind::kFifoDataRead) {
    state.status.sensor_fifo_data_failures++;
  }
  record_sampling_error_locked(state, kErrorSensorRead, now_ms);
  portEXIT_CRITICAL(&g_sampling_lock);
}

// False when the ring is full: the sample is dropped.
bool enqueue_pending_sample(SampleHandoff& handoff, const PendingSample& sample) {
  if (handoff.size == kSampleHandoffQueueSamples) {
    return false;
  }
  handoff.samples[handoff.head] = sample;
  handoff.head = (handoff.head + 1) % kSampleHandoffQueueSamples;
  handoff.size++;
  return true;
}

bool dequeue_pending_sample(SampleHandoff& handoff, PendingSample* sample) {
  if (handoff.size == 0) {
    return false;
  }
  *sample = handoff.samples[handoff.tail];
  handoff.tail = (handoff.tail + 1) % kSampleHandoffQueueSamples;
  handoff.size--;
  return true;
}

void publish_sample(SamplingState& state, const timing::ResampledSample& resampled) {
  PendingSample sample{};
  sample.sample_us = static_cast<uint64_t>(resampled.sample_us);
  memcpy(sample.xyz, resampled.xyz, sizeof(sample.xyz));
  sample.gap_before = state.pending_gap;
  const uint32_t now_ms = millis();
  portENTER_CRITICAL(&g_sampling_lock);
  state.status.samples_total++;
  const bool ok = enqueue_pending_sample(state.handoff, sample);
  if (!ok) {
    state.status.sampling_handoff_overflow_drops++;
    record_sampling_error_locked(state, kErrorHandoffOverflow, now_ms);
  }
  state.status.sample_handoff_size = static_cast<uint16_t>(state.handoff.size);
  portEXIT_CRITICAL(&g_sampling_lock);
  // A dropped sample leaves a hole the next published sample has to mark.
  state.pending_gap = !ok;
}

// Stamps one drained sensor sample and publishes the resampled samples it completes.
void resample_and_publish(SamplingState& state, const int16_t* xyz) {
  timing::ResampledSample resampled[kResampledPerInput];
  const int64_t stamp_q16 = timing::sample_clock_take(state.sample_clock);
  const size_t completed =
      timing::resampler_push(state.resampler, xyz, stamp_q16, resampled, kResampledPerInput);
  for (size_t i = 0; i < completed; ++i) {
    publish_sample(state, resampled[i]);
  }
}

// Reads the FIFO depth, steers the sample clock with it, then drains and
// publishes every sample the FIFO holds. Samples read before a failure are kept.
FailureKind drain_sensor_fifo_once(SamplingState& state) {
  size_t entries = 0;
  const int64_t before_us = esp_timer_get_time();
  const FailureKind status_failure = state.adxl.read_fifo_entries(&entries);
  const int64_t after_us = esp_timer_get_time();
  if (status_failure != FailureKind::kNone) {
    return status_failure;
  }
  state.last_fifo_poll_us = after_us;
  if (entries > ADXL345::kMaxFifoEntries) {
    entries = ADXL345::kMaxFifoEntries;
  }
  if (entries == 0) {
    note_fifo_poll(state, entries);
    return FailureKind::kNone;
  }
  state.last_fifo_data_us = after_us;
  // A full FIFO may have lost samples: always observe it, so the loss is
  // counted (a slow read only blurs the estimate by its duration).
  const bool fifo_overflowed = entries >= kAdxlFifoFullEntries;
  if (!state.sample_clock.locked || fifo_overflowed ||
      (after_us - before_us) <= kMaxClockObservationWindowUs) {
    const timing::SampleClockObservation observation = timing::sample_clock_observe(
        state.sample_clock, before_us + ((after_us - before_us) / 2), entries, fifo_overflowed);
    if (observation.resynced) {
      // The samples around the discontinuity cannot be interpolated across.
      note_clock_resync(state, observation.lost_samples);
      timing::resampler_reset(state.resampler);
      state.pending_gap = true;
    }
  }
  note_fifo_poll(state, entries);

  size_t samples_read = 0;
  const FailureKind data_failure =
      state.adxl.read_fifo_samples(state.sensor_batch_xyz, entries, &samples_read);
  portENTER_CRITICAL(&g_sampling_lock);
  state.status.sensor_samples_total += static_cast<uint32_t>(samples_read);
  portEXIT_CRITICAL(&g_sampling_lock);
  for (size_t i = 0; i < samples_read; ++i) {
    resample_and_publish(state, &state.sensor_batch_xyz[i * kAxesPerSample]);
  }
  return data_failure;
}

// Drains the FIFO. A failed drain is retried once, then once more after a bus
// recovery; returns what failed last.
FailureKind drain_sensor_fifo(SamplingState& state) {
  if (drain_sensor_fifo_once(state) == FailureKind::kNone ||
      drain_sensor_fifo_once(state) == FailureKind::kNone) {
    return FailureKind::kNone;
  }
  count(state.status.sensor_bus_recovery_attempts);
  const FailureKind recovery_failure = state.adxl.recover_bus();
  if (recovery_failure != FailureKind::kNone) {
    return recovery_failure;
  }
  count(state.status.sensor_bus_recovery_success);
  return drain_sensor_fifo_once(state);
}

// Signed, so it holds across the millis() wrap.
bool sensor_reinit_cooldown_over(const SamplingState& state, uint32_t now_ms) {
  return static_cast<int32_t>(now_ms - state.last_sensor_reinit_ms) >=
         static_cast<int32_t>(kSensorReinitCooldownMs);
}

// Takes the sensor out of use and re-initialises it, at once or, within the
// cooldown of the last attempt, on a later poll.
void reinit_sensor(SamplingState& state) {
  state.sensor_ok = false;
  const uint32_t now_ms = millis();
  if (state.last_sensor_reinit_ms != 0 && !sensor_reinit_cooldown_over(state, now_ms)) {
    return;
  }
  state.last_sensor_reinit_ms = now_ms;
  count(state.status.sensor_reinit_attempts);
  // A re-init empties the FIFO; the sample clock sees the gap and resyncs.
  state.sensor_ok = state.adxl.begin();
  if (state.sensor_ok) {
    state.last_fifo_data_us = esp_timer_get_time();
    state.sensor_consecutive_errors = 0;
    count(state.status.sensor_reinit_success);
  }
}

void poll_sensor_fifo(SamplingState& state) {
  if (!state.sensor_ok) {
    reinit_sensor(state);
    if (!state.sensor_ok) {
      return;
    }
  }

  const FailureKind failure = drain_sensor_fifo(state);
  if (failure == FailureKind::kNone) {
    state.sensor_consecutive_errors = 0;
    // The sensor answers but has made no sample for kSensorNoDataTimeoutUs:
    // it is not measuring (back from its own power-on reset in standby).
    if (state.last_fifo_poll_us - state.last_fifo_data_us >
        static_cast<int64_t>(kSensorNoDataTimeoutUs)) {
      note_sensor_no_data(state);
      reinit_sensor(state);
    }
    return;
  }

  state.sensor_consecutive_errors++;
  note_sensor_read_error(state, failure);
  // Another device id means the sensor lost its state: re-initialise at once.
  if (failure == FailureKind::kDeviceIdMismatch ||
      (state.sensor_consecutive_errors >= kSensorReinitErrorThreshold &&
       sensor_reinit_cooldown_over(state, millis()))) {
    reinit_sensor(state);
  }
}

void sampling_timer_callback(void*) {
  if (g_sampling_task_handle != nullptr) {
    xTaskNotifyGive(g_sampling_task_handle);
  }
}

// Each poll arms the next one first, so the interval runs from poll start to
// poll start. The interval only sets how often the FIFO is drained, never the
// sample rate or the stamps, so its jitter costs nothing.
void arm_next_poll(SamplingState& state) {
  const uint32_t interval_us = timing::sampling_poll_interval_us(
      state.poll_rng_state, kSamplingPollIntervalUs, kSamplingPollJitterUs);
  const esp_err_t err = esp_timer_start_once(g_sampling_timer_handle, interval_us);
  if (err != ESP_OK) {
    Serial.printf("WARN: failed to arm sampling timer (%d)\n", static_cast<int>(err));
  }
}

// Enrols the sampling task in the task watchdog on its first poll and feeds
// it. Enrolment is retried every poll until it works: the watchdog may not be
// initialised yet when the task starts (main.cpp configures it after startup).
void feed_sampling_watchdog(SamplingState& state) {
  if (!state.watchdog_subscribed) {
    const esp_err_t err = esp_task_wdt_add(nullptr);
    // ESP_ERR_INVALID_ARG: this task is already subscribed.
    state.watchdog_subscribed = err == ESP_OK || err == ESP_ERR_INVALID_ARG;
  }
  if (state.watchdog_subscribed) {
    (void)esp_task_wdt_reset();
  }
}

// One poll. The wait for the timer is bounded, so a timer that failed to arm
// cannot park the task: it wakes anyway, arms the next poll and keeps draining.
// Only a poll the timer started feeds the task watchdog, so the watchdog resets
// the sensor both when a poll hangs (a stuck I2C transaction) and when the
// timer stays dead; either way the loop task would still say HELLO while no
// data flows, and only a reset helps.
void run_sampling_poll(SamplingState& state) {
  const bool timer_fired = ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(kSamplingPollWaitTimeoutMs)) > 0;
  if (timer_fired) {
    feed_sampling_watchdog(state);
  }
  arm_next_poll(state);
  poll_sensor_fifo(state);
}

void sampling_task_main(void* arg) {
  auto& state = *static_cast<SamplingState*>(arg);
  while (true) {
    run_sampling_poll(state);
  }
}

}  // namespace

SamplingState::SamplingState()
    : adxl(Wire, kAdxlI2cAddr, kI2cSdaPin, kI2cSclPin, kAdxlRateCode) {}

bool begin_sampling(SamplingState& state) {
  state.sample_clock = timing::make_sample_clock(kSampleRateHz);
  timing::resampler_init(state.resampler, kSampleRateHz);
  state.poll_rng_state = static_cast<uint32_t>(esp_timer_get_time()) | 1U;

  state.sensor_ok = state.adxl.begin();
  state.last_fifo_data_us = esp_timer_get_time();
  if (!state.sensor_ok) {
    record_sampling_error_locked(state, kErrorSensorRead, millis());  // no task yet to lock out
  }

  esp_timer_create_args_t timer_args = {};
  timer_args.callback = &sampling_timer_callback;
  timer_args.dispatch_method = ESP_TIMER_TASK;
  timer_args.name = "vs_sampling";
  const esp_err_t timer_err = esp_timer_create(&timer_args, &g_sampling_timer_handle);
  if (timer_err != ESP_OK) {
    Serial.printf("WARN: failed to create sampling timer (%d)\n", static_cast<int>(timer_err));
    return false;
  }

  // One above the loop task this runs on.
  const BaseType_t created = xTaskCreatePinnedToCore(sampling_task_main,
                                                     "vs_sampling",
                                                     kSamplingTaskStackBytes,
                                                     &state,
                                                     uxTaskPriorityGet(nullptr) + 1,
                                                     &g_sampling_task_handle,
                                                     kSamplingTaskCore);
  if (created != pdPASS) {
    Serial.printf("WARN: failed to create sampling task\n");
    return false;
  }
  Serial.printf("task cores: loop=%d current=%d sampling=%d\n",
                kArduinoLoopTaskCore,
                static_cast<int>(xPortGetCoreID()),
                kSamplingTaskCore);

  // The first poll arms every later one.
  xTaskNotifyGive(g_sampling_task_handle);
  return true;
}

void service_sample_handoff(SamplingState& state,
                            FrameQueueState& queue_state,
                            RuntimeStatus& status,
                            int64_t clock_offset_us) {
  PendingSample sample{};
  while (true) {
    portENTER_CRITICAL(&g_sampling_lock);
    const bool has_sample = dequeue_pending_sample(state.handoff, &sample);
    portEXIT_CRITICAL(&g_sampling_lock);
    if (!has_sample) {
      return;
    }
    append_sample(queue_state, status, sample, clock_offset_us);
  }
}

SamplingStatusSnapshot snapshot_sampling_status(SamplingState& state) {
  portENTER_CRITICAL(&g_sampling_lock);
  const SamplingStatusSnapshot snapshot = state.status;
  portEXIT_CRITICAL(&g_sampling_lock);
  return snapshot;
}

}  // namespace vibesensor::runtime
