"""Simulate high-rate AirPods Pro IMU/HR frames and stream them to ``axo_bridge`` (TCP or Windows pipe)."""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

from axo.binary_layout import RAW_IMU_SIZE, TELEMETRY_SIZE
from axo.demos import mock_raw_packet_stream
from axo.serialization import raw_imu_to_bytes, telemetry_from_bytes


async def _pipe_roundtrip(payload: bytes) -> bytes:
    """Write one raw frame and read one telemetry frame via a Windows named pipe (thread offload)."""

    if sys.platform != "win32":
        msg = "--pipe is only supported on Windows"
        raise SystemExit(msg)

    def _sync() -> bytes:
        path = r"\\.\pipe\AXO_TELEMETRY"
        with open(path, "r+b", buffering=0) as pipe:  # noqa: SIM115
            pipe.write(payload)
            pipe.flush()
            return pipe.read(TELEMETRY_SIZE)

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _sync)


async def main_async(args: argparse.Namespace) -> None:
    """Drive the mock generator and print rolling telemetry summaries."""

    stream = mock_raw_packet_stream(hz=args.rate, duration_s=args.seconds)
    reader: asyncio.StreamReader | None = None
    writer: asyncio.StreamWriter | None = None
    if not args.pipe:
        reader, writer = await asyncio.open_connection(args.host, args.port)

    count = 0
    t_print = time.perf_counter()
    async for raw in stream:
        payload = raw_imu_to_bytes(raw)
        if args.pipe:
            blob = await _pipe_roundtrip(payload)
        else:
            assert writer is not None and reader is not None
            writer.write(payload)
            await writer.drain()
            blob = await reader.readexactly(TELEMETRY_SIZE)
        tele = telemetry_from_bytes(blob)
        count += 1
        now = time.perf_counter()
        if now - t_print >= 1.0:
            t_print = now
            print(
                f"seq={tele.sequence} hr={tele.heart_rate_bpm:.1f} "
                f"jerk={tele.jerk_norm:.3f} mot_z={tele.motion_z_score:.2f}",
                flush=True,
            )
        if args.max_packets and count >= args.max_packets:
            break

    if writer is not None:
        writer.close()
        await writer.wait_closed()


def parse_args() -> argparse.Namespace:
    """CLI for choosing transport, rate, and duration."""

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--rate", type=float, default=50.0, help="Samples per second.")
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--max-packets", type=int, default=0, help="Stop after N packets (0 = no limit).")
    p.add_argument(
        "--pipe",
        action="store_true",
        help="Use Windows named pipe transport (server must be started with axo_bridge --pipe).",
    )
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    print(f"mock_airpod_stream: raw={RAW_IMU_SIZE}B telem={TELEMETRY_SIZE}B", flush=True)
    asyncio.run(main_async(args))
