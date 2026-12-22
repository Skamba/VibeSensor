from __future__ import annotations

import asyncio
import functools
import random
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.signal import lfilter

from vibesensor.common.units import MPS_TO_KMH
from vibesensor.ingest.protocol_messages import sensor_id_mac
from vibesensor.ingest.sensor_units import ADXL345_SCALE_G_PER_LSB
from vibesensor.simulator.adxl345_front_end import Adxl345FrontEnd
from vibesensor.simulator.body_attitude import SensorAttitude
from vibesensor.simulator.confounders import SensorConfounders
from vibesensor.simulator.fault_forces import OrderForce, order_force_mg
from vibesensor.simulator.profiles import (
    DEFAULT_SPEED_KMH,
    PROFILE_LIBRARY,
    SIMULATOR_CAR,
    Profile,
    RoadResonance,
)
from vibesensor.simulator.road_surface import ISO8608_GD_N0_M3, RoadSurface
from vibesensor.simulator.road_vibration import RoadVibration, SensorMount, mount_for_name
from vibesensor.simulator.sim_scene import normalize_wheel_slot
from vibesensor.simulator.wheel_kinematics import CORNERS, DriveState, SimCar

__all__ = ["SimSensor", "make_sensor_id"]

_TWO_PI = 2.0 * np.pi

# ESP32 crystals are specified around ±10-40 ppm; stay within that envelope.
_MAX_CLOCK_DRIFT_PPM = 40.0
_COUNTS_PER_MG = 1.0 / (1000.0 * ADXL345_SCALE_G_PER_LSB)
# How many times per turn of its shaft each order key's tone comes.
_ORDER_MULTIPLES = {
    "wheel_1x": 1.0,
    "wheel_2x": 2.0,
    "shaft_1x": 1.0,
    "engine_1x": 1.0,
    "engine_2x": 2.0,
}
# Road resonances draw their own noise, so adding or tuning one leaves the
# rest of a sensor's simulated signal as it was.
_RESONANCE_SEED_SALT = 0x5E50
_ROAD_SEED_SALT = 0x8608
_FRONT_END_SEED_SALT = 0xAD45
_MOUNTING_SEED_SALT = 0x6A11
# Road resonances are specified on a road between ISO 8608 classes A and B.
_RESONANCE_REFERENCE_GD_N0_M3 = float(np.sqrt(ISO8608_GD_N0_M3["A"] * ISO8608_GD_N0_M3["B"]))
# A warm engine idles at about 800 rpm.
_IDLE_ENGINE_HZ = 800.0 / 60.0


@functools.cache
def _resonator(resonance: RoadResonance, sample_rate_hz: int) -> tuple[np.ndarray, np.ndarray]:
    """Band-pass biquad (unit peak gain) ringing at the mode, scaled so unit
    white noise comes out at unit RMS."""
    w0 = 2.0 * np.pi * resonance.hz / sample_rate_hz
    alpha = np.sin(w0) / (2.0 * resonance.q)
    b = np.array([alpha, 0.0, -alpha]) / (1.0 + alpha)
    a = np.array([1.0, -2.0 * np.cos(w0) / (1.0 + alpha), (1.0 - alpha) / (1.0 + alpha)])
    # Noise power through a unit-peak band-pass: its equivalent noise bandwidth
    # (pi/2 * hz/q) over the Nyquist band.
    return b / np.sqrt(np.pi * resonance.hz / (resonance.q * sample_rate_hz)), a


@dataclass(slots=True)
class SimSensor:
    name: str
    sensor_id: bytes
    control_port: int
    sample_rate_hz: int
    frame_samples: int
    server_host: str
    server_data_port: int
    server_control_port: int
    profile_name: str
    seq: int = 0
    phase_s: float = 0.0
    amp_scale: float = 1.0
    noise_scale: float = 1.0
    noise_floor_std: float = 3.5
    scene_gain: float = 1.0
    scene_noise_gain: float = 1.0
    scene_mode: str = "all"
    paused: bool = False
    # What the car is doing now: its true speed, longitudinal acceleration and
    # the curvature of its path (1 / turn radius, positive turning left). Order
    # tones turn at the speeds the car's wheel kinematics give for them.
    current_speed_kmh: float = DEFAULT_SPEED_KMH
    current_accel_mps2: float = 0.0
    current_curvature_1pm: float = 0.0
    # The road's grade (%, uphill positive) the drive is heading for; the car
    # reaches it along a vertical curve.
    current_grade_pct: float = 0.0
    # Sensor-clock model mirroring the ESP firmware (see firmware/esp/src):
    # samples are scheduled on the device's own microsecond timer, which
    # drifts by a few tens of ppm against the server clock; ``t0_us`` is the
    # first sample's due time plus the server-provided clock offset.
    clock_drift_ppm: float = 0.0
    device_boot_mono_s: float = 0.0
    clock_offset_us: int = 0
    handshake_complete: bool = False
    # Network/scheduling delay between a frame completing and its transmit.
    # It only affects arrival time, never the frame's sample timestamps.
    send_jitter_s: float = 0.0
    start_offset_s: float = 0.0
    control_transport: asyncio.DatagramTransport | None = None
    data_transport: asyncio.DatagramTransport | None = None
    bump_state: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float32))
    phase_offsets: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float32))
    rng: np.random.Generator | None = None
    # The simulated car (tires, driveline); the simulator follows the server's
    # active car's tire size and ratios when reachable.
    car: SimCar = SIMULATOR_CAR
    # Gearbox ratio the engine drives through, when not the car's top gear:
    # engine orders follow it, wheels and driveshaft do not.
    gear_ratio: float | None = None
    # Running phase (rad) of each tone at the start of the next frame, keyed by
    # tone identity, so a tone whose frequency follows the speed stays
    # phase-continuous across frames instead of jumping at every frame edge.
    tone_phases: dict[tuple[str, float], float] = field(default_factory=dict)
    # Each road resonance's filter state per axis, so it rings on across frames.
    resonance_states: dict[RoadResonance, np.ndarray] = field(default_factory=dict)
    resonance_rng: np.random.Generator | None = None
    # The road the drive runs on. When set, the sensor feels it through a
    # quarter car at its mount and reads everything through the ADXL345 front
    # end (see docs/simulator_realism.md); ``None`` keeps the idealised sensor:
    # white noise, random bumps and an int16-wide output.
    road: RoadSurface | None = None
    # Distance the front axle has covered along ``road`` (m).
    distance_m: float = 0.0
    mount: SensorMount = field(init=False)
    road_vibration: RoadVibration = field(init=False)
    front_end: Adxl345FrontEnd = field(init=False)
    # Gravity and the car's own acceleration as this sensor's mounting reads them.
    attitude: SensorAttitude = field(init=False)
    # A loose mount, parking flat spots and the like (``simulator/confounders.py``).
    confounders: SensorConfounders | None = None

    def __post_init__(self) -> None:
        seed = int.from_bytes(self.sensor_id, "little")
        self.rng = np.random.default_rng(seed)
        self.resonance_rng = np.random.default_rng((seed, _RESONANCE_SEED_SALT))
        self.phase_offsets = np.asarray(self.rng.uniform(0.0, np.pi, size=3), dtype=np.float32)
        # Per-sensor crystal error, like real ESP32 boards (tens of ppm), so
        # sensors run at slightly different true rates, as in real deployments.
        self.clock_drift_ppm = float(self.rng.uniform(-_MAX_CLOCK_DRIFT_PPM, _MAX_CLOCK_DRIFT_PPM))
        self.send_jitter_s = float(self.rng.uniform(0.001, 0.007))
        self.start_offset_s = float(self.rng.uniform(0.0, 0.045))
        # The device timer counts from its own boot, unrelated to the server
        # clock, so t0_us only becomes server-relative after clock sync.
        self.device_boot_mono_s = time.monotonic() - float(self.rng.uniform(1.0, 30.0))
        self.mount, axle_share = mount_for_name(self.name)
        self.road_vibration = RoadVibration(
            mount=self.mount,
            axle_share=axle_share,
            sample_rate_hz=self.sample_rate_hz,
            rng=np.random.default_rng((seed, _ROAD_SEED_SALT)),
        )
        self.front_end = Adxl345FrontEnd.for_sensor(
            self.sample_rate_hz, np.random.default_rng((seed, _FRONT_END_SEED_SALT))
        )
        self.attitude = SensorAttitude.for_sensor(
            self.name, np.random.default_rng((seed, _MOUNTING_SEED_SALT))
        )

    @property
    def profile(self) -> Profile:
        return PROFILE_LIBRARY[self.profile_name]

    @property
    def mac_address(self) -> str:
        return sensor_id_mac(self.sensor_id.hex())

    @property
    def _device_clock_scale(self) -> float:
        return 1.0 + (self.clock_drift_ppm * 1e-6)

    def device_time_us(self, mono_s: float | None = None) -> int:
        """Return the simulated device timer (``esp_timer_get_time``) in µs."""
        now_s = time.monotonic() if mono_s is None else mono_s
        return int((now_s - self.device_boot_mono_s) * 1_000_000.0 * self._device_clock_scale)

    def monotonic_at_device_us(self, device_us: float) -> float:
        """Return the host monotonic time at which the device timer reads *device_us*."""
        return self.device_boot_mono_s + (device_us / (1_000_000.0 * self._device_clock_scale))

    def order_tone_hz(self, order_key: str) -> float:
        """Frequency of one order now, from the car's wheel kinematics, in the engine's gear.

        A wheel order key may name its wheel (``wheel_1x@front-left``); without
        one it is the wheel at this sensor's corner, or the four wheels' mean
        for a sensor at no corner.
        """
        base, _, corner = order_key.partition("@")
        state = DriveState(
            self.current_speed_kmh, self.current_accel_mps2, self.current_curvature_1pm
        )
        if base.startswith("wheel_"):
            hz = self.car.wheel_hz(corner or normalize_wheel_slot(self.name), state)
        elif base.startswith("shaft_"):
            hz = self.car.shaft_hz(state)
        else:
            hz = self.car.engine_hz(state, self.gear_ratio)
        return hz * _ORDER_MULTIPLES[base]

    def order_force_tone(self, force: OrderForce) -> tuple[float, tuple[float, float, float]]:
        """The frequency and level (mg per axis) at which this sensor reads *force* now."""
        hz = self.order_tone_hz(force.order_key) * force.multiple
        own = normalize_wheel_slot(self.name)
        corner = force.order_key.partition("@")[2] or own
        tire = self.car.tires[CORNERS.index(corner) if corner in CORNERS else 0]
        amps = order_force_mg(force, hz, self.mount, tire.rim_radius_m, own_wheel=corner == own)
        gain = self.profile.order_resonance_gain(self.current_speed_kmh)
        return hz, (amps[0] * gain, amps[1] * gain, amps[2] * gain)

    def pulse(self, strength: float) -> None:
        vec = np.asarray(self.profile.bump_strength, dtype=np.float32)
        self.bump_state += vec * np.float32(strength)

    def summary(self) -> str:
        return (
            f"{self.name} id={self.sensor_id.hex()} "
            f"mac={self.mac_address} profile={self.profile_name} "
            f"amp={self.amp_scale:.2f} noise={self.noise_scale:.2f} "
            f"floor={self.noise_floor_std:.1f} "
            f"scene={self.scene_mode}:{self.scene_gain:.2f} paused={self.paused} "
            f"clock_drift={self.clock_drift_ppm:+.1f}ppm "
            f"tx_jitter={self.send_jitter_s * 1000:.1f}ms "
            f"offset={self.start_offset_s * 1000:.1f}ms"
        )

    def make_frame(self) -> np.ndarray:
        if self.paused:
            self.phase_s += self.frame_samples / self.sample_rate_hz
            return np.zeros((self.frame_samples, 3), dtype=np.int16)

        assert self.rng is not None  # guaranteed by __post_init__
        profile = self.profile

        dt = 1.0 / self.sample_rate_hz
        t = self.phase_s + np.arange(self.frame_samples, dtype=np.float32) * dt

        modulation = 1.0 + profile.modulation_depth * np.sin(_TWO_PI * profile.modulation_hz * t)
        local_signal: np.ndarray[Any, np.dtype[Any]] = np.zeros(
            (self.frame_samples, 3), dtype=np.float32
        )
        # Order tones turn with the car's wheels and driveline; their amplitude
        # follows the profile's speed law.
        order_gain = profile.order_amplitude_gain(self.current_speed_kmh)

        _sin = np.sin
        _phase = self.phase_offsets
        local_tones: list[tuple[tuple[str, float], float, tuple[float, float, float]]] = [
            (("hz", freq_hz), freq_hz, amps_xyz) for freq_hz, amps_xyz in profile.tones
        ]
        local_tones.extend(
            (
                (order_key, multiple),
                self.order_tone_hz(order_key) * multiple,
                (amps_xyz[0] * order_gain, amps_xyz[1] * order_gain, amps_xyz[2] * order_gain),
            )
            for order_key, multiple, amps_xyz in profile.order_tones
        )
        # A fault given as forces: as strong as its force through the car to
        # this sensor's mount.
        for force in profile.order_forces:
            hz, mg = self.order_force_tone(force)
            local_tones.append(
                (
                    (force.order_key, force.multiple),
                    hz,
                    (mg[0] * _COUNTS_PER_MG, mg[1] * _COUNTS_PER_MG, mg[2] * _COUNTS_PER_MG),
                )
            )
        # Integrate each tone's phase from its previous frame: evaluating
        # ``sin(2*pi*f*t)`` on absolute time would jump the phase at every
        # frame edge whenever ``f`` follows a changing speed, smearing the
        # tone into sidebands at +/- the frame rate.
        sample_offsets_s = np.arange(self.frame_samples, dtype=np.float64) * dt
        frame_s = self.frame_samples * dt
        next_tone_phases: dict[tuple[str, float], float] = {}
        realistic = self.road is not None
        for tone_key, effective_hz, amps_xyz in local_tones:
            if effective_hz <= 0:
                continue
            if realistic:
                # The sensor's own filter; a tone above ODR/2 folds back into
                # the band because the samples are taken at the tone's instants.
                gain = self.front_end.tone_gain(effective_hz)
                amps_xyz = (amps_xyz[0] * gain, amps_xyz[1] * gain, amps_xyz[2] * gain)
            start_phase = self.tone_phases.get(tone_key, 0.0)
            omega_t = start_phase + _TWO_PI * effective_hz * sample_offsets_s
            next_tone_phases[tone_key] = (start_phase + _TWO_PI * effective_hz * frame_s) % _TWO_PI
            local_signal[:, 0] += amps_xyz[0] * _sin(omega_t + _phase[0])
            local_signal[:, 1] += amps_xyz[1] * _sin(omega_t + _phase[1])
            local_signal[:, 2] += amps_xyz[2] * _sin(omega_t + _phase[2])
        self.tone_phases = next_tone_phases

        local_signal *= modulation[:, None]
        if self.road is not None:
            return self._realistic_frame(profile, local_signal, t[-1] + dt)
        local_signal += self._bumps(profile, profile.bump_probability)

        noise = self.rng.normal(
            0.0,
            profile.noise_std
            * self.noise_scale
            * self.scene_noise_gain
            * profile.noise_gain(self.current_speed_kmh),
            size=local_signal.shape,
        ).astype(np.float32)
        local_signal += noise
        signal = local_signal * (self.amp_scale * self.scene_gain)
        # Keep a minimum broadband floor on every sensor even in quiet/low-gain scenes.
        floor_noise = self.rng.normal(
            0.0,
            self.noise_floor_std,
            size=signal.shape,
        ).astype(np.float32)
        signal += self._road_resonances(profile, 1.0)
        signal = self._housing(signal)
        signal += floor_noise

        self.phase_s = float(t[-1] + dt)
        result: np.ndarray[Any, np.dtype[Any]] = np.clip(signal, -32768, 32767).astype(np.int16)
        return result

    def _housing(self, signal: np.ndarray) -> np.ndarray:
        """What the sensor housing reads: the car's vibration (through its fixing),
        gravity and the car's acceleration, turned by however far a loose fixing slipped."""
        if self.confounders is not None:
            signal = self._confounded(signal)
        signal = signal + self.attitude.frame_counts(
            speed_kmh=self.current_speed_kmh,
            accel_mps2=self.current_accel_mps2,
            curvature_1pm=self.current_curvature_1pm,
            grade_pct=self.current_grade_pct,
            samples=self.frame_samples,
            dt=1.0 / self.sample_rate_hz,
        )
        if self.confounders is not None:
            signal = self.confounders.slipped(signal, self.sample_rate_hz)
        return signal

    def _confounded(self, signal: np.ndarray) -> np.ndarray:
        """The car's motion plus what the confounders add, as the mounted housing reads it."""
        assert self.confounders is not None
        signal = signal + self.confounders.mechanical(
            # This sensor's own wheel: its tyre's flat spot.
            wheel_hz=max(0.0, self.order_tone_hz("wheel_1x")),
            # The engine idles at a standstill.
            engine_hz=max(_IDLE_ENGINE_HZ, self.order_tone_hz("engine_1x")),
            speed_kmh=self.current_speed_kmh,
            samples=self.frame_samples,
            dt=1.0 / self.sample_rate_hz,
        )
        return self.confounders.through_fixing(signal, self.sample_rate_hz)

    def _realistic_frame(
        self, profile: Profile, local_signal: np.ndarray, next_phase_s: float
    ) -> np.ndarray:
        """The frame as the real sensor reads it on ``road``.

        The road's vibration at this mount replaces the profile's white noise
        and random bumps (a scenario's explicit pulses stay), and the ADXL345
        front end adds its noise and offset, rounds and clips.
        """
        assert self.road is not None and self.rng is not None
        local_signal += self._bumps(profile, 0.0)
        signal = local_signal.astype(np.float64) * (self.amp_scale * self.scene_gain)
        road_mg = self.road_vibration.frame_mg(
            self.road, self.distance_m, self.current_speed_kmh, self.frame_samples
        )
        signal += road_mg * _COUNTS_PER_MG
        roughness = np.sqrt(self.road.gd_n0_m3(self.distance_m) / _RESONANCE_REFERENCE_GD_N0_M3)
        signal += self._road_resonances(profile, float(roughness))
        signal = self._housing(signal)
        frame_s = self.frame_samples / self.sample_rate_hz
        self.distance_m += max(0.0, self.current_speed_kmh) / MPS_TO_KMH * frame_s
        self.phase_s = float(next_phase_s)
        return self.front_end.read(signal, self.rng)

    def _bumps(self, profile: Profile, bump_probability: float) -> np.ndarray:
        """Each sample's decaying bump state, in counts.

        Every sample draws one uniform for whether a bump starts there and, when
        one does, three more for its jitter; the state then decays by
        ``bump_decay`` per sample. Draws run in blocks up to the next bump, so
        the random stream and the float32 values match a per-sample loop.
        """
        assert self.rng is not None  # guaranteed by __post_init__
        rng = self.rng
        bit_generator = rng.bit_generator
        samples = self.frame_samples
        out = np.empty((samples, 3), dtype=np.float32)
        strength = np.asarray(profile.bump_strength, dtype=np.float32)
        decay = np.float32(profile.bump_decay)
        state = self.bump_state
        start = 0
        while start < samples:
            saved = bit_generator.state
            hits = np.flatnonzero(rng.random(samples - start) < bump_probability)
            bump = samples if hits.size == 0 else start + int(hits[0])
            if bump < samples:
                # Rewind to draw exactly the uniforms up to and including the bump's.
                bit_generator.state = saved
                rng.random(bump - start + 1)
            # Decay through the samples before the bump (the accumulate multiplies
            # sequentially in float32, as repeated ``*=`` would).
            if bump > start:
                factors = np.full((bump - start, 3), decay, dtype=np.float32)
                factors[0] = state
                out[start:bump] = np.multiply.accumulate(factors, axis=0)
                state = out[bump - 1] * decay
            if bump == samples:
                break
            jitter = rng.uniform(0.85, 1.15, size=3).astype(np.float32)
            state = state + strength * jitter
            out[bump] = state
            state = state * decay
            start = bump + 1
        self.bump_state = state
        return out

    def _road_resonances(self, profile: Profile, roughness: float) -> np.ndarray:
        """The road-excited modes, in counts: band-passed noise that grows with speed.

        They are what the sensor itself feels, whatever the scene's gains;
        *roughness* scales them with the road (1 on the profile's own road).
        """
        assert self.resonance_rng is not None  # guaranteed by __post_init__
        out = np.zeros((self.frame_samples, 3), dtype=np.float64)
        gain = profile.resonance_gain(self.current_speed_kmh) * roughness
        states: dict[RoadResonance, np.ndarray] = {}
        for resonance in profile.road_resonances:
            b, a = _resonator(resonance, self.sample_rate_hz)
            state = self.resonance_states.get(resonance)
            if state is None:
                state = np.zeros((2, 3))
            drive = self.resonance_rng.normal(0.0, 1.0, size=out.shape)
            drive *= gain * _COUNTS_PER_MG * np.asarray(resonance.rms_mg)
            rung, states[resonance] = lfilter(b, a, drive, axis=0, zi=state)
            out += rung
        self.resonance_states = states
        return out.astype(np.float32)


def make_sensor_id(seed: int) -> bytes:
    rng = random.Random(seed)
    return bytes(
        [
            0x02,  # locally administered unicast
            0x5A,
            rng.randrange(0, 255),
            rng.randrange(0, 255),
            rng.randrange(0, 255),
            seed & 0xFF,
        ]
    )
