"""Async clients for AXO: C++ bridge (TCP/named pipe) or pure-Python parity engine."""

from __future__ import annotations

import asyncio
import socket
import sys
from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from axo.binary_layout import TELEMETRY_SIZE
from axo.engine import TelemetryProcessor
from axo.models import RawImuPacket, TelemetryPacket
from axo.serialization import raw_imu_to_bytes, telemetry_from_bytes


@runtime_checkable
class BridgeClient(Protocol):
    """Protocol shared by TCP, Windows named-pipe, and local parity engine clients."""

    async def connect(self) -> None: ...
    async def close(self) -> None: ...
    async def roundtrip(self, raw: RawImuPacket) -> TelemetryPacket: ...
    async def __aenter__(self) -> BridgeClient: ...
    async def __aexit__(self, exc_type, exc, tb) -> None: ...


class TcpBridgeClient:
    """Bidirectional asyncio client: sends ``RawImuPacket``, receives ``TelemetryPacket``."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        *,
        connect_timeout: float = 5.0,
        io_timeout: float = 5.0,
        verify_crc: bool = True,
    ) -> None:
        self._host = host
        self._port = port
        self._connect_timeout = connect_timeout
        self._io_timeout = io_timeout
        self._verify_crc = verify_crc
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()

    @property
    def mode(self) -> str:
        return "cpp_tcp"

    async def __aenter__(self) -> TcpBridgeClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def connect(self) -> None:
        """Open a low-latency (``TCP_NODELAY``) TCP connection to ``axo_bridge``."""

        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self._host, self._port),
            timeout=self._connect_timeout,
        )
        sock = self._writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

    async def close(self) -> None:
        """Shutdown the transport and flush buffers."""

        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=2.0)
            except (OSError, TimeoutError):
                pass

    async def roundtrip(self, raw: RawImuPacket) -> TelemetryPacket:
        """Send one raw frame and await the matching processed telemetry reply."""

        async with self._lock:
            if self._reader is None or self._writer is None:
                msg = "client is not connected"
                raise RuntimeError(msg)
            payload = raw_imu_to_bytes(raw)
            self._writer.write(payload)
            await asyncio.wait_for(self._writer.drain(), timeout=self._io_timeout)
            buf = await asyncio.wait_for(
                self._reader.readexactly(TELEMETRY_SIZE),
                timeout=self._io_timeout,
            )
            return telemetry_from_bytes(buf, verify_crc=self._verify_crc)


class LocalEngineClient:
    """In-process client backed by :class:`~axo.engine.TelemetryProcessor` (Vercel-safe)."""

    def __init__(self) -> None:
        self._processor = TelemetryProcessor()
        self._connected = False

    @property
    def mode(self) -> str:
        return "python_native"

    async def __aenter__(self) -> LocalEngineClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def connect(self) -> None:
        self._processor.reset()
        self._connected = True

    async def close(self) -> None:
        self._connected = False

    async def roundtrip(self, raw: RawImuPacket) -> TelemetryPacket:
        if not self._connected:
            msg = "client is not connected"
            raise RuntimeError(msg)
        return self._processor.process_raw(raw)


def _open_windows_pipe_sync(path: str = r"\\.\pipe\AXO_TELEMETRY"):
    """Open a duplex Windows named pipe (blocking). Used from a worker thread."""

    return open(path, "r+b", buffering=0)  # noqa: SIM115 - intentional raw pipe handle


def _read_exact_file(handle, size: int) -> bytes:
    """Loop-read until exactly ``size`` bytes are read or EOF is reached."""

    chunks = bytearray()
    while len(chunks) < size:
        chunk = handle.read(size - len(chunks))
        if not chunk:
            msg = f"short read / EOF from pipe (got {len(chunks)} of {size} bytes)"
            raise OSError(msg)
        chunks.extend(chunk)
    return bytes(chunks)


class PipeBridgeClient:
    """Windows named-pipe client matching ``axo_bridge --pipe`` (duplex byte stream)."""

    def __init__(self, path: str = r"\\.\pipe\AXO_TELEMETRY", *, verify_crc: bool = True) -> None:
        if sys.platform != "win32":
            msg = "PipeBridgeClient is only supported on Windows"
            raise RuntimeError(msg)
        self._path = path
        self._verify_crc = verify_crc
        self._pipe = None
        self._lock = asyncio.Lock()

    @property
    def mode(self) -> str:
        return "cpp_pipe"

    async def __aenter__(self) -> PipeBridgeClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def connect(self) -> None:
        """Connect to the pipe (blocks in executor until server accepts)."""

        loop = asyncio.get_running_loop()
        self._pipe = await loop.run_in_executor(None, _open_windows_pipe_sync, self._path)

    async def close(self) -> None:
        """Close the pipe handle safely after any in-flight round-trip finishes."""

        async with self._lock:
            if self._pipe is not None:
                pipe = self._pipe
                self._pipe = None
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, pipe.close)

    async def roundtrip(self, raw: RawImuPacket) -> TelemetryPacket:
        """Blocking read/write issued via executor with exact-length read loop."""

        async with self._lock:
            if self._pipe is None:
                msg = "client is not connected"
                raise RuntimeError(msg)
            payload = raw_imu_to_bytes(raw)
            pipe = self._pipe
            loop = asyncio.get_running_loop()

            def _rw() -> TelemetryPacket:
                pipe.write(payload)
                pipe.flush()
                data = _read_exact_file(pipe, TELEMETRY_SIZE)
                return telemetry_from_bytes(data, verify_crc=self._verify_crc)

            return await loop.run_in_executor(None, _rw)


async def iter_roundtrips(
    client: BridgeClient, packets: AsyncIterator[RawImuPacket]
) -> AsyncIterator[TelemetryPacket]:
    """Stream processed telemetry for an async iterator of raw packets."""

    async for pkt in packets:
        yield await client.roundtrip(pkt)
