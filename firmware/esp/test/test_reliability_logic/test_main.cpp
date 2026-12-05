#include <unity.h>

#include "../../src/runtime_config.h"
#include "reliability.h"

// Every check here uses the firmware's own configuration (runtime_config.h),
// so a tuning change is tested as it ships. The loops that apply these rules
// are tested where they run: Wi-Fi retries in test_runtime_wifi, sensor
// re-init in test_runtime_sampling.

namespace {

namespace reliability = vibesensor::reliability;
namespace runtime = vibesensor::runtime;

}  // namespace

// The largest DATA packet the clamp allows fits one WiFiUDP datagram.
void test_frame_samples_are_clamped_to_one_wifiudp_datagram() {
  TEST_ASSERT_EQUAL_UINT16(
      (runtime::kWifiUdpPacketBufferBytes - vibesensor::kDataHeaderBytes) / 6U,
      runtime::kFrameSamplesMaxByDatagram);
  TEST_ASSERT_TRUE(vibesensor::kDataHeaderBytes + runtime::kFrameSamplesMaxByDatagram * 6U <=
                   runtime::kWifiUdpPacketBufferBytes);
  TEST_ASSERT_EQUAL_UINT16(
      runtime::kFrameSamplesMaxByDatagram,
      reliability::clamp_frame_samples(500, runtime::kMaxDatagramBytes, vibesensor::kDataHeaderBytes));
  TEST_ASSERT_TRUE(runtime::kFrameSamples <= runtime::kFrameSamplesMaxByDatagram);
}

void test_frame_samples_zero_uses_safe_minimum() {
  TEST_ASSERT_EQUAL_UINT16(
      1, reliability::clamp_frame_samples(0, runtime::kMaxDatagramBytes, vibesensor::kDataHeaderBytes));
}

void test_clamp_sample_rate_keeps_rates_in_range() {
  TEST_ASSERT_EQUAL_UINT16(
      400, reliability::clamp_sample_rate(400, runtime::kSampleRateMinHz, runtime::kSampleRateMaxHz));
  TEST_ASSERT_EQUAL_UINT16(
      runtime::kSampleRateMinHz,
      reliability::clamp_sample_rate(
          runtime::kSampleRateMinHz, runtime::kSampleRateMinHz, runtime::kSampleRateMaxHz));
  TEST_ASSERT_EQUAL_UINT16(
      runtime::kSampleRateMaxHz,
      reliability::clamp_sample_rate(
          runtime::kSampleRateMaxHz, runtime::kSampleRateMinHz, runtime::kSampleRateMaxHz));
}

void test_clamp_sample_rate_raises_rates_below_the_minimum() {
  TEST_ASSERT_EQUAL_UINT16(
      runtime::kSampleRateMinHz,
      reliability::clamp_sample_rate(0, runtime::kSampleRateMinHz, runtime::kSampleRateMaxHz));
  TEST_ASSERT_EQUAL_UINT16(
      runtime::kSampleRateMinHz,
      reliability::clamp_sample_rate(
          runtime::kSampleRateMinHz - 1, runtime::kSampleRateMinHz, runtime::kSampleRateMaxHz));
}

void test_clamp_sample_rate_lowers_rates_above_the_maximum() {
  TEST_ASSERT_EQUAL_UINT16(
      runtime::kSampleRateMaxHz,
      reliability::clamp_sample_rate(
          runtime::kSampleRateMaxHz + 1, runtime::kSampleRateMinHz, runtime::kSampleRateMaxHz));
  TEST_ASSERT_EQUAL_UINT16(
      runtime::kSampleRateMaxHz,
      reliability::clamp_sample_rate(UINT16_MAX, runtime::kSampleRateMinHz, runtime::kSampleRateMaxHz));
}

// The Wi-Fi reconnect delay with the shipped base and cap: 4 s, 8 s, then
// 10 s, each with up to +/-12.5 % jitter and never above the cap.
void test_wifi_retry_delay_grows_to_the_cap_and_stays_bounded() {
  const uint32_t base_ms = runtime::kWifiRetryIntervalMs;
  const uint32_t cap_ms = runtime::kWifiRetryIntervalMaxMs;
  for (uint32_t random_value = 0; random_value < 4000; random_value += 37) {
    const uint32_t first = reliability::compute_retry_delay_ms(base_ms, cap_ms, 0, random_value);
    TEST_ASSERT_TRUE(first >= base_ms - base_ms / 8 && first < base_ms + base_ms / 8);
    const uint32_t second = reliability::compute_retry_delay_ms(base_ms, cap_ms, 1, random_value);
    TEST_ASSERT_TRUE(second >= 2 * base_ms - base_ms / 4 && second < 2 * base_ms + base_ms / 4);
  }
  // Every failure count up to the saturated 0xFF stays within the cap.
  uint8_t failures = 0;
  for (uint32_t i = 0; i < 300; ++i) {
    failures = reliability::saturating_inc_u8(failures);
    const uint32_t delay = reliability::compute_retry_delay_ms(base_ms, cap_ms, failures, i * 7919U);
    TEST_ASSERT_TRUE(delay <= cap_ms);
    if (failures >= 2) {
      TEST_ASSERT_TRUE(delay >= cap_ms - cap_ms / 8);
    }
  }
  TEST_ASSERT_EQUAL_UINT8(0xFF, failures);
}

void test_sensor_read_retry_step_stages_bounded_recovery() {
  const reliability::SensorReadRetryStep immediate =
      reliability::sensor_read_retry_step(0, reliability::SensorFailureClass::kRegisterAccess);
  TEST_ASSERT_TRUE(immediate.retry_read);
  TEST_ASSERT_FALSE(immediate.recover_bus);

  const reliability::SensorReadRetryStep bus_recovery =
      reliability::sensor_read_retry_step(1, reliability::SensorFailureClass::kPartialFifoDrain);
  TEST_ASSERT_TRUE(bus_recovery.retry_read);
  TEST_ASSERT_TRUE(bus_recovery.recover_bus);

  const reliability::SensorReadRetryStep exhausted =
      reliability::sensor_read_retry_step(2, reliability::SensorFailureClass::kFifoData);
  TEST_ASSERT_FALSE(exhausted.retry_read);
  TEST_ASSERT_FALSE(exhausted.recover_bus);
}

void test_sensor_read_retry_step_stops_for_terminal_failures() {
  const reliability::SensorReadRetryStep terminal =
      reliability::sensor_read_retry_step(0, reliability::SensorFailureClass::kSensorIdentity);
  TEST_ASSERT_FALSE(terminal.retry_read);
  TEST_ASSERT_FALSE(terminal.recover_bus);
}

void test_sensor_failure_requires_forced_reinit_only_for_sensor_state_loss() {
  TEST_ASSERT_FALSE(reliability::sensor_failure_requires_forced_reinit(
      reliability::SensorFailureClass::kRegisterAccess));
  TEST_ASSERT_FALSE(reliability::sensor_failure_requires_forced_reinit(
      reliability::SensorFailureClass::kRepeatedCommunication));
  TEST_ASSERT_TRUE(reliability::sensor_failure_requires_forced_reinit(
      reliability::SensorFailureClass::kSensorIdentity));
  TEST_ASSERT_TRUE(reliability::sensor_failure_requires_forced_reinit(
      reliability::SensorFailureClass::kSensorConfiguration));
}

void test_retry_due_zero_retry_at_always_true() {
  // retry_at_ms == 0 means "fire immediately on first check".
  TEST_ASSERT_TRUE(reliability::retry_due(0, 0));
  TEST_ASSERT_TRUE(reliability::retry_due(1000, 0));
}

void test_retry_due_respects_wall_clock_across_millis_wrap() {
  TEST_ASSERT_TRUE(reliability::retry_due(5000, 5000));
  TEST_ASSERT_TRUE(reliability::retry_due(5001, 5000));
  TEST_ASSERT_FALSE(reliability::retry_due(4999, 5000));
  // Scheduled just before millis() wraps, checked just after it.
  TEST_ASSERT_TRUE(reliability::retry_due(5, 0xFFFFFFF0U));
  TEST_ASSERT_FALSE(reliability::retry_due(0xFFFFFFF0U, 5));
}

void test_saturating_inc_u8_does_not_wrap() {
  uint8_t v = 0xFE;
  v = reliability::saturating_inc_u8(v);
  TEST_ASSERT_EQUAL_UINT8(0xFF, v);
  v = reliability::saturating_inc_u8(v);
  TEST_ASSERT_EQUAL_UINT8(0xFF, v);
}

// sensor_should_reinit() with the shipped threshold and cooldown.
void test_sensor_reinit_needs_the_error_threshold() {
  const uint8_t threshold = runtime::kSensorReinitErrorThreshold;
  const uint32_t cooldown_ms = runtime::kSensorReinitCooldownMs;
  TEST_ASSERT_FALSE(reliability::sensor_should_reinit(0, threshold, cooldown_ms, 0, cooldown_ms));
  TEST_ASSERT_FALSE(
      reliability::sensor_should_reinit(threshold - 1, threshold, cooldown_ms, 0, cooldown_ms));
  TEST_ASSERT_TRUE(reliability::sensor_should_reinit(threshold, threshold, cooldown_ms, 0, cooldown_ms));
  TEST_ASSERT_TRUE(reliability::sensor_should_reinit(0xFF, threshold, cooldown_ms, 0, cooldown_ms));
}

void test_sensor_reinit_waits_for_the_cooldown_across_millis_wrap() {
  const uint8_t threshold = runtime::kSensorReinitErrorThreshold;
  const uint32_t cooldown_ms = runtime::kSensorReinitCooldownMs;
  TEST_ASSERT_FALSE(
      reliability::sensor_should_reinit(threshold, threshold, 3000 + cooldown_ms - 1, 3000, cooldown_ms));
  TEST_ASSERT_TRUE(
      reliability::sensor_should_reinit(threshold, threshold, 3000 + cooldown_ms, 3000, cooldown_ms));
  // Last re-init 1000 ms before millis() wrapped.
  const uint32_t last_ms = 0U - 1000U;
  TEST_ASSERT_FALSE(
      reliability::sensor_should_reinit(threshold, threshold, cooldown_ms - 1001U, last_ms, cooldown_ms));
  TEST_ASSERT_TRUE(
      reliability::sensor_should_reinit(threshold, threshold, cooldown_ms - 1000U, last_ms, cooldown_ms));
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_frame_samples_are_clamped_to_one_wifiudp_datagram);
  RUN_TEST(test_frame_samples_zero_uses_safe_minimum);
  RUN_TEST(test_clamp_sample_rate_keeps_rates_in_range);
  RUN_TEST(test_clamp_sample_rate_raises_rates_below_the_minimum);
  RUN_TEST(test_clamp_sample_rate_lowers_rates_above_the_maximum);
  RUN_TEST(test_wifi_retry_delay_grows_to_the_cap_and_stays_bounded);
  RUN_TEST(test_sensor_read_retry_step_stages_bounded_recovery);
  RUN_TEST(test_sensor_read_retry_step_stops_for_terminal_failures);
  RUN_TEST(test_sensor_failure_requires_forced_reinit_only_for_sensor_state_loss);
  RUN_TEST(test_retry_due_zero_retry_at_always_true);
  RUN_TEST(test_retry_due_respects_wall_clock_across_millis_wrap);
  RUN_TEST(test_saturating_inc_u8_does_not_wrap);
  RUN_TEST(test_sensor_reinit_needs_the_error_threshold);
  RUN_TEST(test_sensor_reinit_waits_for_the_cooldown_across_millis_wrap);
  return UNITY_END();
}
