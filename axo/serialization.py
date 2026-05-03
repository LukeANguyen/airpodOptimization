"""Serialize/deserialize AXO binary frames into Pydantic models."""

from __future__ import annotations

from axo.binary_layout import RAW_IMU_STRUCT, TELEMETRY_SIZE, TELEMETRY_STRUCT
from axo.models import RawImuPacket, TelemetryPacket


def raw_imu_to_bytes(packet: RawImuPacket) -> bytes:
    """Encode :class:`~axo.models.RawImuPacket` into the C++ ``RawImuPacket`` wire layout."""

    ax, ay, az = packet.accel_local
    gx, gy, gz = packet.gyro_local
    qw, qx, qy, qz = packet.quat_wxyz
    return RAW_IMU_STRUCT.pack(
        packet.timestamp_us,
        packet.sequence,
        ax,
        ay,
        az,
        gx,
        gy,
        gz,
        qw,
        qx,
        qy,
        qz,
        packet.heart_rate_bpm,
    )


def telemetry_from_bytes(blob: bytes) -> TelemetryPacket:
    """Decode a ``TelemetryPacket`` blob produced by ``axo_bridge`` into a Pydantic model."""

    if len(blob) != TELEMETRY_SIZE:
        msg = f"expected {TELEMETRY_SIZE} bytes, got {len(blob)}"
        raise ValueError(msg)
    (
        ts,
        seq,
        ax,
        ay,
        az,
        gx,
        gy,
        gz,
        rx,
        ry,
        rz,
        hr,
        jerk,
        hr_z,
        mot_z,
        macd,
        res,
    ) = TELEMETRY_STRUCT.unpack(blob)
    return TelemetryPacket(
        timestamp_us=int(ts),
        sequence=int(seq),
        accel_global=(ax, ay, az),
        gyro_global=(gx, gy, gz),
        euler_rpy_deg=(rx, ry, rz),
        heart_rate_bpm=float(hr),
        jerk_norm=float(jerk),
        hr_z_score=float(hr_z),
        motion_z_score=float(mot_z),
        macd_histogram=float(macd),
        reserved=res,
    )
