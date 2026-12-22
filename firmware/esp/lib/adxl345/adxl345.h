#pragma once

#include <Arduino.h>
#include <Wire.h>

// BW_RATE code of a supported output data rate (25 Hz x 2^n up to 3200 Hz), or 0.
constexpr uint8_t adxl345_rate_code(uint32_t rate_hz) {
  return rate_hz == 25     ? 0x08
         : rate_hz == 50   ? 0x09
         : rate_hz == 100  ? 0x0A
         : rate_hz == 200  ? 0x0B
         : rate_hz == 400  ? 0x0C
         : rate_hz == 800  ? 0x0D
         : rate_hz == 1600 ? 0x0E
         : rate_hz == 3200 ? 0x0F
                           : 0;
}

class ADXL345 {
 public:
  enum class FailureKind : uint8_t {
    kNone,
    kFifoStatusRead,
    kFifoDataRead,
    kDeviceIdRead,
    kDeviceIdMismatch,
  };

  // The FIFO holds 32 samples; one more waits in the output registers.
  static constexpr size_t kMaxFifoEntries = 33;

  // rate_code is the BW_RATE output data rate, see adxl345_rate_code().
  ADXL345(TwoWire& wire, uint8_t i2c_addr, int sda_pin, int scl_pin, uint8_t rate_code);

  // Restarts the I2C bus and configures the sensor; call it before any read.
  bool begin();

  // Restarts the I2C bus and checks that the sensor answers, without
  // configuring it again: kNone, kDeviceIdRead or kDeviceIdMismatch.
  FailureKind recover_bus();

  // Reads how many samples the FIFO holds (FIFO_STATUS entries, 0..33).
  FailureKind read_fifo_entries(size_t* entries);

  // Pops `count` FIFO entries into XYZ triples. `samples_read` is less than
  // `count` only on a failure.
  FailureKind read_fifo_samples(int16_t* xyz_interleaved, size_t count, size_t* samples_read);

 private:
  TwoWire& wire_;
  uint8_t i2c_addr_;
  int sda_pin_;
  int scl_pin_;
  uint8_t rate_code_;

  bool read_registers(uint8_t reg, uint8_t* out, size_t len);
  bool write_register(uint8_t reg, uint8_t value);
};
