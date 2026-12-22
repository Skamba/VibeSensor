#include "vibesensor_proto.h"

#include <cstring>

namespace vibesensor {
namespace {

constexpr size_t kHelloNameMaxBytes = 32;
constexpr size_t kFirmwareVersionMaxBytes = 32;
constexpr uint8_t kHelloCapExplicitAck = 1 << 0;

// The write_* functions append at `out` and return the position after it.

uint8_t* write_bytes(uint8_t* out, const void* src, size_t len) {
  memcpy(out, src, len);
  return out + len;
}

// Little-endian, the low `sizeof(T)` bytes of `value`.
template <typename T>
uint8_t* write_le(uint8_t* out, T value) {
  for (size_t i = 0; i < sizeof(T); ++i) {
    out[i] = static_cast<uint8_t>((value >> (8 * i)) & 0xFF);
  }
  return out + sizeof(T);
}

uint8_t* write_header(uint8_t* out, MessageType type, const uint8_t* sensor_id) {
  *out++ = type;
  *out++ = kProtoVersion;
  return write_bytes(out, sensor_id, kSensorIdBytes);
}

template <typename T>
T read_le(const uint8_t* src) {
  T value = 0;
  for (size_t i = 0; i < sizeof(T); ++i) {
    value = static_cast<T>(value | (static_cast<T>(src[i]) << (8 * i)));
  }
  return value;
}

bool is_packet_for(const uint8_t* data,
                   size_t len,
                   MessageType type,
                   size_t min_len,
                   const uint8_t* sensor_id) {
  return len >= min_len && data[0] == type && data[1] == kProtoVersion &&
         memcmp(data + 2, sensor_id, kSensorIdBytes) == 0;
}

}  // namespace

size_t pack_hello(uint8_t* out,
                  size_t out_len,
                  const uint8_t sensor_id[kSensorIdBytes],
                  uint16_t control_port,
                  uint16_t sample_rate_hz,
                  uint16_t frame_samples,
                  const char* name,
                  const char* firmware_version,
                  uint32_t queue_overflow_drops) {
  const size_t name_len = strnlen(name, kHelloNameMaxBytes);
  const size_t fw_len = strnlen(firmware_version, kFirmwareVersionMaxBytes);
  if (out_len < kHelloFixedBytes + name_len + fw_len) {
    return 0;
  }
  uint8_t* p = write_header(out, kMsgHello, sensor_id);
  p = write_le(p, control_port);
  p = write_le(p, sample_rate_hz);
  p = write_le(p, frame_samples);
  *p++ = static_cast<uint8_t>(name_len);
  p = write_bytes(p, name, name_len);
  *p++ = static_cast<uint8_t>(fw_len);
  p = write_bytes(p, firmware_version, fw_len);
  p = write_le(p, queue_overflow_drops);
  *p++ = kHelloCapExplicitAck;
  return static_cast<size_t>(p - out);
}

size_t pack_data(uint8_t* out,
                 size_t out_len,
                 const uint8_t sensor_id[kSensorIdBytes],
                 uint32_t seq,
                 uint64_t t0_us,
                 const int16_t* xyz_interleaved,
                 uint16_t sample_count) {
  const size_t payload_len = static_cast<size_t>(sample_count) * kXyzSampleBytes;
  if (out_len < kDataHeaderBytes + payload_len) {
    return 0;
  }
  uint8_t* p = write_header(out, kMsgData, sensor_id);
  p = write_le(p, seq);
  p = write_le(p, t0_us);
  p = write_le(p, sample_count);
  // The ESP32 is little-endian, as the int16 samples are on the wire.
  p = write_bytes(p, xyz_interleaved, payload_len);
  return static_cast<size_t>(p - out);
}

size_t pack_ack(uint8_t (&out)[kAckBytes],
                const uint8_t sensor_id[kSensorIdBytes],
                uint32_t cmd_seq,
                uint8_t status) {
  uint8_t* p = write_header(out, kMsgAck, sensor_id);
  p = write_le(p, cmd_seq);
  *p = status;
  return kAckBytes;
}

size_t pack_ack_sync_clock(uint8_t (&out)[kAckSyncClockBytes],
                           const uint8_t sensor_id[kSensorIdBytes],
                           uint32_t cmd_seq,
                           uint64_t device_receive_us,
                           uint64_t device_send_us) {
  uint8_t* p = write_header(out, kMsgAck, sensor_id);
  p = write_le(p, cmd_seq);
  *p++ = 0;  // status
  p = write_le(p, device_receive_us);
  write_le(p, device_send_us);
  return kAckSyncClockBytes;
}

bool parse_cmd(const uint8_t* data,
               size_t len,
               const uint8_t expected_sensor_id[kSensorIdBytes],
               Command* out) {
  if (!is_packet_for(data, len, kMsgCmd, kCmdHeaderBytes, expected_sensor_id)) {
    return false;
  }
  out->id = data[kPacketHeaderBytes];
  out->seq = read_le<uint32_t>(data + kPacketHeaderBytes + 1);
  const uint8_t* body = data + kCmdHeaderBytes;
  if (out->id == kCmdIdentify) {
    if (len < kCmdIdentifyBytes) {
      return false;
    }
    out->identify_duration_ms = read_le<uint16_t>(body);
  } else if (out->id == kCmdSyncClock) {
    if (len < kCmdSyncClockBytes) {
      return false;
    }
    out->applied_offset_us = static_cast<int64_t>(read_le<uint64_t>(body + 8));
    out->round_trip_us = read_le<uint32_t>(body + 16);
  }
  return true;
}

bool parse_data_ack(const uint8_t* data,
                    size_t len,
                    const uint8_t expected_sensor_id[kSensorIdBytes],
                    uint32_t* out_last_seq_received) {
  if (!is_packet_for(data, len, kMsgDataAck, kDataAckBytes, expected_sensor_id)) {
    return false;
  }
  *out_last_seq_received = read_le<uint32_t>(data + kPacketHeaderBytes);
  return true;
}

bool parse_hello_ack(const uint8_t* data,
                     size_t len,
                     const uint8_t expected_sensor_id[kSensorIdBytes]) {
  return is_packet_for(data, len, kMsgHelloAck, kHelloAckBytes, expected_sensor_id);
}

}  // namespace vibesensor
