"""Synthetic streams for offline integration testing (no AirPods hardware required)."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import AsyncIterator

from axo.models import RawImuPacket


async def mock_raw_packet_stream(*, hz: float, duration_s: float) -> AsyncIterator[RawImuPacket]:
    """Yield pseudo-realistic IMU/HR samples at ``hz`` for ``duration_s`` seconds (asyncio-friendly)."""

    dt = 1.0 / max(hz, 1e-6)
    total = int(max(duration_s, 0.0) * hz)
    t0_us = time.time_ns() // 1000
    g = 9.80665
    for i in range(total):
        ts_us = t0_us + int(i * dt * 1_000_000.0)
        phase = i * 0.08
        hr = 118.0 + 0.45 * i * dt + 4.0 * math.sin(phase * 0.7)
        sway = 0.05 * math.sin(phase)
        roll_tilt = 0.04 * math.sin(phase * 1.1)
        pitch_tilt = 0.03 * math.cos(phase * 0.9)
        qw = math.cos(roll_tilt / 2) * math.cos(pitch_tilt / 2)
        qx = math.sin(roll_tilt / 2) * math.cos(pitch_tilt / 2)
        qy = math.cos(roll_tilt / 2) * math.sin(pitch_tilt / 2)
        qz = math.sin(roll_tilt / 2) * math.sin(pitch_tilt / 2)
        norm = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
        qw, qx, qy, qz = qw / norm, qx / norm, qy / norm, qz / norm
        yield RawImuPacket(
            timestamp_us=ts_us,
            sequence=i,
            accel_local=(sway * g, 0.12 * g + 0.02 * math.sin(phase * 3.0), 0.98 * g),
            gyro_local=(0.05 * math.cos(phase), 0.03 * math.sin(phase * 1.3), 0.01 * math.sin(phase * 0.5)),
            quat_wxyz=(qw, qx, qy, qz),
            heart_rate_bpm=float(hr),
        )
        await asyncio.sleep(0.0)
