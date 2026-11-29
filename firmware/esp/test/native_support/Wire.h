#pragma once

#include <cstddef>
#include <cstdint>
#include <deque>
#include <vector>

// Host-side I2C bus with one register-addressed device on it, enough to run
// the real ADXL345 driver: writes land in a register map and a write log, a
// read starts at the register the last write addressed, and a 6-byte read of
// the data registers pops one scripted FIFO entry.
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

  // --- the device and bus a test scripts ---
  uint8_t device_addr = 0;
  uint8_t registers[0x40] = {};
  std::deque<std::vector<uint8_t>> fifo_entries;
  // The transaction (0-based, counted from reset) that the device does not
  // acknowledge, or -1. Register writes and read-address phases both count.
  int nack_transaction = -1;
  // The read (0-based) that returns one byte too few, or -1.
  int short_read = -1;

  // --- what the driver did ---
  int sda_pin = -1;
  int scl_pin = -1;
  unsigned long clock_hz = 0;
  int begin_calls = 0;
  std::vector<RegisterWrite> register_writes;
  std::vector<Read> reads;

  void begin(int sda = 0, int scl = 0) {
    sda_pin = sda;
    scl_pin = scl;
    begin_calls++;
  }
  void setClock(unsigned long hz) { clock_hz = hz; }

  void beginTransmission(uint8_t addr) {
    tx_addr_ = addr;
    tx_.clear();
  }
  size_t write(uint8_t value) {
    tx_.push_back(value);
    return 1;
  }
  // 0 on success, 2 for an address NACK (as the Arduino core reports it).
  uint8_t endTransmission(bool = true) {
    const int transaction = transactions_++;
    if (tx_addr_ != device_addr || transaction == nack_transaction || tx_.empty()) {
      return 2;
    }
    pointer_ = tx_[0];
    if (tx_.size() == 2) {
      register_writes.push_back({tx_[0], tx_[1]});
      registers[tx_[0] % sizeof(registers)] = tx_[1];
    }
    return 0;
  }
  size_t requestFrom(uint8_t addr, size_t len, bool = true) {
    rx_.clear();
    if (addr != device_addr) {
      return 0;
    }
    const int read_index = static_cast<int>(reads.size());
    reads.push_back({pointer_, len});
    if (pointer_ == kDataRegister && len == kFifoEntryBytes && !fifo_entries.empty()) {
      rx_.assign(fifo_entries.front().begin(), fifo_entries.front().end());
      fifo_entries.pop_front();
    } else {
      for (size_t i = 0; i < len; ++i) {
        rx_.push_back(registers[(pointer_ + i) % sizeof(registers)]);
      }
    }
    if (read_index == short_read && !rx_.empty()) {
      rx_.pop_back();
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
  uint8_t tx_addr_ = 0;
  std::vector<uint8_t> tx_;
  std::deque<uint8_t> rx_;
  uint8_t pointer_ = 0;
  int transactions_ = 0;
};

static TwoWire Wire;
