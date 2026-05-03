"""Pydantic models mirroring the C++ POD telemetry contracts."""

from __future__ import annotations

from pydantic import BaseModel, Field


class RawImuPacket(BaseModel):
    """Single IMU + HR sample as ingested from the sensor path before frame transforms."""

    timestamp_us: int = Field(..., description="Monotonic timestamp in microseconds.")
    sequence: int = Field(..., description="Monotonic sequence index for drop detection.")
    accel_local: tuple[float, float, float] = Field(..., description="m/s^2 in body frame.")
    gyro_local: tuple[float, float, float] = Field(..., description="rad/s in body frame.")
    quat_wxyz: tuple[float, float, float, float] = Field(
        ..., description="Unit quaternion (w,x,y,z) mapping body->world."
    )
    heart_rate_bpm: float = Field(..., description="Instantaneous heart rate (BPM).")


class TelemetryPacket(BaseModel):
    """Processed telemetry emitted by the C++ engine after transforms + anomaly scoring."""

    timestamp_us: int
    sequence: int
    accel_global: tuple[float, float, float]
    gyro_global: tuple[float, float, float]
    euler_rpy_deg: tuple[float, float, float]
    heart_rate_bpm: float
    jerk_norm: float
    hr_z_score: float
    motion_z_score: float
    macd_histogram: float
    reserved: bytes = Field(default=b"\x00\x00\x00\x00")


class WindowMetrics(BaseModel):
    """Aggregates for one analysis window (default 30 seconds of telemetry)."""

    window_start_us: int
    window_end_us: int
    sample_count: int
    heart_rate_mean: float
    heart_rate_max: float
    jerk_mean: float
    jerk_p95: float
    roll_std_deg: float
    pitch_std_deg: float
    hr_z_mean: float
    motion_z_mean: float
    macd_mean: float
