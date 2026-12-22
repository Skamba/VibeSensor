#pragma once

#include <Arduino.h>

#include "adxl345.h"
#include "vibesensor_contracts.h"
#include "vibesensor_proto.h"

namespace vibesensor::runtime {

constexpr char kSensorName[] = "vibe-node";

// Build identity fw-<date>+<digest of the build inputs>, defined at build time by
// tools/firmware/firmware_build_version.py (PlatformIO extra script).
#ifndef VIBESENSOR_FIRMWARE_VERSION
#define VIBESENSOR_FIRMWARE_VERSION "0.0.0-dev"
#endif
// The marker lets the release tooling read the version out of firmware.bin
// (tools/release/main_release.py); HELLO sends only the part after it.
#define VIBESENSOR_FIRMWARE_VERSION_MARKER "VIBESENSOR_FIRMWARE_VERSION="
constexpr char kFirmwareVersionTag[] =
    VIBESENSOR_FIRMWARE_VERSION_MARKER VIBESENSOR_FIRMWARE_VERSION;
constexpr const char* kFirmwareVersion =
    kFirmwareVersionTag + (sizeof(VIBESENSOR_FIRMWARE_VERSION_MARKER) - 1);
static_assert(sizeof(VIBESENSOR_FIRMWARE_VERSION) - 1 <= 32,
              "VIBESENSOR_FIRMWARE_VERSION must fit the 32-byte HELLO field");

// Largest DATA datagram. Arduino-ESP32's WiFiUDP (NetworkUDP) buffers at most
// 1460 bytes per packet and sends a longer one as several datagrams, which the
// server rejects (`if (tx_buffer_len == 1460) { endPacket(); ... }` in
// NetworkUdp.cpp). 1460 is also below the 1472-byte UDP payload of an
// MTU-1500 path, so DATA packets are never IP-fragmented.
constexpr size_t kMaxDatagramBytes = 1460;
constexpr size_t kMaxFrameSamples =
    (kMaxDatagramBytes - vibesensor::kDataHeaderBytes) / vibesensor::kXyzSampleBytes;

constexpr uint16_t kSampleRateHz = 800;
constexpr uint16_t kFrameSamples = 80;
constexpr size_t kAxesPerSample = 3;
constexpr uint8_t kAdxlRateCode = adxl345_rate_code(kSampleRateHz);
static_assert(kAdxlRateCode != 0,
              "kSampleRateHz must be an ADXL345 output data rate (25 Hz x 2^n)");
static_assert(kFrameSamples > 0 && kFrameSamples <= kMaxFrameSamples,
              "a DATA packet must fit one WiFiUDP datagram");

constexpr uint16_t kServerDataPort = VS_SERVER_UDP_DATA_PORT;
constexpr uint16_t kServerControlPort = VS_SERVER_UDP_CONTROL_PORT;
constexpr uint16_t kControlPortBase = VS_FIRMWARE_CONTROL_PORT_BASE;

// Frames the queue holds; it shrinks towards the minimum when the heap cannot
// give it that much.
constexpr size_t kFrameQueueLenTarget = 128;
constexpr size_t kFrameQueueLenMin = 16;

constexpr uint32_t kHelloIntervalMs = 2000;

constexpr uint32_t kWifiConnectTimeoutMs = 15000;
constexpr uint8_t kWifiInitialConnectAttempts = 3;
constexpr uint32_t kWifiRetryBackoffMs = 2000;
constexpr uint32_t kWifiRetryIntervalMs = 4000;
// A sensor that lost the hotspot (the Pi rebooting, a brown-out) retries at least
// every 10 s, so it is back within seconds of the hotspot instead of up to a minute.
constexpr uint32_t kWifiRetryIntervalMaxMs = 10000;
constexpr uint32_t kWifiScanIntervalMs = 20000;

#if defined(CONFIG_ARDUINO_RUNNING_CORE)
constexpr int kArduinoLoopTaskCore = CONFIG_ARDUINO_RUNNING_CORE;
#else
constexpr int kArduinoLoopTaskCore = 1;
#endif
// The sampling task runs on the core the loop task does not use; the ESP32-C3
// has only core 0.
#if defined(CONFIG_FREERTOS_UNICORE) && CONFIG_FREERTOS_UNICORE
constexpr int kSamplingTaskCore = 0;
#else
constexpr int kSamplingTaskCore = kArduinoLoopTaskCore == 0 ? 1 : 0;
#endif

// The sampling task drains the whole ADXL345 FIFO every poll. The interval
// varies by +/- the jitter around the base (see sample_timing.h) so
// I2C read bursts do not form a fixed cadence; the longest interval must stay
// well inside the 32-sample FIFO (40 ms at 800 Hz).
constexpr uint32_t kSamplingPollIntervalUs = 10000;
constexpr uint32_t kSamplingPollJitterUs = 5000;
// The sampling task waits at most this long for its poll timer before it polls
// anyway and re-arms the timer (see run_sampling_poll in runtime_sampling.cpp).
constexpr uint32_t kSamplingPollWaitTimeoutMs = 250;
// A sensor that answers I2C but puts nothing in its FIFO for this long has
// stopped sampling: an ADXL345 that browned out on its own (a loose cable)
// comes back from power-on reset in standby with the FIFO bypassed, and reads
// as an empty FIFO with no error. The sampling task then re-initialises it.
// At least 250 ms and 10 sample periods, far beyond the first sample after a
// (re)start (one period plus 1.1 ms) and the longest poll interval.
constexpr uint32_t kSensorNoDataTimeoutUs =
    (10U * (1000000U / kSampleRateHz)) > 250000U ? (10U * (1000000U / kSampleRateHz)) : 250000U;
// Task watchdog timeout for the loop task and the sampling task: a task that
// stops for this long resets the sensor.
constexpr uint32_t kTaskWatchdogTimeoutMs = 15000;
// When the sampling task cannot be started the sensor restarts after this delay.
constexpr uint32_t kSamplingStartFailureRestartDelayMs = 2000;
constexpr size_t kSampleHandoffQueueSamples = static_cast<size_t>(kFrameSamples) * 2U;
constexpr size_t kMaxTxFramesPerLoop = 2;
constexpr size_t kMaxDataAckPacketsPerLoop = 8;
constexpr uint32_t kDataRetransmitIntervalMs = 120;
constexpr uint8_t kDataMaxRetransmits = 4;
// A frame older than this is dropped unsent: a short Wi-Fi drop or stall (a
// reconnect, a Pi 3 Bluetooth scan sharing the radio) keeps its last 3 s of data,
// which the server places by t0_us and the queue (12.8 s) holds easily. The server
// side assumes this bound (``SENSOR_TIMING_MAX_LAG_US``, registry comments).
constexpr uint32_t kDataMaxFrameAgeMs = 3000;
constexpr uint32_t kStatusReportIntervalMs = 10000;
constexpr uint16_t kMaxIdentifyDurationMs = 10000;
constexpr uint8_t kSensorReinitErrorThreshold = 3;
constexpr uint32_t kSensorReinitCooldownMs = 5000;

static_assert(kSamplingPollJitterUs < kSamplingPollIntervalUs,
              "sampling poll jitter must stay below the poll interval");
static_assert(static_cast<uint64_t>(kSamplingPollIntervalUs + kSamplingPollJitterUs) *
                      kSampleRateHz <=
                  16ULL * 1000000ULL,
              "the longest sampling poll interval must stay within half the ADXL345 FIFO");
static_assert(static_cast<uint64_t>(kSamplingPollWaitTimeoutMs) * 1000ULL >=
                  4ULL * (kSamplingPollIntervalUs + kSamplingPollJitterUs),
              "the sampling poll wait timeout must stay well above the longest poll interval");
static_assert(kSamplingPollWaitTimeoutMs * 4U <= kTaskWatchdogTimeoutMs,
              "the sampling poll wait timeout must stay well below the task watchdog timeout");
static_assert(static_cast<uint64_t>(kSensorNoDataTimeoutUs) >=
                  4ULL * (kSamplingPollIntervalUs + kSamplingPollJitterUs) +
                      4ULL * (1000000ULL / kSampleRateHz),
              "the no-data timeout must stay well above a poll interval and a sample period");

constexpr int kI2cSdaPin = 26;
constexpr int kI2cSclPin = 32;
constexpr uint8_t kAdxlI2cAddr = 0x53;

#ifndef LED_BUILTIN
constexpr int kLedPin = 27;
#else
constexpr int kLedPin = LED_BUILTIN;
#endif
constexpr uint16_t kLedPixels = 1;
constexpr uint16_t kIdentifyBlinkPeriodMs = 300;
constexpr uint8_t kIdentifyBrightness = 64;

}  // namespace vibesensor::runtime
