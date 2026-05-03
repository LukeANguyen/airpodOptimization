"""High-level asyncio orchestration: raw packets → telemetry → 30s coaching windows."""

from __future__ import annotations

from collections.abc import AsyncIterator

from axo.agent import generate_coach_insight
from axo.bridge_client import TcpBridgeClient
from axo.metrics import aggregate_window
from axo.models import RawImuPacket, TelemetryPacket
from axo.session import WorkoutSession


async def iter_processed_stream(
    client: TcpBridgeClient, raw_stream: AsyncIterator[RawImuPacket]
) -> AsyncIterator[TelemetryPacket]:
    """Map an async raw packet iterator through ``client.roundtrip`` without blocking the event loop."""

    async for raw in raw_stream:
        yield await client.roundtrip(raw)


async def coach_live_session(
    client: TcpBridgeClient,
    raw_stream: AsyncIterator[RawImuPacket],
    *,
    window_seconds: float = 30.0,
    on_insight=None,
) -> None:
    """Accumulate telemetry into ``window_seconds`` slices and emit coaching insights."""

    session = WorkoutSession()
    window_buf: list[TelemetryPacket] = []
    window_start_us: int | None = None

    async for tele in iter_processed_stream(client, raw_stream):
        session.append_sample(tele)
        if window_start_us is None:
            window_start_us = tele.timestamp_us
        window_buf.append(tele)

        span_us = tele.timestamp_us - window_start_us
        if span_us >= int(window_seconds * 1_000_000):
            metrics = aggregate_window(window_buf)
            session.append_window(metrics)
            text = await generate_coach_insight(metrics, session)
            if on_insight is not None:
                on_insight(metrics, text)
            else:
                print(text, flush=True)
            window_buf.clear()
            window_start_us = tele.timestamp_us
