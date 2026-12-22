#pragma once

#include <Arduino.h>

// The UDP packets of docs/protocol.md, byte for byte as the server's codec
// packs and parses them (test_protocol_contract).
namespace vibesensor {

constexpr uint8_t kProtoVersion = 1;
constexpr size_t kSensorIdBytes = 6;
constexpr size_t kXyzSampleBytes = 6;  // three int16
// Every packet starts with its type, the protocol version and the sensor id.
constexpr size_t kPacketHeaderBytes = 1 + 1 + kSensorIdBytes;
constexpr size_t kHelloFixedBytes = kPacketHeaderBytes + 2 + 2 + 2 + 1 + 1 + 4 + 1;
constexpr size_t kDataHeaderBytes = kPacketHeaderBytes + 4 + 8 + 2;
constexpr size_t kAckBytes = kPacketHeaderBytes + 4 + 1;
constexpr size_t kAckSyncClockBytes = kAckBytes + 8 + 8;
constexpr size_t kDataAckBytes = kPacketHeaderBytes + 4;
constexpr size_t kHelloAckBytes = kPacketHeaderBytes;
constexpr size_t kCmdHeaderBytes = kPacketHeaderBytes + 1 + 4;
constexpr size_t kCmdIdentifyBytes = kCmdHeaderBytes + 2;
constexpr size_t kCmdSyncClockBytes = kCmdHeaderBytes + 8 + 8 + 4;

enum MessageType : uint8_t {
  kMsgHello = 1,
  kMsgData = 2,
  kMsgCmd = 3,
  kMsgAck = 4,
  kMsgDataAck = 5,
  kMsgHelloAck = 6,
};

enum CommandId : uint8_t {
  kCmdIdentify = 1,
  kCmdSyncClock = 2,
};

struct Command {
  uint8_t id = 0;  // a CommandId, or one this firmware does not know
  uint32_t seq = 0;
  // kCmdIdentify
  uint16_t identify_duration_ms = 0;
  // kCmdSyncClock; the packet's server_time_us is not needed here.
  int64_t applied_offset_us = 0;
  uint32_t round_trip_us = 0;
};

// The pack functions return the packet length. pack_hello and pack_data return
// 0 when it does not fit out_len.

// Name and firmware version are cut to their 32-byte fields. HELLO always
// advertises that this firmware waits for HELLO_ACK before sending DATA.
size_t pack_hello(uint8_t* out,
                  size_t out_len,
                  const uint8_t sensor_id[kSensorIdBytes],
                  uint16_t control_port,
                  uint16_t sample_rate_hz,
                  uint16_t frame_samples,
                  const char* name,
                  const char* firmware_version,
                  uint32_t queue_overflow_drops);

size_t pack_data(uint8_t* out,
                 size_t out_len,
                 const uint8_t sensor_id[kSensorIdBytes],
                 uint32_t seq,
                 uint64_t t0_us,
                 const int16_t* xyz_interleaved,
                 uint16_t sample_count);

size_t pack_ack(uint8_t (&out)[kAckBytes],
                const uint8_t sensor_id[kSensorIdBytes],
                uint32_t cmd_seq,
                uint8_t status);

// A successful ACK (status 0) with the two device times the server syncs with.
size_t pack_ack_sync_clock(uint8_t (&out)[kAckSyncClockBytes],
                           const uint8_t sensor_id[kSensorIdBytes],
                           uint32_t cmd_seq,
                           uint64_t device_receive_us,
                           uint64_t device_send_us);

// The parse functions refuse a packet of another type, protocol version or
// sensor, and one cut short; they ignore trailing bytes.

bool parse_cmd(const uint8_t* data,
               size_t len,
               const uint8_t expected_sensor_id[kSensorIdBytes],
               Command* out);

bool parse_data_ack(const uint8_t* data,
                    size_t len,
                    const uint8_t expected_sensor_id[kSensorIdBytes],
                    uint32_t* out_last_seq_received);

bool parse_hello_ack(const uint8_t* data,
                     size_t len,
                     const uint8_t expected_sensor_id[kSensorIdBytes]);

}  // namespace vibesensor
