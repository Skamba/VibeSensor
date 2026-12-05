#include <unity.h>

#include "../../src/runtime_queue.cpp"
#include "../../src/runtime_sample_handoff.cpp"
#include "../../src/runtime_sampling.cpp"

namespace fake_adxl {
size_t fifo_entries = 0;
// The next this-many FIFO_STATUS reads fail.
uint32_t status_failures = 0;
// The next this-many FIFO data drains fail after delivering data_failure_after samples.
uint32_t data_failures = 0;
size_t data_failure_after = 0;
// What a bus recovery finds; kNone means it works.
ADXL345::FailureKind recover_failure = ADXL345::FailureKind::kNone;
bool begin_ok = true;
uint32_t begin_calls = 0;
uint32_t recover_calls = 0;

void reset() {
  fifo_entries = 0;
  status_failures = 0;
  data_failures = 0;
  data_failure_after = 0;
  recover_failure = ADXL345::FailureKind::kNone;
  begin_ok = true;
  begin_calls = 0;
  recover_calls = 0;
}
}  // namespace fake_adxl

ADXL345::ADXL345(TwoWire& wire, uint8_t i2c_addr, int sda_pin, int scl_pin, uint8_t rate_code)
    : wire_(wire),
      i2c_addr_(i2c_addr),
      sda_pin_(sda_pin),
      scl_pin_(scl_pin),
      rate_code_(rate_code),
      available_(false) {}

bool ADXL345::begin(FailureKind* failure_kind) {
  fake_adxl::begin_calls++;
  available_ = fake_adxl::begin_ok;
  if (failure_kind != nullptr) {
    *failure_kind = fake_adxl::begin_ok ? FailureKind::kNone : FailureKind::kDeviceIdRead;
  }
  return fake_adxl::begin_ok;
}

bool ADXL345::recover_bus(FailureKind* failure_kind) {
  fake_adxl::recover_calls++;
  if (failure_kind != nullptr) {
    *failure_kind = fake_adxl::recover_failure;
  }
  return fake_adxl::recover_failure == FailureKind::kNone;
}

bool ADXL345::available() const { return available_; }

bool ADXL345::read_fifo_entries(size_t* entries, FailureKind* failure_kind) {
  *entries = 0;
  if (fake_adxl::status_failures > 0) {
    fake_adxl::status_failures--;
    if (failure_kind != nullptr) {
      *failure_kind = FailureKind::kFifoStatusRead;
    }
    return false;
  }
  if (failure_kind != nullptr) {
    *failure_kind = FailureKind::kNone;
  }
  *entries = fake_adxl::fifo_entries;
  return true;
}

size_t ADXL345::read_fifo_samples(int16_t* xyz, size_t count, FailureKind* failure_kind) {
  if (failure_kind != nullptr) {
    *failure_kind = FailureKind::kNone;
  }
  if (fake_adxl::data_failures > 0) {
    fake_adxl::data_failures--;
    if (fake_adxl::data_failure_after < count) {
      count = fake_adxl::data_failure_after;
    }
    if (failure_kind != nullptr) {
      *failure_kind = FailureKind::kFifoDataRead;
    }
  }
  // A sensor at rest: constant acceleration on every axis.
  for (size_t i = 0; i < count; ++i) {
    xyz[i * 3 + 0] = 100;
    xyz[i * 3 + 1] = -200;
    xyz[i * 3 + 2] = 256;
  }
  fake_adxl::fifo_entries -= count;
  return count;
}

bool ADXL345::read_reg(uint8_t, uint8_t*) { return false; }

bool ADXL345::write_reg(uint8_t, uint8_t) { return false; }

bool ADXL345::read_multi(uint8_t, uint8_t*, size_t) { return false; }

namespace {

using vibesensor::runtime::DataFrame;
using vibesensor::runtime::FrameQueueState;
using vibesensor::runtime::PendingSample;
using vibesensor::runtime::RuntimeStatus;
using vibesensor::runtime::SamplingState;

FrameQueueState make_queue_state(DataFrame* frames, size_t capacity) {
  FrameQueueState state{};
  state.queue = frames;
  state.capacity = capacity;
  return state;
}

void expect_xyz_sample(const DataFrame& frame,
                       uint16_t sample_index,
                       int16_t expected_x,
                       int16_t expected_y,
                       int16_t expected_z) {
  const size_t offset = static_cast<size_t>(sample_index) * vibesensor::runtime::kAxesPerSample;
  TEST_ASSERT_EQUAL_INT16(expected_x, frame.xyz[offset + 0]);
  TEST_ASSERT_EQUAL_INT16(expected_y, frame.xyz[offset + 1]);
  TEST_ASSERT_EQUAL_INT16(expected_z, frame.xyz[offset + 2]);
}

void enqueue_sample(SamplingState& state, uint64_t due_us, int16_t base) {
  PendingSample sample{};
  sample.sample_us = due_us;
  sample.x = base;
  sample.y = static_cast<int16_t>(base + 1);
  sample.z = static_cast<int16_t>(base + 2);
  TEST_ASSERT_TRUE(vibesensor::runtime::enqueue_pending_sample(state.handoff, sample));
}

}  // namespace

void setUp() {
  arduino_test::reset_time();
  esp_task_wdt_test::reset();
  esp_timer_test::start_once_result() = ESP_OK;
  esp_timer_test::start_once_calls() = 0;
  freertos_test::notify_take_result() = 0;
  freertos_test::last_notify_wait_ticks() = 0;
  fake_adxl::reset();
}

void test_service_sample_handoff_builds_frame_and_updates_snapshot() {
  SamplingState sampling_state;
  vibesensor::runtime::initialize_sample_handoff(
      sampling_state.handoff, sampling_state.handoff_storage, vibesensor::runtime::kSampleHandoffQueueSamples);
  DataFrame frames[2] = {};
  FrameQueueState queue_state = make_queue_state(frames, 2);
  RuntimeStatus status{};

  for (uint16_t i = 0; i < vibesensor::runtime::kFrameSamples; ++i) {
    enqueue_sample(sampling_state, 1000 + i, static_cast<int16_t>(10 + i));
  }

  vibesensor::runtime::service_sample_handoff(sampling_state, queue_state, status, 25);

  const DataFrame* frame = vibesensor::runtime::peek_frame(queue_state);
  TEST_ASSERT_NOT_NULL(frame);
  TEST_ASSERT_EQUAL_UINT64(1025, frame->t0_us);
  TEST_ASSERT_EQUAL_UINT16(vibesensor::runtime::kFrameSamples, frame->sample_count);
  expect_xyz_sample(*frame, 0, 10, 11, 12);
  const int16_t last_sample =
      static_cast<int16_t>(10 + vibesensor::runtime::kFrameSamples - 1);
  expect_xyz_sample(*frame,
                    vibesensor::runtime::kFrameSamples - 1,
                    last_sample,
                    static_cast<int16_t>(last_sample + 1),
                    static_cast<int16_t>(last_sample + 2));

  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT16(0, snapshot.sample_handoff_size);
  TEST_ASSERT_EQUAL_UINT16(
      vibesensor::runtime::kSampleHandoffQueueSamples, snapshot.sample_handoff_capacity);
}

void prepare_polling(SamplingState& state) {
  vibesensor::runtime::initialize_sample_handoff(
      state.handoff, state.handoff_storage, vibesensor::runtime::kSampleHandoffQueueSamples);
  state.sample_clock = vibesensor::sample_timing::make_sample_clock(800);
  vibesensor::sample_timing::resampler_init(state.resampler, 800);
  state.sensor_ok = true;
  state.sensor_consecutive_errors = 0;
  state.last_sensor_reinit_ms = 0;
  fake_adxl::fifo_entries = 0;
}

void poll_at(SamplingState& state, uint64_t esp_time_us, size_t fifo_entries) {
  arduino_test::set_esp_time(esp_time_us);
  fake_adxl::fifo_entries = fifo_entries;
  vibesensor::runtime::poll_sensor_fifo(state);
}

// The first poll finds 8 samples at t=100000: the oldest was taken 7.5
// periods earlier. The resampler interpolates over 32 inputs (15 before, 16
// after the output time): its first output is at the 16th input's time and
// it trails the input by 31 samples.
constexpr uint64_t kFirstInputUs = 100000 - 625 - (7 * 1250);
constexpr uint64_t kFirstOutputUs = kFirstInputUs + (15 * 1250);

void test_poll_drains_fifo_and_publishes_samples_on_the_real_time_grid() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  DataFrame frames[2] = {};
  FrameQueueState queue_state = make_queue_state(frames, 2);
  RuntimeStatus status{};

  for (uint64_t k = 0; k < 20; ++k) {
    poll_at(sampling_state, 100000 + (k * 10000), 8);
    TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::fifo_entries);
  }
  vibesensor::runtime::service_sample_handoff(sampling_state, queue_state, status, 1000000);

  const DataFrame* frame = vibesensor::runtime::peek_frame(queue_state);
  TEST_ASSERT_NOT_NULL(frame);
  TEST_ASSERT_EQUAL_UINT64(1000000 + kFirstOutputUs, frame->t0_us);
  TEST_ASSERT_EQUAL_UINT16(vibesensor::runtime::kFrameSamples, frame->sample_count);
  expect_xyz_sample(*frame, 0, 100, -200, 256);
  expect_xyz_sample(*frame, 79, 100, -200, 256);
  TEST_ASSERT_EQUAL_UINT64(kFirstOutputUs + (80 * 1250), queue_state.build_t0_us);
  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(160, snapshot.sensor_samples_total);
  TEST_ASSERT_EQUAL_UINT32(160 - 31, snapshot.samples_total);
  TEST_ASSERT_EQUAL_UINT32(0, snapshot.sensor_fifo_overflows);
  TEST_ASSERT_EQUAL_UINT32(0, snapshot.sampling_lost_samples);
  TEST_ASSERT_EQUAL_INT32(0, snapshot.sample_clock_error_us);
}

void test_fifo_overflow_counts_lost_samples_and_starts_a_new_frame() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  DataFrame frames[2] = {};
  FrameQueueState queue_state = make_queue_state(frames, 2);
  RuntimeStatus status{};

  for (uint64_t k = 0; k < 4; ++k) {
    poll_at(sampling_state, 100000 + (k * 10000), 8);
  }
  // The task stalls for 90 ms: the FIFO is full and 39 samples were overwritten.
  poll_at(sampling_state, 220000, 33);
  vibesensor::runtime::service_sample_handoff(sampling_state, queue_state, status, 0);

  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_fifo_overflows);
  TEST_ASSERT_EQUAL_UINT32(39, snapshot.sampling_lost_samples);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sampling_clock_resyncs);
  // The samples before the gap go out as a short frame; the frame after the
  // gap starts on the same grid, at the first point the new input covers.
  const DataFrame* frame = vibesensor::runtime::peek_frame(queue_state);
  TEST_ASSERT_NOT_NULL(frame);
  TEST_ASSERT_EQUAL_UINT16(32 - 31, frame->sample_count);
  TEST_ASSERT_EQUAL_UINT64(kFirstOutputUs, frame->t0_us);
  TEST_ASSERT_EQUAL_UINT16(33 - 31, queue_state.build_count);
  TEST_ASSERT_EQUAL_UINT64(220000 - 625 - (32 * 1250) + (15 * 1250), queue_state.build_t0_us);
}

// A poll 40 ms late finds the FIFO full after it overwrote only 7 samples: a
// small loss is counted and starts a new frame just like a large one.
void test_a_poll_40_ms_late_counts_the_few_samples_the_fifo_lost() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  DataFrame frames[2] = {};
  FrameQueueState queue_state = make_queue_state(frames, 2);
  RuntimeStatus status{};

  for (uint64_t k = 0; k < 4; ++k) {
    poll_at(sampling_state, 100000 + (k * 10000), 8);
  }
  // 50 ms since the last poll: 40 samples made, the 33-entry FIFO kept the newest.
  poll_at(sampling_state, 180000, 33);
  vibesensor::runtime::service_sample_handoff(sampling_state, queue_state, status, 0);

  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_fifo_overflows);
  TEST_ASSERT_EQUAL_UINT32(7, snapshot.sampling_lost_samples);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sampling_clock_resyncs);
  const DataFrame* frame = vibesensor::runtime::peek_frame(queue_state);
  TEST_ASSERT_NOT_NULL(frame);
  TEST_ASSERT_EQUAL_UINT16(32 - 31, frame->sample_count);
  TEST_ASSERT_EQUAL_UINT16(33 - 31, queue_state.build_count);
  TEST_ASSERT_EQUAL_UINT64(180000 - 625 - (32 * 1250) + (15 * 1250), queue_state.build_t0_us);
}

// A sensor 2.9 % fast (823 Hz, as measured on an ATOM Lite) drained by the
// real polls: each poll's FIFO depth steers the sample clock onto the
// sensor's real rate and sample times.
void test_polls_steer_the_sample_clock_onto_an_off_nominal_sensor() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  const double period_us = 1000000.0 / 823.0;
  const double first_sample_us = 437.0;
  uint64_t drained = 0;
  PendingSample discarded{};
  for (uint64_t k = 0; k < 3000; ++k) {  // 30 s
    const uint64_t now_us = 100000 + k * 10000;
    const uint64_t produced =
        static_cast<uint64_t>((static_cast<double>(now_us) - first_sample_us) / period_us) + 1;
    poll_at(sampling_state, now_us, static_cast<size_t>(produced - drained));
    drained = produced;
    while (vibesensor::runtime::dequeue_pending_sample(sampling_state.handoff, &discarded)) {
    }
  }

  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_UINT32_WITHIN(823U * 3U, 823000U, snapshot.sensor_rate_mhz);
  TEST_ASSERT_EQUAL_UINT32(0, snapshot.sampling_clock_resyncs);
  // The next sample's stamp is within the half-period quantisation of its real time.
  const int64_t next_true_us =
      static_cast<int64_t>(first_sample_us + static_cast<double>(drained) * period_us);
  TEST_ASSERT_INT64_WITHIN(700, next_true_us,
                           sampling_state.sample_clock.next_sample_q16 / 65536);
}

// A FIFO_STATUS read that took longer than kMaxClockObservationWindowUs (the
// task was preempted mid-read) does not tell when the samples were taken: the
// clock is not steered by it.
void test_a_slow_fifo_status_read_does_not_steer_the_sample_clock() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  for (uint64_t k = 0; k < 10; ++k) {
    poll_at(sampling_state, 100000 + (k * 10000), 8);
  }
  const vibesensor::sample_timing::SampleClock before = sampling_state.sample_clock;

  // 11 entries where 8 were due (3 periods off), read in 600 us.
  arduino_test::set_esp_time_step(600);
  poll_at(sampling_state, 200000, 11);

  TEST_ASSERT_EQUAL_INT64(before.period_q16, sampling_state.sample_clock.period_q16);
  TEST_ASSERT_EQUAL_INT64(before.last_error_us, sampling_state.sample_clock.last_error_us);
  TEST_ASSERT_EQUAL_INT64(before.next_sample_q16 + 11 * before.period_q16,
                          sampling_state.sample_clock.next_sample_q16);
}

void test_timer_started_poll_feeds_the_task_watchdog_and_drains_the_fifo() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  arduino_test::set_esp_time(100000);
  fake_adxl::fifo_entries = 8;
  freertos_test::notify_take_result() = 1;

  vibesensor::runtime::run_sampling_poll(sampling_state);
  vibesensor::runtime::run_sampling_poll(sampling_state);

  // Enrolled once, fed on every poll the timer started.
  TEST_ASSERT_TRUE(sampling_state.watchdog_subscribed);
  TEST_ASSERT_EQUAL_UINT32(1, esp_task_wdt_test::add_calls());
  TEST_ASSERT_EQUAL_UINT32(2, esp_task_wdt_test::reset_calls());
  TEST_ASSERT_EQUAL_UINT32(2, esp_timer_test::start_once_calls());
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::fifo_entries);
  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(8, snapshot.sensor_samples_total);
}

void test_poll_wait_is_bounded_so_a_dead_timer_cannot_park_the_task() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  arduino_test::set_esp_time(100000);
  fake_adxl::fifo_entries = 8;
  // The timer failed to arm, so no notification ever comes: the wait times out.
  esp_timer_test::start_once_result() = ESP_FAIL;
  freertos_test::notify_take_result() = 0;

  vibesensor::runtime::run_sampling_poll(sampling_state);

  TEST_ASSERT_EQUAL_UINT32(vibesensor::runtime::kSamplingPollWaitTimeoutMs,
                           freertos_test::last_notify_wait_ticks());
  TEST_ASSERT_TRUE(freertos_test::last_notify_wait_ticks() != portMAX_DELAY);
  // The task still tries to arm the next poll and drains the sensor...
  TEST_ASSERT_EQUAL_UINT32(1, esp_timer_test::start_once_calls());
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::fifo_entries);
  // ...but does not feed the watchdog: a timer that stays dead resets the sensor.
  TEST_ASSERT_EQUAL_UINT32(0, esp_task_wdt_test::reset_calls());
}

void test_watchdog_enrolment_is_retried_until_the_watchdog_is_up() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  freertos_test::notify_take_result() = 1;
  esp_task_wdt_test::add_result() = ESP_ERR_INVALID_STATE;  // not initialised yet

  vibesensor::runtime::run_sampling_poll(sampling_state);
  TEST_ASSERT_FALSE(sampling_state.watchdog_subscribed);
  TEST_ASSERT_EQUAL_UINT32(0, esp_task_wdt_test::reset_calls());

  esp_task_wdt_test::add_result() = ESP_OK;
  vibesensor::runtime::run_sampling_poll(sampling_state);
  TEST_ASSERT_TRUE(sampling_state.watchdog_subscribed);
  TEST_ASSERT_EQUAL_UINT32(2, esp_task_wdt_test::add_calls());
  TEST_ASSERT_EQUAL_UINT32(1, esp_task_wdt_test::reset_calls());
}

// A failed drain is retried at once, then once more after a bus recovery; a
// poll that ends clean records no sensor error.
void test_a_failed_drain_is_retried_then_recovered_over_the_bus() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  arduino_test::set_millis(10000);
  fake_adxl::status_failures = 2;

  poll_at(sampling_state, 100000, 8);

  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::recover_calls);
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::fifo_entries);
  TEST_ASSERT_EQUAL_UINT8(0, sampling_state.sensor_consecutive_errors);
  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(8, snapshot.sensor_samples_total);
  TEST_ASSERT_EQUAL_UINT32(0, snapshot.sensor_read_errors);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_bus_recovery_attempts);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_bus_recovery_success);
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::begin_calls);
}

// Samples read before a data-read failure are kept; the rest stay in the FIFO
// for the retry.
void test_samples_before_a_partial_drain_failure_are_kept() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  arduino_test::set_millis(10000);
  fake_adxl::data_failures = 1;
  fake_adxl::data_failure_after = 3;

  poll_at(sampling_state, 100000, 8);

  const vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(8, snapshot.sensor_samples_total);
  TEST_ASSERT_EQUAL_UINT32(0, snapshot.sensor_read_errors);
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::recover_calls);
}

// Each poll whose retries all fail counts one error; the third in a row
// re-initialises the sensor, at most once per cooldown.
void test_repeated_failed_polls_reinit_the_sensor_once_per_cooldown() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  fake_adxl::status_failures = 1000;
  uint32_t now_ms = 10000;
  arduino_test::set_millis(now_ms);

  for (uint8_t poll = 1; poll < vibesensor::runtime::kSensorReinitErrorThreshold; ++poll) {
    poll_at(sampling_state, 100000 + poll * 10000ULL, 8);
    TEST_ASSERT_EQUAL_UINT8(poll, sampling_state.sensor_consecutive_errors);
  }
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::begin_calls);

  poll_at(sampling_state, 200000, 8);
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);
  TEST_ASSERT_TRUE(sampling_state.sensor_ok);
  TEST_ASSERT_EQUAL_UINT8(0, sampling_state.sensor_consecutive_errors);
  vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(vibesensor::runtime::kSensorReinitErrorThreshold,
                           snapshot.sensor_read_errors);
  TEST_ASSERT_EQUAL_UINT32(vibesensor::runtime::kSensorReinitErrorThreshold,
                           snapshot.sensor_fifo_status_failures);
  TEST_ASSERT_EQUAL_UINT32(vibesensor::runtime::kSensorReinitErrorThreshold,
                           snapshot.sensor_bus_recovery_attempts);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_reinit_attempts);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_reinit_success);

  // Still failing: within the cooldown the error count grows but no re-init runs.
  for (int poll = 0; poll < 5; ++poll) {
    now_ms += 500;
    arduino_test::set_millis(now_ms);
    poll_at(sampling_state, 300000 + poll * 10000ULL, 8);
  }
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);
  TEST_ASSERT_TRUE(sampling_state.sensor_consecutive_errors >=
                   vibesensor::runtime::kSensorReinitErrorThreshold);

  arduino_test::set_millis(10000 + vibesensor::runtime::kSensorReinitCooldownMs);
  poll_at(sampling_state, 400000, 8);
  TEST_ASSERT_EQUAL_UINT32(2, fake_adxl::begin_calls);
}

// A bus recovery that finds another device forces a re-init at once; a
// re-init that fails leaves the sensor off until the cooldown has passed.
void test_a_sensor_identity_failure_forces_a_reinit_and_retries_after_cooldown() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  arduino_test::set_millis(10000);
  fake_adxl::status_failures = 2;
  fake_adxl::recover_failure = ADXL345::FailureKind::kDeviceIdMismatch;
  fake_adxl::begin_ok = false;

  poll_at(sampling_state, 100000, 8);
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);
  TEST_ASSERT_FALSE(sampling_state.sensor_ok);
  TEST_ASSERT_EQUAL_UINT32(1, vibesensor::runtime::snapshot_sampling_status(sampling_state)
                                  .sensor_read_errors);

  // Within the cooldown the sensor is left alone and nothing is read.
  arduino_test::set_millis(10000 + vibesensor::runtime::kSensorReinitCooldownMs - 1);
  poll_at(sampling_state, 110000, 8);
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);
  TEST_ASSERT_EQUAL_UINT32(8, fake_adxl::fifo_entries);

  fake_adxl::begin_ok = true;
  arduino_test::set_millis(10000 + vibesensor::runtime::kSensorReinitCooldownMs);
  poll_at(sampling_state, 120000, 8);
  TEST_ASSERT_EQUAL_UINT32(2, fake_adxl::begin_calls);
  TEST_ASSERT_TRUE(sampling_state.sensor_ok);
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::fifo_entries);
}

// An ADXL345 that browned out on its own comes back in standby: every I2C
// read works and the FIFO stays empty. After kSensorNoDataTimeoutUs without a
// sample the sensor is re-initialised, then at most once per cooldown.
void test_a_sensor_that_answers_but_makes_no_samples_is_reinitialised() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  arduino_test::set_millis(10000);
  for (uint64_t k = 0; k < 10; ++k) {
    poll_at(sampling_state, 100000 + (k * 10000), 8);
  }
  const uint64_t last_data_us = 190000;
  const uint64_t timeout_us = vibesensor::runtime::kSensorNoDataTimeoutUs;

  for (uint64_t t = last_data_us + 10000; t <= last_data_us + timeout_us; t += 10000) {
    poll_at(sampling_state, t, 0);
  }
  TEST_ASSERT_EQUAL_UINT32(0, fake_adxl::begin_calls);

  poll_at(sampling_state, last_data_us + timeout_us + 10000, 0);
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);
  TEST_ASSERT_TRUE(sampling_state.sensor_ok);
  vibesensor::runtime::SamplingStatusSnapshot snapshot =
      vibesensor::runtime::snapshot_sampling_status(sampling_state);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_no_data_reinits);
  TEST_ASSERT_EQUAL_UINT32(1, snapshot.sensor_reinit_attempts);
  TEST_ASSERT_EQUAL_UINT8(17, snapshot.last_error_code);

  // The re-init restarts the timeout: still silent, the sensor gets the full
  // timeout again before it counts as stopped a second time.
  const uint64_t reinit_us = last_data_us + timeout_us + 10000;
  uint64_t t = reinit_us + 10000;
  for (; t <= reinit_us + timeout_us; t += 10000) {
    poll_at(sampling_state, t, 0);
  }
  TEST_ASSERT_TRUE(sampling_state.sensor_ok);
  TEST_ASSERT_EQUAL_UINT32(
      1, vibesensor::runtime::snapshot_sampling_status(sampling_state).sensor_no_data_reinits);
  // Then it does, and the next re-init waits for the cooldown.
  for (; t <= last_data_us + 3 * timeout_us; t += 10000) {
    poll_at(sampling_state, t, 0);
  }
  TEST_ASSERT_FALSE(sampling_state.sensor_ok);
  TEST_ASSERT_EQUAL_UINT32(
      2, vibesensor::runtime::snapshot_sampling_status(sampling_state).sensor_no_data_reinits);
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);
  arduino_test::set_millis(10000 + vibesensor::runtime::kSensorReinitCooldownMs);
  poll_at(sampling_state, t, 0);
  TEST_ASSERT_EQUAL_UINT32(2, fake_adxl::begin_calls);
}

// Start-up, a slow first fill and a slow stream (one sample every 40 ms, as
// at 25 Hz) never look like a sensor that stopped.
void test_a_slow_first_fill_and_a_sparse_stream_do_not_reinit_the_sensor() {
  SamplingState sampling_state;
  arduino_test::set_millis(10000);
  arduino_test::set_esp_time(1000000);
  TEST_ASSERT_TRUE(vibesensor::runtime::begin_sampling(sampling_state));
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);

  uint64_t t = 1000000;
  for (int k = 0; k < 20; ++k) {  // 200 ms before the first sample shows
    t += 10000;
    poll_at(sampling_state, t, 0);
  }
  for (int k = 0; k < 1000; ++k) {  // 10 s, one sample every fourth poll
    t += 10000;
    poll_at(sampling_state, t, (k % 4) == 3 ? 1 : 0);
  }
  TEST_ASSERT_EQUAL_UINT32(1, fake_adxl::begin_calls);
  TEST_ASSERT_EQUAL_UINT32(
      0, vibesensor::runtime::snapshot_sampling_status(sampling_state).sensor_no_data_reinits);
}

// Samples the full handoff queue drops leave a hole: the next sample that gets
// through starts a new frame, so the frame before it goes out short.
void test_handoff_overflow_marks_a_gap_and_starts_a_new_frame() {
  SamplingState sampling_state;
  prepare_polling(sampling_state);
  DataFrame frames[8] = {};
  FrameQueueState queue_state = make_queue_state(frames, 8);
  RuntimeStatus status{};

  // 20 polls publish 160 - 31 = 129 samples; the loop takes them all.
  for (uint64_t k = 0; k < 20; ++k) {
    poll_at(sampling_state, 100000 + (k * 10000), 8);
  }
  vibesensor::runtime::service_sample_handoff(sampling_state, queue_state, status, 0);
  TEST_ASSERT_EQUAL_UINT16(129 - 80, queue_state.build_count);

  // The loop stalls for 21 polls: 168 samples for a 160-sample queue.
  for (uint64_t k = 20; k < 41; ++k) {
    poll_at(sampling_state, 100000 + (k * 10000), 8);
  }
  TEST_ASSERT_EQUAL_UINT32(
      8, vibesensor::runtime::snapshot_sampling_status(sampling_state).sampling_handoff_overflow_drops);
  vibesensor::runtime::service_sample_handoff(sampling_state, queue_state, status, 0);
  // 49 + 160 samples: two more full frames, 49 samples building.
  TEST_ASSERT_EQUAL_UINT32(3, vibesensor::runtime::frame_queue_size(queue_state));
  TEST_ASSERT_EQUAL_UINT16(49, queue_state.build_count);
  const uint64_t last_delivered_us = queue_state.build_t0_us + 48 * 1250ULL;

  poll_at(sampling_state, 100000 + (41 * 10000), 8);
  vibesensor::runtime::service_sample_handoff(sampling_state, queue_state, status, 0);
  TEST_ASSERT_EQUAL_UINT32(4, vibesensor::runtime::frame_queue_size(queue_state));
  TEST_ASSERT_EQUAL_UINT16(49, frames[3].sample_count);
  TEST_ASSERT_EQUAL_UINT16(8, queue_state.build_count);
  // The new frame starts after the 8 dropped samples, on the same grid.
  TEST_ASSERT_EQUAL_UINT64(last_delivered_us + 9 * 1250ULL, queue_state.build_t0_us);
}

int main(int argc, char** argv) {
  UNITY_BEGIN();
  RUN_TEST(test_service_sample_handoff_builds_frame_and_updates_snapshot);
  RUN_TEST(test_poll_drains_fifo_and_publishes_samples_on_the_real_time_grid);
  RUN_TEST(test_fifo_overflow_counts_lost_samples_and_starts_a_new_frame);
  RUN_TEST(test_a_poll_40_ms_late_counts_the_few_samples_the_fifo_lost);
  RUN_TEST(test_polls_steer_the_sample_clock_onto_an_off_nominal_sensor);
  RUN_TEST(test_a_slow_fifo_status_read_does_not_steer_the_sample_clock);
  RUN_TEST(test_timer_started_poll_feeds_the_task_watchdog_and_drains_the_fifo);
  RUN_TEST(test_poll_wait_is_bounded_so_a_dead_timer_cannot_park_the_task);
  RUN_TEST(test_watchdog_enrolment_is_retried_until_the_watchdog_is_up);
  RUN_TEST(test_a_failed_drain_is_retried_then_recovered_over_the_bus);
  RUN_TEST(test_samples_before_a_partial_drain_failure_are_kept);
  RUN_TEST(test_repeated_failed_polls_reinit_the_sensor_once_per_cooldown);
  RUN_TEST(test_a_sensor_identity_failure_forces_a_reinit_and_retries_after_cooldown);
  RUN_TEST(test_handoff_overflow_marks_a_gap_and_starts_a_new_frame);
  RUN_TEST(test_a_sensor_that_answers_but_makes_no_samples_is_reinitialised);
  RUN_TEST(test_a_slow_first_fill_and_a_sparse_stream_do_not_reinit_the_sensor);
  return UNITY_END();
}
