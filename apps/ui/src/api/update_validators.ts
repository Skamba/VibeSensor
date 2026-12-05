import * as v from "valibot";

import type {
  HealthStatusPayload,
  UpdateIssue,
  UpdateStatusPayload,
  UsbInternetStatusPayload,
} from "./types";
import {
  type AcceptsEveryContractValue,
  parseRuntimeBoundary,
} from "../runtime_boundary_validation";

const finiteNumberSchema = v.pipe(v.number(), v.finite());
const integerSchema = v.pipe(finiteNumberSchema, v.integer());
const nullableStringSchema = v.nullable(v.string());
const nullableFiniteNumberSchema = v.nullable(finiteNumberSchema);

const updateStateSchema = v.picklist(["idle", "running", "success", "failed"]);
const updateTransportSchema = v.picklist(["wifi", "usb_internet"]);
const updatePhaseSchema = v.picklist([
  "idle",
  "validating",
  "stopping_hotspot",
  "connecting_wifi",
  "connecting_usb_internet",
  "checking",
  "downloading",
  "installing",
  "restoring_hotspot",
  "done",
]);
const healthStatusSchema = v.picklist(["ok", "warn", "degraded"]);
const expectedFrameLossSchema = v.nullable(
  v.picklist(["stream_start", "bluetooth_scan", "bluetooth_pairing"]),
);
const subsystemHealthStatusSchema = v.picklist([
  "ready",
  "degraded",
  "unhealthy",
]);
const rawCapturePressureStateSchema = v.picklist(["ok", "warn", "degraded"]);
const sensorTimingStateSchema = v.picklist([
  "unknown",
  "ok",
  "timestamp_lag",
  "rate_mismatch",
]);

const stringMapSchema = v.record(v.string(), v.string());
const integerMapSchema = v.record(v.string(), integerSchema);

const updateIssueSchema = v.looseObject({
  detail: v.string(),
  message: v.string(),
  phase: v.string(),
});

const updateRuntimeSchema = v.looseObject({
  assets_verified: v.boolean(),
  commit: v.string(),
  has_packaged_static: v.boolean(),
  static_assets_hash: v.string(),
  static_build_commit: v.string(),
  static_build_source_hash: v.string(),
  ui_source_hash: v.string(),
  version: v.string(),
});

const updateStatusPayloadSchema = v.looseObject({
  exit_code: v.optional(v.nullable(integerSchema)),
  finished_at: v.optional(nullableFiniteNumberSchema),
  issues: v.array(updateIssueSchema),
  last_success_at: v.optional(nullableFiniteNumberSchema),
  log_tail: v.array(v.string()),
  phase: updatePhaseSchema,
  phase_elapsed_s: v.optional(nullableFiniteNumberSchema),
  phase_started_at: v.optional(nullableFiniteNumberSchema),
  runtime: updateRuntimeSchema,
  ssid: v.optional(nullableStringSchema),
  started_at: v.optional(nullableFiniteNumberSchema),
  state: updateStateSchema,
  transport: updateTransportSchema,
  updated_at: v.optional(nullableFiniteNumberSchema),
  uplink_interface: v.optional(nullableStringSchema),
});

const usbInternetStatusPayloadSchema = v.looseObject({
  connection_name: v.optional(nullableStringSchema),
  detected: v.boolean(),
  diagnostic: v.string(),
  driver: v.optional(nullableStringSchema),
  gateway: v.optional(nullableStringSchema),
  has_default_route: v.boolean(),
  interface_name: v.optional(nullableStringSchema),
  ipv4_addresses: v.array(v.string()),
  usable: v.boolean(),
});

const healthDataLossSchema = v.looseObject({
  affected_sensors: integerSchema,
  buffer_overflow_drops: integerSchema,
  frames_dropped: integerSchema,
  parse_errors: integerSchema,
  queue_overflow_drops: integerSchema,
  server_queue_drops: integerSchema,
  tracked_sensors: integerSchema,
});

const healthRecentDataLossSchema = v.looseObject({
  window_s: integerSchema,
  frame_loss_sensors: integerSchema,
  frames_dropped: integerSchema,
  expected_frames_dropped: integerSchema,
  buffer_overflow_drops: integerSchema,
  queue_overflow_drops: integerSchema,
  server_queue_drops: integerSchema,
  parse_errors: integerSchema,
});

const healthIntakeStatsSchema = v.looseObject({
  last_compute_all_duration_s: finiteNumberSchema,
  last_compute_duration_s: finiteNumberSchema,
  last_ingest_duration_s: finiteNumberSchema,
  total_compute_calls: integerSchema,
  total_ingested_samples: integerSchema,
});

const healthPersistenceSchema = v.looseObject({
  analysis_active_run_id: nullableStringSchema,
  analysis_elapsed_s: nullableFiniteNumberSchema,
  analysis_in_progress: v.boolean(),
  analysis_queue_depth: integerSchema,
  analysis_queue_max_depth: integerSchema,
  analysis_queue_oldest_age_s: nullableFiniteNumberSchema,
  analysis_started_at: nullableFiniteNumberSchema,
  analyzing_oldest_age_s: nullableFiniteNumberSchema,
  analyzing_run_count: integerSchema,
  last_completed_run_error: nullableStringSchema,
  last_completed_run_id: nullableStringSchema,
  samples_dropped: integerSchema,
  samples_written: integerSchema,
  write_error: nullableStringSchema,
});

const healthUdpIngestSchema = v.looseObject({
  dropped_datagrams: integerSchema,
  enqueued_datagrams: integerSchema,
  last_ack_latency_ms: finiteNumberSchema,
  last_packet_queue_age_ms: finiteNumberSchema,
  max_ack_latency_ms: finiteNumberSchema,
  max_packet_queue_age_ms: finiteNumberSchema,
  processed_datagrams: integerSchema,
  queue_depth: integerSchema,
  queue_max_depth: integerSchema,
});

const healthRawCaptureSchema = v.looseObject({
  dropped_chunks: integerSchema,
  pressure_state: rawCapturePressureStateSchema,
  queue_depth: integerSchema,
  queue_max_depth: integerSchema,
  write_error_chunks: integerSchema,
});

const healthWsPublishSchema = v.looseObject({
  active_connections: integerSchema,
  last_publish_duration_ms: finiteNumberSchema,
  max_publish_duration_ms: finiteNumberSchema,
  total_publish_ticks: integerSchema,
});

const healthIngestSensorSchema = v.looseObject({
  advertised_sample_rate_hz: integerSchema,
  sensor_id: v.string(),
  duplicates_received: integerSchema,
  effective_sample_rate_hz: nullableFiniteNumberSchema,
  estimated_ingest_hz: finiteNumberSchema,
  firmware_status: v.picklist(["current", "outdated", "unknown"]),
  firmware_version: v.string(),
  expected_frames_dropped: integerSchema,
  frames_dropped: integerSchema,
  last_ack_latency_ms: finiteNumberSchema,
  last_packet_queue_age_ms: finiteNumberSchema,
  last_expected_loss_reason: expectedFrameLossSchema,
  late_packets: integerSchema,
  parse_errors: integerSchema,
  processed_packets: integerSchema,
  processed_samples: integerSchema,
  queue_overflow_drops: integerSchema,
  server_queue_drops: integerSchema,
  timing_min_lag_ms: nullableFiniteNumberSchema,
  timing_state: sensorTimingStateSchema,
});

const healthIngestSchema = v.looseObject({
  sensors: v.array(healthIngestSensorSchema),
  raw_capture: healthRawCaptureSchema,
  udp: healthUdpIngestSchema,
  ws_publish: healthWsPublishSchema,
});

const healthSubsystemSchema = v.looseObject({
  reason_codes: v.array(v.string()),
  status: subsystemHealthStatusSchema,
});

const healthRootSideSchema = v.looseObject({
  expected_digest: v.string(),
  installed_digest: nullableStringSchema,
  state: v.picklist(["current", "outdated", "not_installed"]),
});

const temperatureStateSchema = v.picklist(["unknown", "normal", "warm", "hot"]);

const healthPowerSchema = v.looseObject({
  hottest_state_seen: temperatureStateSchema,
  temperature_c: v.nullable(finiteNumberSchema),
  temperature_state: temperatureStateSchema,
  undervoltage_now: v.nullable(v.boolean()),
  undervoltage_seen: v.boolean(),
});

const healthStatusPayloadSchema = v.looseObject({
  background_task_failures: stringMapSchema,
  data_loss: healthDataLossSchema,
  db_corruption_detected: v.boolean(),
  db_last_write_duration_s: finiteNumberSchema,
  db_max_write_duration_s: finiteNumberSchema,
  degradation_reasons: v.array(v.string()),
  frame_size_mismatch_count: integerSchema,
  history_db_quarantined: v.array(v.string()),
  ingest: healthIngestSchema,
  intake_stats: healthIntakeStatsSchema,
  max_tick_duration_s: finiteNumberSchema,
  persistence: healthPersistenceSchema,
  power: healthPowerSchema,
  processing_failure_categories: integerMapSchema,
  processing_failures: integerSchema,
  processing_last_failure: nullableStringSchema,
  recent_data_loss: healthRecentDataLossSchema,
  processing_state: v.string(),
  root_side: healthRootSideSchema,
  sample_rate_mismatch_count: integerSchema,
  startup_error: nullableStringSchema,
  startup_phase: v.string(),
  startup_state: v.string(),
  startup_warnings: v.array(v.string()),
  status: healthStatusSchema,
  subsystems: v.record(v.string(), healthSubsystemSchema),
  tick_count: integerSchema,
  tick_duration_s: finiteNumberSchema,
});

export function parseUpdateStatusPayload(
  payload: unknown,
): UpdateStatusPayload {
  return parseRuntimeBoundary({
    boundary: "update status response",
    payload,
    schema: updateStatusPayloadSchema,
  });
}

export function parseUsbInternetStatusPayload(
  payload: unknown,
): UsbInternetStatusPayload {
  return parseRuntimeBoundary({
    boundary: "USB internet status response",
    payload,
    schema: usbInternetStatusPayloadSchema,
  });
}

export function parseHealthStatusPayload(
  payload: unknown,
): HealthStatusPayload {
  return parseRuntimeBoundary({
    boundary: "health status response",
    payload,
    schema: healthStatusPayloadSchema,
  });
}

void (updateIssueSchema satisfies v.GenericSchema<UpdateIssue>);
void (updateStatusPayloadSchema satisfies v.GenericSchema<UpdateStatusPayload>);
void (usbInternetStatusPayloadSchema satisfies v.GenericSchema<UsbInternetStatusPayload>);
void (healthStatusPayloadSchema satisfies v.GenericSchema<HealthStatusPayload>);
void (true satisfies AcceptsEveryContractValue<
  typeof updateIssueSchema,
  UpdateIssue
>);
void (true satisfies AcceptsEveryContractValue<
  typeof updateStatusPayloadSchema,
  UpdateStatusPayload
>);
void (true satisfies AcceptsEveryContractValue<
  typeof usbInternetStatusPayloadSchema,
  UsbInternetStatusPayload
>);
void (true satisfies AcceptsEveryContractValue<
  typeof healthStatusPayloadSchema,
  HealthStatusPayload
>);
