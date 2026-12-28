"""Synthetic AirPods Pro IMU + HR streams for offline testing and live SSE demos."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import AsyncIterator

from axo.models import RawImuPacket

SCENARIOS: dict[str, str] = {
    "steady": "Steady aerobic zone with smooth head/torso alignment.",
    "fatigue": "Progressive cardiac drift, elevated head sway, and jerky transitions.",
    "hr_spike": "Baseline aerobic pace interrupted by sudden acute heart-rate spikes.",
    "form_drift": "Stable heart rate with increasing roll/pitch instability and jerk bursts.",
    "intervals": "Alternating moderate recovery and high-intensity burst intervals.",
    "packet_drop": "Simulated Bluetooth sequence gaps and transient jitter.",
}


def euler_zyx_to_quat_wxyz(roll_rad: float, pitch_rad: float, yaw_rad: float = 0.0) -> tuple[float, float, float, float]:
    """Build unit quaternion ``q = qz(yaw) * qy(pitch) * qx(roll)`` (Hamilton w,x,y,z)."""

    cr = math.cos(roll_rad * 0.5)
    sr = math.sin(roll_rad * 0.5)
    cp = math.cos(pitch_rad * 0.5)
    sp = math.sin(pitch_rad * 0.5)
    cy = math.cos(yaw_rad * 0.5)
    sy = math.sin(yaw_rad * 0.5)

    qw = cr * cp * cy + sr * sp * sy
    qx = sr * cp * cy - cr * sp * sy
    qy = cr * sp * cy + sr * cp * sy
    qz = cr * cp * sy - sr * sp * cy
    norm = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
    if norm <= 1e-12:
        return (1.0, 0.0, 0.0, 0.0)
    return (qw / norm, qx / norm, qy / norm, qz / norm)


def _rotate_world_to_body(
    q_wxyz: tuple[float, float, float, float],
    v_world: tuple[float, float, float],
) -> tuple[float, float, float]:
    """Inverse-rotate world vector into sensor/body frame using conjugate of unit quaternion."""

    w, x, y, z = q_wxyz
    cx, cy, cz = -x, -y, -z
    vx, vy, vz = v_world
    tx = 2.0 * (cy * vz - cz * vy)
    ty = 2.0 * (cz * vx - cx * vz)
    tz = 2.0 * (cx * vy - cy * vx)
    return (
        vx + w * tx + (cy * tz - cz * ty),
        vy + w * ty + (cz * tx - cx * tz),
        vz + w * tz + (cx * ty - cy * tx),
    )


async def mock_raw_packet_stream(
    *,
    hz: float = 50.0,
    duration_s: float = 10.0,
    scenario: str = "steady",
    realtime: bool = False,
) -> AsyncIterator[RawImuPacket]:
    """Yield physically consistent synthetic IMU/HR samples for a chosen scenario."""

    if scenario not in SCENARIOS:
        msg = f"unknown scenario {scenario!r}; expected one of {sorted(SCENARIOS)}"
        raise ValueError(msg)

    hz = max(hz, 1e-3)
    dt = 1.0 / hz
    total = int(max(duration_s, 0.0) * hz)
    t0_us = time.time_ns() // 1000
    wall_t0 = time.perf_counter()
    g = 9.80665
    seq = 0

    for i in range(total):
        t = i * dt
        frac = t / max(duration_s, 1e-3)
        ts_us = t0_us + int(t * 1_000_000.0)
        cadence_rad = 2.0 * math.pi * 1.45 * t  # ~87 strides/min unilateral (~174 spm total)

        # Default steady profile
        hr = 124.0 + 2.5 * math.sin(0.35 * t)
        roll = 0.035 * math.sin(cadence_rad)
        pitch = 0.03 * math.cos(cadence_rad * 0.5)
        yaw = 0.02 * math.sin(0.25 * t)
        dyn_x = 0.35 * math.sin(cadence_rad)
        dyn_y = 0.25 * math.cos(cadence_rad * 0.5)
        dyn_z = 1.1 * math.sin(cadence_rad)

        if scenario == "fatigue":
            hr = 126.0 + 48.0 * frac + 2.5 * math.sin(0.4 * t)
            sway_gain = 1.0 + 3.2 * (frac ** 1.4)
            roll *= sway_gain
            pitch *= sway_gain
            # Inject jerky spikes late in the workout.
            if frac > 0.55 and (i % max(1, int(hz * 1.2)) == 0):
                dyn_z += 7.5
                dyn_x += 4.2
        elif scenario == "hr_spike":
            hr = 128.0 + 1.5 * math.sin(0.5 * t)
            if 0.35 <= frac <= 0.42 or 0.72 <= frac <= 0.78:
                hr += 36.0
        elif scenario == "form_drift":
            hr = 132.0 + 4.0 * math.sin(0.3 * t)
            sway_gain = 1.0 + 4.0 * frac
            roll *= sway_gain
            pitch *= sway_gain
            if frac > 0.45 and (i % max(1, int(hz * 0.8)) == 0):
                dyn_y += 6.0
        elif scenario == "intervals":
            block = int(t // 6.0) % 2
            if block == 1:
                hr = 160.0 + 8.0 * math.sin(0.6 * t)
                dyn_z *= 2.4
                roll *= 1.9
                pitch *= 1.7
            else:
                hr = 122.0 + 3.0 * math.sin(0.5 * t)
        elif scenario == "packet_drop":
            hr = 130.0 + 3.0 * math.sin(0.4 * t)
            if i > 0 and i % max(1, int(hz * 1.5)) == 0:
                seq += 3  # simulate 3 dropped frames

        quat = euler_zyx_to_quat_wxyz(roll, pitch, yaw)
        accel_world = (dyn_x, dyn_y, g + dyn_z)
        accel_local = _rotate_world_to_body(quat, accel_world)
        gyro_local = (
            0.08 * math.cos(cadence_rad) * (1.0 + (2.0 * frac if scenario in ("fatigue", "form_drift") else 0.0)),
            0.06 * math.sin(cadence_rad * 0.5),
            0.02 * math.cos(0.25 * t),
        )

        yield RawImuPacket(
            timestamp_us=ts_us,
            sequence=seq,
            accel_local=accel_local,
            gyro_local=gyro_local,
            quat_wxyz=quat,
            heart_rate_bpm=float(hr),
        )
        seq += 1

        if realtime:
            target = wall_t0 + (i + 1) * dt
            delay = target - time.perf_counter()
            if delay > 0.0:
                await asyncio.sleep(delay)
        else:
            await asyncio.sleep(0.0)
