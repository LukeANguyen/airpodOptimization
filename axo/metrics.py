"""Windowed biomechanical and signal-integrity aggregates over telemetry samples."""

from __future__ import annotations

import math
from statistics import mean

from axo.engine import GRAVITY_MPS2
from axo.models import TelemetryPacket, WindowMetrics


def _circular_std_deg(angles_deg: list[float]) -> float:
    """Circular standard deviation (degrees) resistant to +/-180 wraparound."""

    if len(angles_deg) < 2:
        return 0.0
    sin_sum = 0.0
    cos_sum = 0.0
    for deg in angles_deg:
        rad = math.radians(deg)
        sin_sum += math.sin(rad)
        cos_sum += math.cos(rad)
    n = float(len(angles_deg))
    r = math.hypot(sin_sum, cos_sum) / n
    # Guard floating-point rounding slightly above 1.0 or near 0.0.
    r = min(1.0, max(1e-12, r))
    if r >= 1.0 - 1e-12:
        return 0.0
    return math.degrees(math.sqrt(-2.0 * math.log(r)))


def _percentile_nearest(values: list[float], q: float) -> float:
    """Return the ``q`` nearest-rank percentile (``q`` in ``[0,1]``)."""

    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    idx = min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))
    return xs[idx]


def _estimate_cadence_hz(timestamps_us: list[int], dyn_accels: list[float]) -> float:
    """Estimate cyclical step/rep rate (Hz) via thresholded upward crossings with refractory."""

    n = len(dyn_accels)
    if n < 6 or len(timestamps_us) != n:
        return 0.0
    duration_s = (timestamps_us[-1] - timestamps_us[0]) * 1e-6
    if duration_s < 0.5:
        return 0.0
    mu = math.fsum(dyn_accels) / n
    var = math.fsum((x - mu) * (x - mu) for x in dyn_accels) / n
    sigma = math.sqrt(max(var, 0.0))
    if sigma < 0.15:
        return 0.0
    threshold = mu + 0.55 * sigma
    refractory_us = 250_000  # <= 4 Hz upper bound for human cadence
    last_cross_us = -refractory_us
    peaks = 0
    above_prev = dyn_accels[0] > threshold
    for i in range(1, n):
        above_now = dyn_accels[i] > threshold
        if above_now and not above_prev:
            ts = timestamps_us[i]
            if ts - last_cross_us >= refractory_us:
                peaks += 1
                last_cross_us = ts
        above_prev = above_now
    if peaks < 2:
        return 0.0
    return peaks / duration_s


def aggregate_window(samples: list[TelemetryPacket]) -> WindowMetrics:
    """Collapse a contiguous telemetry batch into stability, load, and integrity metrics."""

    if not samples:
        msg = "samples must be non-empty"
        raise ValueError(msg)

    ts_list = [s.timestamp_us for s in samples]
    ts_start = ts_list[0]
    ts_end = ts_list[-1]
    span_s = max((ts_end - ts_start) * 1e-6, 0.0)
    sample_rate_hz = (len(samples) - 1) / span_s if (len(samples) > 1 and span_s > 0.0) else 0.0

    hrs = [s.heart_rate_bpm for s in samples if math.isfinite(s.heart_rate_bpm)] or [0.0]
    jerks = [s.jerk_norm for s in samples if math.isfinite(s.jerk_norm)] or [0.0]
    rolls = [s.euler_rpy_deg[0] for s in samples if math.isfinite(s.euler_rpy_deg[0])]
    pitches = [s.euler_rpy_deg[1] for s in samples if math.isfinite(s.euler_rpy_deg[1])]
    yaws = [s.euler_rpy_deg[2] for s in samples if math.isfinite(s.euler_rpy_deg[2])]
    hr_z = [s.hr_z_score for s in samples if math.isfinite(s.hr_z_score)] or [0.0]
    mot_z = [s.motion_z_score for s in samples if math.isfinite(s.motion_z_score)] or [0.0]
    macd = [s.macd_histogram for s in samples if math.isfinite(s.macd_histogram)] or [0.0]

    dyn_accels = []
    for s in samples:
        ax, ay, az = s.accel_global
        if math.isfinite(ax) and math.isfinite(ay) and math.isfinite(az):
            dyn_accels.append(math.sqrt(ax * ax + ay * ay + az * az) - GRAVITY_MPS2)
        else:
            dyn_accels.append(0.0)
    accel_dyn_rms = math.sqrt(math.fsum(d * d for d in dyn_accels) / len(dyn_accels))

    hr_anom = sum(1 for s in samples if s.hr_anomaly)
    mot_anom = sum(1 for s in samples if s.motion_anomaly)
    anom = sum(1 for s in samples if s.hr_anomaly or s.motion_anomaly)
    dropped = sum(s.dropped_since_last for s in samples)
    bad_inputs = sum(1 for s in samples if s.bad_input)
    warmups = sum(1 for s in samples if s.is_warmup)

    return WindowMetrics(
        window_start_us=ts_start,
        window_end_us=ts_end,
        sample_count=len(samples),
        heart_rate_mean=float(mean(hrs)),
        heart_rate_max=float(max(hrs)),
        heart_rate_min=float(min(hrs)),
        jerk_mean=float(mean(jerks)),
        jerk_p95=_percentile_nearest(jerks, 0.95),
        roll_std_deg=_circular_std_deg(rolls),
        pitch_std_deg=_circular_std_deg(pitches),
        yaw_std_deg=_circular_std_deg(yaws),
        hr_z_mean=float(mean(hr_z)),
        hr_z_max_abs=float(max(abs(v) for v in hr_z)),
        motion_z_mean=float(mean(mot_z)),
        motion_z_max=float(max(mot_z)),
        macd_mean=float(mean(macd)),
        macd_abs_max=float(max(abs(v) for v in macd)),
        accel_dyn_rms=float(accel_dyn_rms),
        cadence_hz=_estimate_cadence_hz(ts_list, dyn_accels),
        sample_rate_hz=float(sample_rate_hz),
        anomaly_count=anom,
        hr_anomaly_count=hr_anom,
        motion_anomaly_count=mot_anom,
        dropped_packets=dropped,
        bad_input_count=bad_inputs,
        warmup_ratio=warmups / float(len(samples)),
    )
