#include <unity.h>

#include <string>

#include "../../src/runtime_status.cpp"

using vibesensor::runtime::RuntimeStatus;
using vibesensor::runtime::SamplingStatusSnapshot;

void setUp() {
  arduino_test::reset_time();
  Serial.reset();
}

void test_status_line_is_printed_once_per_interval() {
  RuntimeStatus status{};
  SamplingStatusSnapshot sampling{};
  const uint32_t interval_ms = vibesensor::runtime::kStatusReportIntervalMs;

  vibesensor::runtime::report_runtime_status(status, sampling, 3, 128, interval_ms - 1);
  TEST_ASSERT_EQUAL_UINT32(0, Serial.lines_printed);

  vibesensor::runtime::report_runtime_status(status, sampling, 3, 128, interval_ms);
  TEST_ASSERT_EQUAL_UINT32(1, Serial.lines_printed);
  TEST_ASSERT_TRUE(Serial.last_line.find("q=3/128") != std::string::npos);

  vibesensor::runtime::report_runtime_status(status, sampling, 3, 128, 2 * interval_ms - 1);
  TEST_ASSERT_EQUAL_UINT32(1, Serial.lines_printed);
  vibesensor::runtime::report_runtime_status(status, sampling, 3, 128, 2 * interval_ms);
  TEST_ASSERT_EQUAL_UINT32(2, Serial.lines_printed);
}

// The loop task and the sampling task keep their own last error; the line
// shows whichever happened last.
void test_status_line_reports_the_newest_error_of_either_task() {
  RuntimeStatus status{};
  status.queue_overflow_drops = 5;
  arduino_test::set_millis(4000);
  vibesensor::runtime::set_last_error(status, vibesensor::runtime::kErrorRetransmitDrop);
  SamplingStatusSnapshot sampling{};
  sampling.last_error_code = 2;
  sampling.last_error_ms = 3000;
  sampling.sampling_lost_samples = 39;
  sampling.sensor_reinit_success = 3;
  sampling.sensor_reinit_attempts = 4;
  sampling.sensor_no_data_reinits = 2;
  const uint32_t interval_ms = vibesensor::runtime::kStatusReportIntervalMs;

  vibesensor::runtime::report_runtime_status(status, sampling, 0, 16, interval_ms);
  TEST_ASSERT_TRUE(Serial.last_line.find("last_error=12@4000") != std::string::npos);
  TEST_ASSERT_TRUE(Serial.last_line.find("drop={queue:5 ") != std::string::npos);
  TEST_ASSERT_TRUE(Serial.last_line.find("lost:39 ") != std::string::npos);
  TEST_ASSERT_TRUE(Serial.last_line.find("reinit:3/4 nodata:2 ") != std::string::npos);

  sampling.last_error_ms = 4001;
  vibesensor::runtime::report_runtime_status(status, sampling, 0, 16, 2 * interval_ms);
  TEST_ASSERT_TRUE(Serial.last_line.find("last_error=2@4001") != std::string::npos);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_status_line_is_printed_once_per_interval);
  RUN_TEST(test_status_line_reports_the_newest_error_of_either_task);
  return UNITY_END();
}
