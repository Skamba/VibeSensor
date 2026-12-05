// Generated from backend-owned shared constants
// Do not edit manually; run make sync-contracts

export const defaultLocationCodes = [
  "front_left_wheel",
  "front_right_wheel",
  "rear_left_wheel",
  "rear_right_wheel",
  "transmission",
  "driveshaft_tunnel",
  "engine_bay",
  "front_subframe",
  "rear_subframe",
  "driver_seat",
  "front_passenger_seat",
  "rear_left_seat",
  "rear_center_seat",
  "rear_right_seat",
  "trunk"
] as const;

export const defaultAnalysisSettings = {
  "speed_uncertainty_pct": 1.0,
  "tire_diameter_uncertainty_pct": 1.0,
  "final_drive_uncertainty_pct": 0.1,
  "gear_uncertainty_pct": 0.2,
  "tire_deflection_factor": 0.97
} as const;

export const analysisSettingsBounds = {
  "speed_uncertainty_pct": {
    "min": 0.0,
    "max": 100.0
  },
  "tire_diameter_uncertainty_pct": {
    "min": 0.0,
    "max": 100.0
  },
  "final_drive_uncertainty_pct": {
    "min": 0.0,
    "max": 100.0
  },
  "gear_uncertainty_pct": {
    "min": 0.0,
    "max": 100.0
  },
  "final_drive_ratio": {
    "min": 0.1,
    "max": 20.0
  },
  "current_gear_ratio": {
    "min": 0.1,
    "max": 20.0
  },
  "tire_width_mm": {
    "min": 100.0,
    "max": 500.0
  },
  "tire_aspect_pct": {
    "min": 10.0,
    "max": 90.0
  },
  "rim_in": {
    "min": 10.0,
    "max": 30.0
  },
  "front_tire_width_mm": {
    "min": 100.0,
    "max": 500.0
  },
  "front_tire_aspect_pct": {
    "min": 10.0,
    "max": 90.0
  },
  "front_rim_in": {
    "min": 10.0,
    "max": 30.0
  },
  "rear_tire_width_mm": {
    "min": 100.0,
    "max": 500.0
  },
  "rear_tire_aspect_pct": {
    "min": 10.0,
    "max": 90.0
  },
  "rear_rim_in": {
    "min": 10.0,
    "max": 30.0
  },
  "tire_deflection_factor": {
    "min": 0.85,
    "max": 1.0
  }
} as const;

export const defaultLiveAnalysisConfig = {
  "sampleRateHz": 800,
  "fftWindowSizeSamples": 2048,
  "spectrumMinHz": 5.0,
  "spectrumMaxHz": 200.0,
  "peakBandwidthHz": 1.2,
  "peakSeparationHz": 1.2,
  "strengthAlgorithmVersion": "strength-db-scalar-v1",
  "peakDetectorVersion": "peak-band-rms-v1",
  "calibrationProfileId": "noise-floor-p20-v1"
} as const;

export const nearTieDominanceThreshold = 1.15 as const;

export const weakReferenceProvenances = [
  "family_default",
  "unverified"
] as const;

export const carCaptureCapabilities = {
  "ICE|missing|missing|missing": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|missing|estimate": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|missing|checked": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|estimate|missing": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|estimate|estimate": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|estimate|checked": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|checked|missing": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|checked|estimate": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|missing|checked|checked": ["missing_tire", "missing_tire", "missing_tire"],
  "ICE|checked|missing|missing": ["ok", "missing_final_drive", "missing_ratios"],
  "ICE|checked|missing|estimate": ["ok", "missing_final_drive", "missing_final_drive"],
  "ICE|checked|missing|checked": ["ok", "missing_final_drive", "missing_final_drive"],
  "ICE|checked|estimate|missing": ["ok", "estimated_final_drive", "missing_top_gear"],
  "ICE|checked|estimate|estimate": ["ok", "estimated_final_drive", "estimated_ratios"],
  "ICE|checked|estimate|checked": ["ok", "estimated_final_drive", "estimated_ratios"],
  "ICE|checked|checked|missing": ["ok", "ok", "missing_top_gear"],
  "ICE|checked|checked|estimate": ["ok", "ok", "estimated_ratios"],
  "ICE|checked|checked|checked": ["ok", "ok", "estimated_top_gear"],
  "PHEV|missing|missing|missing": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|missing|estimate": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|missing|checked": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|estimate|missing": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|estimate|estimate": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|estimate|checked": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|checked|missing": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|checked|estimate": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|missing|checked|checked": ["missing_tire", "missing_tire", "missing_tire"],
  "PHEV|checked|missing|missing": ["ok", "missing_final_drive", "missing_ratios"],
  "PHEV|checked|missing|estimate": ["ok", "missing_final_drive", "missing_final_drive"],
  "PHEV|checked|missing|checked": ["ok", "missing_final_drive", "missing_final_drive"],
  "PHEV|checked|estimate|missing": ["ok", "estimated_final_drive", "missing_top_gear"],
  "PHEV|checked|estimate|estimate": ["ok", "estimated_final_drive", "hybrid_estimated"],
  "PHEV|checked|estimate|checked": ["ok", "estimated_final_drive", "hybrid_estimated"],
  "PHEV|checked|checked|missing": ["ok", "ok", "missing_top_gear"],
  "PHEV|checked|checked|estimate": ["ok", "ok", "hybrid_estimated"],
  "PHEV|checked|checked|checked": ["ok", "ok", "hybrid_estimated"],
  "EV|missing|missing|missing": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|missing|estimate": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|missing|checked": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|estimate|missing": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|estimate|estimate": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|estimate|checked": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|checked|missing": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|checked|estimate": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|missing|checked|checked": ["missing_tire", "missing_tire", "not_applicable"],
  "EV|checked|missing|missing": ["ok", "missing_final_drive", "not_applicable"],
  "EV|checked|missing|estimate": ["ok", "missing_final_drive", "not_applicable"],
  "EV|checked|missing|checked": ["ok", "missing_final_drive", "not_applicable"],
  "EV|checked|estimate|missing": ["ok", "estimated_final_drive", "not_applicable"],
  "EV|checked|estimate|estimate": ["ok", "estimated_final_drive", "not_applicable"],
  "EV|checked|estimate|checked": ["ok", "estimated_final_drive", "not_applicable"],
  "EV|checked|checked|missing": ["ok", "ok", "not_applicable"],
  "EV|checked|checked|estimate": ["ok", "ok", "not_applicable"],
  "EV|checked|checked|checked": ["ok", "ok", "not_applicable"],
} as const;
