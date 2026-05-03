"""Session-scoped workout memory so the coach can compare against earlier windows."""

from __future__ import annotations

from collections import deque

from axo.models import TelemetryPacket, WindowMetrics


class WorkoutSession:
    """Tracks workout timeline: rolling telemetry history and baseline window aggregates."""

    def __init__(self, history_seconds: float = 600.0, assumed_sample_hz: float = 50.0) -> None:
        max_samples = int(history_seconds * assumed_sample_hz * 1.2)
        self._telemetry: deque[TelemetryPacket] = deque(maxlen=max(1024, max_samples))
        self._windows: deque[WindowMetrics] = deque(maxlen=256)
        self._baseline: WindowMetrics | None = None

    def append_sample(self, packet: TelemetryPacket) -> None:
        """Append one processed sample to the rolling session buffer."""

        self._telemetry.append(packet)

    def append_window(self, metrics: WindowMetrics) -> None:
        """Record a completed analysis window and optionally capture the first window as baseline."""

        self._windows.append(metrics)
        if self._baseline is None:
            self._baseline = metrics

    @property
    def baseline(self) -> WindowMetrics | None:
        """First completed window aggregate (warm-up proxy), if available."""

        return self._baseline

    def recent_telemetry(self, max_items: int | None = None) -> list[TelemetryPacket]:
        """Return recent telemetry from oldest-to-newest within the deque window."""

        if max_items is None:
            return list(self._telemetry)
        tail = list(self._telemetry)[-max_items:]
        return tail
