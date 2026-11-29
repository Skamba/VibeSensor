#pragma once

#include "freertos/FreeRTOS.h"

using TaskHandle_t = void*;

inline BaseType_t xTaskCreatePinnedToCore(void (*)(void*),
                                          const char*,
                                          uint32_t,
                                          void*,
                                          UBaseType_t,
                                          TaskHandle_t* out_handle,
                                          BaseType_t) {
  if (out_handle != nullptr) {
    *out_handle = reinterpret_cast<void*>(0x1);
  }
  return pdPASS;
}

inline void vTaskDelete(TaskHandle_t) {}

inline UBaseType_t uxTaskPriorityGet(void*) { return 1; }

namespace freertos_test {

// What the next ulTaskNotifyTake() returns: the notification count, or 0 when
// the wait timed out.
inline uint32_t& notify_take_result() {
  static uint32_t value = 0;
  return value;
}

// The timeout the last ulTaskNotifyTake() was called with.
inline uint32_t& last_notify_wait_ticks() {
  static uint32_t value = 0;
  return value;
}

}  // namespace freertos_test

inline uint32_t ulTaskNotifyTake(BaseType_t, uint32_t wait_ticks) {
  freertos_test::last_notify_wait_ticks() = wait_ticks;
  return freertos_test::notify_take_result();
}

inline BaseType_t xTaskNotifyGive(TaskHandle_t) { return pdPASS; }

inline BaseType_t xPortGetCoreID() { return 0; }
