"""End-to-end demo: synthetic IMU/HR -> AXO DSP engine -> windowed Performance Coach insights."""

from __future__ import annotations

import argparse
import asyncio
import json

from axo.bridge_client import BridgeClient, LocalEngineClient, TcpBridgeClient
from axo.demos import SCENARIOS, mock_raw_packet_stream
from axo.models import CoachInsight, WindowMetrics
from axo.pipeline import coach_live_session


async def _run(
    host: str,
    port: int,
    window_s: float,
    hz: float,
    duration_s: float,
    scenario: str,
    local: bool,
    realtime: bool,
    as_json: bool,
) -> None:
    client: BridgeClient = LocalEngineClient() if local else TcpBridgeClient(host, port)

    def _emit(metrics: WindowMetrics, insight: CoachInsight) -> None:
        if as_json:
            print(json.dumps({"window": metrics.model_dump(), "insight": insight.model_dump()}), flush=True)
        else:
            print(
                f"[W{insight.window_index} | {insight.status.upper()} | {insight.source}] "
                f"{insight.summary}\n  Action: {insight.recommended_action}",
                flush=True,
            )

    async with client:
        await coach_live_session(
            client,
            mock_raw_packet_stream(hz=hz, duration_s=duration_s, scenario=scenario, realtime=realtime),
            window_seconds=window_s,
            on_structured_insight=_emit,
        )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--window-seconds", type=float, default=10.0)
    p.add_argument("--hz", type=float, default=50.0)
    p.add_argument("--duration", type=float, default=32.0)
    p.add_argument("--scenario", default="fatigue", choices=sorted(SCENARIOS))
    p.add_argument("--local", action="store_true", help="Run with Python parity engine (no C++ daemon).")
    p.add_argument("--realtime", action="store_true", help="Pace stream in wall-clock time.")
    p.add_argument("--json", action="store_true", help="Emit newline-delimited JSON records.")
    args = p.parse_args()
    asyncio.run(
        _run(
            args.host,
            args.port,
            args.window_seconds,
            args.hz,
            args.duration,
            args.scenario,
            args.local,
            args.realtime,
            args.json,
        )
    )


if __name__ == "__main__":
    main()
