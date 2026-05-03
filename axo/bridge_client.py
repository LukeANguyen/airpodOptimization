"""Async clients for the AXO C++ bridge (TCP loopback or Windows named pipe)."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator

from axo.binary_layout import TELEMETRY_SIZE
from axo.models import RawImuPacket, TelemetryPacket
from axo.serialization import raw_imu_to_bytes, telemetry_from_bytes


class TcpBridgeClient:
    """Bidirectional asyncio client: sends ``RawImuPacket``, receives ``TelemetryPacket`` per round-trip."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self._host = host
        self._port = port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self) -> None:
        """Open a TCP connection to ``axo_bridge``."""

        self._reader, self._writer = await asyncio.open_connection(self._host, self._port)

    async def close(self) -> None:
        """Shutdown the transport and flush buffers."""

        if self._writer is not None:
            self._writer.close()
            await self._writer.wait_closed()
        self._reader = None
        self._writer = None

    async def roundtrip(self, raw: RawImuPacket) -> TelemetryPacket:
        """Send one raw frame and await the matching processed telemetry reply."""

        if self._reader is None or self._writer is None:
            msg = "client is not connected"
            raise RuntimeError(msg)
        payload = raw_imu_to_bytes(raw)
        self._writer.write(payload)
        await self._writer.drain()
        buf = await self._reader.readexactly(TELEMETRY_SIZE)
        return telemetry_from_bytes(buf)


async def iter_roundtrips(
    client: TcpBridgeClient, packets: AsyncIterator[RawImuPacket]
) -> AsyncIterator[TelemetryPacket]:
    """Stream processed telemetry for an async iterator of raw packets (non-blocking ingestion)."""

    async for pkt in packets:
        yield await client.roundtrip(pkt)


def _open_windows_pipe_sync(path: str = r"\\.\pipe\AXO_TELEMETRY"):
    """Open a duplex Windows named pipe (blocking). Used from a worker thread."""

    return open(path, "r+b", buffering=0)  # noqa: SIM115 - intentional raw pipe handle


class PipeBridgeClient:
    """Windows named-pipe client matching ``axo_bridge --pipe`` (duplex byte stream)."""

    def __init__(self, path: str = r"\\.\pipe\AXO_TELEMETRY") -> None:
        if sys.platform != "win32":
            msg = "PipeBridgeClient is only supported on Windows"
            raise RuntimeError(msg)
        self._path = path
        self._pipe = None

    async def connect(self) -> None:
        """Connect to the pipe (may block briefly until ``ConnectNamedPipe`` completes server-side)."""

        loop = asyncio.get_running_loop()
        self._pipe = await loop.run_in_executor(None, _open_windows_pipe_sync, self._path)

    async def close(self) -> None:
        """Close the pipe handle."""

        if self._pipe is not None:
            self._pipe.close()
            self._pipe = None

    async def roundtrip(self, raw: RawImuPacket) -> TelemetryPacket:
        """Blocking read/write issued via ``asyncio.to_thread``/executor for asyncio compatibility."""

        if self._pipe is None:
            msg = "client is not connected"
            raise RuntimeError(msg)
        payload = raw_imu_to_bytes(raw)
        loop = asyncio.get_running_loop()

        def _rw() -> TelemetryPacket:
            self._pipe.write(payload)
            self._pipe.flush()
            data = self._pipe.read(TELEMETRY_SIZE)
            if len(data) != TELEMETRY_SIZE:
                msg = "short read from pipe"
                raise OSError(msg)
            return telemetry_from_bytes(data)

        return await loop.run_in_executor(None, _rw)
