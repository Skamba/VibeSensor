#pragma once

#include <Arduino.h>

#include "adxl345.h"
#include "reliability.h"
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
// Override (smaller only) via build_flags: -D VIBESENSOR_MAX_UDP_PAYLOAD=<bytes>
constexpr size_t kWifiUdpPacketBufferBytes = 1460;
#ifndef VIBESENSOR_MAX_UDP_PAYLOAD
#define VIBESENSOR_MAX_UDP_PAYLOAD 1460
#endif
constexpr size_t kMaxDatagramBytes = static_cast<size_t>(VIBESENSOR_MAX_UDP_PAYLOAD);
static_assert(kMaxDatagramBytes <= kWifiUdpPacketBufferBytes,
              "VIBESENSOR_MAX_UDP_PAYLOAD must fit WiFiUDP's 1460-byte packet buffer");

#ifndef VIBESENSOR_SAMPLE_RATE_HZ
#define VIBESENSOR_SAMPLE_RATE_HZ 800
#endif
#ifndef VIBESENSOR_FRAME_SAMPLES
#define VIBESENSOR_FRAME_SAMPLES 80
#endif
#ifndef VIBESENSOR_SERVER_DATA_PORT
#define VIBESENSOR_SERVER_DATA_PORT VS_SERVER_UDP_DATA_PORT
#endif
#ifndef VIBESENSOR_SERVER_CONTROL_PORT
#define VIBESENSOR_SERVER_CONTROL_PORT VS_SERVER_UDP_CONTROL_PORT
#endif
#ifndef VIBESENSOR_CONTROL_PORT_BASE
#define VIBESENSOR_CONTROL_PORT_BASE VS_FIRMWARE_CONTROL_PORT_BASE
#endif

constexpr uint16_t kSampleRateMinHz = 25;
constexpr uint16_t kSampleRateMaxHz = 3200;
constexpr uint16_t kConfiguredSampleRateHz = static_cast<uint16_t>(VIBESENSOR_SAMPLE_RATE_HZ);
constexpr uint16_t kSampleRateHz = vibesensor::reliability::clamp_sample_rate(
    kConfiguredSampleRateHz, kSampleRateMinHz, kSampleRateMaxHz);
constexpr uint16_t kFrameSamplesMaxByDatagram =
    vibesensor::reliability::max_frame_samples(kMaxDatagramBytes, vibesensor::kDataHeaderBytes);
constexpr uint16_t kConfiguredFrameSamples = static_cast<uint16_t>(VIBESENSOR_FRAME_SAMPLES);
constexpr uint16_t kFrameSamples = vibesensor::reliability::clamp_frame_samples(
    kConfiguredFrameSamples, kMaxDatagramBytes, vibesensor::kDataHeaderBytes);
constexpr uint16_t kServerDataPort = static_cast<uint16_t>(VIBESENSOR_SERVER_DATA_PORT);
constexpr uint16_t kServerControlPort = static_cast<uint16_t>(VIBESENSOR_SERVER_CONTROL_PORT);
constexpr uint16_t kControlPortBase = static_cast<uint16_t>(VIBESENSOR_CONTROL_PORT_BASE);
constexpr size_t kAxesPerSample = 3;

#ifndef VIBESENSOR_FRAME_QUEUE_LEN_TARGET
#define VIBESENSOR_FRAME_QUEUE_LEN_TARGET 128
#endif
#ifndef VIBESENSOR_FRAME_QUEUE_LEN_MIN
#define VIBESENSOR_FRAME_QUEUE_LEN_MIN 16
#endif
constexpr size_t kFrameQueueLenTarget = static_cast<size_t>(VIBESENSOR_FRAME_QUEUE_LEN_TARGET);
constexpr size_t kFrameQueueLenMin = static_cast<size_t>(VIBESENSOR_FRAME_QUEUE_LEN_MIN);

constexpr uint32_t kHelloIntervalMs = 2000;

#ifndef VIBESENSOR_WIFI_CONNECT_TIMEOUT_MS
#define VIBESENSOR_WIFI_CONNECT_TIMEOUT_MS 15000
#endif
#ifndef VIBESENSOR_WIFI_RETRY_BACKOFF_MS
#define VIBESENSOR_WIFI_RETRY_BACKOFF_MS 2000
#endif
#ifndef VIBESENSOR_WIFI_RETRY_INTERVAL_MS
#define VIBESENSOR_WIFI_RETRY_INTERVAL_MS 4000
#endif
#ifndef VIBESENSOR_WIFI_INITIAL_CONNECT_ATTEMPTS
#define VIBESENSOR_WIFI_INITIAL_CONNECT_ATTEMPTS 3
#endif
constexpr uint32_t kWifiConnectTimeoutMs = static_cast<uint32_t>(VIBESENSOR_WIFI_CONNECT_TIMEOUT_MS);
constexpr uint32_t kWifiRetryBackoffMs = static_cast<uint32_t>(VIBESENSOR_WIFI_RETRY_BACKOFF_MS);
constexpr uint32_t kWifiRetryIntervalMs = static_cast<uint32_t>(VIBESENSOR_WIFI_RETRY_INTERVAL_MS);
constexpr uint8_t kWifiInitialConnectAttempts =
    static_cast<uint8_t>(VIBESENSOR_WIFI_INITIAL_CONNECT_ATTEMPTS);

#if defined(CONFIG_FREERTOS_UNICORE) && CONFIG_FREERTOS_UNICORE
constexpr int kRuntimeCoreCount = 1;
#else
constexpr int kRuntimeCoreCount = 2;
#endif

#if defined(CONFIG_ARDUINO_RUNNING_CORE)
constexpr int kArduinoLoopTaskCore = CONFIG_ARDUINO_RUNNING_CORE;
#elif defined(ARDUINO_RUNNING_CORE)
constexpr int kArduinoLoopTaskCore = ARDUINO_RUNNING_CORE;
#else
constexpr int kArduinoLoopTaskCore = 1;
#endif

constexpr int kSamplingTaskFallbackCore = 0;

constexpr int preferred_sampling_task_core(int loop_task_core,
                                           int runtime_core_count,
                                           int fallback_core = kSamplingTaskFallbackCore) {
  return (runtime_core_count <= 1)
             ? ((loop_task_core >= 0) ? loop_task_core : 0)
             : ((loop_task_core == 0) ? 1 : ((loop_task_core == 1) ? 0 : fallback_core));
}

constexpr int kDefaultSamplingTaskCore =
    preferred_sampling_task_core(kArduinoLoopTaskCore, kRuntimeCoreCount);

#ifndef VIBESENSOR_SAMPLING_TASK_CORE
#define VIBESENSOR_SAMPLING_TASK_CORE kDefaultSamplingTaskCore
#endif
constexpr int kSamplingTaskCore = VIBESENSOR_SAMPLING_TASK_CORE;

// The sampling task drains the whole ADXL345 FIFO every poll. The interval
// varies by +/- the jitter around the base (see sample_timing.h) so
// I2C read bursts do not form a fixed cadence; the longest interval must stay
// well inside the 32-sample FIFO (40 ms at 800 Hz).
#ifndef VIBESENSOR_SAMPLING_POLL_INTERVAL_US
#define VIBESENSOR_SAMPLING_POLL_INTERVAL_US 10000
#endif
#ifndef VIBESENSOR_SAMPLING_POLL_JITTER_US
#define VIBESENSOR_SAMPLING_POLL_JITTER_US 5000
#endif
constexpr uint32_t kSamplingPollIntervalUs =
    static_cast<uint32_t>(VIBESENSOR_SAMPLING_POLL_INTERVAL_US);
constexpr uint32_t kSamplingPollJitterUs = static_cast<uint32_t>(VIBESENSOR_SAMPLING_POLL_JITTER_US);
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
constexpr uint8_t kAdxlRateCode = adxl345_rate_code(kSampleRateHz);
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
// A sensor that lost the hotspot (the Pi rebooting, a brown-out) retries at least
// every 10 s, so it is back within seconds of the hotspot instead of up to a minute.
constexpr uint32_t kWifiRetryIntervalMaxMs = 10000;

#ifndef VIBESENSOR_WIFI_SCAN_INTERVAL_MS
#define VIBESENSOR_WIFI_SCAN_INTERVAL_MS 20000
#endif
constexpr uint32_t kWifiScanIntervalMs = static_cast<uint32_t>(VIBESENSOR_WIFI_SCAN_INTERVAL_MS);

static_assert(VIBESENSOR_SAMPLE_RATE_HZ > 0, "VIBESENSOR_SAMPLE_RATE_HZ must be > 0");
static_assert(VIBESENSOR_FRAME_SAMPLES > 0, "VIBESENSOR_FRAME_SAMPLES must be > 0");
static_assert(VIBESENSOR_FRAME_QUEUE_LEN_MIN > 0,
              "VIBESENSOR_FRAME_QUEUE_LEN_MIN must be > 0");
static_assert(VIBESENSOR_FRAME_QUEUE_LEN_TARGET >= VIBESENSOR_FRAME_QUEUE_LEN_MIN,
              "VIBESENSOR_FRAME_QUEUE_LEN_TARGET must be >= VIBESENSOR_FRAME_QUEUE_LEN_MIN");
static_assert(VIBESENSOR_WIFI_INITIAL_CONNECT_ATTEMPTS > 0,
              "VIBESENSOR_WIFI_INITIAL_CONNECT_ATTEMPTS must be > 0");
static_assert(kFrameSamplesMaxByDatagram > 0, "kMaxDatagramBytes too small for protocol");
static_assert(kRuntimeCoreCount > 0, "runtime must expose at least one core");
static_assert(kArduinoLoopTaskCore >= -1 && kArduinoLoopTaskCore < kRuntimeCoreCount,
              "Arduino loop task core must be -1 (no affinity) or within the runtime core range");
static_assert(kSamplingTaskCore >= 0 && kSamplingTaskCore < kRuntimeCoreCount,
              "sampling task core must be inside the runtime core range");
static_assert(kDefaultSamplingTaskCore >= 0 && kDefaultSamplingTaskCore < kRuntimeCoreCount,
              "default sampling task core must be inside the runtime core range");
static_assert(kAdxlRateCode != 0,
              "VIBESENSOR_SAMPLE_RATE_HZ must be an ADXL345 output data rate (25 Hz x 2^n)");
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
static_assert(kSampleHandoffQueueSamples >= static_cast<size_t>(kFrameSamples),
              "sample handoff queue must hold at least one frame of samples");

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
