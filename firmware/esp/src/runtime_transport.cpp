#include "runtime_transport.h"

#include <Esp.h>
#include <WiFi.h>
#include <esp_mac.h>
#include <esp_timer.h>
#include <string.h>

#include "runtime_config.h"
#include "vibesensor_network.h"
#include "vibesensor_proto.h"

namespace vibesensor::runtime {
namespace {

constexpr uint8_t kTransportErrorStaleFrameDrop = 11;
constexpr uint8_t kTransportErrorRetransmitLimitDrop = 12;

// getEfuseMac() copies the MAC into the uint64_t in memory order, so on the
// little-endian ESP32 cores its least significant byte is the first octet
// (MAC 11:22:33:44:55:66 reads 0x665544332211).
void derive_fallback_sensor_id(uint8_t sensor_id[vibesensor::kSensorIdBytes]) {
  uint64_t fallback_id = ESP.getEfuseMac();
  if (fallback_id == 0ULL) {
    fallback_id = (static_cast<uint64_t>(esp_random()) << 32) | esp_random();
    fallback_id &= 0x0000FFFFFFFFFFFFULL;
    // First octet: locally administered (bit 1 set), unicast (bit 0 clear).
    fallback_id = (fallback_id & ~0x03ULL) | 0x02ULL;
  }
  for (size_t i = 0; i < vibesensor::kSensorIdBytes; ++i) {
    sensor_id[i] = static_cast<uint8_t>(fallback_id & 0xFFU);
    fallback_id >>= 8U;
  }
}

// Age since the frame was queued. A frame sent before keeps its queue age, so
// kDataMaxFrameAgeMs bounds how old any frame is when it goes out.
uint32_t frame_age_ms(const DataFrame& frame, uint32_t now_ms) {
  return now_ms - frame.queued_ms;
}

// Reads the datagram parsePacket() just reported, at most `capacity` bytes of
// it, and drops the rest: the core keeps unread bytes and its parsePacket()
// reports no further datagram until they are gone, so one datagram longer than
// the buffer would stop all reception on the socket.
size_t read_datagram(WiFiUDP& udp, uint8_t* buffer, size_t capacity) {
  const int read = udp.read(buffer, capacity);
  udp.clear();
  return read > 0 ? static_cast<size_t>(read) : 0U;
}

bool send_control_packet(TransportState& state,
                         RuntimeStatus& status,
                         const uint8_t* packet,
                         size_t len,
                         uint8_t error_code) {
  if (state.control_udp.beginPacket(vibesensor_network::server_ip, kServerControlPort) != 1) {
    set_last_error(status, error_code);
    return false;
  }
  state.control_udp.write(packet, len);
  if (state.control_udp.endPacket() != 1) {
    set_last_error(status, error_code);
    return false;
  }
  return true;
}

void send_ack(TransportState& state,
              RuntimeStatus& status,
              uint32_t cmd_seq,
              uint8_t ack_status) {
  uint8_t packet[vibesensor::kAckBytes];
  size_t len = vibesensor::pack_ack(
      packet, sizeof(packet), state.sensor_id, cmd_seq, ack_status);
  if (len == 0) {
    return;
  }
  send_control_packet(state, status, packet, len, 8);
}

void send_sync_clock_ack(TransportState& state,
                         RuntimeStatus& status,
                         uint32_t cmd_seq,
                         uint64_t device_receive_us,
                         uint64_t device_send_us,
                         uint8_t ack_status) {
  uint8_t packet[vibesensor::kAckSyncClockBytes];
  size_t len = vibesensor::pack_ack_sync_clock(packet,
                                               sizeof(packet),
                                               state.sensor_id,
                                               cmd_seq,
                                               device_receive_us,
                                               device_send_us,
                                               ack_status);
  if (len == 0) {
    return;
  }
  send_control_packet(state, status, packet, len, 8);
}

}  // namespace

void initialize_transport(TransportState& state) {
  // Read the station MAC from eFuse: on Arduino-ESP32 3.x WiFi.macAddress() returns
  // 00:00:00:00:00:00 once the station interface is down (e.g. after a failed boot connect).
  if (esp_read_mac(state.sensor_id, ESP_MAC_WIFI_STA) != ESP_OK) {
    derive_fallback_sensor_id(state.sensor_id);
  }
  state.control_port =
      static_cast<uint16_t>(kControlPortBase + (state.sensor_id[5] % 100));
  state.handshake_complete = false;
  state.data_udp.begin(0);
  state.control_udp.begin(state.control_port);
}

bool send_hello(TransportState& state, RuntimeStatus& status) {
  if (WiFi.status() != WL_CONNECTED) {
    state.handshake_complete = false;
    return false;
  }
  uint8_t packet[128];
  size_t len = vibesensor::pack_hello(packet,
                                      sizeof(packet),
                                      state.sensor_id,
                                      state.control_port,
                                      kSampleRateHz,
                                      kFrameSamples,
                                      kSensorName,
                                      kFirmwareVersion,
                                      status.queue_overflow_drops,
                                      vibesensor::kHelloCapExplicitAck);
  if (len == 0) {
    return false;
  }
  return send_control_packet(state, status, packet, len, 4);
}

void service_hello(TransportState& state, RuntimeStatus& status) {
  uint32_t now = millis();
  if (now - state.last_hello_ms >= kHelloIntervalMs) {
    if (send_hello(state, status)) {
      state.last_hello_ms = now;
    }
  }
}

void service_tx(TransportState& state,
                FrameQueueState& queue_state,
                RuntimeStatus& status) {
  if (WiFi.status() != WL_CONNECTED) {
    state.handshake_complete = false;
    return;
  }
  if (!state.handshake_complete) {
    return;
  }

  uint8_t packet[kMaxDatagramBytes];
  for (size_t sent = 0; sent < kMaxTxFramesPerLoop; ++sent) {
    DataFrame* frame = peek_frame(queue_state);
    if (frame == nullptr) {
      return;
    }

    uint32_t now_ms = millis();
    if (frame_age_ms(*frame, now_ms) >= kDataMaxFrameAgeMs) {
      status.tx_stale_frame_drops++;
      set_last_error(status, kTransportErrorStaleFrameDrop);
      drop_front_frame(queue_state);
      continue;
    }
    if (frame->transmitted &&
        (now_ms - frame->last_tx_ms) < kDataRetransmitIntervalMs) {
      return;
    }
    if (frame->tx_attempts >= static_cast<uint8_t>(kDataMaxRetransmits + 1U)) {
      status.tx_retransmit_limit_drops++;
      set_last_error(status, kTransportErrorRetransmitLimitDrop);
      drop_front_frame(queue_state);
      continue;
    }

    size_t len = vibesensor::pack_data(packet,
                                       sizeof(packet),
                                       state.sensor_id,
                                       frame->seq,
                                       frame->t0_us,
                                       frame->xyz,
                                       frame->sample_count);
    if (len == 0) {
      status.tx_pack_failures++;
      set_last_error(status, 5);
      drop_front_frame(queue_state);
      continue;
    }

    if (state.data_udp.beginPacket(vibesensor_network::server_ip, kServerDataPort) != 1) {
      status.tx_begin_failures++;
      set_last_error(status, 6);
      break;
    }
    state.data_udp.write(packet, len);
    if (state.data_udp.endPacket() != 1) {
      status.tx_end_failures++;
      set_last_error(status, 7);
      break;
    }
    frame->transmitted = true;
    frame->tx_attempts++;
    frame->last_tx_ms = now_ms;
  }
}

void service_control_rx(TransportState& state,
                        FrameQueueState& queue_state,
                        LedState& led_state,
                        RuntimeStatus& status) {
  int packet_size = state.control_udp.parsePacket();
  if (packet_size <= 0) {
    return;
  }
  uint8_t packet[64];
  const size_t read = read_datagram(state.control_udp, packet, sizeof(packet));
  if (read == 0) {
    return;
  }

  if (packet[0] == vibesensor::kMsgHelloAck) {
    if (!vibesensor::parse_hello_ack(packet, read, state.sensor_id)) {
      status.control_parse_errors++;
      set_last_error(status, 9);
      return;
    }
    state.handshake_complete = true;
    return;
  }

  if (packet[0] == vibesensor::kMsgDataAck) {
    uint32_t last_seq_received = 0;
    bool ok_ack = vibesensor::parse_data_ack(
        packet, read, state.sensor_id, &last_seq_received);
    if (ok_ack) {
      ack_data_frames(queue_state, last_seq_received);
    }
    return;
  }

  uint8_t cmd_id = 0;
  uint32_t cmd_seq = 0;
  uint16_t identify_ms = 0;
  uint64_t server_time_us = 0;
  int64_t applied_offset_us = 0;
  uint32_t round_trip_us = 0;
  bool ok = vibesensor::parse_cmd(packet,
                                  read,
                                  state.sensor_id,
                                  &cmd_id,
                                  &cmd_seq,
                                  &identify_ms,
                                  &server_time_us,
                                  &applied_offset_us,
                                  &round_trip_us);
  if (!ok) {
    status.control_parse_errors++;
    set_last_error(status, 9);
    return;
  }

  if (cmd_id == vibesensor::kCmdIdentify) {
    identify_ms = identify_ms > kMaxIdentifyDurationMs ? kMaxIdentifyDurationMs : identify_ms;
    start_identify(led_state, identify_ms, millis());
    send_ack(state, status, cmd_seq, 0);
  } else if (cmd_id == vibesensor::kCmdSyncClock) {
    const uint64_t device_receive_us = static_cast<uint64_t>(esp_timer_get_time());
    if (round_trip_us > 0) {
      state.clock_offset_us = applied_offset_us;
      status.sync_offset_us = applied_offset_us;
      status.sync_round_trip_us = round_trip_us;
    }
    const uint64_t device_send_us = static_cast<uint64_t>(esp_timer_get_time());
    send_sync_clock_ack(
        state, status, cmd_seq, device_receive_us, device_send_us, 0);
  } else {
    send_ack(state, status, cmd_seq, 2);
  }
}

void service_data_rx(TransportState& state,
                     FrameQueueState& queue_state,
                     RuntimeStatus& status) {
  uint8_t packet[32];
  for (size_t i = 0; i < kMaxDataAckPacketsPerLoop; ++i) {
    int packet_size = state.data_udp.parsePacket();
    if (packet_size <= 0) {
      return;
    }
    const size_t read = read_datagram(state.data_udp, packet, sizeof(packet));
    if (read == 0 || packet[0] != vibesensor::kMsgDataAck) {
      continue;
    }
    uint32_t last_seq_received = 0;
    bool ok_ack = vibesensor::parse_data_ack(
        packet, read, state.sensor_id, &last_seq_received);
    if (ok_ack) {
      ack_data_frames(queue_state, last_seq_received);
    } else {
      status.data_ack_parse_errors++;
      set_last_error(status, 10);
    }
  }
}

}  // namespace vibesensor::runtime
