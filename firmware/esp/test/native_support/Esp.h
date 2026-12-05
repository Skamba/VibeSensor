#pragma once

#include <cstdint>
#include <cstring>

// Mirrors Arduino-ESP32 3.3.12 cores/esp32/Esp.cpp:
//
//   uint64_t EspClass::getEfuseMac(void) {
//     uint64_t _chipmacid = 0LL;
//     esp_efuse_mac_get_default((uint8_t *)(&_chipmacid));
//     return _chipmacid;
//   }
//
// The six MAC bytes are copied in memory order into the uint64_t, so on the
// little-endian ESP32 cores (and the little-endian test host) mac[0] is the
// least significant byte: MAC 11:22:33:44:55:66 reads as 0x665544332211.
class ESPClass {
 public:
  // The factory MAC in transmission order, as esp_efuse_mac_get_default writes it.
  void setEfuseMac(const uint8_t mac[6]) { memcpy(efuse_mac_, mac, sizeof(efuse_mac_)); }

  uint64_t getEfuseMac() const {
    uint64_t chip_mac_id = 0;
    memcpy(&chip_mac_id, efuse_mac_, sizeof(efuse_mac_));
    return chip_mac_id;
  }

 private:
  uint8_t efuse_mac_[6] = {0xD0, 0x5A, 0x00, 0x00, 0x00, 0x01};
};

static ESPClass ESP;
