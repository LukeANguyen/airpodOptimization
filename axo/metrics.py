"""Windowed aggregates over telemetry samples for coaching inputs."""

from __future__ import annotations

from statistics import mean
from statistics import pstdev

from axo.models import TelemetryPacket, WindowMetrics


def _pop_std_deg(values: list[float]) -> float:
    """Population stddev for small samples; returns 0.0 for degenerate windows."""

    if len(values) < 2:
        return 0.0
    return float(pstdev(values))


def _percentile_nearest(values: list[float], q: float) -> float:
    """Return the ``q`` nearest-rank percentile (``q`` in ``[0,1]``) with deterministic indexing."""

    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    idx = min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))
    return xs[idx]


def aggregate_window(samples: list[TelemetryPacket]) -> WindowMetrics:
    """Collapse a contiguous telemetry batch into scalar stability + cardiovascular stress proxies."""

    if not samples:
        msg = "samples must be non-empty"
        raise ValueError(msg)

    ts_start = samples[0].timestamp_us
    ts_end = samples[-1].timestamp_us
    hrs = [s.heart_rate_bpm for s in samples]
    jerks = [s.jerk_norm for s in samples]
    rolls = [s.euler_rpy_deg[0] for s in samples]
    pitches = [s.euler_rpy_deg[1] for s in samples]
    hr_z = [s.hr_z_score for s in samples]
    mot_z = [s.motion_z_score for s in samples]
    macd = [s.macd_histogram for s in samples]

    return WindowMetrics(
        window_start_us=ts_start,
        window_end_us=ts_end,
        sample_count=len(samples),
        heart_rate_mean=float(mean(hrs)),
        heart_rate_max=float(max(hrs)),
        jerk_mean=float(mean(jerks)),
        jerk_p95=_percentile_nearest(jerks, 0.95),
        roll_std_deg=_pop_std_deg(rolls),
        pitch_std_deg=_pop_std_deg(pitches),
        hr_z_mean=float(mean(hr_z)),
        motion_z_mean=float(mean(mot_z)),
        macd_mean=float(mean(macd)),
    )
