#include "adxl345.h"

namespace {
constexpr uint8_t REG_DEVID = 0x00;
constexpr uint8_t REG_BW_RATE = 0x2C;
constexpr uint8_t REG_POWER_CTL = 0x2D;
constexpr uint8_t REG_DATA_FORMAT = 0x31;
constexpr uint8_t REG_DATAX0 = 0x32;
constexpr uint8_t REG_FIFO_CTL = 0x38;
constexpr uint8_t REG_FIFO_STATUS = 0x39;

constexpr uint8_t VALUE_DEVID = 0xE5;
constexpr uint8_t VALUE_POWER_CTL_STANDBY = 0x00;
constexpr uint8_t VALUE_POWER_CTL_MEASURE = 0x08;
constexpr uint8_t VALUE_DATA_FORMAT_FULL_RES_16G = 0x0B;
constexpr uint8_t VALUE_FIFO_STREAM_MODE = 0x80;
constexpr uint8_t MASK_FIFO_ENTRIES = 0x3F;
constexpr uint32_t kI2cClockHz = 400000;
constexpr unsigned int kFifoPopDelayUs = 5;

void set_failure(ADXL345::FailureKind* out, ADXL345::FailureKind failure) {
  if (out != nullptr) {
    *out = failure;
  }
}

// (Re)starts the I2C driver. In the Arduino-ESP32 core, begin() on a bus that
// is already started only logs "Bus already started" and keeps the old driver
// (Wire.cpp:299-303 in 3.3.12), so a restart has to end() it first; end() on a
// bus that was never started does nothing (Wire.cpp:325-352).
void configure_bus(TwoWire& wire, int sda_pin, int scl_pin) {
  wire.end();
  wire.begin(sda_pin, scl_pin);
  wire.setClock(kI2cClockHz);
}
}  // namespace

ADXL345::ADXL345(TwoWire& wire,
                 uint8_t i2c_addr,
                 int sda_pin,
                 int scl_pin,
                 uint8_t rate_code)
    : wire_(wire),
      i2c_addr_(i2c_addr),
      sda_pin_(sda_pin),
      scl_pin_(scl_pin),
      rate_code_(rate_code),
      available_(false) {}

bool ADXL345::begin(FailureKind* failure_kind) {
  set_failure(failure_kind, FailureKind::kNone);
  configure_bus(wire_, sda_pin_, scl_pin_);

  uint8_t devid = 0;
  if (!read_reg(REG_DEVID, &devid)) {
    set_failure(failure_kind, FailureKind::kDeviceIdRead);
    available_ = false;
    return false;
  }
  if (devid != VALUE_DEVID) {
    set_failure(failure_kind, FailureKind::kDeviceIdMismatch);
    available_ = false;
    return false;
  }

  // Standby while configuring.
  if (!write_reg(REG_POWER_CTL, VALUE_POWER_CTL_STANDBY)) {
    set_failure(failure_kind, FailureKind::kConfigWrite);
    available_ = false;
    return false;
  }
  // Full resolution + +/-16g.
  if (!write_reg(REG_DATA_FORMAT, VALUE_DATA_FORMAT_FULL_RES_16G)) {
    set_failure(failure_kind, FailureKind::kConfigWrite);
    available_ = false;
    return false;
  }
  // Output data rate: the sample rate the firmware declares.
  if (!write_reg(REG_BW_RATE, rate_code_)) {
    set_failure(failure_kind, FailureKind::kConfigWrite);
    available_ = false;
    return false;
  }
  // FIFO stream mode: the FIFO keeps the newest 32 samples; the sampling task
  // polls and drains it, so no watermark or interrupt is used.
  if (!write_reg(REG_FIFO_CTL, VALUE_FIFO_STREAM_MODE)) {
    set_failure(failure_kind, FailureKind::kConfigWrite);
    available_ = false;
    return false;
  }
  // Measurement mode.
  if (!write_reg(REG_POWER_CTL, VALUE_POWER_CTL_MEASURE)) {
    set_failure(failure_kind, FailureKind::kConfigWrite);
    available_ = false;
    return false;
  }

  available_ = true;
  return true;
}

bool ADXL345::recover_bus(FailureKind* failure_kind) {
  set_failure(failure_kind, FailureKind::kNone);
  configure_bus(wire_, sda_pin_, scl_pin_);

  uint8_t devid = 0;
  if (!read_reg(REG_DEVID, &devid)) {
    set_failure(failure_kind, FailureKind::kDeviceIdRead);
    return false;
  }
  if (devid != VALUE_DEVID) {
    set_failure(failure_kind, FailureKind::kDeviceIdMismatch);
    return false;
  }

  available_ = true;
  return true;
}

bool ADXL345::available() const {
  return available_;
}

bool ADXL345::read_fifo_entries(size_t* entries, FailureKind* failure_kind) {
  set_failure(failure_kind, FailureKind::kNone);
  *entries = 0;
  if (!available_) {
    return false;
  }
  uint8_t fifo_status = 0;
  if (!read_reg(REG_FIFO_STATUS, &fifo_status)) {
    set_failure(failure_kind, FailureKind::kFifoStatusRead);
    return false;
  }
  *entries = static_cast<size_t>(fifo_status & MASK_FIFO_ENTRIES);
  return true;
}

size_t ADXL345::read_fifo_samples(int16_t* xyz_interleaved,
                                  size_t count,
                                  FailureKind* failure_kind) {
  set_failure(failure_kind, FailureKind::kNone);
  if (!available_ || count == 0 || xyz_interleaved == nullptr) {
    return 0;
  }

  // Read each FIFO entry individually (6 bytes per entry).
  // The ADXL345 FIFO pops one entry per complete 6-byte read of
  // registers 0x32-0x37.  A single I2C transaction requesting more
  // than 6 bytes reads past the data registers into FIFO_CTL/STATUS
  // and the rest of the register map — corrupting every sample after
  // the first.
  //
  // The datasheet requires >= 5 µs between the end of one data-register
  // read (transition past 0x37) and the start of the next FIFO read or
  // FIFO_STATUS read, so the FIFO entry is fully popped.
  uint8_t raw[6];
  for (size_t i = 0; i < count; ++i) {
    if (i > 0) {
      delayMicroseconds(kFifoPopDelayUs);
    }
    if (!read_multi(REG_DATAX0, raw, 6)) {
      set_failure(failure_kind, FailureKind::kFifoDataRead);
      return i;
    }
    const size_t out = i * 3;
    xyz_interleaved[out + 0] = static_cast<int16_t>(raw[0] | (raw[1] << 8));
    xyz_interleaved[out + 1] = static_cast<int16_t>(raw[2] | (raw[3] << 8));
    xyz_interleaved[out + 2] = static_cast<int16_t>(raw[4] | (raw[5] << 8));
  }
  delayMicroseconds(kFifoPopDelayUs);
  return count;
}

bool ADXL345::read_reg(uint8_t reg, uint8_t* out_value) {
  wire_.beginTransmission(i2c_addr_);
  wire_.write(reg);
  if (wire_.endTransmission(false) != 0) {
    return false;
  }
  if (wire_.requestFrom(i2c_addr_, static_cast<size_t>(1), true) != 1) {
    return false;
  }
  if (out_value != nullptr) {
    *out_value = static_cast<uint8_t>(wire_.read());
  } else {
    (void)wire_.read();
  }
  return true;
}

bool ADXL345::write_reg(uint8_t reg, uint8_t value) {
  wire_.beginTransmission(i2c_addr_);
  wire_.write(reg);
  wire_.write(value);
  return wire_.endTransmission(true) == 0;
}

bool ADXL345::read_multi(uint8_t reg, uint8_t* out, size_t len) {
  wire_.beginTransmission(i2c_addr_);
  wire_.write(reg);
  if (wire_.endTransmission(false) != 0) {
    memset(out, 0, len);
    return false;
  }
  size_t got = wire_.requestFrom(i2c_addr_, len, true);
  for (size_t i = 0; i < len; ++i) {
    if (i < got) {
      out[i] = wire_.read();
    } else {
      out[i] = 0;
    }
  }
  return got == len;
}
