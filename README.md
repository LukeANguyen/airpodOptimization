# AXO — AirPod Exercise Optimization System

Real-time IMU + heart-rate diagnostics, anomaly detection, and agentic AI coaching for AirPods Pro (3rd gen).

## Architecture

- **`cpp/`** — High-frequency, zero-leak C++20 bridge (`axo_bridge`):
  - Packed, trivially copyable binary contracts: `RawImuPacket` (56B) and `TelemetryPacket` (72B) with diagnostic flags, dropped-packet counters, protocol version, and CRC-8.
  - Lock-free, cache-line-aligned SPSC `RingBuffer<T, Capacity>` with acquire/release atomics.
  - Quaternion vector rotation & ZYX Euler conversion with NaN/Inf sanitization and gimbal-lock handling.
  - Trailing-window (double-precision, unmasked) Z-score + sample-rate-aware MACD `AnomalyDetector` with timestamp-reversal and sequence-gap protection.
  - Multi-client TCP server (`TCP_NODELAY`, per-client isolated detector, clean signal/poll shutdown, worker thread reaping) and overlapped Windows named pipe server.
- **`axo/`** — Python package:
  - `engine.py`: pure-Python mathematical parity engine matching the C++ DSP pipeline (used automatically on Vercel or when `axo_bridge` isn't running).
  - `bridge_client.py`: async `TcpBridgeClient` (`TCP_NODELAY`), `PipeBridgeClient` (exact-length read loop), and `LocalEngineClient`.
  - `metrics.py` & `session.py`: circular angle stddev, cadence estimation, cardiac drift slope, stability trends, and stateless session snapshots.
  - `agent.py`: structured tool-grounded coaching agent (`analyze_cardiovascular_load`, `analyze_postural_stability`, `analyze_movement_smoothness`, `analyze_signal_integrity`) with optional OpenAI or Gemini synthesis via `httpx` and safe heuristic fallback.
  - `server.py`: Starlette ASGI server exposing JSON and Server-Sent Events (SSE) endpoints.
- **`public/`** — Zero-build live dashboard served statically by Vercel CDN (and locally by `axo.server`):
  - Real-time HiDPI `<canvas>` charts for Heart Rate (with anomaly dots), Dynamic Acceleration & Jerk, Anomaly Z-Scores & MACD histogram, and a live 3D Head/AirPods orientation visualizer.
  - Scenario/rate/window/pacing controls consuming `GET /api/stream` via `EventSource`.
  - Agentic AI Coach feed with status pills, recommended actions, and collapsible 4-tool JSON traces, plus a built-in `POST /api/ingest` lab.
- **`api/index.py` & `vercel.json`** — Zero-daemon Vercel Python ASGI entrypoint supporting HTTP streaming (SSE) alongside the `public/` static frontend.

## Quickstart

### 1. Run Python tests
```bash
python -m unittest discover -s tests -v
```

### 2. Run the coaching demo (no C++ build needed)
```bash
python -m scripts.run_axo_coach_demo --local --scenario fatigue --window-seconds 10 --duration 32
```

### 3. Run the streaming API locally
```bash
uvicorn axo.server:app --host 127.0.0.1 --port 8000 --reload
```
Test the live SSE stream:
```bash
curl -N "http://127.0.0.1:8000/api/stream?scenario=fatigue&hz=20&duration=12&window_seconds=4"
```

### 4. Build & run the C++ bridge (optional local high-frequency mode)
```bash
cmake -S cpp -B cpp/build -DAXO_BUILD_TESTS=ON
cmake --build cpp/build --config Release
ctest --test-dir cpp/build -C Release --output-on-failure
./cpp/build/axo_bridge --tcp 8765
```
Point the Python API at the running C++ bridge:
```bash
AXO_BRIDGE_HOST=127.0.0.1 AXO_BRIDGE_PORT=8765 uvicorn axo.server:app --port 8000
```

## Deploying to Vercel

Vercel serverless functions cannot host a raw TCP daemon (`axo_bridge`) or Windows named pipe, so `api/index.py` automatically runs the pure-Python parity engine (`LocalEngineClient`) and streams real-time updates over HTTP **Server-Sent Events (`text/event-stream`)**:

1. Import this repo in Vercel (Python runtime detects `api/index.py` + `vercel.json` + `requirements.txt`).
2. Optional environment variables:
   - `OPENAI_API_KEY` (and optional `AXO_OPENAI_MODEL`, default `gpt-4o-mini`)
   - `GEMINI_API_KEY` (and optional `AXO_GEMINI_MODEL`, default `gemini-2.0-flash`)
   - `AXO_LLM_PROVIDER` (`auto` | `openai` | `gemini` | `heuristic`)
   - `AXO_CORS_ORIGINS` (comma-separated allowed origins, default `*`)
3. Connect your frontend with `EventSource('/api/stream?scenario=fatigue&hz=20&duration=30&window_seconds=5')` or push real AirPods packets from an iOS `CMHeadphoneMotionManager` companion app to `POST /api/ingest` (JSON or raw 56-byte `application/octet-stream`).

## Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Status, engine mode, LLM provider status |
| `GET` | `/api/scenarios` | Synthetic demo scenarios |
| `GET` | `/api/stream` | SSE stream (`meta`, `telemetry`, `window`, `insight`, `done`) |
| `POST` | `/api/ingest` | Process JSON packet(s) or 56B binary frames (`?format=binary` optional) |
| `POST` | `/api/coach` | Generate structured `CoachInsight` from `WindowMetrics` |
| `POST` | `/api/session/analyze` | Stateless full batch analysis (telemetry + windows + insights) |
