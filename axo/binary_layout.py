"""Binary layouts matching ``cpp/include/axo/*.hpp`` (little-endian, ``#pragma pack(1)``)."""

from __future__ import annotations

import struct

# RawImuPacket: timestamp_us, sequence, accel_local[3], gyro_local[3], quat_wxyz[4], heart_rate_bpm
RAW_IMU_STRUCT = struct.Struct("<Q I 3f 3f 4f f")
RAW_IMU_SIZE = RAW_IMU_STRUCT.size

# TelemetryPacket: timestamp_us, sequence, accel_global[3], gyro_global[3], euler_rpy_deg[3],
# heart_rate_bpm, jerk_norm, hr_z_score, motion_z_score, macd_histogram, reserved[4]
TELEMETRY_STRUCT = struct.Struct("<Q I 3f 3f 3f 5f 4s")
TELEMETRY_SIZE = TELEMETRY_STRUCT.size
