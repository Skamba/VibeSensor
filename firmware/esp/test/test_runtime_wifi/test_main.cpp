#include <unity.h>

#include <vector>

#include "../../src/runtime_status.cpp"
#include "../../src/runtime_wifi.cpp"

namespace {

using vibesensor::runtime::RuntimeStatus;
using vibesensor::runtime::WifiState;

std::vector<WiFiClass::ScanResult> target_scan_results() {
  WiFiClass::ScanResult other;
  other.ssid = "OtherNetwork";
  other.bssid = {{0, 1, 2, 3, 4, 5}};
  other.channel = 1;
  other.has_bssid = true;

  WiFiClass::ScanResult target;
  target.ssid = vibesensor_network::wifi_ssid;
  target.bssid = {{6, 7, 8, 9, 10, 11}};
  target.channel = 6;
  target.has_bssid = true;

  std::vector<WiFiClass::ScanResult> results;
  results.push_back(other);
  results.push_back(target);
  return results;
}

}  // namespace

void setUp() {
  arduino_test::reset_time();
  WiFi.reset();
  Preferences::store().clear();
}

void test_load_wifi_credentials_prefers_nvs_and_falls_back_to_build_defaults() {
  WifiState fallback{};
  vibesensor::runtime::load_wifi_credentials(fallback);
  TEST_ASSERT_EQUAL_STRING(vibesensor_network::wifi_ssid, fallback.ssid);
  TEST_ASSERT_EQUAL_STRING(vibesensor_network::wifi_psk, fallback.psk);

  Preferences::store()["vs_wifi/ssid"] = "Workshop";
  Preferences::store()["vs_wifi/psk"] = "secret-psk";
  WifiState stored{};
  vibesensor::runtime::load_wifi_credentials(stored);
  TEST_ASSERT_EQUAL_STRING("Workshop", stored.ssid);
  TEST_ASSERT_EQUAL_STRING("secret-psk", stored.psk);

  // An SSID without a PSK is an open hotspot, not the build-time PSK.
  Preferences::store().erase("vs_wifi/psk");
  WifiState open_ap{};
  vibesensor::runtime::load_wifi_credentials(open_ap);
  TEST_ASSERT_EQUAL_STRING("Workshop", open_ap.ssid);
  TEST_ASSERT_EQUAL_STRING("", open_ap.psk);
}

void test_connect_wifi_joins_the_hotspot_stored_in_nvs() {
  Preferences::store()["vs_wifi/ssid"] = "Workshop";
  Preferences::store()["vs_wifi/psk"] = "secret-psk";
  WiFiClass::ScanResult target;
  target.ssid = "Workshop";
  target.bssid = {{1, 2, 3, 4, 5, 6}};
  target.channel = 11;
  WiFi.setScanResults({target});
  WiFi.queueBeginOutcome(0);
  WifiState state{};
  RuntimeStatus status{};

  TEST_ASSERT_TRUE(vibesensor::runtime::connect_wifi(state, status));

  TEST_ASSERT_EQUAL_INT32(11, state.target_channel);
  TEST_ASSERT_EQUAL_UINT32(1, WiFi.begin_calls.size());
  TEST_ASSERT_EQUAL_STRING("Workshop", WiFi.begin_calls[0].ssid.c_str());
  TEST_ASSERT_EQUAL_STRING("secret-psk", WiFi.begin_calls[0].psk.c_str());
}

void test_connect_wifi_retries_until_connected_and_uses_scanned_bssid() {
  WifiState state{};
  RuntimeStatus status{};
  const std::vector<WiFiClass::ScanResult> scan_results = target_scan_results();
  WiFi.setScanResults(scan_results);
  WiFi.queueBeginOutcome(-1);
  WiFi.queueBeginOutcome(-1);
  WiFi.queueBeginOutcome(2);

  const bool ok = vibesensor::runtime::connect_wifi(state, status);

  TEST_ASSERT_TRUE(ok);
  TEST_ASSERT_TRUE(state.has_target_bssid);
  TEST_ASSERT_EQUAL_INT32(6, state.target_channel);
  TEST_ASSERT_EQUAL_UINT8_ARRAY(scan_results[1].bssid.data(), state.target_bssid, 6);
  TEST_ASSERT_EQUAL_UINT32(2, status.wifi_connect_failures);
  TEST_ASSERT_EQUAL_UINT8(15, status.last_error_code);  // Wi-Fi connect failure
  TEST_ASSERT_EQUAL_INT(WIFI_STA, WiFi.mode_value);
  TEST_ASSERT_FALSE(WiFi.sleep_enabled);
  TEST_ASSERT_EQUAL_UINT32(6000, WiFi.scan_timeout_ms);
  TEST_ASSERT_EQUAL_UINT32(3, WiFi.begin_calls.size());
  TEST_ASSERT_TRUE(WiFi.begin_calls[0].used_bssid);
  TEST_ASSERT_EQUAL_INT32(6, WiFi.begin_calls[0].channel);
  TEST_ASSERT_EQUAL_UINT8_ARRAY(scan_results[1].bssid.data(), WiFi.begin_calls[0].bssid.data(), 6);
  TEST_ASSERT_EQUAL_UINT32(2, WiFi.disconnect_calls.size());
  TEST_ASSERT_TRUE(WiFi.disconnect_calls[0].wifioff);
  TEST_ASSERT_TRUE(WiFi.disconnect_calls[0].eraseap);
  TEST_ASSERT_EQUAL_UINT32(0, WiFi.disconnect_calls[0].timeout_ms);
}

void test_service_wifi_starts_async_scan_and_schedules_backoff_retry() {
  WifiState state{};
  vibesensor::runtime::load_wifi_credentials(state);  // done by connect_wifi() at boot
  RuntimeStatus status{};
  WiFi.setStatus(WL_DISCONNECTED);
  WiFi.setScanResults(target_scan_results());
  WiFi.setAsyncScanResponse(WIFI_SCAN_RUNNING);
  WiFi.setScanCompleteResponse(2);
  WiFi.queueBeginOutcome(-1);
  arduino_test::set_random_value(0);
  arduino_test::set_millis(25000);

  vibesensor::runtime::service_wifi(state, status);

  TEST_ASSERT_TRUE(state.scan_in_progress);
  TEST_ASSERT_EQUAL_UINT32(25000, state.last_wifi_scan_ms);
  TEST_ASSERT_EQUAL_UINT32(1, status.wifi_reconnect_attempts);
  // The first wait is the 4 s base, minus the 12.5 % jitter at random 0.
  TEST_ASSERT_EQUAL_UINT32(25000 + 3500, state.wifi_next_retry_ms);
  TEST_ASSERT_EQUAL_UINT32(1, state.wifi_retry_failures);
  TEST_ASSERT_EQUAL_UINT8(16, status.last_error_code);  // Wi-Fi reconnect attempt
  TEST_ASSERT_EQUAL_UINT32(1, WiFi.disconnect_calls.size());
  TEST_ASSERT_TRUE(WiFi.disconnect_calls[0].wifioff);
  TEST_ASSERT_FALSE(WiFi.disconnect_calls[0].eraseap);
  TEST_ASSERT_EQUAL_UINT32(0, WiFi.disconnect_calls[0].timeout_ms);

  arduino_test::set_millis(26000);
  vibesensor::runtime::service_wifi(state, status);

  TEST_ASSERT_FALSE(state.scan_in_progress);
  TEST_ASSERT_TRUE(state.has_target_bssid);
  TEST_ASSERT_EQUAL_INT32(6, state.target_channel);
  TEST_ASSERT_EQUAL_UINT32(1, status.wifi_reconnect_attempts);
}

void test_a_sensor_that_lost_the_hotspot_retries_at_least_every_10_s() {
  WifiState state{};
  vibesensor::runtime::load_wifi_credentials(state);
  RuntimeStatus status{};
  WiFi.setStatus(WL_DISCONNECTED);
  uint32_t attempts = 0;
  uint32_t last_attempt_ms = 0;
  uint32_t longest_gap_ms = 0;

  // Two minutes without the hotspot (the Pi rebooting), checked every millisecond.
  for (uint32_t now_ms = 1000; now_ms <= 121000; ++now_ms) {
    arduino_test::set_millis(now_ms);
    arduino_test::set_random_value(now_ms * 2654435761U);
    vibesensor::runtime::service_wifi(state, status);
    if (status.wifi_reconnect_attempts != attempts) {
      if (attempts > 0 && now_ms - last_attempt_ms > longest_gap_ms) {
        longest_gap_ms = now_ms - last_attempt_ms;
      }
      attempts = status.wifi_reconnect_attempts;
      last_attempt_ms = now_ms;
    }
  }

  TEST_ASSERT_TRUE(longest_gap_ms <= 10000);
  TEST_ASSERT_TRUE(longest_gap_ms >= 8000);  // still backed off, not hammering
  TEST_ASSERT_TRUE(attempts >= 12);
}

// The documented backoff (README.md): 4 s, 8 s, then the 10 s cap. At
// random 0 each wait sits at the low end of its +/-12.5 % jitter.
void test_reconnect_attempts_back_off_4_s_then_8_s_then_the_10_s_cap() {
  WifiState state{};
  vibesensor::runtime::load_wifi_credentials(state);
  RuntimeStatus status{};
  WiFi.setStatus(WL_DISCONNECTED);
  arduino_test::set_random_value(0);
  std::vector<uint32_t> attempt_ms;
  for (uint32_t now_ms = 1000; now_ms <= 40000 && attempt_ms.size() < 5; ++now_ms) {
    arduino_test::set_millis(now_ms);
    const uint32_t before = status.wifi_reconnect_attempts;
    vibesensor::runtime::service_wifi(state, status);
    if (status.wifi_reconnect_attempts != before) {
      attempt_ms.push_back(now_ms);
    }
  }

  TEST_ASSERT_EQUAL_UINT32(5, attempt_ms.size());
  TEST_ASSERT_EQUAL_UINT32(4000 - 500, attempt_ms[1] - attempt_ms[0]);
  TEST_ASSERT_EQUAL_UINT32(8000 - 1000, attempt_ms[2] - attempt_ms[1]);
  TEST_ASSERT_EQUAL_UINT32(10000 - 1250, attempt_ms[3] - attempt_ms[2]);
  TEST_ASSERT_EQUAL_UINT32(10000 - 1250, attempt_ms[4] - attempt_ms[3]);
}

// Every wait keeps to its step +/-12.5 % and never exceeds the cap, whatever
// the jitter and however many attempts failed.
void test_the_retry_delay_stays_within_its_jitter_and_the_cap() {
  const uint32_t base_ms = vibesensor::runtime::kWifiRetryIntervalMs;
  const uint32_t cap_ms = vibesensor::runtime::kWifiRetryIntervalMaxMs;
  for (uint32_t failures = 0; failures < 300; ++failures) {
    const uint32_t step_ms = failures == 0 ? base_ms : failures == 1 ? 2 * base_ms : cap_ms;
    for (uint32_t random_value = 0; random_value < 4000; random_value += 37) {
      const uint32_t delay_ms = vibesensor::runtime::retry_delay_ms(failures, random_value);
      TEST_ASSERT_TRUE(delay_ms >= step_ms - step_ms / 8 && delay_ms <= step_ms + step_ms / 8);
      TEST_ASSERT_TRUE(delay_ms <= cap_ms);
    }
  }
}

void test_a_scheduled_retry_is_kept_across_the_millis_wrap() {
  WifiState state{};
  vibesensor::runtime::load_wifi_credentials(state);
  RuntimeStatus status{};
  WiFi.setStatus(WL_DISCONNECTED);

  // Due just after the wrap: too early just before it.
  state.wifi_next_retry_ms = 5;
  arduino_test::set_millis(0xFFFFFFF0U);
  vibesensor::runtime::service_wifi(state, status);
  TEST_ASSERT_EQUAL_UINT32(0, status.wifi_reconnect_attempts);
  arduino_test::set_millis(4);
  vibesensor::runtime::service_wifi(state, status);
  TEST_ASSERT_EQUAL_UINT32(0, status.wifi_reconnect_attempts);

  // Due just before the wrap: overdue just after it.
  state.wifi_next_retry_ms = 0xFFFFFFF0U;
  vibesensor::runtime::service_wifi(state, status);
  TEST_ASSERT_EQUAL_UINT32(1, status.wifi_reconnect_attempts);
}

// The error codes tell a failed boot connect, a reconnect attempt and the
// transport's frame drops (11, 12) apart.
void test_wifi_errors_have_their_own_last_error_codes() {
  WifiState state{};
  RuntimeStatus status{};
  WiFi.setScanResults(target_scan_results());
  WiFi.queueBeginOutcome(-1);
  WiFi.queueBeginOutcome(-1);
  WiFi.queueBeginOutcome(-1);
  TEST_ASSERT_FALSE(vibesensor::runtime::connect_wifi(state, status));
  TEST_ASSERT_EQUAL_UINT8(15, status.last_error_code);

  WiFi.setStatus(WL_DISCONNECTED);
  WiFi.setAsyncScanResponse(-2);  // WIFI_SCAN_FAILED
  arduino_test::set_millis(50000);
  vibesensor::runtime::service_wifi(state, status);
  TEST_ASSERT_EQUAL_UINT32(1, status.wifi_reconnect_attempts);
  TEST_ASSERT_EQUAL_UINT8(16, status.last_error_code);

  state.wifi_next_retry_ms = 60000;
  state.last_wifi_scan_ms = 0;
  vibesensor::runtime::service_wifi(state, status);
  TEST_ASSERT_EQUAL_UINT8(13, status.last_error_code);
}

// A reconnect clears the backoff: after the next drop the sensor retries at
// once and then on the short first step, not the 10 s cap it had reached.
void test_a_reconnect_resets_the_retry_backoff() {
  WifiState state{};
  vibesensor::runtime::load_wifi_credentials(state);
  RuntimeStatus status{};
  WiFi.setStatus(WL_DISCONNECTED);
  arduino_test::set_random_value(0);
  for (uint32_t now_ms = 1000; now_ms <= 61000; now_ms += 100) {
    arduino_test::set_millis(now_ms);
    vibesensor::runtime::service_wifi(state, status);
  }
  TEST_ASSERT_TRUE(state.wifi_retry_failures >= 5);

  arduino_test::set_millis(62000);
  WiFi.setStatus(WL_CONNECTED);
  vibesensor::runtime::service_wifi(state, status);
  TEST_ASSERT_EQUAL_UINT32(0, state.wifi_retry_failures);
  TEST_ASSERT_EQUAL_UINT32(0, state.wifi_next_retry_ms);

  const uint32_t attempts_before = status.wifi_reconnect_attempts;
  arduino_test::set_millis(90000);
  WiFi.setStatus(WL_DISCONNECTED);
  vibesensor::runtime::service_wifi(state, status);
  TEST_ASSERT_EQUAL_UINT32(attempts_before + 1, status.wifi_reconnect_attempts);
  // First step after a reset: the 4 s base, minus the 12.5 % jitter at random 0.
  TEST_ASSERT_EQUAL_UINT32(90000 + 3500, state.wifi_next_retry_ms);
}

int main(int argc, char** argv) {
  UNITY_BEGIN();
  RUN_TEST(test_load_wifi_credentials_prefers_nvs_and_falls_back_to_build_defaults);
  RUN_TEST(test_connect_wifi_joins_the_hotspot_stored_in_nvs);
  RUN_TEST(test_connect_wifi_retries_until_connected_and_uses_scanned_bssid);
  RUN_TEST(test_service_wifi_starts_async_scan_and_schedules_backoff_retry);
  RUN_TEST(test_a_sensor_that_lost_the_hotspot_retries_at_least_every_10_s);
  RUN_TEST(test_a_reconnect_resets_the_retry_backoff);
  RUN_TEST(test_reconnect_attempts_back_off_4_s_then_8_s_then_the_10_s_cap);
  RUN_TEST(test_the_retry_delay_stays_within_its_jitter_and_the_cap);
  RUN_TEST(test_a_scheduled_retry_is_kept_across_the_millis_wrap);
  RUN_TEST(test_wifi_errors_have_their_own_last_error_codes);
  return UNITY_END();
}
