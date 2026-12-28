"""Simulate AirPods Pro IMU/HR frames and stream them to ``axo_bridge`` (TCP or Windows pipe)."""

from __future__ import annotations

import argparse
import asyncio
import time

from axo.binary_layout import RAW_IMU_SIZE, TELEMETRY_SIZE, decode_flag_names
from axo.bridge_client import BridgeClient, LocalEngineClient, PipeBridgeClient, TcpBridgeClient
from axo.demos import SCENARIOS, mock_raw_packet_stream


async def main_async(args: argparse.Namespace) -> None:
    """Drive the mock generator over a single persistent transport and print summaries."""

    client: BridgeClient
    if args.local:
        client = LocalEngineClient()
    elif args.pipe:
        client = PipeBridgeClient()
    else:
        client = TcpBridgeClient(args.host, args.port)

    async with client:
        stream = mock_raw_packet_stream(
            hz=args.rate,
            duration_s=args.seconds,
            scenario=args.scenario,
            realtime=args.realtime,
        )
        count = 0
        t_print = time.perf_counter()
        async for raw in stream:
            tele = await client.roundtrip(raw)
            count += 1
            now = time.perf_counter()
            if now - t_print >= 1.0 or count == 1:
                t_print = now
                flags = ",".join(decode_flag_names(tele.flags)) or "ok"
                print(
                    f"seq={tele.sequence} hr={tele.heart_rate_bpm:.1f} "
                    f"jerk={tele.jerk_norm:.3f} hr_z={tele.hr_z_score:.2f} "
                    f"mot_z={tele.motion_z_score:.2f} flags={flags}",
                    flush=True,
                )
            if args.max_packets and count >= args.max_packets:
                break
        print(f"stream complete: {count} packets via {client.mode}", flush=True)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--rate", type=float, default=50.0, help="Samples per second.")
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--scenario", default="fatigue", choices=sorted(SCENARIOS))
    p.add_argument("--realtime", action="store_true", help="Pace emission in wall-clock time.")
    p.add_argument("--max-packets", type=int, default=0, help="Stop after N packets (0 = no limit).")
    p.add_argument("--pipe", action="store_true", help="Use Windows named pipe transport.")
    p.add_argument("--local", action="store_true", help="Use in-process Python parity engine.")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    print(f"mock_airpod_stream: raw={RAW_IMU_SIZE}B telem={TELEMETRY_SIZE}B", flush=True)
    asyncio.run(main_async(args))
