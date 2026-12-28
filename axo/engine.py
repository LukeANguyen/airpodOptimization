"""Pure-Python parity implementation of the C++ AXO transform + anomaly detection engine.

Mirrors ``cpp/src/transforms.cpp`` and ``cpp/src/anomaly_detector.cpp`` so the backend
runs identically in serverless environments (such as Vercel) where the native TCP bridge
cannot run, or locally when ``axo_bridge`` has not been compiled yet.
"""

from __future__ import annotations

import math
from collections import deque

from axo.binary_layout import (
    FLAG_BAD_INPUT,
    FLAG_BAD_QUAT,
    FLAG_BAD_TIMESTAMP,
    FLAG_HR_ANOMALY,
    FLAG_MOTION_ANOMALY,
    FLAG_PACKET_DROP,
    FLAG_WARMUP,
    build_reserved_bytes,
    TELEMETRY_STRUCT,
)
from axo.models import RawImuPacket, TelemetryPacket

GRAVITY_MPS2 = 9.80665
MIN_QUAT_NORM_SQ = 1e-8
MIN_HR_BPM = 0.0
MAX_HR_BPM = 300.0
MIN_DT_S = 1e-4
MAX_DT_S = 10.0
RESTART_BACK_JUMP_US = 5_000_000

TAU_FAST_S = 0.12
TAU_SLOW_S = 0.26
TAU_SIG_S = 0.09
NOMINAL_DT_S = 0.02

RAD_TO_DEG = 180.0 / math.pi


def _clamp_finite(v: float) -> float:
    return v if math.isfinite(v) else 0.0


def sanitize_quaternion(quat_wxyz: tuple[float, float, float, float]) -> tuple[tuple[float, float, float, float], bool]:
    """Validate and normalize (w, x, y, z) quaternion; falls back to identity if invalid."""

    w, x, y, z = quat_wxyz
    if not (math.isfinite(w) and math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return (1.0, 0.0, 0.0, 0.0), True
    sq = w * w + x * x + y * y + z * z
    if not math.isfinite(sq) or sq <= MIN_QUAT_NORM_SQ:
        return (1.0, 0.0, 0.0, 0.0), True
    bad = abs(sq - 1.0) > 0.05
    inv = 1.0 / math.sqrt(sq)
    return (w * inv, x * inv, y * inv, z * inv), bad


def sanitize_vec3(v: tuple[float, float, float]) -> tuple[tuple[float, float, float], bool]:
    """Replace non-finite components with 0.0 and report whether any were sanitized."""

    bad = False
    out = []
    for c in v:
        if math.isfinite(c):
            out.append(float(c))
        else:
            bad = True
            out.append(0.0)
    return (out[0], out[1], out[2]), bad


def sanitize_hr(hr_bpm: float) -> tuple[float, bool]:
    """Reject non-finite HR and clamp out-of-range values to [0, 300] BPM."""

    if not math.isfinite(hr_bpm):
        return 0.0, True
    if hr_bpm < MIN_HR_BPM:
        return MIN_HR_BPM, True
    if hr_bpm > MAX_HR_BPM:
        return MAX_HR_BPM, True
    return float(hr_bpm), False


def rotate_vector_to_global(
    q_wxyz: tuple[float, float, float, float],
    v_body: tuple[float, float, float],
) -> tuple[float, float, float]:
    """Rotate ``v_body`` by unit Hamilton quaternion ``q_wxyz`` (body -> world)."""

    if not all(math.isfinite(c) for c in v_body):
        return (0.0, 0.0, 0.0)
    q, _ = sanitize_quaternion(q_wxyz)
    w, x, y, z = q
    vx, vy, vz = v_body
    # t = 2 * cross(q_xyz, v)
    tx = 2.0 * (y * vz - z * vy)
    ty = 2.0 * (z * vx - x * vz)
    tz = 2.0 * (x * vy - y * vx)
    # v' = v + w * t + cross(q_xyz, t)
    rx = vx + w * tx + (y * tz - z * ty)
    ry = vy + w * ty + (z * tx - x * tz)
    rz = vz + w * tz + (x * ty - y * tx)
    if not (math.isfinite(rx) and math.isfinite(ry) and math.isfinite(rz)):
        return v_body
    return (rx, ry, rz)


def quaternion_to_euler_rpy_deg(q_wxyz: tuple[float, float, float, float]) -> tuple[float, float, float]:
    """Convert body->world unit quaternion to ZYX Tait-Bryan (roll, pitch, yaw) degrees."""

    if not all(math.isfinite(c) for c in q_wxyz):
        return (0.0, 0.0, 0.0)
    w, x, y, z = q_wxyz
    sq = w * w + x * x + y * y + z * z
    if not math.isfinite(sq) or sq <= MIN_QUAT_NORM_SQ:
        return (0.0, 0.0, 0.0)
    inv = 1.0 / math.sqrt(sq)
    w, x, y, z = w * inv, x * inv, y * inv, z * inv

    r00 = 1.0 - 2.0 * (y * y + z * z)
    r01 = 2.0 * (x * y - w * z)
    r10 = 2.0 * (x * y + w * z)
    r11 = 1.0 - 2.0 * (x * x + z * z)
    r20 = 2.0 * (x * z - w * y)
    r21 = 2.0 * (y * z + w * x)
    r22 = 1.0 - 2.0 * (x * x + y * y)

    cos_pitch = math.sqrt(r00 * r00 + r10 * r10)
    if cos_pitch < 1e-5:
        pitch = (math.pi * 0.5) if (-r20 >= 0.0) else (-math.pi * 0.5)
        roll = 0.0
        yaw = math.atan2(-r01, r11)
    else:
        roll = math.atan2(r21, r22)
        pitch = math.atan2(-r20, cos_pitch)
        yaw = math.atan2(r10, r00)

    return (roll * RAD_TO_DEG, pitch * RAD_TO_DEG, yaw * RAD_TO_DEG)


def _trailing_stats(ring: deque[float]) -> tuple[float, float]:
    n = len(ring)
    if n == 0:
        return 0.0, 0.0
    mean = math.fsum(ring) / n
    if n < 2:
        return mean, 0.0
    var = math.fsum((v - mean) * (v - mean) for v in ring) / (n - 1)
    return mean, math.sqrt(max(var, 0.0))


def _exp_alpha(dt_s: float, tau_s: float) -> float:
    clamped = max(MIN_DT_S, min(1.0, dt_s))
    return 1.0 - math.exp(-clamped / tau_s)


class AnomalyDetector:
    """Sliding-window trailing Z-score + time-constant MACD anomaly detector."""

    WINDOW = 64
    MIN_SAMPLES_FOR_Z = 8
    MIN_HR_SIGMA_BPM = 0.5
    MIN_JERK_SIGMA_MPS3 = 0.25
    HR_Z_THRESHOLD = 2.5
    MOTION_Z_THRESHOLD = 2.5

    def __init__(self) -> None:
        self._hr_ring: deque[float] = deque(maxlen=self.WINDOW)
        self._jerk_ring: deque[float] = deque(maxlen=self.WINDOW)
        self._prev_accel: tuple[float, float, float] | None = None
        self._prev_ts_us: int = 0
        self._prev_seq: int | None = None
        self.total_dropped_packets: int = 0
        self._ema_fast: float = 0.0
        self._ema_slow: float = 0.0
        self._signal: float = 0.0
        self._macd_init: bool = False
        self.last_jerk_norm: float = 0.0

    def reset(self) -> None:
        """Clear all trailing windows, MACD state, and sequence/timestamp memory."""

        self._hr_ring.clear()
        self._jerk_ring.clear()
        self._prev_accel = None
        self._prev_ts_us = 0
        self._prev_seq = None
        self.total_dropped_packets = 0
        self._ema_fast = 0.0
        self._ema_slow = 0.0
        self._signal = 0.0
        self._macd_init = False
        self.last_jerk_norm = 0.0

    def observe(
        self,
        hr_bpm: float,
        accel_global: tuple[float, float, float],
        timestamp_us: int,
        sequence: int,
    ) -> tuple[float, float, float, float, int, int]:
        """Return ``(jerk_norm, hr_z, motion_z, macd_hist, flags, dropped_since_last)``."""

        flags = 0
        dropped = 0

        if not math.isfinite(hr_bpm):
            hr_bpm = 0.0
            flags |= FLAG_BAD_INPUT
        ax, ay, az = accel_global
        if not (math.isfinite(ax) and math.isfinite(ay) and math.isfinite(az)):
            ax = ax if math.isfinite(ax) else 0.0
            ay = ay if math.isfinite(ay) else 0.0
            az = az if math.isfinite(az) else 0.0
            flags |= FLAG_BAD_INPUT
        accel = (ax, ay, az)

        seq = int(sequence) & 0xFFFFFFFF
        if self._prev_seq is not None:
            delta = (seq - self._prev_seq) & 0xFFFFFFFF
            if 1 < delta < 0x80000000:
                dropped = delta - 1
                self.total_dropped_packets += dropped
                flags |= FLAG_PACKET_DROP
        self._prev_seq = seq

        jerk = 0.0
        dt_s = NOMINAL_DT_S
        update_prev_motion = True
        valid_jerk_sample = False

        if self._prev_accel is not None:
            if timestamp_us > self._prev_ts_us:
                raw_dt = (timestamp_us - self._prev_ts_us) * 1e-6
                if raw_dt > MAX_DT_S:
                    jerk = 0.0
                    dt_s = NOMINAL_DT_S
                else:
                    dt_s = max(raw_dt, MIN_DT_S)
                    dx = accel[0] - self._prev_accel[0]
                    dy = accel[1] - self._prev_accel[1]
                    dz = accel[2] - self._prev_accel[2]
                    jerk = math.sqrt(dx * dx + dy * dy + dz * dz) / dt_s
                    valid_jerk_sample = True
            else:
                flags |= FLAG_BAD_TIMESTAMP
                if self._prev_ts_us - timestamp_us > RESTART_BACK_JUMP_US:
                    self._prev_accel = None
                    self._macd_init = False
                else:
                    update_prev_motion = False

        jerk = _clamp_finite(jerk)
        self.last_jerk_norm = jerk

        # Score against trailing baseline BEFORE inserting current sample.
        if len(self._hr_ring) >= self.MIN_SAMPLES_FOR_Z:
            hr_mu, hr_std = _trailing_stats(self._hr_ring)
            hr_z = _clamp_finite((hr_bpm - hr_mu) / max(hr_std, self.MIN_HR_SIGMA_BPM))
        else:
            hr_z = 0.0
            flags |= FLAG_WARMUP

        if len(self._jerk_ring) >= self.MIN_SAMPLES_FOR_Z:
            jerk_mu, jerk_std = _trailing_stats(self._jerk_ring)
            motion_z = _clamp_finite((jerk - jerk_mu) / max(jerk_std, self.MIN_JERK_SIGMA_MPS3))
        else:
            motion_z = 0.0
            flags |= FLAG_WARMUP

        if not (flags & FLAG_WARMUP):
            if abs(hr_z) >= self.HR_Z_THRESHOLD:
                flags |= FLAG_HR_ANOMALY
            if motion_z >= self.MOTION_Z_THRESHOLD:
                flags |= FLAG_MOTION_ANOMALY

        self._hr_ring.append(hr_bpm)
        if valid_jerk_sample:
            self._jerk_ring.append(jerk)

        mag = math.sqrt(accel[0] * accel[0] + accel[1] * accel[1] + accel[2] * accel[2])
        excess_mag = mag - GRAVITY_MPS2
        macd_hist = 0.0
        if not self._macd_init:
            self._ema_fast = excess_mag
            self._ema_slow = excess_mag
            self._signal = 0.0
            self._macd_init = True
        elif update_prev_motion:
            a_fast = _exp_alpha(dt_s, TAU_FAST_S)
            a_slow = _exp_alpha(dt_s, TAU_SLOW_S)
            a_sig = _exp_alpha(dt_s, TAU_SIG_S)
            self._ema_fast = a_fast * excess_mag + (1.0 - a_fast) * self._ema_fast
            self._ema_slow = a_slow * excess_mag + (1.0 - a_slow) * self._ema_slow
            macd_line = self._ema_fast - self._ema_slow
            self._signal = a_sig * macd_line + (1.0 - a_sig) * self._signal
            macd_hist = _clamp_finite(macd_line - self._signal)

        if update_prev_motion:
            self._prev_accel = accel
            self._prev_ts_us = timestamp_us

        return jerk, hr_z, motion_z, macd_hist, flags, dropped


class TelemetryProcessor:
    """Stateful processor transforming ``RawImuPacket`` into ``TelemetryPacket``."""

    def __init__(self) -> None:
        self.detector = AnomalyDetector()

    def reset(self) -> None:
        self.detector.reset()

    def process_raw(self, raw: RawImuPacket) -> TelemetryPacket:
        q, bad_quat = sanitize_quaternion(raw.quat_wxyz)
        acc_l, bad_acc = sanitize_vec3(raw.accel_local)
        gyr_l, bad_gyr = sanitize_vec3(raw.gyro_local)
        hr, bad_hr = sanitize_hr(raw.heart_rate_bpm)

        acc_g = rotate_vector_to_global(q, acc_l)
        gyr_g = rotate_vector_to_global(q, gyr_l)
        euler = quaternion_to_euler_rpy_deg(q)

        jerk, hr_z, motion_z, macd_h, flags, dropped = self.detector.observe(
            hr, acc_g, raw.timestamp_us, raw.sequence
        )
        if bad_quat:
            flags |= FLAG_BAD_QUAT
        if bad_acc or bad_gyr or bad_hr:
            flags |= FLAG_BAD_INPUT

        prefix = TELEMETRY_STRUCT.pack(
            int(raw.timestamp_us),
            int(raw.sequence) & 0xFFFFFFFF,
            *acc_g,
            *gyr_g,
            *euler,
            hr,
            jerk,
            hr_z,
            motion_z,
            macd_h,
            b"\x00\x00\x00\x00",
        )[:68]
        reserved = build_reserved_bytes(flags, dropped, prefix)

        return TelemetryPacket(
            timestamp_us=raw.timestamp_us,
            sequence=raw.sequence & 0xFFFFFFFF,
            accel_global=acc_g,
            gyro_global=gyr_g,
            euler_rpy_deg=euler,
            heart_rate_bpm=hr,
            jerk_norm=jerk,
            hr_z_score=hr_z,
            motion_z_score=motion_z,
            macd_histogram=macd_h,
            reserved=reserved,
        )
