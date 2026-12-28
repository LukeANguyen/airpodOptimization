"""High-level asyncio orchestration: raw packets -> telemetry -> windows -> agent insights."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable
from typing import Any

from axo.agent import run_coach_agent
from axo.bridge_client import BridgeClient, LocalEngineClient
from axo.metrics import aggregate_window
from axo.models import CoachInsight, RawImuPacket, TelemetryPacket, WindowMetrics
from axo.session import WorkoutSession


async def iter_processed_stream(
    client: BridgeClient, raw_stream: AsyncIterator[RawImuPacket]
) -> AsyncIterator[TelemetryPacket]:
    """Map an async raw packet iterator through ``client.roundtrip``."""

    async for raw in raw_stream:
        yield await client.roundtrip(raw)


async def stream_coaching_events(
    client: BridgeClient,
    raw_stream: AsyncIterator[RawImuPacket],
    *,
    window_seconds: float = 30.0,
    flush_partial: bool = True,
    telemetry_stride: int = 1,
    session: WorkoutSession | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield structured ``telemetry``, ``window``, ``insight``, and ``done`` events."""

    active_session = session if session is not None else WorkoutSession()
    window_buf: list[TelemetryPacket] = []
    window_start_us: int | None = None
    window_us = max(1, int(window_seconds * 1_000_000))
    stride = max(1, int(telemetry_stride))
    idx = 0

    async for tele in iter_processed_stream(client, raw_stream):
        active_session.append_sample(tele)
        if idx % stride == 0:
            yield {"type": "telemetry", "data": tele.to_json_dict()}
        idx += 1

        if window_start_us is None:
            window_start_us = tele.timestamp_us
        span_us = tele.timestamp_us - window_start_us
        if span_us < 0:
            # Non-monotonic jump: restart current accumulation window cleanly.
            window_buf.clear()
            window_start_us = tele.timestamp_us
            span_us = 0

        window_buf.append(tele)
        if span_us >= window_us:
            metrics = aggregate_window(window_buf)
            active_session.append_window(metrics)
            insight = await run_coach_agent(metrics, active_session)
            yield {"type": "window", "data": metrics.model_dump()}
            yield {"type": "insight", "data": insight.model_dump()}
            window_buf.clear()
            window_start_us = None

    if flush_partial and window_buf:
        metrics = aggregate_window(window_buf)
        active_session.append_window(metrics)
        insight = await run_coach_agent(metrics, active_session)
        yield {"type": "window", "data": metrics.model_dump()}
        yield {"type": "insight", "data": insight.model_dump()}
        window_buf.clear()

    yield {"type": "done", "data": active_session.to_summary_dict()}


async def coach_live_session(
    client: BridgeClient,
    raw_stream: AsyncIterator[RawImuPacket],
    *,
    window_seconds: float = 30.0,
    on_insight: Callable[[WindowMetrics, str], Any] | None = None,
    on_structured_insight: Callable[[WindowMetrics, CoachInsight], Any] | None = None,
    flush_partial: bool = True,
) -> WorkoutSession:
    """Accumulate telemetry into ``window_seconds`` slices and emit coaching insights."""

    session = WorkoutSession()
    last_metrics: WindowMetrics | None = None

    async for event in stream_coaching_events(
        client,
        raw_stream,
        window_seconds=window_seconds,
        flush_partial=flush_partial,
        telemetry_stride=10**9,  # skip raw telemetry yields when only insights are needed
        session=session,
    ):
        if event["type"] == "window":
            last_metrics = WindowMetrics.model_validate(event["data"])
        elif event["type"] == "insight" and last_metrics is not None:
            insight = CoachInsight.model_validate(event["data"])
            if on_structured_insight is not None:
                res = on_structured_insight(last_metrics, insight)
                if inspect.isawaitable(res):
                    await res
            elif on_insight is not None:
                res = on_insight(last_metrics, insight.summary)
                if inspect.isawaitable(res):
                    await res
            else:
                print(f"[{insight.status.upper()}] {insight.summary}", flush=True)

    return session


async def analyze_raw_packets(
    packets: list[RawImuPacket],
    *,
    window_seconds: float = 10.0,
    client: BridgeClient | None = None,
    baseline: WindowMetrics | None = None,
) -> dict[str, Any]:
    """Run full DSP + windowing + agent coaching over a batch of raw packets."""

    session = WorkoutSession()
    if baseline is not None:
        session._baseline = baseline  # noqa: SLF001 - intentional stateless session seed

    owns_client = client is None
    active_client = client if client is not None else LocalEngineClient()
    if owns_client:
        await active_client.connect()

    telemetry_items: list[dict[str, Any]] = []
    windows: list[dict[str, Any]] = []
    insights: list[dict[str, Any]] = []

    async def _gen() -> AsyncIterator[RawImuPacket]:
        for pkt in packets:
            yield pkt

    try:
        async for ev in stream_coaching_events(
            active_client,
            _gen(),
            window_seconds=window_seconds,
            flush_partial=True,
            telemetry_stride=1,
            session=session,
        ):
            if ev["type"] == "telemetry":
                telemetry_items.append(ev["data"])
            elif ev["type"] == "window":
                windows.append(ev["data"])
            elif ev["type"] == "insight":
                insights.append(ev["data"])
    finally:
        if owns_client:
            await active_client.close()

    return {
        "telemetry": telemetry_items,
        "windows": windows,
        "insights": insights,
        "summary": session.to_summary_dict(),
    }
