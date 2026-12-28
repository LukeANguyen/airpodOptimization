"""Agentic Performance Coach: grounded diagnostic tools + optional LLM synthesis."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import math
import os
from typing import Any

from axo.models import CoachInsight, WindowMetrics
from axo.session import WorkoutSession


def _tool_cardiovascular_load(current: WindowMetrics, session: WorkoutSession) -> dict[str, Any]:
    """Evaluate HR zone, delta versus baseline, cardiac drift, and HR anomalies."""

    baseline = session.baseline
    hr = current.heart_rate_mean
    hr_delta = (hr - baseline.heart_rate_mean) if baseline is not None else 0.0
    drift = session.cardiac_drift_bpm_per_min()
    elapsed_min = 0.0
    if session.window_count >= 2:
        elapsed_min = (current.window_end_us - session.windows[0].window_start_us) * 1e-6 / 60.0

    if hr < 110:
        zone = "recovery"
    elif hr < 135:
        zone = "aerobic_base"
    elif hr < 155:
        zone = "tempo"
    elif hr < 172:
        zone = "threshold"
    else:
        zone = "vo2_peak"

    findings: list[str] = []
    severity = "optimal"
    if current.hr_anomaly_count >= 2 or current.hr_z_max_abs >= 4.0:
        severity = "alert"
        findings.append(
            f"Sharp heart-rate spike detected ({current.hr_anomaly_count} anomalous samples, peak |z|={current.hr_z_max_abs:.1f})."
        )
    elif current.hr_anomaly_count == 1 or (baseline is not None and hr_delta >= 12.0):
        severity = "caution"
        findings.append(f"Heart rate jumped +{hr_delta:.1f} BPM versus opening baseline.")

    # Only flag cardiac drift after sufficient elapsed time + meaningful BPM rise to avoid
    # false alarms from normal 1-2 BPM short-window oscillation.
    if drift is not None and elapsed_min >= 0.5 and hr_delta >= 5.0 and drift >= 6.0:
        if severity == "optimal":
            severity = "caution"
        findings.append(f"Cardiac drift trending up at +{drift:.1f} BPM/min across windows.")

    return {
        "tool": "analyze_cardiovascular_load",
        "zone": zone,
        "hr_mean": round(hr, 1),
        "hr_max": round(current.heart_rate_max, 1),
        "hr_delta_vs_baseline": round(hr_delta, 1),
        "cardiac_drift_bpm_per_min": round(drift, 2) if drift is not None else None,
        "hr_anomaly_count": current.hr_anomaly_count,
        "severity": severity,
        "findings": findings,
    }


def _tool_postural_stability(current: WindowMetrics, session: WorkoutSession) -> dict[str, Any]:
    """Assess head/torso orientation sway (circular roll/pitch/yaw std) vs baseline."""

    baseline = session.baseline
    sway_deg = math.hypot(current.roll_std_deg, current.pitch_std_deg)
    base_sway = (
        math.hypot(baseline.roll_std_deg, baseline.pitch_std_deg) if baseline is not None else None
    )
    delta_pct = session.stability_delta_pct(current)

    findings: list[str] = []
    severity = "optimal"
    if base_sway is not None and sway_deg > base_sway * 1.45 and (sway_deg - base_sway) > 1.0:
        severity = "alert"
        findings.append(
            f"Postural sway climbed to {sway_deg:.1f} deg (+{delta_pct or 0:.0f}% vs baseline)."
        )
    elif base_sway is not None and sway_deg > base_sway * 1.15 and (sway_deg - base_sway) > 0.5:
        severity = "caution"
        findings.append(
            f"Orientation variability rose to {sway_deg:.1f} deg (+{delta_pct or 0:.0f}% vs baseline)."
        )
    elif sway_deg > 10.0:
        severity = "caution"
        findings.append(f"Absolute head/torso sway is elevated ({sway_deg:.1f} deg).")

    return {
        "tool": "analyze_postural_stability",
        "sway_rms_deg": round(sway_deg, 2),
        "baseline_sway_deg": round(base_sway, 2) if base_sway is not None else None,
        "delta_pct": round(delta_pct, 1) if delta_pct is not None else None,
        "yaw_std_deg": round(current.yaw_std_deg, 2),
        "severity": severity,
        "findings": findings,
    }


def _tool_movement_smoothness(current: WindowMetrics) -> dict[str, Any]:
    """Analyze jerk spikes, motion Z-scores, MACD energy shift, and cadence."""

    findings: list[str] = []
    severity = "optimal"
    if current.motion_anomaly_count >= 3 or current.motion_z_max >= 5.0:
        severity = "alert"
        findings.append(
            f"Repeated impulsive motion spikes ({current.motion_anomaly_count} flagged, peak motion z={current.motion_z_max:.1f})."
        )
    elif current.motion_z_mean > 1.25 or current.motion_anomaly_count >= 1:
        severity = "caution"
        findings.append(
            f"Elevated jerk variability (jerk p95={current.jerk_p95:.2f} m/s^3, mean motion z={current.motion_z_mean:.2f})."
        )

    if current.macd_abs_max > 1.5:
        findings.append(
            f"Acceleration energy trend break detected (max |MACD|={current.macd_abs_max:.2f})."
        )

    return {
        "tool": "analyze_movement_smoothness",
        "jerk_mean": round(current.jerk_mean, 3),
        "jerk_p95": round(current.jerk_p95, 3),
        "motion_z_mean": round(current.motion_z_mean, 2),
        "motion_z_max": round(current.motion_z_max, 2),
        "macd_abs_max": round(current.macd_abs_max, 3),
        "accel_dyn_rms": round(current.accel_dyn_rms, 3),
        "cadence_hz": round(current.cadence_hz, 2),
        "motion_anomaly_count": current.motion_anomaly_count,
        "severity": severity,
        "findings": findings,
    }


def _tool_signal_integrity(current: WindowMetrics) -> dict[str, Any]:
    """Check packet drops, invalid inputs, and sample-rate adequacy."""

    findings: list[str] = []
    drop_rate = current.dropped_packets / max(1, current.sample_count + current.dropped_packets)
    severity = "optimal"
    if drop_rate >= 0.05 or current.bad_input_count >= 3:
        severity = "caution"
        if current.dropped_packets > 0:
            findings.append(
                f"Detected {current.dropped_packets} dropped packets ({drop_rate * 100:.1f}% loss)."
            )
        if current.bad_input_count > 0:
            findings.append(
                f"Sanitized {current.bad_input_count} malformed sensor samples in this window."
            )
    elif current.dropped_packets > 0:
        findings.append(f"Minor packet loss: {current.dropped_packets} gap packet(s) skipped.")

    return {
        "tool": "analyze_signal_integrity",
        "sample_count": current.sample_count,
        "sample_rate_hz": round(current.sample_rate_hz, 1),
        "dropped_packets": current.dropped_packets,
        "drop_rate_pct": round(drop_rate * 100.0, 2),
        "bad_input_count": current.bad_input_count,
        "warmup_ratio": round(current.warmup_ratio, 2),
        "severity": severity,
        "findings": findings,
    }


def _synthesize_deterministic(
    current: WindowMetrics,
    session: WorkoutSession,
    tool_trace: list[dict[str, Any]],
) -> CoachInsight:
    """Compose a grounded CoachInsight strictly from tool outputs."""

    cardio, stability, smoothness, integrity = tool_trace
    window_idx = session.window_count

    if current.warmup_ratio > 0.75:
        return CoachInsight(
            window_index=window_idx,
            status="warmup",
            summary=(
                f"Warming up the anomaly baseline ({current.sample_count} samples, "
                f"avg {current.heart_rate_mean:.0f} BPM). Keep steady form while sensors lock in."
            ),
            cues=["Maintain relaxed shoulders and consistent breathing while baseline calibrates."],
            anomalies=[],
            trend_notes=["Collecting initial baseline statistics; Z-score alerts suppressed."],
            recommended_action="Continue steady warm-up pace.",
            tool_trace=tool_trace,
            metrics_snapshot={
                "hr_mean": cardio["hr_mean"],
                "hr_max": cardio["hr_max"],
                "sway_rms_deg": stability["sway_rms_deg"],
                "jerk_p95": smoothness["jerk_p95"],
                "cadence_hz": smoothness["cadence_hz"],
            },
            source="heuristic",
        )

    anomalies = [
        *cardio["findings"],
        *stability["findings"],
        *smoothness["findings"],
        *integrity["findings"],
    ]

    severities = [cardio["severity"], stability["severity"], smoothness["severity"], integrity["severity"]]
    if "alert" in severities:
        status = "alert"
    elif "caution" in severities:
        status = "caution"
    else:
        status = "optimal"

    cues: list[str] = []
    trend_notes: list[str] = []

    if cardio["hr_delta_vs_baseline"] > 3.0 and session.baseline is not None and session.baseline != current:
        trend_notes.append(f"HR +{cardio['hr_delta_vs_baseline']:.0f} BPM vs opening window.")
    if cardio["cardiac_drift_bpm_per_min"] is not None:
        trend_notes.append(f"Cardiac drift slope: {cardio['cardiac_drift_bpm_per_min']:+.1f} BPM/min.")
    if stability["delta_pct"] is not None and session.baseline != current:
        trend_notes.append(f"Sway delta vs baseline: {stability['delta_pct']:+.0f}%.")

    if stability["severity"] in ("caution", "alert"):
        cues.append("Brace your core and slow the eccentric phase to tighten head/torso alignment.")
    if smoothness["severity"] in ("caution", "alert"):
        cues.append("Smooth out transition phases and avoid bouncing or jerking under load.")
    if cardio["zone"] in ("threshold", "vo2_peak") and stability["sway_rms_deg"] > 4.0:
        cues.append("At high cardiovascular load, trim range of motion slightly or extend rest by 15-30s.")
    if integrity["dropped_packets"] > 0:
        cues.append("Check AirPods Bluetooth proximity to reduce telemetry packet drops.")
    if not cues:
        cues.append("Mechanics and heart-rate coupling look steady—maintain current tempo and breathing.")

    if status == "alert":
        action = "Ease intensity immediately for 30-60s, reset posture, and reassess next window."
    elif status == "caution":
        action = "Hold current load/pace and emphasize cleaner control before progressing."
    else:
        action = "Maintain current pace; cleared to continue or progress gradually."

    lead = f"HR averages {current.heart_rate_mean:.0f} BPM (zone: {cardio['zone'].replace('_', ' ')})"
    if stability["delta_pct"] is not None and abs(stability["delta_pct"]) >= 10.0 and session.baseline != current:
        lead += f" with {stability['sway_rms_deg']:.1f} deg sway ({stability['delta_pct']:+.0f}% vs baseline)"
    else:
        lead += f" with {stability['sway_rms_deg']:.1f} deg sway"
    lead += "."

    if anomalies:
        summary = f"{lead} {anomalies[0]} {cues[0]}"
    else:
        summary = f"{lead} {cues[0]}"

    return CoachInsight(
        window_index=window_idx,
        status=status,
        summary=summary.strip(),
        cues=cues,
        anomalies=anomalies,
        trend_notes=trend_notes,
        recommended_action=action,
        tool_trace=tool_trace,
        metrics_snapshot={
            "hr_mean": cardio["hr_mean"],
            "hr_max": cardio["hr_max"],
            "hr_zone": cardio["zone"],
            "sway_rms_deg": stability["sway_rms_deg"],
            "jerk_p95": smoothness["jerk_p95"],
            "motion_z_max": smoothness["motion_z_max"],
            "cadence_hz": smoothness["cadence_hz"],
            "dropped_packets": integrity["dropped_packets"],
        },
        source="heuristic",
    )


def get_llm_provider_status() -> dict[str, Any]:
    """Report which LLM provider is configured without exposing secrets."""

    pref = os.environ.get("AXO_LLM_PROVIDER", "auto").strip().lower()
    has_openai = bool(os.environ.get("OPENAI_API_KEY"))
    has_gemini = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))

    if pref == "heuristic":
        active = "heuristic"
    elif pref == "openai" and has_openai:
        active = "openai"
    elif pref == "gemini" and has_gemini:
        active = "gemini"
    elif pref == "auto":
        if has_openai:
            active = "openai"
        elif has_gemini:
            active = "gemini"
        else:
            active = "heuristic"
    else:
        active = "heuristic"

    return {
        "preference": pref,
        "active_provider": active,
        "openai_configured": has_openai,
        "gemini_configured": has_gemini,
    }


async def _call_openai_llm(system_prompt: str, user_prompt: str) -> str | None:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return None
    model = os.environ.get("AXO_OPENAI_MODEL", "gpt-4o-mini")
    try:
        import httpx

        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "temperature": 0.2,
                    "max_tokens": 180,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            resp.raise_for_status()
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
            return text.strip() if isinstance(text, str) and text.strip() else None
    except Exception:
        return None


async def _call_gemini_llm(system_prompt: str, user_prompt: str) -> str | None:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        return None
    model = os.environ.get("AXO_GEMINI_MODEL", "gemini-2.0-flash")
    try:
        import httpx

        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={
                    "x-goog-api-key": api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {"temperature": 0.2, "maxOutputTokens": 180},
                },
            )
            resp.raise_for_status()
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            return text or None
    except Exception:
        return None


async def run_coach_agent(current: WindowMetrics, session: WorkoutSession) -> CoachInsight:
    """Execute diagnostic tools and optionally refine narrative with OpenAI or Gemini."""

    tool_trace = [
        _tool_cardiovascular_load(current, session),
        _tool_postural_stability(current, session),
        _tool_movement_smoothness(current),
        _tool_signal_integrity(current),
    ]
    insight = _synthesize_deterministic(current, session, tool_trace)

    provider = get_llm_provider_status()["active_provider"]
    if provider == "heuristic" or insight.status == "warmup":
        return insight

    system_prompt = (
        "You are an evidence-based biomechanical performance coach analyzing wearable AirPods Pro "
        "IMU + heart-rate diagnostics. Use ONLY the grounded tool outputs provided—do not invent "
        "numbers or make medical diagnoses. Reply in exactly one concise paragraph (2-3 sentences) "
        "with concrete movement/pacing cues."
    )
    user_prompt = json.dumps(
        {
            "status": insight.status,
            "recommended_action": insight.recommended_action,
            "anomalies": insight.anomalies,
            "trend_notes": insight.trend_notes,
            "tools": tool_trace,
        },
        ensure_ascii=True,
    )

    llm_text: str | None = None
    if provider == "openai":
        llm_text = await _call_openai_llm(system_prompt, user_prompt)
    elif provider == "gemini":
        llm_text = await _call_gemini_llm(system_prompt, user_prompt)

    if llm_text:
        return insight.model_copy(update={"summary": llm_text, "source": provider})
    return insight.model_copy(update={"source": "heuristic_fallback"})


async def generate_coach_insight(current: WindowMetrics, session: WorkoutSession) -> str:
    """Backwards-compatible helper returning the coaching summary string."""

    insight = await run_coach_agent(current, session)
    return insight.summary


def generate_coach_insight_blocking(current: WindowMetrics, session: WorkoutSession) -> str:
    """Synchronous entrypoint safe both outside and inside an active asyncio event loop."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(generate_coach_insight(current, session))

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(generate_coach_insight(current, session))).result()
