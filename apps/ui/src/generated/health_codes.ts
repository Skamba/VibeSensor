// Generated from vibesensor.health.verdict (tools/config/generate_health_codes.py)
// Do not edit manually; run make sync-contracts

/** Every entry `/api/health` can list in `degradation_reasons`. */
export const healthDegradationReasons = [
  "analyzing_runs_present",
  "background_task_failures",
  "buffer_overflow_drops",
  "db_corruption_detected",
  "frame_size_mismatch",
  "frames_dropped",
  "last_analysis_failed",
  "parse_errors",
  "persistence_samples_dropped",
  "persistence_write_error",
  "processing_failure:compute_all",
  "processing_failure:evict_sensors",
  "processing_failure:sync_clock",
  "processing_failures",
  "processing_state:degraded",
  "processing_state:fatal",
  "queue_overflow_drops",
  "raw_capture_dropped_chunks",
  "raw_capture_pressure:degraded",
  "raw_capture_pressure:warn",
  "raw_capture_write_errors",
  "sample_rate_mismatch",
  "sensor_rate_mismatch",
  "sensor_timestamp_lag",
  "server_queue_drops",
  "startup_error",
  "startup_state:failed",
  "startup_state:starting",
  "startup_warnings"
] as const;

/** Every key of `/api/health` `subsystems`. */
export const healthSubsystemNames = [
  "database",
  "firmware",
  "hotspot_network",
  "ingest",
  "post_analysis",
  "power",
  "processing",
  "raw_capture",
  "recorder",
  "root_side",
  "runtime",
  "updates",
  "websocket"
] as const;

/** Every entry a subsystem can list in `reason_codes`. */
export const healthSubsystemReasonCodes = [
  "analyzing_runs_present",
  "background_task_failures",
  "buffer_overflow_drops",
  "db_corruption_detected",
  "frame_size_mismatch",
  "frames_dropped",
  "history_db_quarantined",
  "last_analysis_failed",
  "overheated_seen",
  "parse_errors",
  "persistence_samples_dropped",
  "persistence_write_error",
  "processing_failure_category",
  "processing_failures",
  "processing_state_not_ok",
  "queue_overflow_drops",
  "raw_capture_dropped_chunks",
  "raw_capture_pressure",
  "raw_capture_write_errors",
  "root_side_outdated",
  "sample_rate_mismatch",
  "sensor_firmware_outdated",
  "server_queue_drops",
  "startup_error",
  "startup_not_ready",
  "startup_warnings",
  "undervoltage_seen"
] as const;

/** Every `/api/health` `processing_state`. */
export const healthProcessingStates = [
  "degraded",
  "fatal",
  "ok"
] as const;
