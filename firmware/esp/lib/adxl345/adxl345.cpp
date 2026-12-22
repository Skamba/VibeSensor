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
      rate_code_(rate_code) {}

bool ADXL345::begin() {
  // The sensor is configured in standby. FIFO stream mode keeps the newest 32
  // samples; the sampling task polls and drains it, so no watermark or
  // interrupt is used.
  return recover_bus() == FailureKind::kNone &&
         write_register(REG_POWER_CTL, VALUE_POWER_CTL_STANDBY) &&
         write_register(REG_DATA_FORMAT, VALUE_DATA_FORMAT_FULL_RES_16G) &&
         write_register(REG_BW_RATE, rate_code_) &&
         write_register(REG_FIFO_CTL, VALUE_FIFO_STREAM_MODE) &&
         write_register(REG_POWER_CTL, VALUE_POWER_CTL_MEASURE);
}

ADXL345::FailureKind ADXL345::recover_bus() {
  // In the Arduino-ESP32 core, begin() on a bus that is already started only
  // logs "Bus already started" and keeps the old driver (Wire.cpp:299-303 in
  // 3.3.12), so a restart has to end() it first; end() on a bus that was never
  // started does nothing (Wire.cpp:325-352).
  wire_.end();
  wire_.begin(sda_pin_, scl_pin_);
  wire_.setClock(kI2cClockHz);

  uint8_t devid = 0;
  if (!read_registers(REG_DEVID, &devid, 1)) {
    return FailureKind::kDeviceIdRead;
  }
  return devid == VALUE_DEVID ? FailureKind::kNone : FailureKind::kDeviceIdMismatch;
}

ADXL345::FailureKind ADXL345::read_fifo_entries(size_t* entries) {
  *entries = 0;
  uint8_t fifo_status = 0;
  if (!read_registers(REG_FIFO_STATUS, &fifo_status, 1)) {
    return FailureKind::kFifoStatusRead;
  }
  *entries = static_cast<size_t>(fifo_status & MASK_FIFO_ENTRIES);
  return FailureKind::kNone;
}

ADXL345::FailureKind ADXL345::read_fifo_samples(int16_t* xyz_interleaved,
                                                size_t count,
                                                size_t* samples_read) {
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
    if (!read_registers(REG_DATAX0, raw, sizeof(raw))) {
      *samples_read = i;
      return FailureKind::kFifoDataRead;
    }
    int16_t* xyz = xyz_interleaved + i * 3;
    xyz[0] = static_cast<int16_t>(raw[0] | (raw[1] << 8));
    xyz[1] = static_cast<int16_t>(raw[2] | (raw[3] << 8));
    xyz[2] = static_cast<int16_t>(raw[4] | (raw[5] << 8));
    delayMicroseconds(kFifoPopDelayUs);
  }
  *samples_read = count;
  return FailureKind::kNone;
}

bool ADXL345::read_registers(uint8_t reg, uint8_t* out, size_t len) {
  wire_.beginTransmission(i2c_addr_);
  wire_.write(reg);
  if (wire_.endTransmission(false) != 0 || wire_.requestFrom(i2c_addr_, len, true) != len) {
    return false;
  }
  for (size_t i = 0; i < len; ++i) {
    out[i] = static_cast<uint8_t>(wire_.read());
  }
  return true;
}

bool ADXL345::write_register(uint8_t reg, uint8_t value) {
  wire_.beginTransmission(i2c_addr_);
  wire_.write(reg);
  wire_.write(value);
  return wire_.endTransmission(true) == 0;
}
