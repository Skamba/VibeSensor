#pragma once

#include <cstddef>
#include <cstdint>
#include <deque>
#include <vector>

// Host-side I2C bus with one register-addressed device on it, enough to run
// the real ADXL345 driver: writes land in a register map and a write log, a
// read starts at the register the last write addressed, and a 6-byte read of
// the data registers pops one scripted FIFO entry.
//
// The bus follows the Arduino-ESP32 3.3.12 TwoWire (cores/esp32/Wire.cpp) on
// the IDF 5.x i2c_master driver (cores/esp32/esp32-hal-i2c-ng.c):
// - begin() on a bus that is already started does nothing (Wire.cpp:299-303,
//   "Bus already started in Master Mode."): pins and clock stay as they were.
//   Only end() then begin() restarts the driver (Wire.cpp:325-352 deinits it).
// - A fresh driver runs at 100 kHz until setClock() (i2c-ng.c:98-99).
// - endTransmission(false) sends nothing: it only marks the transaction as a
//   repeated start and returns 0 (Wire.cpp:457-469). The write and the read go
//   out together in requestFrom() (Wire.cpp:517-533), so a NACK of the
//   register-address phase shows up there, as 0 bytes read.
// - A read is all or nothing: the driver reports the requested length on
//   success and 0 on any error (i2c-ng.c:345, 382; Wire.cpp:547).
// - A bus that is not started (never begun, or ended) has no buffers:
//   write() takes nothing, endTransmission() returns 4 and requestFrom()
//   returns 0 (Wire.cpp:452-455, 502-510, 555-558).
class TwoWire {
 public:
  struct RegisterWrite {
    uint8_t reg;
    uint8_t value;
  };
  struct Read {
    uint8_t reg;
    size_t len;
  };

  static constexpr uint8_t kDataRegister = 0x32;
  static constexpr size_t kFifoEntryBytes = 6;
  static constexpr unsigned long kDefaultClockHz = 100000;

  // --- the device and bus a test scripts ---
  uint8_t device_addr = 0;
  uint8_t registers[0x40] = {};
  std::deque<std::vector<uint8_t>> fifo_entries;
  // The transaction (0-based, counted from reset) that the device does not
  // acknowledge, or -1. Register writes and read-address phases both count;
  // a NACKed read-address phase fails its requestFrom().
  int nack_transaction = -1;
  // The read (0-based) that fails on the bus and returns no bytes, or -1.
  int failed_read = -1;

  // --- what the driver did ---
  int sda_pin = -1;
  int scl_pin = -1;
  unsigned long clock_hz = 0;
  int begin_calls = 0;
  // begin() calls that (re)started the driver; a begin() on a started bus does not.
  int bus_inits = 0;
  int end_calls = 0;
  std::vector<RegisterWrite> register_writes;
  std::vector<Read> reads;

  bool started() const { return started_; }

  bool begin(int sda = -1, int scl = -1, uint32_t = 0) {
    begin_calls++;
    if (started_) {
      return true;
    }
    started_ = true;
    bus_inits++;
    sda_pin = sda;
    scl_pin = scl;
    clock_hz = kDefaultClockHz;
    return true;
  }
  bool end() {
    end_calls++;
    started_ = false;
    non_stop_ = false;
    return true;
  }
  bool setClock(uint32_t hz) {
    if (!started_) {
      return false;
    }
    clock_hz = hz;
    return true;
  }

  void beginTransmission(uint8_t addr) {
    non_stop_ = false;
    tx_addr_ = addr;
    tx_.clear();
  }
  size_t write(uint8_t value) {
    if (!started_) {
      return 0;
    }
    tx_.push_back(value);
    return 1;
  }
  // 0 on success, 2 for a NACK, 4 when the bus is not started.
  uint8_t endTransmission(bool send_stop = true) {
    if (!started_) {
      return 4;
    }
    const int transaction = transactions_++;
    const bool acked = tx_addr_ == device_addr && transaction != nack_transaction;
    if (!send_stop) {
      non_stop_ = true;
      pending_acked_ = acked;
      return 0;
    }
    if (!acked) {
      return 2;
    }
    apply_write();
    return 0;
  }
  size_t requestFrom(uint8_t addr, size_t len, bool = true) {
    rx_.clear();
    if (!started_) {
      return 0;
    }
    if (non_stop_) {
      non_stop_ = false;
      if (addr != tx_addr_ || !pending_acked_) {
        return 0;
      }
      apply_write();
    } else if (addr != device_addr) {
      return 0;
    }
    const int read_index = static_cast<int>(reads.size());
    reads.push_back({pointer_, len});
    if (read_index == failed_read) {
      return 0;
    }
    if (pointer_ == kDataRegister && len == kFifoEntryBytes && !fifo_entries.empty()) {
      rx_.assign(fifo_entries.front().begin(), fifo_entries.front().end());
      fifo_entries.pop_front();
    } else {
      for (size_t i = 0; i < len; ++i) {
        rx_.push_back(registers[(pointer_ + i) % sizeof(registers)]);
      }
    }
    return rx_.size();
  }
  int read() {
    if (rx_.empty()) {
      return -1;
    }
    const uint8_t value = rx_.front();
    rx_.pop_front();
    return value;
  }

 private:
  void apply_write() {
    if (tx_.empty()) {
      return;
    }
    pointer_ = tx_[0];
    if (tx_.size() == 2) {
      register_writes.push_back({tx_[0], tx_[1]});
      registers[tx_[0] % sizeof(registers)] = tx_[1];
    }
  }

  bool started_ = false;
  bool non_stop_ = false;
  bool pending_acked_ = false;
  uint8_t tx_addr_ = 0;
  std::vector<uint8_t> tx_;
  std::deque<uint8_t> rx_;
  uint8_t pointer_ = 0;
  int transactions_ = 0;
};

static TwoWire Wire;
