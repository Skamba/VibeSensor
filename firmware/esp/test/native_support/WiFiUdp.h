#pragma once

#include <cstdint>
#include <deque>
#include <initializer_list>
#include <vector>

#include "Arduino.h"

// Mirrors the datagram handling of Arduino-ESP32 3.3.12
// (libraries/Network/src/NetworkUdp.cpp; WiFiUdp.h is `typedef NetworkUDP WiFiUDP;`):
//
//   size_t NetworkUDP::write(uint8_t data) {
//     ...
//     if (tx_buffer_len == 1460) {
//       endPacket();
//       tx_buffer_len = 0;
//     }
//     tx_buffer[tx_buffer_len++] = data;
//     return 1;
//   }
//
// A packet longer than 1460 bytes leaves as a 1460-byte datagram followed by
// the rest, each its own datagram.
//
//   int NetworkUDP::parsePacket() {
//     if (rx_buffer) {
//       return 0;
//     }
//     ...
//     if ((len = recvfrom(udp_server, buf, 1460, MSG_DONTWAIT, ...)) == -1) {
//
//   int NetworkUDP::read(char *buffer, size_t len) {
//     if (!rx_buffer) {
//       return 0;
//     }
//     int out = rx_buffer->read(buffer, len);
//     if (!rx_buffer->available()) {
//       cbuf *b = rx_buffer;
//       rx_buffer = 0;
//       delete b;
//     }
//     return out;
//   }
//
//   void NetworkUDP::clear() {
//     if (!rx_buffer) {
//       return;
//     }
//     cbuf *b = rx_buffer;
//     rx_buffer = 0;
//     delete b;
//   }
//
// A datagram whose bytes are not all read stays buffered, and parsePacket()
// reports no new datagram until it is read to the end or clear()ed.
class WiFiUDP {
 public:
  static constexpr size_t kCoreBufferBytes = 1460;

  struct SentPacket {
    IPAddress ip;
    uint16_t port = 0;
    std::vector<uint8_t> payload;
  };

  int begin(uint16_t port) {
    begin_port = port;
    return 1;
  }

  void reset() {
    begin_port = 0;
    sent_packets.clear();
    incoming_packets_.clear();
    rx_buffer_.clear();
    begin_packet_results_.clear();
    end_packet_results_.clear();
    active_payload_.clear();
    packet_open_ = false;
  }

  void setBeginPacketResults(std::initializer_list<int> results) {
    begin_packet_results_ = std::deque<int>(results.begin(), results.end());
  }

  void setEndPacketResults(std::initializer_list<int> results) {
    end_packet_results_ = std::deque<int>(results.begin(), results.end());
  }

  int beginPacket(const IPAddress& ip, uint16_t port) {
    active_ip_ = ip;
    active_port_ = port;
    active_payload_.clear();
    const int result = begin_packet_results_.empty() ? 1 : begin_packet_results_.front();
    if (!begin_packet_results_.empty()) {
      begin_packet_results_.pop_front();
    }
    packet_open_ = (result == 1);
    return result;
  }

  size_t write(const uint8_t* data, size_t len) {
    if (!packet_open_) {
      return 0;
    }
    for (size_t i = 0; i < len; ++i) {
      if (active_payload_.size() == kCoreBufferBytes) {
        // The core sends the full buffer as its own datagram and starts over.
        send_active_payload();
        active_payload_.clear();
      }
      active_payload_.push_back(data[i]);
    }
    return len;
  }

  int endPacket() {
    const int result = end_packet_results_.empty() ? 1 : end_packet_results_.front();
    if (!end_packet_results_.empty()) {
      end_packet_results_.pop_front();
    }
    if (packet_open_ && result == 1) {
      send_active_payload();
    }
    packet_open_ = false;
    active_payload_.clear();
    return result;
  }

  void queueIncoming(const uint8_t* data, size_t len) {
    incoming_packets_.push_back(std::vector<uint8_t>(data, data + len));
  }

  int parsePacket() {
    if (!rx_buffer_.empty() || incoming_packets_.empty()) {
      return 0;
    }
    std::vector<uint8_t> packet = incoming_packets_.front();
    incoming_packets_.pop_front();
    if (packet.size() > kCoreBufferBytes) {
      packet.resize(kCoreBufferBytes);  // recvfrom(udp_server, buf, 1460, ...)
    }
    rx_buffer_.assign(packet.begin(), packet.end());
    return static_cast<int>(packet.size());
  }

  int read(uint8_t* buffer, size_t len) {
    size_t copied = 0;
    while (copied < len && !rx_buffer_.empty()) {
      buffer[copied++] = rx_buffer_.front();
      rx_buffer_.pop_front();
    }
    return static_cast<int>(copied);
  }

  void clear() { rx_buffer_.clear(); }

  // Bytes of the current datagram not read yet.
  size_t unread_bytes() const { return rx_buffer_.size(); }

  uint16_t begin_port = 0;
  std::vector<SentPacket> sent_packets;

 private:
  void send_active_payload() {
    SentPacket packet;
    packet.ip = active_ip_;
    packet.port = active_port_;
    packet.payload = active_payload_;
    sent_packets.push_back(packet);
  }

  std::deque<std::vector<uint8_t>> incoming_packets_;
  std::deque<uint8_t> rx_buffer_;
  std::deque<int> begin_packet_results_;
  std::deque<int> end_packet_results_;
  IPAddress active_ip_;
  uint16_t active_port_ = 0;
  std::vector<uint8_t> active_payload_;
  bool packet_open_ = false;
};
