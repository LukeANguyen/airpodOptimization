"""End-to-end demo: mock IMU → ``axo_bridge`` → 30s Performance Coach insights."""

from __future__ import annotations

import argparse
import asyncio

from axo.bridge_client import TcpBridgeClient
from axo.demos import mock_raw_packet_stream
from axo.pipeline import coach_live_session


async def _run(host: str, port: int, window_s: float, hz: float, duration_s: float) -> None:
    """Connect to the C++ bridge and stream synthetic packets through the coaching pipeline."""

    client = TcpBridgeClient(host, port)
    await client.connect()
    try:
        await coach_live_session(
            client,
            mock_raw_packet_stream(hz=hz, duration_s=duration_s),
            window_seconds=window_s,
        )
    finally:
        await client.close()


def main() -> None:
    """Parse CLI arguments and run the asyncio demo."""

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--window-seconds", type=float, default=30.0)
    p.add_argument("--hz", type=float, default=50.0)
    p.add_argument("--duration", type=float, default=65.0)
    args = p.parse_args()
    asyncio.run(_run(args.host, args.port, args.window_seconds, args.hz, args.duration))


if __name__ == "__main__":
    main()
