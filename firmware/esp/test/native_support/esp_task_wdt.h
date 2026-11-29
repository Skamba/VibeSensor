#pragma once

#include <cstdint>

#include "esp_err.h"

namespace esp_task_wdt_test {

// What esp_task_wdt_add() returns, and the calls the code under test made.
inline esp_err_t& add_result() {
  static esp_err_t value = ESP_OK;
  return value;
}

inline uint32_t& add_calls() {
  static uint32_t value = 0;
  return value;
}

inline uint32_t& reset_calls() {
  static uint32_t value = 0;
  return value;
}

inline void reset() {
  add_result() = ESP_OK;
  add_calls() = 0;
  reset_calls() = 0;
}

}  // namespace esp_task_wdt_test

inline esp_err_t esp_task_wdt_add(void*) {
  esp_task_wdt_test::add_calls()++;
  return esp_task_wdt_test::add_result();
}

inline esp_err_t esp_task_wdt_reset() {
  esp_task_wdt_test::reset_calls()++;
  return ESP_OK;
}
