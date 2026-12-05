#include <unity.h>

#include <array>
#include <cstring>
#include <vector>

#include "../native_support/generated_protocol_contract_fixtures.h"

#include "../../lib/vibesensor_proto/vibesensor_proto.cpp"
#include "../../src/runtime_led.cpp"
#include "../../src/runtime_queue.cpp"
#include "../../src/runtime_status.cpp"
#include "../../src/runtime_transport.cpp"

namespace {

namespace fixture = vibesensor::test_support;

using vibesensor::runtime::DataFrame;
using vibesensor::runtime::FrameQueueState;
using vibesensor::runtime::LedState;
using vibesensor::runtime::RuntimeStatus;
using vibesensor::runtime::TransportState;

FrameQueueState make_queue_state(DataFrame* frames, size_t capacity) {
  FrameQueueState state{};
  state.queue = frames;
  state.capacity = capacity;
  return state;
}

void append_full_frame(FrameQueueState& state,
                       RuntimeStatus& status,
                       int16_t sample_base,
                       uint64_t first_sample_us,
                       int64_t clock_offset_us) {
  for (uint16_t i = 0; i < vibesensor::runtime::kFrameSamples; ++i) {
    const int16_t value = static_cast<int16_t>(sample_base + static_cast<int16_t>(i));
    vibesensor::runtime::append_sample(state,
                                       status,
                                       value,
                                       static_cast<int16_t>(value + 1),
                                       static_cast<int16_t>(value + 2),
                                       first_sample_us + i,
                                       false,
                                       clock_offset_us);
  }
}

void copy_sensor_id(uint8_t out[vibesensor::kSensorIdBytes],
                    const std::array<uint8_t, vibesensor::kSensorIdBytes>& value) {
  for (size_t i = 0; i < value.size(); ++i) {
    out[i] = value[i];
  }
}

}  // namespace

void setUp() {
  arduino_test::reset_time();
  WiFi.reset();
  const uint8_t station_mac[vibesensor::kSensorIdBytes] = {0xD0, 0x5A, 0x00, 0x00, 0x00, 0x01};
  ESP.setEfuseMac(station_mac);
  arduino_test::set_station_mac(station_mac);
  arduino_test::set_random_value(0);
}

void test_service_tx_tracks_send_failures_and_retries_after_backoff() {
  DataFrame frames[1] = {};
  FrameQueueState queue_state = make_queue_state(frames, 1);
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);
  transport.handshake_complete = true;
  WiFi.setStatus(WL_CONNECTED);
  arduino_test::set_millis(1000);
  append_full_frame(queue_state, status, 10, 1000, 0);

  transport.data_udp.setBeginPacketResults({0});
  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(1, status.tx_begin_failures);
  TEST_ASSERT_EQUAL_UINT8(6, status.last_error_code);
  TEST_ASSERT_EQUAL_UINT32(0, transport.data_udp.sent_packets.size());
  TEST_ASSERT_FALSE(vibesensor::runtime::peek_frame(queue_state)->transmitted);

  transport.data_udp.setBeginPacketResults({1, 1});
  transport.data_udp.setEndPacketResults({1, 1});
  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(1, transport.data_udp.sent_packets.size());
  TEST_ASSERT_TRUE(vibesensor::runtime::peek_frame(queue_state)->transmitted);
  TEST_ASSERT_EQUAL_UINT32(1000, vibesensor::runtime::peek_frame(queue_state)->last_tx_ms);

  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(1, transport.data_udp.sent_packets.size());

  arduino_test::advance_millis(vibesensor::runtime::kDataRetransmitIntervalMs);
  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(2, transport.data_udp.sent_packets.size());
}

void test_service_control_rx_handles_handshake_identify_and_sync_clock() {
  RuntimeStatus status{};
  TransportState transport{};
  LedState led_state;
  vibesensor::runtime::begin_leds(led_state);
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);

  // The server's HELLO_ACK for this sensor: type, version, sensor id.
  uint8_t hello_ack[vibesensor::kHelloAckBytes] = {vibesensor::kMsgHelloAck,
                                                   vibesensor::kProtoVersion};
  memcpy(hello_ack + 2, transport.sensor_id, vibesensor::kSensorIdBytes);
  transport.control_udp.queueIncoming(hello_ack, sizeof(hello_ack));
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  TEST_ASSERT_TRUE(transport.handshake_complete);

  arduino_test::set_millis(5000);
  transport.control_udp.queueIncoming(
      fixture::kIdentifyPacket.data(), fixture::kIdentifyPacket.size());
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  TEST_ASSERT_EQUAL_UINT32(6500, led_state.blink_until_ms);
  TEST_ASSERT_EQUAL_UINT32(1, transport.control_udp.sent_packets.size());
  uint8_t expected_ack[vibesensor::kAckBytes] = {};
  const size_t expected_ack_len = vibesensor::pack_ack(
      expected_ack, sizeof(expected_ack), transport.sensor_id, fixture::kIdentifyCmdSeq, 0);
  TEST_ASSERT_EQUAL_UINT32(expected_ack_len, transport.control_udp.sent_packets[0].payload.size());
  TEST_ASSERT_EQUAL_UINT8_ARRAY(
      expected_ack, transport.control_udp.sent_packets[0].payload.data(), expected_ack_len);

  arduino_test::set_esp_time(fixture::kSyncClockAckReceiveUs);
  arduino_test::set_esp_time_step(
      fixture::kSyncClockAckSendUs - fixture::kSyncClockAckReceiveUs);
  transport.control_udp.queueIncoming(
      fixture::kSyncClockPacket.data(), fixture::kSyncClockPacket.size());
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  TEST_ASSERT_EQUAL_INT64(fixture::kSyncClockAppliedOffsetUs, transport.clock_offset_us);
  TEST_ASSERT_EQUAL_INT64(fixture::kSyncClockAppliedOffsetUs, status.sync_offset_us);
  TEST_ASSERT_EQUAL_UINT32(fixture::kSyncClockRoundTripUs, status.sync_round_trip_us);
  TEST_ASSERT_EQUAL_UINT32(2, transport.control_udp.sent_packets.size());
  TEST_ASSERT_EQUAL_UINT8_ARRAY(fixture::kSyncClockAckPacket.data(),
                                transport.control_udp.sent_packets[1].payload.data(),
                                fixture::kSyncClockAckPacket.size());
}

void test_service_tx_drops_stale_and_retry_exhausted_frames() {
  DataFrame frames[1] = {};
  FrameQueueState queue_state = make_queue_state(frames, 1);
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);
  transport.handshake_complete = true;
  WiFi.setStatus(WL_CONNECTED);

  arduino_test::set_millis(1000);
  append_full_frame(queue_state, status, 10, 1000, 0);
  DataFrame* frame = vibesensor::runtime::peek_frame(queue_state);
  TEST_ASSERT_NOT_NULL(frame);
  frame->queued_ms = 1000U - vibesensor::runtime::kDataMaxFrameAgeMs;

  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(1, status.tx_stale_frame_drops);
  TEST_ASSERT_EQUAL_UINT8(11, status.last_error_code);
  TEST_ASSERT_NULL(vibesensor::runtime::peek_frame(queue_state));

  append_full_frame(queue_state, status, 100, 2000, 0);
  frame = vibesensor::runtime::peek_frame(queue_state);
  TEST_ASSERT_NOT_NULL(frame);
  frame->transmitted = true;
  frame->queued_ms = 1000;
  frame->last_tx_ms = 1000;
  frame->tx_attempts = static_cast<uint8_t>(vibesensor::runtime::kDataMaxRetransmits + 1U);
  arduino_test::set_millis(1000 + vibesensor::runtime::kDataRetransmitIntervalMs);

  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(1, status.tx_retransmit_limit_drops);
  TEST_ASSERT_EQUAL_UINT8(12, status.last_error_code);
  TEST_ASSERT_NULL(vibesensor::runtime::peek_frame(queue_state));
}

void test_frames_queued_during_a_short_wifi_drop_are_sent_after_reconnect() {
  DataFrame frames[32] = {};
  FrameQueueState queue_state = make_queue_state(frames, 32);
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);
  WiFi.setStatus(WL_DISCONNECTED);

  // One frame from before the drop: 3 s old once Wi-Fi is back.
  arduino_test::set_millis(500);
  append_full_frame(queue_state, status, 0, 500000, 0);
  // 2.5 s without Wi-Fi: 25 frames of 100 ms queue up, none sent or dropped yet.
  for (uint32_t i = 0; i < 25; ++i) {
    const uint32_t now_ms = 1000 + i * 100;
    arduino_test::set_millis(now_ms);
    append_full_frame(queue_state, status, static_cast<int16_t>(i), now_ms * 1000ULL, 0);
    vibesensor::runtime::service_tx(transport, queue_state, status);
  }
  TEST_ASSERT_EQUAL_UINT32(0, transport.data_udp.sent_packets.size());
  TEST_ASSERT_EQUAL_UINT32(0, status.tx_stale_frame_drops);

  arduino_test::set_millis(3500);
  WiFi.setStatus(WL_CONNECTED);
  transport.handshake_complete = true;
  for (int i = 0; i < 64 && vibesensor::runtime::peek_frame(queue_state) != nullptr; ++i) {
    vibesensor::runtime::service_tx(transport, queue_state, status);
    const DataFrame* head = vibesensor::runtime::peek_frame(queue_state);
    if (head != nullptr && head->transmitted) {
      vibesensor::runtime::ack_data_frames(queue_state, head->seq);
    }
  }

  // Everything the drop queued is delivered; only the 3 s old frame is not.
  TEST_ASSERT_NULL(vibesensor::runtime::peek_frame(queue_state));
  TEST_ASSERT_EQUAL_UINT32(1, status.tx_stale_frame_drops);
  TEST_ASSERT_EQUAL_UINT32(25, transport.data_udp.sent_packets.size());
  TEST_ASSERT_EQUAL_UINT32(0, status.queue_overflow_drops);
}

void test_initialize_transport_uses_station_mac_while_wifi_is_down() {
  TransportState transport{};
  WiFi.setStatus(WL_DISCONNECTED);
  const uint8_t station_mac[vibesensor::kSensorIdBytes] = {0x24, 0x0A, 0xC4, 0x12, 0x34, 0x63};
  arduino_test::set_station_mac(station_mac);

  vibesensor::runtime::initialize_transport(transport);

  TEST_ASSERT_EQUAL_UINT8_ARRAY(station_mac, transport.sensor_id, vibesensor::kSensorIdBytes);
  TEST_ASSERT_EQUAL_UINT16(
      vibesensor::runtime::kControlPortBase + (0x63U % 100U),
      transport.control_port);
}

void test_initialize_transport_uses_efuse_fallback_sensor_id_when_mac_read_fails() {
  TransportState transport{};
  const uint8_t unused_mac[vibesensor::kSensorIdBytes] = {};
  arduino_test::set_station_mac(unused_mac, ESP_FAIL);
  // getEfuseMac() packs the MAC in memory order: 11:22:33:44:55:66 reads 0x665544332211.
  const uint8_t factory_mac[vibesensor::kSensorIdBytes] = {0x11, 0x22, 0x33, 0x44, 0x55, 0x66};
  ESP.setEfuseMac(factory_mac);

  vibesensor::runtime::initialize_transport(transport);

  // The sensor id is the factory MAC in its usual order, as esp_read_mac gives it.
  TEST_ASSERT_EQUAL_UINT8_ARRAY(factory_mac, transport.sensor_id, vibesensor::kSensorIdBytes);
  TEST_ASSERT_EQUAL_UINT16(
      vibesensor::runtime::kControlPortBase + (0x66U % 100U),
      transport.control_port);
}

void test_random_fallback_sensor_id_is_a_locally_administered_unicast_mac() {
  TransportState transport{};
  const uint8_t no_mac[vibesensor::kSensorIdBytes] = {};
  arduino_test::set_station_mac(no_mac, ESP_FAIL);
  ESP.setEfuseMac(no_mac);
  // All random bits set: the multicast bit must still come out clear.
  arduino_test::set_random_value(0xFFFFFFFFU);

  vibesensor::runtime::initialize_transport(transport);

  // First octet: locally administered (bit 1) and unicast (bit 0 clear).
  TEST_ASSERT_EQUAL_HEX8(0x02, transport.sensor_id[0] & 0x03U);
  TEST_ASSERT_EQUAL_HEX8(0xFE, transport.sensor_id[0]);
  TEST_ASSERT_EQUAL_HEX8(0xFF, transport.sensor_id[5]);
}

// Any datagram longer than the read buffer (a stray packet on the hotspot, a
// longer future DATA_ACK) must not leave unread bytes behind: the core reports
// no further datagram until they are gone.
void test_an_oversized_control_datagram_does_not_deafen_the_control_socket() {
  RuntimeStatus status{};
  TransportState transport{};
  LedState led_state;
  vibesensor::runtime::begin_leds(led_state);
  copy_sensor_id(transport.sensor_id, fixture::kHelloSensorId);

  uint8_t stray[100] = {};
  stray[0] = 0x42;
  transport.control_udp.queueIncoming(stray, sizeof(stray));
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  TEST_ASSERT_EQUAL_UINT32(0, transport.control_udp.unread_bytes());
  TEST_ASSERT_EQUAL_UINT32(1, status.control_parse_errors);

  transport.control_udp.queueIncoming(fixture::kHelloAckPacket.data(),
                                      fixture::kHelloAckPacket.size());
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  TEST_ASSERT_TRUE(transport.handshake_complete);
}

void test_an_oversized_data_datagram_does_not_deafen_the_data_socket() {
  DataFrame frames[4] = {};
  FrameQueueState queue_state = make_queue_state(frames, 4);
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kDataSensorId);
  append_full_frame(queue_state, status, 10, 1000, 0);
  append_full_frame(queue_state, status, 20, 2000, 0);

  // A DATA_ACK with 28 appended bytes: its first 12 bytes are a valid ack of seq 0.
  uint8_t extended_ack[40] = {};
  memcpy(extended_ack, fixture::kDataAckPacket.data(), fixture::kDataAckPacket.size());
  memset(extended_ack + 8, 0, 4);
  transport.data_udp.queueIncoming(extended_ack, sizeof(extended_ack));
  vibesensor::runtime::service_data_rx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(0, transport.data_udp.unread_bytes());
  TEST_ASSERT_EQUAL_UINT32(1, vibesensor::runtime::frame_queue_size(queue_state));

  uint8_t ack_seq_1[vibesensor::kDataAckBytes] = {};
  memcpy(ack_seq_1, fixture::kDataAckPacket.data(), sizeof(ack_seq_1));
  memset(ack_seq_1 + 8, 0, 4);
  ack_seq_1[8] = 1;
  transport.data_udp.queueIncoming(ack_seq_1, sizeof(ack_seq_1));
  vibesensor::runtime::service_data_rx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(0, vibesensor::runtime::frame_queue_size(queue_state));
  TEST_ASSERT_EQUAL_UINT32(0, status.data_ack_parse_errors);
}

void test_service_data_rx_counts_foreign_acks_and_skips_other_messages() {
  DataFrame frames[2] = {};
  FrameQueueState queue_state = make_queue_state(frames, 2);
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kDataSensorId);
  append_full_frame(queue_state, status, 10, 1000, 0);

  // Another sensor's ack of seq 0 must not evict this sensor's frame 0.
  uint8_t foreign_ack[vibesensor::kDataAckBytes] = {};
  memcpy(foreign_ack, fixture::kDataAckPacket.data(), sizeof(foreign_ack));
  foreign_ack[7] ^= 0xFF;
  memset(foreign_ack + 8, 0, 4);
  transport.data_udp.queueIncoming(foreign_ack, sizeof(foreign_ack));
  // A message that is not a DATA_ACK is ignored without counting.
  transport.data_udp.queueIncoming(fixture::kHelloAckPacket.data(),
                                   fixture::kHelloAckPacket.size());
  vibesensor::runtime::service_data_rx(transport, queue_state, status);

  TEST_ASSERT_EQUAL_UINT32(1, status.data_ack_parse_errors);
  TEST_ASSERT_EQUAL_UINT8(10, status.last_error_code);
  TEST_ASSERT_EQUAL_UINT32(1, vibesensor::runtime::frame_queue_size(queue_state));
}

void test_service_data_rx_reads_a_bounded_number_of_datagrams_per_loop() {
  DataFrame frames[2] = {};
  FrameQueueState queue_state = make_queue_state(frames, 2);
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kDataSensorId);
  uint8_t foreign_ack[vibesensor::kDataAckBytes] = {};
  memcpy(foreign_ack, fixture::kDataAckPacket.data(), sizeof(foreign_ack));
  foreign_ack[7] ^= 0xFF;
  for (size_t i = 0; i < vibesensor::runtime::kMaxDataAckPacketsPerLoop + 3; ++i) {
    transport.data_udp.queueIncoming(foreign_ack, sizeof(foreign_ack));
  }

  vibesensor::runtime::service_data_rx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(vibesensor::runtime::kMaxDataAckPacketsPerLoop,
                           status.data_ack_parse_errors);
  vibesensor::runtime::service_data_rx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(vibesensor::runtime::kMaxDataAckPacketsPerLoop + 3,
                           status.data_ack_parse_errors);
}

// The largest frame the clamp allows must leave as one datagram: the core's
// UDP transmit buffer holds 1460 bytes and sends a longer packet in pieces,
// which the server rejects as size mismatches.
void test_the_largest_frame_the_clamp_allows_is_sent_as_one_datagram() {
  const uint16_t max_samples = vibesensor::runtime::kFrameSamplesMaxByDatagram;
  std::vector<int16_t> xyz(static_cast<size_t>(max_samples) * vibesensor::runtime::kAxesPerSample, 7);
  std::vector<uint8_t> packet(vibesensor::runtime::kMaxDatagramBytes);
  const size_t len = vibesensor::pack_data(packet.data(),
                                           packet.size(),
                                           fixture::kDataSensorId.data(),
                                           1,
                                           2,
                                           xyz.data(),
                                           max_samples);
  TEST_ASSERT_EQUAL_UINT32(vibesensor::kDataHeaderBytes + max_samples * 6U, len);

  WiFiUDP udp;
  TEST_ASSERT_EQUAL_INT(1, udp.beginPacket(vibesensor_network::server_ip,
                                           vibesensor::runtime::kServerDataPort));
  udp.write(packet.data(), len);
  TEST_ASSERT_EQUAL_INT(1, udp.endPacket());

  TEST_ASSERT_EQUAL_UINT32(1, udp.sent_packets.size());
  TEST_ASSERT_EQUAL_UINT32(len, udp.sent_packets[0].payload.size());
}

// kDataMaxFrameAgeMs bounds how old a frame may be when it goes out, counted
// from when it was queued, also for a frame sent once before.
void test_a_frame_past_the_max_age_is_not_sent_again() {
  DataFrame frames[2] = {};
  FrameQueueState queue_state = make_queue_state(frames, 2);
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kDataSensorId);
  WiFi.setStatus(WL_CONNECTED);
  transport.handshake_complete = true;
  arduino_test::set_millis(1000);
  append_full_frame(queue_state, status, 10, 1000, 0);

  // First sent 2.9 s after it was queued (the server was slow to acknowledge HELLO).
  arduino_test::set_millis(1000 + vibesensor::runtime::kDataMaxFrameAgeMs - 100);
  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(1, transport.data_udp.sent_packets.size());

  // Wi-Fi drops before the ack and is back, handshake done, 2.5 s later.
  WiFi.setStatus(WL_DISCONNECTED);
  vibesensor::runtime::service_tx(transport, queue_state, status);
  arduino_test::advance_millis(2500);
  WiFi.setStatus(WL_CONNECTED);
  transport.handshake_complete = true;
  vibesensor::runtime::service_tx(transport, queue_state, status);

  TEST_ASSERT_EQUAL_UINT32(1, transport.data_udp.sent_packets.size());
  TEST_ASSERT_EQUAL_UINT32(1, status.tx_stale_frame_drops);
  TEST_ASSERT_NULL(vibesensor::runtime::peek_frame(queue_state));
}

void test_service_hello_beacons_every_interval_and_only_with_wifi() {
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kHelloSensorId);
  transport.control_port = fixture::kHelloControlPort;
  transport.handshake_complete = true;

  // Without Wi-Fi nothing is sent and the handshake has to be redone.
  WiFi.setStatus(WL_DISCONNECTED);
  arduino_test::set_millis(vibesensor::runtime::kHelloIntervalMs);
  vibesensor::runtime::service_hello(transport, status);
  TEST_ASSERT_EQUAL_UINT32(0, transport.control_udp.sent_packets.size());
  TEST_ASSERT_FALSE(transport.handshake_complete);

  // Back on Wi-Fi the overdue HELLO goes out at once, then every interval.
  WiFi.setStatus(WL_CONNECTED);
  arduino_test::advance_millis(1);
  vibesensor::runtime::service_hello(transport, status);
  TEST_ASSERT_EQUAL_UINT32(1, transport.control_udp.sent_packets.size());
  const WiFiUDP::SentPacket& hello = transport.control_udp.sent_packets[0];
  TEST_ASSERT_TRUE(hello.ip == vibesensor_network::server_ip);
  TEST_ASSERT_EQUAL_UINT16(vibesensor::runtime::kServerControlPort, hello.port);
  TEST_ASSERT_EQUAL_UINT8(vibesensor::kMsgHello, hello.payload[0]);
  TEST_ASSERT_EQUAL_UINT8_ARRAY(fixture::kHelloSensorId.data(), hello.payload.data() + 2, 6);

  arduino_test::advance_millis(vibesensor::runtime::kHelloIntervalMs - 1);
  vibesensor::runtime::service_hello(transport, status);
  TEST_ASSERT_EQUAL_UINT32(1, transport.control_udp.sent_packets.size());
  arduino_test::advance_millis(1);
  vibesensor::runtime::service_hello(transport, status);
  TEST_ASSERT_EQUAL_UINT32(2, transport.control_udp.sent_packets.size());

  // A HELLO the stack refused is retried on the next loop, not an interval later.
  transport.control_udp.setBeginPacketResults({0});
  arduino_test::advance_millis(vibesensor::runtime::kHelloIntervalMs);
  vibesensor::runtime::service_hello(transport, status);
  TEST_ASSERT_EQUAL_UINT32(2, transport.control_udp.sent_packets.size());
  TEST_ASSERT_EQUAL_UINT8(4, status.last_error_code);
  arduino_test::advance_millis(1);
  vibesensor::runtime::service_hello(transport, status);
  TEST_ASSERT_EQUAL_UINT32(3, transport.control_udp.sent_packets.size());
}

// A sync clock exchange that only measures (round trip 0) must not change the
// offset in use: the server sends one, with offset 0, when it has no sync for
// the sensor yet (after its own restart). It is still answered.
void test_a_measure_only_sync_clock_keeps_the_offset_and_is_acknowledged() {
  RuntimeStatus status{};
  TransportState transport{};
  LedState led_state;
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);
  transport.clock_offset_us = 987654321;
  status.sync_offset_us = 987654321;
  status.sync_round_trip_us = 1500;

  std::array<uint8_t, fixture::kSyncClockPacket.size()> measure_only = fixture::kSyncClockPacket;
  memset(measure_only.data() + 21, 0, 8);   // applied_offset_us = 0
  memset(measure_only.data() + 29, 0, 4);   // round_trip_us = 0
  arduino_test::set_esp_time(fixture::kSyncClockAckReceiveUs);
  arduino_test::set_esp_time_step(
      fixture::kSyncClockAckSendUs - fixture::kSyncClockAckReceiveUs);
  transport.control_udp.queueIncoming(measure_only.data(), measure_only.size());
  vibesensor::runtime::service_control_rx(transport, led_state, status);

  TEST_ASSERT_EQUAL_INT64(987654321, transport.clock_offset_us);
  TEST_ASSERT_EQUAL_INT64(987654321, status.sync_offset_us);
  TEST_ASSERT_EQUAL_UINT32(1500, status.sync_round_trip_us);
  TEST_ASSERT_EQUAL_UINT32(1, transport.control_udp.sent_packets.size());
  TEST_ASSERT_EQUAL_UINT8_ARRAY(fixture::kSyncClockAckPacket.data(),
                                transport.control_udp.sent_packets[0].payload.data(),
                                fixture::kSyncClockAckPacket.size());
}

// Identify blinks at most kMaxIdentifyDurationMs; a command the firmware does
// not know is answered with status 2.
void test_identify_is_capped_and_an_unknown_command_is_refused() {
  RuntimeStatus status{};
  TransportState transport{};
  LedState led_state;
  vibesensor::runtime::begin_leds(led_state);
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);
  arduino_test::set_millis(5000);

  std::array<uint8_t, fixture::kIdentifyPacket.size()> long_identify = fixture::kIdentifyPacket;
  long_identify[13] = 0x60;  // 60000 ms, little-endian
  long_identify[14] = 0xEA;
  transport.control_udp.queueIncoming(long_identify.data(), long_identify.size());
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  TEST_ASSERT_EQUAL_UINT32(5000 + vibesensor::runtime::kMaxIdentifyDurationMs, led_state.blink_until_ms);

  std::array<uint8_t, fixture::kIdentifyPacket.size()> unknown = fixture::kIdentifyPacket;
  unknown[8] = 0x7F;
  transport.control_udp.queueIncoming(unknown.data(), unknown.size());
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  TEST_ASSERT_EQUAL_UINT32(2, transport.control_udp.sent_packets.size());
  uint8_t expected_ack[vibesensor::kAckBytes] = {};
  vibesensor::pack_ack(expected_ack, sizeof(expected_ack), transport.sensor_id, fixture::kIdentifyCmdSeq, 2);
  TEST_ASSERT_EQUAL_UINT32(sizeof(expected_ack), transport.control_udp.sent_packets[1].payload.size());
  TEST_ASSERT_EQUAL_UINT8_ARRAY(
      expected_ack, transport.control_udp.sent_packets[1].payload.data(), sizeof(expected_ack));
  TEST_ASSERT_EQUAL_UINT32(0, status.control_parse_errors);
}

// Another sensor's HELLO_ACK does not open this sensor's data stream.
void test_a_foreign_hello_ack_does_not_complete_the_handshake() {
  RuntimeStatus status{};
  TransportState transport{};
  LedState led_state;
  copy_sensor_id(transport.sensor_id, fixture::kHelloSensorId);

  std::array<uint8_t, fixture::kHelloAckPacket.size()> foreign = fixture::kHelloAckPacket;
  foreign[7] ^= 0xFF;
  transport.control_udp.queueIncoming(foreign.data(), foreign.size());
  vibesensor::runtime::service_control_rx(transport, led_state, status);

  TEST_ASSERT_FALSE(transport.handshake_complete);
  TEST_ASSERT_EQUAL_UINT32(1, status.control_parse_errors);
  TEST_ASSERT_EQUAL_UINT8(9, status.last_error_code);
}

// HELLO reports the frames the queue dropped, all 32 bits of the count.
void test_hello_reports_the_queue_overflow_drops() {
  RuntimeStatus status{};
  TransportState transport{};
  copy_sensor_id(transport.sensor_id, fixture::kHelloSensorId);
  WiFi.setStatus(WL_CONNECTED);
  status.queue_overflow_drops = 4000000001U;

  TEST_ASSERT_TRUE(vibesensor::runtime::send_hello(transport, status));

  // HELLO layout (docs/protocol.md): name_len at 14, firmware_version_len after
  // the name, then the u32 drop count.
  const std::vector<uint8_t>& hello = transport.control_udp.sent_packets[0].payload;
  const size_t name_len = hello[14];
  const size_t fw_len = hello[15 + name_len];
  const size_t at = 16 + name_len + fw_len;
  TEST_ASSERT_EQUAL_UINT32(at + 5, hello.size());
  const uint32_t drops = static_cast<uint32_t>(hello[at]) | (static_cast<uint32_t>(hello[at + 1]) << 8) |
                         (static_cast<uint32_t>(hello[at + 2]) << 16) |
                         (static_cast<uint32_t>(hello[at + 3]) << 24);
  TEST_ASSERT_EQUAL_UINT32(4000000001U, drops);
}

// The handshake is redone after any Wi-Fi drop, even one shorter than the
// HELLO interval (service_hello only looks at Wi-Fi when a HELLO is due): the
// server may have restarted and forgotten the sensor meanwhile.
void test_a_short_wifi_drop_holds_data_until_the_next_hello_ack() {
  DataFrame frames[1] = {};
  FrameQueueState queue_state = make_queue_state(frames, 1);
  RuntimeStatus status{};
  TransportState transport{};
  LedState led_state;
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);
  transport.handshake_complete = true;
  arduino_test::set_millis(1000);
  append_full_frame(queue_state, status, 10, 1000, 0);

  WiFi.setStatus(WL_DISCONNECTED);
  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_FALSE(transport.handshake_complete);

  arduino_test::advance_millis(vibesensor::runtime::kHelloIntervalMs / 4);
  WiFi.setStatus(WL_CONNECTED);
  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(0, transport.data_udp.sent_packets.size());

  uint8_t hello_ack[vibesensor::kHelloAckBytes] = {vibesensor::kMsgHelloAck,
                                                   vibesensor::kProtoVersion};
  memcpy(hello_ack + 2, transport.sensor_id, vibesensor::kSensorIdBytes);
  transport.control_udp.queueIncoming(hello_ack, sizeof(hello_ack));
  vibesensor::runtime::service_control_rx(transport, led_state, status);
  vibesensor::runtime::service_tx(transport, queue_state, status);
  TEST_ASSERT_EQUAL_UINT32(1, transport.data_udp.sent_packets.size());
}

// The server sends DATA_ACK to the data socket only (docs/protocol.md); on the
// control socket it is not a command and acknowledges no frame.
void test_a_data_ack_on_the_control_socket_acknowledges_nothing() {
  DataFrame frames[1] = {};
  FrameQueueState queue_state = make_queue_state(frames, 1);
  RuntimeStatus status{};
  TransportState transport{};
  LedState led_state;
  copy_sensor_id(transport.sensor_id, fixture::kCommandSensorId);
  transport.handshake_complete = true;
  WiFi.setStatus(WL_CONNECTED);
  arduino_test::set_millis(1000);
  append_full_frame(queue_state, status, 10, 1000, 0);
  vibesensor::runtime::service_tx(transport, queue_state, status);
  const DataFrame* sent = vibesensor::runtime::peek_frame(queue_state);
  TEST_ASSERT_NOT_NULL(sent);
  TEST_ASSERT_TRUE(sent->transmitted);

  uint8_t data_ack[vibesensor::kDataAckBytes] = {vibesensor::kMsgDataAck,
                                                 vibesensor::kProtoVersion};
  memcpy(data_ack + 2, transport.sensor_id, vibesensor::kSensorIdBytes);
  for (size_t i = 0; i < 4; ++i) {
    data_ack[8 + i] = static_cast<uint8_t>(sent->seq >> (8 * i));
  }
  transport.control_udp.queueIncoming(data_ack, sizeof(data_ack));
  vibesensor::runtime::service_control_rx(transport, led_state, status);

  TEST_ASSERT_EQUAL_PTR(sent, vibesensor::runtime::peek_frame(queue_state));
  TEST_ASSERT_EQUAL_UINT32(1, status.control_parse_errors);
}

int main(int argc, char** argv) {
  UNITY_BEGIN();
  RUN_TEST(test_service_tx_tracks_send_failures_and_retries_after_backoff);
  RUN_TEST(test_service_control_rx_handles_handshake_identify_and_sync_clock);
  RUN_TEST(test_service_tx_drops_stale_and_retry_exhausted_frames);
  RUN_TEST(test_frames_queued_during_a_short_wifi_drop_are_sent_after_reconnect);
  RUN_TEST(test_initialize_transport_uses_station_mac_while_wifi_is_down);
  RUN_TEST(test_initialize_transport_uses_efuse_fallback_sensor_id_when_mac_read_fails);
  RUN_TEST(test_random_fallback_sensor_id_is_a_locally_administered_unicast_mac);
  RUN_TEST(test_an_oversized_control_datagram_does_not_deafen_the_control_socket);
  RUN_TEST(test_an_oversized_data_datagram_does_not_deafen_the_data_socket);
  RUN_TEST(test_service_data_rx_counts_foreign_acks_and_skips_other_messages);
  RUN_TEST(test_service_data_rx_reads_a_bounded_number_of_datagrams_per_loop);
  RUN_TEST(test_the_largest_frame_the_clamp_allows_is_sent_as_one_datagram);
  RUN_TEST(test_a_frame_past_the_max_age_is_not_sent_again);
  RUN_TEST(test_service_hello_beacons_every_interval_and_only_with_wifi);
  RUN_TEST(test_a_measure_only_sync_clock_keeps_the_offset_and_is_acknowledged);
  RUN_TEST(test_identify_is_capped_and_an_unknown_command_is_refused);
  RUN_TEST(test_a_foreign_hello_ack_does_not_complete_the_handshake);
  RUN_TEST(test_hello_reports_the_queue_overflow_drops);
  RUN_TEST(test_a_short_wifi_drop_holds_data_until_the_next_hello_ack);
  RUN_TEST(test_a_data_ack_on_the_control_socket_acknowledges_nothing);
  return UNITY_END();
}
