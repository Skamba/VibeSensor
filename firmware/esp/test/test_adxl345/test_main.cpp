#include <unity.h>

#include <vector>

// The real driver, run against the fake I2C bus in native_support/Wire.h.
#include "../../lib/adxl345/adxl345.cpp"

namespace {

constexpr uint8_t kAddr = 0x53;
constexpr int kSdaPin = 26;
constexpr int kSclPin = 32;
constexpr uint8_t kRegDevId = 0x00;
constexpr uint8_t kRegBwRate = 0x2C;
constexpr uint8_t kRegPowerCtl = 0x2D;
constexpr uint8_t kRegDataFormat = 0x31;
constexpr uint8_t kRegDataX0 = 0x32;
constexpr uint8_t kRegFifoCtl = 0x38;
constexpr uint8_t kRegFifoStatus = 0x39;
constexpr uint8_t kDevId = 0xE5;

using FailureKind = ADXL345::FailureKind;

// A bus with a healthy ADXL345 at kAddr.
TwoWire make_bus() {
  TwoWire bus;
  bus.device_addr = kAddr;
  bus.registers[kRegDevId] = kDevId;
  return bus;
}

ADXL345 make_driver(TwoWire& bus) {
  return ADXL345(bus, kAddr, kSdaPin, kSclPin, adxl345_rate_code(800));
}

void expect_write(const TwoWire& bus, size_t index, uint8_t reg, uint8_t value) {
  TEST_ASSERT_TRUE(index < bus.register_writes.size());
  TEST_ASSERT_EQUAL_HEX8(reg, bus.register_writes[index].reg);
  TEST_ASSERT_EQUAL_HEX8(value, bus.register_writes[index].value);
}

void expect_failure(FailureKind expected, FailureKind actual) {
  TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(expected), static_cast<uint8_t>(actual));
}

}  // namespace

void setUp() { arduino_test::reset_time(); }

void test_rate_codes_cover_the_sensor_output_data_rates() {
  TEST_ASSERT_EQUAL_HEX8(0x08, adxl345_rate_code(25));
  TEST_ASSERT_EQUAL_HEX8(0x0C, adxl345_rate_code(400));
  TEST_ASSERT_EQUAL_HEX8(0x0D, adxl345_rate_code(800));
  TEST_ASSERT_EQUAL_HEX8(0x0F, adxl345_rate_code(3200));
  // Not an ADXL345 output data rate.
  TEST_ASSERT_EQUAL_HEX8(0x00, adxl345_rate_code(1000));
}

void test_begin_configures_the_bus_and_the_sensor_in_order() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  FailureKind failure = FailureKind::kConfigWrite;

  TEST_ASSERT_FALSE(adxl.available());
  TEST_ASSERT_TRUE(adxl.begin(&failure));

  expect_failure(FailureKind::kNone, failure);
  TEST_ASSERT_TRUE(adxl.available());
  TEST_ASSERT_EQUAL_INT(kSdaPin, bus.sda_pin);
  TEST_ASSERT_EQUAL_INT(kSclPin, bus.scl_pin);
  TEST_ASSERT_EQUAL_UINT32(400000, bus.clock_hz);
  // The identity check comes first: one single-byte read of DEVID.
  TEST_ASSERT_EQUAL_UINT32(1, bus.reads.size());
  TEST_ASSERT_EQUAL_HEX8(kRegDevId, bus.reads[0].reg);
  TEST_ASSERT_EQUAL_UINT32(1, bus.reads[0].len);
  // Standby, full resolution +/-16 g, 800 Hz, FIFO stream mode, then measure.
  TEST_ASSERT_EQUAL_UINT32(5, bus.register_writes.size());
  expect_write(bus, 0, kRegPowerCtl, 0x00);
  expect_write(bus, 1, kRegDataFormat, 0x0B);
  expect_write(bus, 2, kRegBwRate, 0x0D);
  expect_write(bus, 3, kRegFifoCtl, 0x80);
  expect_write(bus, 4, kRegPowerCtl, 0x08);
}

void test_begin_rejects_a_device_that_is_not_an_adxl345() {
  TwoWire bus = make_bus();
  bus.registers[kRegDevId] = 0xE6;
  ADXL345 adxl = make_driver(bus);
  FailureKind failure = FailureKind::kNone;

  TEST_ASSERT_FALSE(adxl.begin(&failure));

  expect_failure(FailureKind::kDeviceIdMismatch, failure);
  TEST_ASSERT_FALSE(adxl.available());
  TEST_ASSERT_EQUAL_UINT32(0, bus.register_writes.size());
}

void test_begin_reports_a_silent_bus_as_a_device_id_read_failure() {
  TwoWire bus = make_bus();
  bus.device_addr = 0x1D;  // nothing answers at 0x53
  ADXL345 adxl = make_driver(bus);
  FailureKind failure = FailureKind::kNone;

  TEST_ASSERT_FALSE(adxl.begin(&failure));

  expect_failure(FailureKind::kDeviceIdRead, failure);
  TEST_ASSERT_FALSE(adxl.available());
}

void test_begin_stops_at_the_first_config_write_the_sensor_does_not_acknowledge() {
  TwoWire bus = make_bus();
  // Transaction 0 addresses DEVID, 1 writes POWER_CTL, 2 writes DATA_FORMAT.
  bus.nack_transaction = 2;
  ADXL345 adxl = make_driver(bus);
  FailureKind failure = FailureKind::kNone;

  TEST_ASSERT_FALSE(adxl.begin(&failure));

  expect_failure(FailureKind::kConfigWrite, failure);
  TEST_ASSERT_FALSE(adxl.available());
  TEST_ASSERT_EQUAL_UINT32(1, bus.register_writes.size());
  expect_write(bus, 0, kRegPowerCtl, 0x00);
}

void test_fifo_entries_are_the_low_six_bits_of_fifo_status() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  TEST_ASSERT_TRUE(adxl.begin());
  // Bit 7 is FIFO_TRIG; the entry count is bits 0..5 (33 = FIFO plus output register).
  bus.registers[kRegFifoStatus] = 0x80 | 33;
  size_t entries = 0;
  FailureKind failure = FailureKind::kFifoStatusRead;

  TEST_ASSERT_TRUE(adxl.read_fifo_entries(&entries, &failure));

  expect_failure(FailureKind::kNone, failure);
  TEST_ASSERT_EQUAL_UINT32(33, entries);
  TEST_ASSERT_EQUAL_HEX8(kRegFifoStatus, bus.reads.back().reg);
  TEST_ASSERT_EQUAL_UINT32(1, bus.reads.back().len);
}

void test_fifo_entries_read_fails_before_begin_and_on_a_bus_error() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  size_t entries = 7;
  FailureKind failure = FailureKind::kNone;

  // Not initialised: no bus traffic, and not reported as a bus failure.
  TEST_ASSERT_FALSE(adxl.read_fifo_entries(&entries, &failure));
  expect_failure(FailureKind::kNone, failure);
  TEST_ASSERT_EQUAL_UINT32(0, entries);
  TEST_ASSERT_EQUAL_UINT32(0, bus.reads.size());

  TEST_ASSERT_TRUE(adxl.begin());
  bus.registers[kRegFifoStatus] = 5;
  bus.nack_transaction = 6;  // begin() used transactions 0..5
  entries = 7;
  TEST_ASSERT_FALSE(adxl.read_fifo_entries(&entries, &failure));
  expect_failure(FailureKind::kFifoStatusRead, failure);
  TEST_ASSERT_EQUAL_UINT32(0, entries);
}

void test_fifo_samples_are_decoded_as_little_endian_signed_xyz() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  TEST_ASSERT_TRUE(adxl.begin());
  // DATAX0, DATAX1, DATAY0, DATAY1, DATAZ0, DATAZ1: low byte first.
  bus.fifo_entries.push_back({0x34, 0x12, 0xFF, 0xFF, 0x00, 0x80});
  bus.fifo_entries.push_back({0x00, 0x01, 0x9C, 0xFF, 0xFF, 0x7F});
  int16_t xyz[6] = {};
  FailureKind failure = FailureKind::kFifoDataRead;
  const size_t reads_before = bus.reads.size();

  const size_t count = adxl.read_fifo_samples(xyz, 2, &failure);

  TEST_ASSERT_EQUAL_UINT32(2, count);
  expect_failure(FailureKind::kNone, failure);
  const int16_t expected[6] = {0x1234, -1, -32768, 256, -100, 32767};
  TEST_ASSERT_EQUAL_INT16_ARRAY(expected, xyz, 6);
  // One 6-byte read of DATAX0..DATAZ1 per entry: a longer read would run past
  // the data registers and corrupt every sample after the first.
  TEST_ASSERT_EQUAL_UINT32(reads_before + 2, bus.reads.size());
  for (size_t i = reads_before; i < bus.reads.size(); ++i) {
    TEST_ASSERT_EQUAL_HEX8(kRegDataX0, bus.reads[i].reg);
    TEST_ASSERT_EQUAL_UINT32(6, bus.reads[i].len);
  }
  TEST_ASSERT_EQUAL_UINT32(0, bus.fifo_entries.size());
  // The FIFO needs 5 us to pop an entry: after each read, the last included.
  const std::vector<unsigned int>& delays = arduino_test::micro_delays();
  TEST_ASSERT_EQUAL_UINT32(2, delays.size());
  TEST_ASSERT_TRUE(delays[0] >= 5);
  TEST_ASSERT_TRUE(delays[1] >= 5);
}

void test_fifo_drain_returns_the_samples_read_before_a_bus_error() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  TEST_ASSERT_TRUE(adxl.begin());
  bus.fifo_entries.push_back({1, 0, 2, 0, 3, 0});
  bus.fifo_entries.push_back({4, 0, 5, 0, 6, 0});
  bus.fifo_entries.push_back({7, 0, 8, 0, 9, 0});
  // begin() made read 0 (DEVID); the drain makes reads 1, 2, 3. Read 2 fails on the bus.
  bus.failed_read = 2;
  int16_t xyz[9] = {};
  FailureKind failure = FailureKind::kNone;

  const size_t count = adxl.read_fifo_samples(xyz, 3, &failure);

  TEST_ASSERT_EQUAL_UINT32(1, count);
  expect_failure(FailureKind::kFifoDataRead, failure);
  const int16_t first[3] = {1, 2, 3};
  TEST_ASSERT_EQUAL_INT16_ARRAY(first, xyz, 3);
  // The third entry was never requested.
  TEST_ASSERT_EQUAL_UINT32(3, bus.reads.size());
}

void test_fifo_drain_does_nothing_before_begin_or_without_a_buffer() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  bus.fifo_entries.push_back({1, 0, 2, 0, 3, 0});
  int16_t xyz[3] = {};

  TEST_ASSERT_EQUAL_UINT32(0, adxl.read_fifo_samples(xyz, 1));
  TEST_ASSERT_TRUE(adxl.begin());
  TEST_ASSERT_EQUAL_UINT32(0, adxl.read_fifo_samples(nullptr, 1));
  TEST_ASSERT_EQUAL_UINT32(0, adxl.read_fifo_samples(xyz, 0));

  TEST_ASSERT_EQUAL_UINT32(1, bus.fifo_entries.size());
}

void test_bus_recovery_restarts_the_bus_and_rechecks_the_identity() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  TEST_ASSERT_TRUE(adxl.begin());
  const size_t writes_after_begin = bus.register_writes.size();
  FailureKind failure = FailureKind::kFifoDataRead;

  TEST_ASSERT_TRUE(adxl.recover_bus(&failure));

  expect_failure(FailureKind::kNone, failure);
  // begin() on a started bus is a no-op in the core, so the driver must end
  // the bus first for the I2C driver to really start again.
  TEST_ASSERT_EQUAL_INT(2, bus.bus_inits);
  TEST_ASSERT_TRUE(bus.started());
  TEST_ASSERT_EQUAL_UINT32(400000, bus.clock_hz);
  // Recovery is the cheap path: it does not reconfigure the sensor.
  TEST_ASSERT_EQUAL_UINT32(writes_after_begin, bus.register_writes.size());

  bus.registers[kRegDevId] = 0x00;
  TEST_ASSERT_FALSE(adxl.recover_bus(&failure));
  expect_failure(FailureKind::kDeviceIdMismatch, failure);
}

// A full re-initialisation (the sampling task's reinit after repeated
// failures) restarts the I2C driver too, at the sensor's clock.
void test_a_second_begin_restarts_the_bus() {
  TwoWire bus = make_bus();
  ADXL345 adxl = make_driver(bus);
  TEST_ASSERT_TRUE(adxl.begin());
  TEST_ASSERT_EQUAL_INT(1, bus.bus_inits);

  TEST_ASSERT_TRUE(adxl.begin());

  TEST_ASSERT_EQUAL_INT(2, bus.bus_inits);
  TEST_ASSERT_EQUAL_INT(kSdaPin, bus.sda_pin);
  TEST_ASSERT_EQUAL_INT(kSclPin, bus.scl_pin);
  TEST_ASSERT_EQUAL_UINT32(400000, bus.clock_hz);
  TEST_ASSERT_EQUAL_UINT32(10, bus.register_writes.size());
}

int main(int argc, char** argv) {
  UNITY_BEGIN();
  RUN_TEST(test_rate_codes_cover_the_sensor_output_data_rates);
  RUN_TEST(test_begin_configures_the_bus_and_the_sensor_in_order);
  RUN_TEST(test_begin_rejects_a_device_that_is_not_an_adxl345);
  RUN_TEST(test_begin_reports_a_silent_bus_as_a_device_id_read_failure);
  RUN_TEST(test_begin_stops_at_the_first_config_write_the_sensor_does_not_acknowledge);
  RUN_TEST(test_fifo_entries_are_the_low_six_bits_of_fifo_status);
  RUN_TEST(test_fifo_entries_read_fails_before_begin_and_on_a_bus_error);
  RUN_TEST(test_fifo_samples_are_decoded_as_little_endian_signed_xyz);
  RUN_TEST(test_fifo_drain_returns_the_samples_read_before_a_bus_error);
  RUN_TEST(test_fifo_drain_does_nothing_before_begin_or_without_a_buffer);
  RUN_TEST(test_bus_recovery_restarts_the_bus_and_rechecks_the_identity);
  RUN_TEST(test_a_second_begin_restarts_the_bus);
  return UNITY_END();
}
