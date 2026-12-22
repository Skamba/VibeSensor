#include <unity.h>

#include <algorithm>
#include <array>

#include "../native_support/generated_protocol_contract_fixtures.h"

#include "../../lib/vibesensor_proto/vibesensor_proto.cpp"

namespace fixture = vibesensor::test_support;

template <size_t N>
void expect_packet_matches_fixture(const std::array<uint8_t, N>& expected,
                                   const uint8_t* actual,
                                   size_t len) {
  TEST_ASSERT_EQUAL_UINT32(expected.size(), len);
  TEST_ASSERT_EQUAL_UINT8_ARRAY(expected.data(), actual, expected.size());
}

void test_pack_hello_matches_python_fixture() {
  std::array<uint8_t, fixture::kHelloPacket.size()> packet = {};
  const size_t len = vibesensor::pack_hello(packet.data(),
                                            packet.size(),
                                            fixture::kHelloSensorId.data(),
                                            fixture::kHelloControlPort,
                                            fixture::kHelloSampleRateHz,
                                            fixture::kHelloFrameSamples,
                                            fixture::kHelloName,
                                            fixture::kHelloFirmwareVersion,
                                            fixture::kHelloQueueOverflowDrops);
  expect_packet_matches_fixture(fixture::kHelloPacket, packet.data(), len);
}

// Strings longer than the 32-byte HELLO fields: both codecs keep the first 32 bytes.
void test_pack_hello_truncates_long_strings_like_python() {
  std::array<uint8_t, fixture::kHelloLongPacket.size()> packet = {};
  const size_t len = vibesensor::pack_hello(packet.data(),
                                            packet.size(),
                                            fixture::kHelloSensorId.data(),
                                            fixture::kHelloControlPort,
                                            fixture::kHelloSampleRateHz,
                                            fixture::kHelloFrameSamples,
                                            fixture::kHelloLongName,
                                            fixture::kHelloLongFirmwareVersion,
                                            fixture::kHelloLongQueueOverflowDrops);
  expect_packet_matches_fixture(fixture::kHelloLongPacket, packet.data(), len);
}

void test_pack_hello_and_data_refuse_a_buffer_one_byte_short() {
  std::array<uint8_t, 128> packet = {};
  TEST_ASSERT_EQUAL_UINT32(0,
                           vibesensor::pack_hello(packet.data(),
                                                  fixture::kHelloPacket.size() - 1,
                                                  fixture::kHelloSensorId.data(),
                                                  fixture::kHelloControlPort,
                                                  fixture::kHelloSampleRateHz,
                                                  fixture::kHelloFrameSamples,
                                                  fixture::kHelloName,
                                                  fixture::kHelloFirmwareVersion,
                                                  fixture::kHelloQueueOverflowDrops));
  TEST_ASSERT_EQUAL_UINT32(0,
                           vibesensor::pack_data(packet.data(),
                                                 fixture::kDataPacket.size() - 1,
                                                 fixture::kDataSensorId.data(),
                                                 fixture::kDataSeq,
                                                 fixture::kDataT0Us,
                                                 fixture::kDataSamples.data(),
                                                 fixture::kDataSampleCount));
}

void test_parse_hello_ack_matches_python_fixture() {
  const bool ok = vibesensor::parse_hello_ack(fixture::kHelloAckPacket.data(),
                                              fixture::kHelloAckPacket.size(),
                                              fixture::kHelloSensorId.data());
  TEST_ASSERT_TRUE(ok);
}

void test_pack_data_matches_python_fixture() {
  std::array<uint8_t, fixture::kDataPacket.size()> packet = {};
  const size_t len = vibesensor::pack_data(packet.data(),
                                           packet.size(),
                                           fixture::kDataSensorId.data(),
                                           fixture::kDataSeq,
                                           fixture::kDataT0Us,
                                           fixture::kDataSamples.data(),
                                           fixture::kDataSampleCount);
  expect_packet_matches_fixture(fixture::kDataPacket, packet.data(), len);
}

void test_parse_identify_matches_python_fixture() {
  vibesensor::Command cmd;
  TEST_ASSERT_TRUE(vibesensor::parse_cmd(fixture::kIdentifyPacket.data(),
                                         fixture::kIdentifyPacket.size(),
                                         fixture::kCommandSensorId.data(),
                                         &cmd));
  TEST_ASSERT_EQUAL_UINT8(vibesensor::kCmdIdentify, cmd.id);
  TEST_ASSERT_EQUAL_UINT32(fixture::kIdentifyCmdSeq, cmd.seq);
  TEST_ASSERT_EQUAL_UINT16(fixture::kIdentifyDurationMs, cmd.identify_duration_ms);
}

void test_parse_sync_clock_matches_python_fixture() {
  vibesensor::Command cmd;
  TEST_ASSERT_TRUE(vibesensor::parse_cmd(fixture::kSyncClockPacket.data(),
                                         fixture::kSyncClockPacket.size(),
                                         fixture::kCommandSensorId.data(),
                                         &cmd));
  TEST_ASSERT_EQUAL_UINT8(vibesensor::kCmdSyncClock, cmd.id);
  TEST_ASSERT_EQUAL_UINT32(fixture::kSyncClockCmdSeq, cmd.seq);
  TEST_ASSERT_EQUAL_INT64(fixture::kSyncClockAppliedOffsetUs, cmd.applied_offset_us);
  TEST_ASSERT_EQUAL_UINT32(fixture::kSyncClockRoundTripUs, cmd.round_trip_us);
}

void test_pack_sync_clock_ack_matches_python_fixture() {
  uint8_t packet[vibesensor::kAckSyncClockBytes] = {};
  const size_t len = vibesensor::pack_ack_sync_clock(packet,
                                                     fixture::kCommandSensorId.data(),
                                                     fixture::kSyncClockCmdSeq,
                                                     fixture::kSyncClockAckReceiveUs,
                                                     fixture::kSyncClockAckSendUs);
  expect_packet_matches_fixture(fixture::kSyncClockAckPacket, packet, len);
}

void test_pack_ack_matches_python_fixture() {
  uint8_t packet[vibesensor::kAckBytes] = {};
  const size_t len = vibesensor::pack_ack(
      packet, fixture::kAckSensorId.data(), fixture::kAckCmdSeq, fixture::kAckStatus);
  expect_packet_matches_fixture(fixture::kAckPacket, packet, len);
}

void test_parse_data_ack_matches_python_fixture() {
  uint32_t last_seq_received = 0;
  const bool ok = vibesensor::parse_data_ack(fixture::kDataAckPacket.data(),
                                             fixture::kDataAckPacket.size(),
                                             fixture::kDataSensorId.data(),
                                             &last_seq_received);
  TEST_ASSERT_TRUE(ok);
  TEST_ASSERT_EQUAL_UINT32(fixture::kDataAckLastSeqReceived, last_seq_received);
}

template <size_t N>
std::array<uint8_t, N> with_byte(const std::array<uint8_t, N>& packet, size_t index, uint8_t value) {
  std::array<uint8_t, N> copy = packet;
  copy[index] = value;
  return copy;
}

bool parse_cmd_packet(const uint8_t* data, size_t len) {
  vibesensor::Command ignored;
  return vibesensor::parse_cmd(data, len, fixture::kCommandSensorId.data(), &ignored);
}

// The server's commands, altered the ways a parser must refuse.
void test_parse_cmd_rejects_other_sensors_versions_types_and_short_packets() {
  const std::array<uint8_t, fixture::kIdentifyPacket.size()>& identify = fixture::kIdentifyPacket;
  const std::array<uint8_t, fixture::kSyncClockPacket.size()>& sync = fixture::kSyncClockPacket;
  TEST_ASSERT_TRUE(parse_cmd_packet(identify.data(), identify.size()));
  TEST_ASSERT_FALSE(parse_cmd_packet(with_byte(identify, 7, 0x00).data(), identify.size()));
  TEST_ASSERT_FALSE(parse_cmd_packet(with_byte(identify, 1, 2).data(), identify.size()));
  TEST_ASSERT_FALSE(
      parse_cmd_packet(with_byte(identify, 0, vibesensor::kMsgAck).data(), identify.size()));
  // A header cut short, an identify without its duration, and a sync clock
  // missing its last byte.
  TEST_ASSERT_FALSE(parse_cmd_packet(identify.data(), vibesensor::kCmdHeaderBytes - 1));
  TEST_ASSERT_FALSE(parse_cmd_packet(identify.data(), identify.size() - 1));
  TEST_ASSERT_FALSE(parse_cmd_packet(sync.data(), sync.size() - 1));
}

// A command id the firmware does not know parses, so the firmware can answer
// it with a failure status (2) instead of staying silent.
void test_parse_cmd_accepts_an_unknown_command_id() {
  vibesensor::Command cmd;
  const std::array<uint8_t, fixture::kIdentifyPacket.size()> unknown =
      with_byte(fixture::kIdentifyPacket, 8, 0x7F);
  TEST_ASSERT_TRUE(vibesensor::parse_cmd(unknown.data(),
                                         vibesensor::kCmdHeaderBytes,
                                         fixture::kCommandSensorId.data(),
                                         &cmd));
  TEST_ASSERT_EQUAL_UINT8(0x7F, cmd.id);
}

void test_parse_data_ack_rejects_other_sensors_and_short_packets_but_allows_trailing_bytes() {
  const std::array<uint8_t, fixture::kDataAckPacket.size()>& ack = fixture::kDataAckPacket;
  const uint8_t* id = fixture::kDataSensorId.data();
  uint32_t last_seq = 0;
  TEST_ASSERT_FALSE(vibesensor::parse_data_ack(with_byte(ack, 2, 0x00).data(), ack.size(), id, &last_seq));
  TEST_ASSERT_FALSE(vibesensor::parse_data_ack(with_byte(ack, 1, 2).data(), ack.size(), id, &last_seq));
  TEST_ASSERT_FALSE(vibesensor::parse_data_ack(
      with_byte(ack, 0, vibesensor::kMsgAck).data(), ack.size(), id, &last_seq));
  TEST_ASSERT_FALSE(vibesensor::parse_data_ack(ack.data(), ack.size() - 1, id, &last_seq));
  TEST_ASSERT_EQUAL_UINT32(0, last_seq);

  std::array<uint8_t, fixture::kDataAckPacket.size() + 4> extended = {};
  std::copy(ack.begin(), ack.end(), extended.begin());
  TEST_ASSERT_TRUE(vibesensor::parse_data_ack(extended.data(), extended.size(), id, &last_seq));
  TEST_ASSERT_EQUAL_UINT32(fixture::kDataAckLastSeqReceived, last_seq);
}

void test_parse_hello_ack_rejects_other_sensors_versions_and_short_packets() {
  const std::array<uint8_t, fixture::kHelloAckPacket.size()>& ack = fixture::kHelloAckPacket;
  const uint8_t* id = fixture::kHelloSensorId.data();
  TEST_ASSERT_FALSE(vibesensor::parse_hello_ack(with_byte(ack, 7, 0x00).data(), ack.size(), id));
  TEST_ASSERT_FALSE(vibesensor::parse_hello_ack(with_byte(ack, 1, 2).data(), ack.size(), id));
  TEST_ASSERT_FALSE(vibesensor::parse_hello_ack(
      with_byte(ack, 0, vibesensor::kMsgDataAck).data(), ack.size(), id));
  TEST_ASSERT_FALSE(vibesensor::parse_hello_ack(ack.data(), ack.size() - 1, id));
}

int main(int argc, char** argv) {
  UNITY_BEGIN();
  RUN_TEST(test_pack_hello_matches_python_fixture);
  RUN_TEST(test_pack_hello_truncates_long_strings_like_python);
  RUN_TEST(test_pack_hello_and_data_refuse_a_buffer_one_byte_short);
  RUN_TEST(test_parse_hello_ack_matches_python_fixture);
  RUN_TEST(test_pack_data_matches_python_fixture);
  RUN_TEST(test_parse_identify_matches_python_fixture);
  RUN_TEST(test_parse_sync_clock_matches_python_fixture);
  RUN_TEST(test_pack_sync_clock_ack_matches_python_fixture);
  RUN_TEST(test_pack_ack_matches_python_fixture);
  RUN_TEST(test_parse_data_ack_matches_python_fixture);
  RUN_TEST(test_parse_cmd_rejects_other_sensors_versions_types_and_short_packets);
  RUN_TEST(test_parse_cmd_accepts_an_unknown_command_id);
  RUN_TEST(test_parse_data_ack_rejects_other_sensors_and_short_packets_but_allows_trailing_bytes);
  RUN_TEST(test_parse_hello_ack_rejects_other_sensors_versions_and_short_packets);
  return UNITY_END();
}
