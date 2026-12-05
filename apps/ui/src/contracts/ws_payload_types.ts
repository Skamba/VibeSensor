// Generated from vibesensor.cli.ws_schema_export
// Do not edit manually; run make sync-contracts

export interface components {
    schemas: {
        LiveWsPayload: {
            rotational_speeds: components["schemas"]["RotationalSpeedsPayload"] | null;
            schema_version: string;
            selected_sensor_id: string | null;
            sensors: components["schemas"]["SensorApiRow"][];
            server_time: string;
            spectra?: components["schemas"]["SpectraPayload"];
            speed_mps: number | null;
        };
        FirmwareStatus: "current" | "outdated" | "unknown";
        OrderBandPayload: {
            center_hz: number;
            code: string;
            firing?: boolean;
            heard_at?: string[];
            key: string;
            tolerance: number;
        };
        RotationalSpeedMode: "calculated" | "measured";
        RotationalSpeedReason: "missing_tire" | "missing_final_drive" | "missing_gear_ratio" | "speed_unavailable";
        RotationalSpeedValuePayload: {
            mode: components["schemas"]["RotationalSpeedMode"] | null;
            reason: components["schemas"]["RotationalSpeedReason"] | null;
            rpm: number | null;
        };
        RotationalSpeedsPayload: {
            basis_speed_source: string | null;
            driveshaft: components["schemas"]["RotationalSpeedValuePayload"];
            engine: components["schemas"]["RotationalSpeedValuePayload"];
            order_bands: components["schemas"]["OrderBandPayload"][] | null;
            wheel: components["schemas"]["RotationalSpeedValuePayload"];
        };
        SensorApiRow: {
            connected: boolean;
            dropped_frames: number;
            firmware_status: components["schemas"]["FirmwareStatus"];
            firmware_version: string;
            frame_loss_recent: boolean;
            frame_samples: number;
            frames_total: number;
            id: string;
            last_seen_age_ms: number | null;
            location_code: string;
            mac_address: string;
            name: string;
            sample_rate_hz: number;
        };
        SpectraPayload: {
            frame_fingerprint?: string;
            freq?: number[];
            sensors?: {
                [key: string]: components["schemas"]["SpectrumSeriesPayload"];
            };
        };
        SpectrumSeriesPayload: {
            combined_spectrum_amp_g?: number[];
            freq?: number[];
            peak_mg?: number;
            strength_metrics?: components["schemas"]["VibrationStrengthMetrics"];
        };
        StrengthPeak: {
            amp: number;
            hz: number;
            local_floor_amp_g?: number;
            strength_bucket: string | null;
            vibration_strength_db: number;
        };
        VibrationStrengthMetrics: {
            noise_floor_amp_g: number;
            peak_amp_g: number;
            strength_bucket: string | null;
            top_peaks: components["schemas"]["StrengthPeak"][];
            vibration_strength_db: number;
        };
        WsErrorPayload: {
            error: "payload_build_failed";
        };
    };
}

export const EXPECTED_SCHEMA_VERSION = "1" as const;

type WsSchema<Name extends keyof components["schemas"]> = components["schemas"][Name];

export type StrengthMetricPeak = WsSchema<"StrengthPeak">;
export type StrengthMetricsPayload = WsSchema<"VibrationStrengthMetrics">;
export type WsSpectrumSeries = WsSchema<"SpectrumSeriesPayload">;
export type WsSpectraPayload = WsSchema<"SpectraPayload">;
export type WsRotationalSpeedValue = WsSchema<"RotationalSpeedValuePayload">;
export type WsRotationalSpeeds = WsSchema<"RotationalSpeedsPayload">;
export type WsSensorInfo = WsSchema<"SensorApiRow">;
export type LiveWsPayload = WsSchema<"LiveWsPayload">;
export type WsErrorPayload = WsSchema<"WsErrorPayload">;
