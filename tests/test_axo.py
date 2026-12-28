"""Comprehensive unit and integration tests for the AXO Python backend and streaming API."""

from __future__ import annotations

import asyncio
import json
import math
import os
import unittest
from unittest.mock import patch

import httpx

from api.index import app as vercel_app
from axo.agent import (
    generate_coach_insight_blocking,
    run_coach_agent,
)
from axo.binary_layout import (
    FLAG_BAD_INPUT,
    FLAG_BAD_QUAT,
    FLAG_BAD_TIMESTAMP,
    FLAG_HR_ANOMALY,
    FLAG_MOTION_ANOMALY,
    FLAG_PACKET_DROP,
    FLAG_WARMUP,
    PROTOCOL_VERSION,
    RAW_IMU_SIZE,
    TELEMETRY_SIZE,
    compute_crc8,
)
from axo.bridge_client import LocalEngineClient, TcpBridgeClient
from axo.demos import euler_zyx_to_quat_wxyz, mock_raw_packet_stream
from axo.engine import (
    GRAVITY_MPS2,
    AnomalyDetector,
    TelemetryProcessor,
    quaternion_to_euler_rpy_deg,
    rotate_vector_to_global,
    sanitize_quaternion,
)
from axo.metrics import aggregate_window
from axo.models import RawImuPacket, TelemetryPacket
from axo.pipeline import analyze_raw_packets, coach_live_session
from axo.serialization import (
    raw_imu_from_bytes,
    raw_imu_to_bytes,
    telemetry_from_bytes,
    telemetry_to_bytes,
    verify_telemetry_crc,
)
from axo.session import WorkoutSession


class BinaryAndSerializationTests(unittest.TestCase):
    def test_struct_sizes_match_cpp_contracts(self) -> None:
        self.assertEqual(RAW_IMU_SIZE, 56)
        self.assertEqual(TELEMETRY_SIZE, 72)

    def test_raw_roundtrip(self) -> None:
        raw = RawImuPacket(
            timestamp_us=123456789,
            sequence=42,
            accel_local=(0.1, -0.2, 9.81),
            gyro_local=(0.01, 0.02, -0.03),
            quat_wxyz=(1.0, 0.0, 0.0, 0.0),
            heart_rate_bpm=137.5,
        )
        blob = raw_imu_to_bytes(raw)
        self.assertEqual(len(blob), 56)
        decoded = raw_imu_from_bytes(blob)
        self.assertEqual(decoded.timestamp_us, raw.timestamp_us)
        self.assertEqual(decoded.sequence, raw.sequence)
        self.assertAlmostEqual(decoded.heart_rate_bpm, raw.heart_rate_bpm, places=4)

    def test_telemetry_crc_and_corruption_detection(self) -> None:
        proc = TelemetryProcessor()
        raw = RawImuPacket(
            timestamp_us=1000,
            sequence=1,
            accel_local=(0.0, 0.0, GRAVITY_MPS2),
            gyro_local=(0.0, 0.0, 0.0),
            quat_wxyz=(1.0, 0.0, 0.0, 0.0),
            heart_rate_bpm=120.0,
        )
        tele = proc.process_raw(raw)
        blob = telemetry_to_bytes(tele, compute_checksum=False)
        self.assertEqual(len(blob), 72)
        self.assertTrue(verify_telemetry_crc(blob))
        self.assertEqual(blob[71], PROTOCOL_VERSION)
        self.assertEqual(blob[70], compute_crc8(blob[:70]))

        parsed = telemetry_from_bytes(blob, verify_crc=True)
        self.assertEqual(parsed.sequence, 1)

        corrupted = bytearray(blob)
        corrupted[16] ^= 0xFF
        self.assertFalse(verify_telemetry_crc(bytes(corrupted)))
        with self.assertRaises(ValueError):
            telemetry_from_bytes(bytes(corrupted), verify_crc=True)


class TransformTests(unittest.TestCase):
    def test_quaternion_rotation_and_euler_roundtrip(self) -> None:
        roll_deg, pitch_deg, yaw_deg = 12.5, -18.0, 35.0
        q = euler_zyx_to_quat_wxyz(
            math.radians(roll_deg), math.radians(pitch_deg), math.radians(yaw_deg)
        )
        r, p, y = quaternion_to_euler_rpy_deg(q)
        self.assertAlmostEqual(r, roll_deg, places=4)
        self.assertAlmostEqual(p, pitch_deg, places=4)
        self.assertAlmostEqual(y, yaw_deg, places=4)

        q_z90 = euler_zyx_to_quat_wxyz(0.0, 0.0, math.pi / 2.0)
        vx, vy, vz = rotate_vector_to_global(q_z90, (1.0, 0.0, 0.0))
        self.assertAlmostEqual(vx, 0.0, places=5)
        self.assertAlmostEqual(vy, 1.0, places=5)
        self.assertAlmostEqual(vz, 0.0, places=5)

    def test_sanitize_inf_nan_and_zero_quat(self) -> None:
        for bad_q in [
            (float("inf"), 0.0, 0.0, 0.0),
            (float("nan"), 0.0, 0.0, 0.0),
            (0.0, 0.0, 0.0, 0.0),
        ]:
            q, was_bad = sanitize_quaternion(bad_q)
            self.assertTrue(was_bad)
            self.assertEqual(q, (1.0, 0.0, 0.0, 0.0))

    def test_gimbal_lock_produces_finite_angles(self) -> None:
        half = math.pi / 4.0
        q_gimbal = (math.cos(half), 0.0, math.sin(half), 0.0)
        r, p, y = quaternion_to_euler_rpy_deg(q_gimbal)
        self.assertTrue(all(math.isfinite(a) for a in (r, p, y)))
        self.assertAlmostEqual(p, 90.0, places=3)


class AnomalyDetectorTests(unittest.TestCase):
    def test_warmup_unmasked_spike_drop_and_timestamp_reversal(self) -> None:
        det = AnomalyDetector()
        steady_acc = (0.0, 0.0, GRAVITY_MPS2)

        for i in range(AnomalyDetector.MIN_SAMPLES_FOR_Z):
            _, hr_z, mot_z, _, flags, _ = det.observe(120.0, steady_acc, i * 20_000, i)
            self.assertTrue(flags & FLAG_WARMUP)
            self.assertEqual(hr_z, 0.0)
            self.assertEqual(mot_z, 0.0)

        for i in range(8, 30):
            hr = 120.0 + (0.5 if i % 2 == 0 else -0.5)
            _, _, _, _, flags, _ = det.observe(hr, steady_acc, i * 20_000, i)
            self.assertFalse(flags & FLAG_HR_ANOMALY)

        # Unmasked spike must jump far above 2.5 sigma.
        _, hr_z, _, _, flags, _ = det.observe(170.0, steady_acc, 30 * 20_000, 30)
        self.assertGreater(hr_z, 20.0)
        self.assertTrue(flags & FLAG_HR_ANOMALY)

        # Motion spike
        _, _, mot_z, _, flags, _ = det.observe(120.0, (0.0, 0.0, GRAVITY_MPS2 + 12.0), 31 * 20_000, 31)
        self.assertGreater(mot_z, 5.0)
        self.assertTrue(flags & FLAG_MOTION_ANOMALY)

        # Sequence drop 31 -> 35 (3 dropped)
        _, _, _, _, flags, dropped = det.observe(120.0, steady_acc, 32 * 20_000, 35)
        self.assertTrue(flags & FLAG_PACKET_DROP)
        self.assertEqual(dropped, 3)

        # Backwards timestamp must not underflow or yield NaN.
        jerk, _, _, macd, flags, _ = det.observe(120.0, steady_acc, 10 * 20_000, 36)
        self.assertTrue(flags & FLAG_BAD_TIMESTAMP)
        self.assertTrue(math.isfinite(jerk))
        self.assertTrue(math.isfinite(macd))

        # NaN/Inf packet via processor
        proc = TelemetryProcessor()
        bad_raw = RawImuPacket(
            timestamp_us=1000,
            sequence=0,
            accel_local=(float("nan"), 0.0, 9.8),
            gyro_local=(0.0, 0.0, 0.0),
            quat_wxyz=(float("inf"), 0.0, 0.0, 0.0),
            heart_rate_bpm=999.0,
        )
        tele = proc.process_raw(bad_raw)
        self.assertTrue(tele.flags & FLAG_BAD_QUAT)
        self.assertTrue(tele.flags & FLAG_BAD_INPUT)
        self.assertEqual(tele.heart_rate_bpm, 300.0)
        self.assertTrue(all(math.isfinite(v) for v in tele.accel_global))


class MetricsAndSessionTests(unittest.TestCase):
    def test_circular_std_handles_wraparound(self) -> None:
        samples = [
            TelemetryPacket(
                timestamp_us=i * 20_000,
                sequence=i,
                accel_global=(0.0, 0.0, GRAVITY_MPS2),
                gyro_global=(0.0, 0.0, 0.0),
                euler_rpy_deg=(179.0 if i % 2 == 0 else -179.0, 0.0, 0.0),
                heart_rate_bpm=125.0,
                jerk_norm=0.1,
                hr_z_score=0.0,
                motion_z_score=0.0,
                macd_histogram=0.0,
            )
            for i in range(20)
        ]
        m = aggregate_window(samples)
        self.assertLess(m.roll_std_deg, 2.0)

    def test_recent_telemetry_zero_returns_empty(self) -> None:
        session = WorkoutSession()
        proc = TelemetryProcessor()
        for i in range(5):
            raw = RawImuPacket(
                timestamp_us=i * 20_000,
                sequence=i,
                accel_local=(0.0, 0.0, GRAVITY_MPS2),
                gyro_local=(0.0, 0.0, 0.0),
                quat_wxyz=(1.0, 0.0, 0.0, 0.0),
                heart_rate_bpm=120.0,
            )
            session.append_sample(proc.process_raw(raw))
        self.assertEqual(session.recent_telemetry(0), [])
        self.assertEqual(len(session.recent_telemetry(2)), 2)
        self.assertEqual([p.sequence for p in session.recent_telemetry(2)], [3, 4])


class PipelineAndAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_fatigue_scenario_triggers_caution_or_alert(self) -> None:
        captured = []

        async def on_insight(metrics, insight) -> None:
            captured.append((metrics, insight))

        async with LocalEngineClient() as client:
            session = await coach_live_session(
                client,
                mock_raw_packet_stream(hz=25.0, duration_s=18.0, scenario="fatigue"),
                window_seconds=6.0,
                on_structured_insight=on_insight,
                flush_partial=True,
            )
        self.assertGreaterEqual(len(captured), 3)
        self.assertIsNotNone(session.cardiac_drift_bpm_per_min())
        self.assertGreater(session.cardiac_drift_bpm_per_min() or 0.0, 0.0)
        statuses = {ins.status for _, ins in captured}
        self.assertTrue("caution" in statuses or "alert" in statuses)
        self.assertTrue(all(len(ins.tool_trace) == 4 for _, ins in captured))

    async def test_llm_failure_falls_back_gracefully(self) -> None:
        packets = [pkt async for pkt in mock_raw_packet_stream(hz=20.0, duration_s=5.0, scenario="steady")]
        res = await analyze_raw_packets(packets, window_seconds=5.0)
        w = res["windows"][0]
        from axo.models import WindowMetrics

        metrics = WindowMetrics.model_validate(w)
        session = WorkoutSession.from_windows([metrics])
        with patch.dict(os.environ, {"OPENAI_API_KEY": "fake-key", "AXO_LLM_PROVIDER": "openai"}):
            with patch("axo.agent._call_openai_llm", return_value=None):
                insight = await run_coach_agent(metrics, session)
                self.assertEqual(insight.source, "heuristic_fallback")
                self.assertTrue(insight.summary)
                # Blocking helper must succeed even inside a running event loop.
                text = generate_coach_insight_blocking(metrics, session)
                self.assertTrue(text)

    async def test_tcp_bridge_client_with_mock_server(self) -> None:
        proc = TelemetryProcessor()

        async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                while True:
                    blob = await reader.readexactly(RAW_IMU_SIZE)
                    raw = raw_imu_from_bytes(blob)
                    tele = proc.process_raw(raw)
                    writer.write(telemetry_to_bytes(tele))
                    await writer.drain()
            except asyncio.IncompleteReadError:
                pass
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            async with TcpBridgeClient("127.0.0.1", port, verify_crc=True) as client:
                raw = RawImuPacket(
                    timestamp_us=100_000,
                    sequence=0,
                    accel_local=(0.0, 0.0, GRAVITY_MPS2),
                    gyro_local=(0.0, 0.0, 0.0),
                    quat_wxyz=(1.0, 0.0, 0.0, 0.0),
                    heart_rate_bpm=128.0,
                )
                tele = await client.roundtrip(raw)
                self.assertEqual(tele.sequence, 0)
                self.assertAlmostEqual(tele.heart_rate_bpm, 128.0, places=3)


class VercelApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_health_and_scenarios(self) -> None:
        transport = httpx.ASGITransport(app=vercel_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r = await client.get("/api/health")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertEqual(body["status"], "ok")
            self.assertEqual(body["engine_configured"], "python_native")

            s = await client.get("/api/scenarios")
            self.assertEqual(s.status_code, 200)
            self.assertIn("fatigue", s.json()["scenarios"])

    async def test_ingest_json_and_binary(self) -> None:
        packets = [pkt async for pkt in mock_raw_packet_stream(hz=20.0, duration_s=1.0, scenario="steady")]
        transport = httpx.ASGITransport(app=vercel_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # JSON ingest
            r_json = await client.post(
                "/api/ingest",
                json={"packets": [p.model_dump() for p in packets]},
            )
            self.assertEqual(r_json.status_code, 200)
            data = r_json.json()
            self.assertEqual(data["count"], len(packets))
            self.assertEqual(data["engine"], "python_native")

            # Binary ingest + binary reply
            raw_blob = b"".join(raw_imu_to_bytes(p) for p in packets)
            r_bin = await client.post(
                "/api/ingest?format=binary",
                content=raw_blob,
                headers={"Content-Type": "application/octet-stream"},
            )
            self.assertEqual(r_bin.status_code, 200)
            self.assertEqual(len(r_bin.content), len(packets) * TELEMETRY_SIZE)
            first_tele = telemetry_from_bytes(r_bin.content[:TELEMETRY_SIZE], verify_crc=True)
            self.assertEqual(first_tele.sequence, 0)

            # Bad binary payload length -> 400
            r_bad = await client.post(
                "/api/ingest",
                content=b"\x00\x01\x02",
                headers={"Content-Type": "application/octet-stream"},
            )
            self.assertEqual(r_bad.status_code, 400)

    async def test_session_analyze_and_coach(self) -> None:
        packets = [pkt async for pkt in mock_raw_packet_stream(hz=20.0, duration_s=8.0, scenario="hr_spike")]
        transport = httpx.ASGITransport(app=vercel_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r = await client.post(
                "/api/session/analyze",
                json={"packets": [p.model_dump() for p in packets], "window_seconds": 4.0},
            )
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertGreaterEqual(len(body["windows"]), 2)
            self.assertEqual(len(body["insights"]), len(body["windows"]))

            c = await client.post(
                "/api/coach",
                json={"window": body["windows"][-1], "baseline": body["windows"][0]},
            )
            self.assertEqual(c.status_code, 200)
            self.assertIn("insight", c.json())

    async def test_sse_stream_events(self) -> None:
        transport = httpx.ASGITransport(app=vercel_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            async with client.stream(
                "GET",
                "/api/stream?scenario=fatigue&hz=20&duration=4&window_seconds=2&realtime=false&stride=5",
            ) as resp:
                self.assertEqual(resp.status_code, 200)
                self.assertIn("text/event-stream", resp.headers["content-type"])
                text = await resp.aread()
            events = []
            for block in text.decode("utf-8").strip().split("\n\n"):
                lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
                if "event" in lines and "data" in lines:
                    events.append((lines["event"], json.loads(lines["data"])))
            names = [name for name, _ in events]
            self.assertEqual(names[0], "meta")
            self.assertIn("telemetry", names)
            self.assertIn("window", names)
            self.assertIn("insight", names)
            self.assertEqual(names[-1], "done")

    async def test_frontend_static_assets(self) -> None:
        transport = httpx.ASGITransport(app=vercel_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_html = await client.get("/")
            self.assertEqual(r_html.status_code, 200)
            self.assertIn("AXO Telemetry Console", r_html.text)
            r_css = await client.get("/styles.css")
            self.assertEqual(r_css.status_code, 200)
            self.assertIn("text/css", r_css.headers["content-type"])
            r_js = await client.get("/app.js")
            self.assertEqual(r_js.status_code, 200)
            self.assertIn("EventSource", r_js.text)


if __name__ == "__main__":
    unittest.main()
