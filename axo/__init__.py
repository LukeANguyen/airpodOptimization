"""AXO: AirPod Exercise Optimization System — ingestion, DSP engine, and coaching agent."""

from axo.engine import AnomalyDetector, TelemetryProcessor
from axo.models import CoachInsight, RawImuPacket, TelemetryPacket, WindowMetrics
from axo.session import WorkoutSession

__all__ = [
    "AnomalyDetector",
    "CoachInsight",
    "RawImuPacket",
    "TelemetryPacket",
    "TelemetryProcessor",
    "WindowMetrics",
    "WorkoutSession",
    "__version__",
]

__version__ = "0.2.0"
