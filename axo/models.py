"""Pydantic models mirroring the C++ POD telemetry contracts and coaching outputs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from axo.binary_layout import (
    FLAG_BAD_INPUT,
    FLAG_BAD_QUAT,
    FLAG_BAD_TIMESTAMP,
    FLAG_HR_ANOMALY,
    FLAG_MOTION_ANOMALY,
    FLAG_PACKET_DROP,
    FLAG_WARMUP,
    decode_flag_names,
)


class RawImuPacket(BaseModel):
    """Single IMU + HR sample as ingested from the sensor path before frame transforms."""

    timestamp_us: int = Field(..., ge=0, le=0xFFFFFFFFFFFFFFFF, description="Monotonic timestamp in microseconds.")
    sequence: int = Field(..., ge=0, le=0xFFFFFFFF, description="Monotonic uint32 sequence index for drop detection.")
    accel_local: tuple[float, float, float] = Field(..., description="m/s^2 in body frame.")
    gyro_local: tuple[float, float, float] = Field(..., description="rad/s in body frame.")
    quat_wxyz: tuple[float, float, float, float] = Field(
        ..., description="Unit quaternion (w,x,y,z) mapping body->world."
    )
    heart_rate_bpm: float = Field(..., description="Instantaneous heart rate (BPM).")


class TelemetryPacket(BaseModel):
    """Processed telemetry emitted by the C++ bridge or parity Python engine."""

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

    @property
    def flags(self) -> int:
        return self.reserved[0] if len(self.reserved) >= 1 else 0

    @property
    def dropped_since_last(self) -> int:
        return self.reserved[1] if len(self.reserved) >= 2 else 0

    @property
    def protocol_version(self) -> int:
        return self.reserved[3] if len(self.reserved) >= 4 else 0

    @property
    def is_warmup(self) -> bool:
        return bool(self.flags & FLAG_WARMUP)

    @property
    def hr_anomaly(self) -> bool:
        return bool(self.flags & FLAG_HR_ANOMALY)

    @property
    def motion_anomaly(self) -> bool:
        return bool(self.flags & FLAG_MOTION_ANOMALY)

    @property
    def packet_drop(self) -> bool:
        return bool(self.flags & FLAG_PACKET_DROP)

    @property
    def bad_input(self) -> bool:
        return bool(self.flags & (FLAG_BAD_QUAT | FLAG_BAD_TIMESTAMP | FLAG_BAD_INPUT))

    def to_json_dict(self) -> dict:
        """JSON-safe representation replacing raw ``reserved`` bytes with structured flags."""

        return {
            "timestamp_us": self.timestamp_us,
            "sequence": self.sequence,
            "accel_global": list(self.accel_global),
            "gyro_global": list(self.gyro_global),
            "euler_rpy_deg": list(self.euler_rpy_deg),
            "heart_rate_bpm": round(self.heart_rate_bpm, 2),
            "jerk_norm": round(self.jerk_norm, 4),
            "hr_z_score": round(self.hr_z_score, 3),
            "motion_z_score": round(self.motion_z_score, 3),
            "macd_histogram": round(self.macd_histogram, 4),
            "flags": decode_flag_names(self.flags),
            "dropped_since_last": self.dropped_since_last,
            "protocol_version": self.protocol_version,
        }


class WindowMetrics(BaseModel):
    """Aggregates for one analysis window of telemetry."""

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
    # Extended diagnostics (defaults preserve compatibility with older serialized windows).
    heart_rate_min: float = 0.0
    hr_z_max_abs: float = 0.0
    motion_z_max: float = 0.0
    yaw_std_deg: float = 0.0
    accel_dyn_rms: float = 0.0
    cadence_hz: float = 0.0
    macd_abs_max: float = 0.0
    sample_rate_hz: float = 0.0
    anomaly_count: int = 0
    hr_anomaly_count: int = 0
    motion_anomaly_count: int = 0
    dropped_packets: int = 0
    bad_input_count: int = 0
    warmup_ratio: float = 0.0


class CoachInsight(BaseModel):
    """Structured output produced by the agentic Performance Coach."""

    window_index: int
    status: Literal["warmup", "optimal", "caution", "alert"]
    summary: str
    cues: list[str] = Field(default_factory=list)
    anomalies: list[str] = Field(default_factory=list)
    trend_notes: list[str] = Field(default_factory=list)
    recommended_action: str
    tool_trace: list[dict] = Field(default_factory=list)
    metrics_snapshot: dict = Field(default_factory=dict)
    source: str = "heuristic"
