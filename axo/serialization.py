"""Serialize/deserialize AXO binary frames into Pydantic models."""

from __future__ import annotations

from axo.binary_layout import (
    CRC_SLICE_END,
    PROTOCOL_VERSION,
    RAW_IMU_STRUCT,
    TELEMETRY_SIZE,
    TELEMETRY_STRUCT,
    compute_crc8,
)
from axo.models import RawImuPacket, TelemetryPacket


def raw_imu_to_bytes(packet: RawImuPacket) -> bytes:
    """Encode :class:`~axo.models.RawImuPacket` into the C++ ``RawImuPacket`` wire layout (56B)."""

    ax, ay, az = packet.accel_local
    gx, gy, gz = packet.gyro_local
    qw, qx, qy, qz = packet.quat_wxyz
    return RAW_IMU_STRUCT.pack(
        int(packet.timestamp_us),
        int(packet.sequence),
        float(ax),
        float(ay),
        float(az),
        float(gx),
        float(gy),
        float(gz),
        float(qw),
        float(qx),
        float(qy),
        float(qz),
        float(packet.heart_rate_bpm),
    )


def raw_imu_from_bytes(blob: bytes) -> RawImuPacket:
    """Decode a 56-byte ``RawImuPacket`` binary frame."""

    if len(blob) != RAW_IMU_STRUCT.size:
        msg = f"expected {RAW_IMU_STRUCT.size} bytes, got {len(blob)}"
        raise ValueError(msg)
    ts, seq, ax, ay, az, gx, gy, gz, qw, qx, qy, qz, hr = RAW_IMU_STRUCT.unpack(blob)
    return RawImuPacket(
        timestamp_us=int(ts),
        sequence=int(seq),
        accel_local=(float(ax), float(ay), float(az)),
        gyro_local=(float(gx), float(gy), float(gz)),
        quat_wxyz=(float(qw), float(qx), float(qy), float(qz)),
        heart_rate_bpm=float(hr),
    )


def telemetry_to_bytes(packet: TelemetryPacket, *, compute_checksum: bool = True) -> bytes:
    """Encode a :class:`~axo.models.TelemetryPacket` into the 72-byte wire layout."""

    reserved = packet.reserved if len(packet.reserved) == 4 else (packet.reserved + b"\x00\x00\x00\x00")[:4]
    raw = TELEMETRY_STRUCT.pack(
        int(packet.timestamp_us),
        int(packet.sequence),
        *packet.accel_global,
        *packet.gyro_global,
        *packet.euler_rpy_deg,
        float(packet.heart_rate_bpm),
        float(packet.jerk_norm),
        float(packet.hr_z_score),
        float(packet.motion_z_score),
        float(packet.macd_histogram),
        reserved,
    )
    if not compute_checksum:
        return raw
    crc = compute_crc8(raw[:CRC_SLICE_END])
    return raw[:CRC_SLICE_END] + bytes((crc, PROTOCOL_VERSION))


def verify_telemetry_crc(blob: bytes) -> bool:
    """Return True if ``blob`` is 72 bytes and carries a valid v1 CRC-8 checksum."""

    if len(blob) != TELEMETRY_SIZE:
        return False
    if blob[71] != PROTOCOL_VERSION:
        return False
    return blob[70] == compute_crc8(blob[:CRC_SLICE_END])


def telemetry_from_bytes(blob: bytes, *, verify_crc: bool = False) -> TelemetryPacket:
    """Decode a ``TelemetryPacket`` blob produced by ``axo_bridge`` into a Pydantic model."""

    if len(blob) != TELEMETRY_SIZE:
        msg = f"expected {TELEMETRY_SIZE} bytes, got {len(blob)}"
        raise ValueError(msg)
    if verify_crc and not verify_telemetry_crc(blob):
        msg = "telemetry CRC-8 or protocol version mismatch"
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
        accel_global=(float(ax), float(ay), float(az)),
        gyro_global=(float(gx), float(gy), float(gz)),
        euler_rpy_deg=(float(rx), float(ry), float(rz)),
        heart_rate_bpm=float(hr),
        jerk_norm=float(jerk),
        hr_z_score=float(hr_z),
        motion_z_score=float(mot_z),
        macd_histogram=float(macd),
        reserved=res,
    )
