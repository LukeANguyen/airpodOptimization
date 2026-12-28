"""Binary layouts and diagnostic flags matching ``cpp/include/axo/*.hpp`` (little-endian)."""

from __future__ import annotations

import struct

# RawImuPacket: timestamp_us, sequence, accel_local[3], gyro_local[3], quat_wxyz[4], heart_rate_bpm
RAW_IMU_STRUCT = struct.Struct("<Q I 3f 3f 4f f")
RAW_IMU_SIZE = RAW_IMU_STRUCT.size  # 56 bytes

# TelemetryPacket: timestamp_us, sequence, accel_global[3], gyro_global[3], euler_rpy_deg[3],
# heart_rate_bpm, jerk_norm, hr_z_score, motion_z_score, macd_histogram, reserved[4]
TELEMETRY_STRUCT = struct.Struct("<Q I 3f 3f 3f 5f 4s")
TELEMETRY_SIZE = TELEMETRY_STRUCT.size  # 72 bytes

PROTOCOL_VERSION = 1

# Diagnostic bitmask stored in TelemetryPacket.reserved[0]
FLAG_WARMUP = 1 << 0
FLAG_HR_ANOMALY = 1 << 1
FLAG_MOTION_ANOMALY = 1 << 2
FLAG_PACKET_DROP = 1 << 3
FLAG_BAD_QUAT = 1 << 4
FLAG_BAD_TIMESTAMP = 1 << 5
FLAG_BAD_INPUT = 1 << 6

CRC_SLICE_END = TELEMETRY_SIZE - 2  # bytes [0..69], matching C++ compute_crc8 offset


def compute_crc8(data: bytes | bytearray | memoryview) -> int:
    """Compute CRC-8 (polynomial 0x07, init 0x00) matching ``axo::compute_crc8``."""

    crc = 0x00
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


def build_reserved_bytes(flags: int, dropped_since_last: int, payload_prefix_70: bytes) -> bytes:
    """Encode ``reserved[4] = [flags, dropped_sat, crc8, version]``."""

    dropped_sat = min(255, max(0, int(dropped_since_last)))
    prefix = payload_prefix_70 + bytes((flags & 0xFF, dropped_sat))
    crc = compute_crc8(prefix[:CRC_SLICE_END])
    return bytes((flags & 0xFF, dropped_sat, crc, PROTOCOL_VERSION))


def decode_flag_names(flags: int) -> list[str]:
    """Return human-readable flag labels for a diagnostic bitmask."""

    mapping = (
        (FLAG_WARMUP, "warmup"),
        (FLAG_HR_ANOMALY, "hr_anomaly"),
        (FLAG_MOTION_ANOMALY, "motion_anomaly"),
        (FLAG_PACKET_DROP, "packet_drop"),
        (FLAG_BAD_QUAT, "bad_quat"),
        (FLAG_BAD_TIMESTAMP, "bad_timestamp"),
        (FLAG_BAD_INPUT, "bad_input"),
    )
    return [name for bit, name in mapping if flags & bit]
