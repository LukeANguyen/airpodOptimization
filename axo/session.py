"""Session-scoped workout memory for baseline comparisons and multi-window trends."""

from __future__ import annotations

import itertools
import math
from collections import deque

from axo.models import TelemetryPacket, WindowMetrics


class WorkoutSession:
    """Tracks workout timeline: rolling telemetry history, windows, and baseline metrics."""

    def __init__(self, history_seconds: float = 600.0, assumed_sample_hz: float = 50.0) -> None:
        max_samples = int(max(history_seconds, 1.0) * max(assumed_sample_hz, 1.0) * 1.2)
        self._telemetry: deque[TelemetryPacket] = deque(maxlen=max(1024, max_samples))
        self._windows: deque[WindowMetrics] = deque(maxlen=256)
        self._baseline: WindowMetrics | None = None
        self.total_samples: int = 0
        self.total_dropped_packets: int = 0

    def reset(self) -> None:
        self._telemetry.clear()
        self._windows.clear()
        self._baseline = None
        self.total_samples = 0
        self.total_dropped_packets = 0

    def append_sample(self, packet: TelemetryPacket) -> None:
        """Append one processed sample to the rolling session buffer."""

        self._telemetry.append(packet)
        self.total_samples += 1
        self.total_dropped_packets += packet.dropped_since_last

    def append_window(self, metrics: WindowMetrics) -> None:
        """Record a completed analysis window and capture the first mature window as baseline."""

        self._windows.append(metrics)
        if self._baseline is None:
            self._baseline = metrics
        elif self._baseline.warmup_ratio > 0.75 and metrics.warmup_ratio <= 0.25:
            # Upgrade baseline once warmup ends so later drift comparisons stay accurate.
            self._baseline = metrics

    @property
    def baseline(self) -> WindowMetrics | None:
        """Opening mature window aggregate, if available."""

        return self._baseline

    @property
    def windows(self) -> list[WindowMetrics]:
        return list(self._windows)

    @property
    def latest_window(self) -> WindowMetrics | None:
        return self._windows[-1] if self._windows else None

    @property
    def window_count(self) -> int:
        return len(self._windows)

    def recent_telemetry(self, max_items: int | None = None) -> list[TelemetryPacket]:
        """Return recent telemetry from oldest-to-newest without copying the full deque."""

        if max_items is None:
            return list(self._telemetry)
        if max_items <= 0:
            return []
        tail = list(itertools.islice(reversed(self._telemetry), max_items))
        tail.reverse()
        return tail

    def cardiac_drift_bpm_per_min(self) -> float | None:
        """Ordinary least-squares HR slope across recorded windows (BPM/min)."""

        if len(self._windows) < 2:
            return None
        t0 = self._windows[0].window_start_us
        xs = [((w.window_start_us + w.window_end_us) * 0.5 - t0) * 1e-6 / 60.0 for w in self._windows]
        ys = [w.heart_rate_mean for w in self._windows]
        mx = math.fsum(xs) / len(xs)
        my = math.fsum(ys) / len(ys)
        denom = math.fsum((x - mx) * (x - mx) for x in xs)
        if denom <= 1e-9:
            return None
        numer = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
        return numer / denom

    def stability_delta_pct(self, current: WindowMetrics) -> float | None:
        """Percent change in combined roll/pitch RMS sway relative to baseline."""

        if self._baseline is None:
            return None
        base_stab = math.hypot(self._baseline.roll_std_deg, self._baseline.pitch_std_deg)
        cur_stab = math.hypot(current.roll_std_deg, current.pitch_std_deg)
        if base_stab < 0.25:
            return None
        return ((cur_stab - base_stab) / base_stab) * 100.0

    def to_summary_dict(self) -> dict:
        """Compact JSON-safe session snapshot for stateless HTTP clients (e.g. Vercel)."""

        return {
            "window_count": self.window_count,
            "total_samples": self.total_samples,
            "total_dropped_packets": self.total_dropped_packets,
            "cardiac_drift_bpm_per_min": (
                round(d, 2) if (d := self.cardiac_drift_bpm_per_min()) is not None else None
            ),
            "baseline": self._baseline.model_dump() if self._baseline is not None else None,
            "latest_window": self.latest_window.model_dump() if self.latest_window is not None else None,
        }

    @classmethod
    def from_windows(
        cls,
        windows: list[WindowMetrics],
        *,
        baseline: WindowMetrics | None = None,
    ) -> WorkoutSession:
        """Reconstruct a lightweight session from previously returned windows."""

        session = cls()
        if baseline is not None:
            session._baseline = baseline
        for w in windows:
            session.append_window(w)
            session.total_samples += w.sample_count
            session.total_dropped_packets += w.dropped_packets
        return session
