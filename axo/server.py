"""Starlette ASGI server providing HTTP + SSE streaming for Vercel and local deployments.

Routes:
  GET  /                  Health + API overview
  GET  /api/health        Backend status, engine mode, LLM provider status
  GET  /api/scenarios     Available synthetic workout scenarios
  GET  /api/stream        Server-Sent Events (SSE) live telemetry + window + insight stream
  POST /api/ingest        Ingest JSON packet(s) or raw 56-byte binary frames
  POST /api/coach         Run agentic coach on caller-supplied WindowMetrics
  POST /api/session/analyze  Process a full batch of RawImuPackets into windows + insights
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from axo import __version__
from axo.agent import get_llm_provider_status, run_coach_agent
from axo.binary_layout import RAW_IMU_SIZE
from axo.bridge_client import BridgeClient, LocalEngineClient, TcpBridgeClient
from axo.demos import SCENARIOS, mock_raw_packet_stream
from axo.models import RawImuPacket, WindowMetrics
from axo.pipeline import analyze_raw_packets, stream_coaching_events
from axo.serialization import raw_imu_from_bytes, telemetry_to_bytes
from axo.session import WorkoutSession

MAX_BATCH_PACKETS = 10_000
MAX_STREAM_DURATION_S = 55.0  # stays safely inside Vercel 60s maxDuration


def _cors_origins() -> list[str]:
    raw = os.environ.get("AXO_CORS_ORIGINS", "*").strip()
    if not raw or raw == "*":
        return ["*"]
    return [item.strip() for item in raw.split(",") if item.strip()]


async def _open_engine_client() -> tuple[BridgeClient, str]:
    """Use C++ TCP bridge when ``AXO_BRIDGE_HOST`` is configured & reachable; else parity engine."""

    host = os.environ.get("AXO_BRIDGE_HOST", "").strip()
    require_cpp = os.environ.get("AXO_REQUIRE_CPP_BRIDGE", "0") == "1"
    if host:
        port = int(os.environ.get("AXO_BRIDGE_PORT", "8765"))
        tcp = TcpBridgeClient(host, port, connect_timeout=1.5, io_timeout=3.0)
        try:
            await tcp.connect()
            return tcp, f"cpp_tcp:{host}:{port}"
        except OSError:
            if require_cpp:
                raise
    local = LocalEngineClient()
    await local.connect()
    return local, "python_native"


def _parse_bool(val: str | None, default: bool) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _sse_frame(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def health(request: Request) -> JSONResponse:
    del request
    bridge_host = os.environ.get("AXO_BRIDGE_HOST", "").strip()
    bridge_port = int(os.environ.get("AXO_BRIDGE_PORT", "8765")) if bridge_host else None
    engine_configured = f"cpp_tcp:{bridge_host}:{bridge_port}" if bridge_host else "python_native"
    return JSONResponse(
        {
            "status": "ok",
            "service": "axo-backend",
            "version": __version__,
            "engine_configured": engine_configured,
            "llm": get_llm_provider_status(),
            "scenarios": list(SCENARIOS.keys()),
            "endpoints": [
                "/api/health",
                "/api/scenarios",
                "/api/stream",
                "/api/ingest",
                "/api/coach",
                "/api/session/analyze",
            ],
        }
    )


async def list_scenarios(request: Request) -> JSONResponse:
    del request
    return JSONResponse({"scenarios": SCENARIOS})


async def sse_stream(request: Request) -> Response:
    """Stream real-time ``telemetry``, ``window``, ``insight``, and ``done`` SSE events."""

    q = request.query_params
    scenario = q.get("scenario", "fatigue").strip().lower()
    if scenario not in SCENARIOS:
        return JSONResponse(
            {"error": f"unknown scenario {scenario!r}", "valid_scenarios": sorted(SCENARIOS)},
            status_code=400,
        )

    try:
        hz = min(100.0, max(1.0, float(q.get("hz", "20"))))
        duration_s = min(MAX_STREAM_DURATION_S, max(1.0, float(q.get("duration", "20"))))
        window_s = min(30.0, max(1.0, float(q.get("window_seconds", "5"))))
        stride = min(100, max(1, int(q.get("stride", "2"))))
    except ValueError:
        return JSONResponse({"error": "invalid numeric query parameter"}, status_code=400)

    realtime = _parse_bool(q.get("realtime"), True)

    async def event_gen():
        client, mode = await _open_engine_client()
        try:
            yield _sse_frame(
                "meta",
                {
                    "engine": mode,
                    "scenario": scenario,
                    "hz": hz,
                    "duration_s": duration_s,
                    "window_seconds": window_s,
                    "realtime": realtime,
                },
            )
            raw_stream = mock_raw_packet_stream(
                hz=hz, duration_s=duration_s, scenario=scenario, realtime=realtime
            )
            async for ev in stream_coaching_events(
                client,
                raw_stream,
                window_seconds=window_s,
                flush_partial=True,
                telemetry_stride=stride,
            ):
                if await request.is_disconnected():
                    break
                yield _sse_frame(ev["type"], ev["data"])
        except asyncio.CancelledError:
            pass
        finally:
            await client.close()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def ingest(request: Request) -> Response:
    """Ingest JSON packet(s) or raw packed 56-byte ``RawImuPacket`` frames."""

    content_type = request.headers.get("content-type", "").lower()
    want_binary = request.query_params.get("format", "").lower() == "binary"
    packets: list[RawImuPacket] = []

    if "application/octet-stream" in content_type:
        body = await request.body()
        if not body or len(body) % RAW_IMU_SIZE != 0:
            return JSONResponse(
                {"error": f"binary payload length must be a non-zero multiple of {RAW_IMU_SIZE} bytes"},
                status_code=400,
            )
        count = len(body) // RAW_IMU_SIZE
        if count > MAX_BATCH_PACKETS:
            return JSONResponse({"error": f"batch exceeds max {MAX_BATCH_PACKETS} packets"}, status_code=413)
        for i in range(count):
            chunk = body[i * RAW_IMU_SIZE : (i + 1) * RAW_IMU_SIZE]
            packets.append(raw_imu_from_bytes(chunk))
    else:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid JSON body"}, status_code=400)

        raw_list: list[Any]
        if isinstance(payload, dict) and "packet" in payload:
            raw_list = [payload["packet"]]
        elif isinstance(payload, dict) and isinstance(payload.get("packets"), list):
            raw_list = payload["packets"]
        elif isinstance(payload, list):
            raw_list = payload
        else:
            return JSONResponse(
                {"error": "expected {'packet': {...}}, {'packets': [...]}, or a JSON list"},
                status_code=400,
            )

        if not raw_list:
            return JSONResponse({"error": "packet batch must not be empty"}, status_code=400)
        if len(raw_list) > MAX_BATCH_PACKETS:
            return JSONResponse({"error": f"batch exceeds max {MAX_BATCH_PACKETS} packets"}, status_code=413)

        try:
            packets = [RawImuPacket.model_validate(item) for item in raw_list]
        except ValidationError as exc:
            return JSONResponse({"error": "packet validation failed", "details": exc.errors()}, status_code=422)

    client, mode = await _open_engine_client()
    try:
        processed = [await client.roundtrip(pkt) for pkt in packets]
    finally:
        await client.close()

    if want_binary:
        blob = b"".join(telemetry_to_bytes(p) for p in processed)
        return Response(blob, media_type="application/octet-stream", headers={"X-AXO-Engine": mode})

    return JSONResponse(
        {
            "engine": mode,
            "count": len(processed),
            "telemetry": [p.to_json_dict() for p in processed],
        }
    )


async def coach(request: Request) -> JSONResponse:
    """Run the agentic AI coach on caller-supplied ``WindowMetrics`` (and optional baseline)."""

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)

    if not isinstance(payload, dict) or "window" not in payload:
        return JSONResponse({"error": "expected {'window': WindowMetrics, ...}"}, status_code=400)

    try:
        window = WindowMetrics.model_validate(payload["window"])
        baseline = (
            WindowMetrics.model_validate(payload["baseline"])
            if payload.get("baseline") is not None
            else None
        )
        history = [WindowMetrics.model_validate(w) for w in payload.get("history", [])]
    except ValidationError as exc:
        return JSONResponse({"error": "metrics validation failed", "details": exc.errors()}, status_code=422)

    session = WorkoutSession.from_windows(history, baseline=baseline)
    session.append_window(window)
    insight = await run_coach_agent(window, session)
    return JSONResponse({"insight": insight.model_dump(), "session": session.to_summary_dict()})


async def analyze_session_endpoint(request: Request) -> JSONResponse:
    """Statelessly analyze a batch of raw packets into telemetry, windows, and insights."""

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)

    if not isinstance(payload, dict) or not isinstance(payload.get("packets"), list):
        return JSONResponse({"error": "expected {'packets': [...], 'window_seconds': ...}"}, status_code=400)

    raw_list = payload["packets"]
    if not raw_list:
        return JSONResponse({"error": "packets must not be empty"}, status_code=400)
    if len(raw_list) > MAX_BATCH_PACKETS:
        return JSONResponse({"error": f"batch exceeds max {MAX_BATCH_PACKETS} packets"}, status_code=413)

    try:
        packets = [RawImuPacket.model_validate(item) for item in raw_list]
        window_s = min(60.0, max(1.0, float(payload.get("window_seconds", 10.0))))
        baseline = (
            WindowMetrics.model_validate(payload["baseline"])
            if payload.get("baseline") is not None
            else None
        )
    except (ValidationError, ValueError) as exc:
        return JSONResponse({"error": "validation failed", "details": str(exc)}, status_code=422)

    client, mode = await _open_engine_client()
    try:
        result = await analyze_raw_packets(
            packets, window_seconds=window_s, client=client, baseline=baseline
        )
    finally:
        await client.close()

    result["engine"] = mode
    return JSONResponse(result)


PUBLIC_DIR = Path(__file__).resolve().parent.parent / "public"


async def index(request: Request) -> Response:
    index_file = PUBLIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, media_type="text/html; charset=utf-8")
    return await health(request)


def create_app() -> Starlette:
    routes: list[Any] = [
        Route("/", index, methods=["GET"]),
        Route("/api/health", health, methods=["GET"]),
        Route("/api/scenarios", list_scenarios, methods=["GET"]),
        Route("/api/stream", sse_stream, methods=["GET"]),
        Route("/api/ingest", ingest, methods=["POST"]),
        Route("/api/coach", coach, methods=["POST"]),
        Route("/api/session/analyze", analyze_session_endpoint, methods=["POST"]),
    ]
    if PUBLIC_DIR.is_dir():
        routes.append(Mount("/", app=StaticFiles(directory=str(PUBLIC_DIR), html=True), name="static"))
    middleware = [
        Middleware(
            CORSMiddleware,
            allow_origins=_cors_origins(),
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
        )
    ]
    return Starlette(routes=routes, middleware=middleware)


app = create_app()
