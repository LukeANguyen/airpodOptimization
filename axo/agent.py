"""Performance Coach agent: maps quantitative windows to natural-language guidance."""

from __future__ import annotations

import asyncio
import os

from axo.models import WindowMetrics
from axo.session import WorkoutSession


def _heuristic_insight(current: WindowMetrics, session: WorkoutSession) -> str:
    """Deterministic narrative when no LLM is configured; encodes stability vs HR coupling heuristics."""

    baseline = session.baseline
    hr = current.heart_rate_mean
    stability_deg = (current.roll_std_deg**2 + current.pitch_std_deg**2) ** 0.5
    base_stab = None
    if baseline is not None:
        base_stab = (baseline.roll_std_deg**2 + baseline.pitch_std_deg**2) ** 0.5

    hr_clause = (
        f"Heart rate is averaging {hr:.0f} BPM in this window"
        f"{' (up versus your opening window)' if baseline and hr > baseline.heart_rate_mean + 3 else ''}."
    )

    if base_stab is not None and stability_deg > base_stab * 1.15:
        stability_clause = (
            "Torso orientation variability has risen versus your start-of-workout baseline—"
            "prioritize bracing and slower eccentrics before adding load or pace."
        )
    elif current.motion_z_mean > 1.25:
        stability_clause = (
            "Movement impulsiveness is elevated (large jerk spikes relative to baseline variability)—"
            "smooth the transition phases and avoid bouncing out of the hole."
        )
    else:
        stability_clause = "Movement quality looks steady relative to recent variability."

    fatigue_clause = ""
    if hr >= 165 and stability_deg > 4.0:
        fatigue_clause = (
            f" At ~{hr:.0f} BPM, reserve stability for core-driven reps—reduce ROM slightly if form drifts."
        )

    coach = f"{hr_clause} {stability_clause}{fatigue_clause}"
    return coach.strip()


async def generate_coach_insight(current: WindowMetrics, session: WorkoutSession) -> str:
    """Produce guidance for the latest window using an LLM when configured, else heuristics."""

    model = os.environ.get("AXO_OPENAI_MODEL", "gpt-4o-mini")
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return _heuristic_insight(current, session)

    try:
        from langchain_core.messages import HumanMessage, SystemMessage
        from langchain_openai import ChatOpenAI
    except ImportError:
        return _heuristic_insight(current, session)

    baseline = session.baseline
    baseline_txt = "n/a"
    if baseline is not None:
        baseline_txt = (
            f"baseline_HR_mean={baseline.heart_rate_mean:.1f}, "
            f"baseline_roll_std_deg={baseline.roll_std_deg:.2f}, "
            f"baseline_pitch_std_deg={baseline.pitch_std_deg:.2f}"
        )

    system = SystemMessage(
        content=(
            "You are an evidence-based performance coach. "
            "Use biomechanical reasoning (stability vs HR coupling). "
            "Give exactly one short paragraph with specific cues—no diagnoses."
        )
    )
    human = HumanMessage(
        content=(
            f"Current window metrics: HR_mean={current.heart_rate_mean:.1f}, HR_max={current.heart_rate_max:.1f}, "
            f"roll_std_deg={current.roll_std_deg:.2f}, pitch_std_deg={current.pitch_std_deg:.2f}, "
            f"jerk_p95={current.jerk_p95:.3f}, motion_z_mean={current.motion_z_mean:.2f}, "
            f"macd_mean={current.macd_mean:.3f}. Baseline: {baseline_txt}."
        )
    )

    llm = ChatOpenAI(model=model, temperature=0.2, api_key=api_key)
    # LangChain chat models expose async APIs; keep asyncio-friendly.
    response = await llm.ainvoke([system, human])
    content = getattr(response, "content", None)
    if isinstance(content, str) and content.strip():
        return content.strip()
    return _heuristic_insight(current, session)


def generate_coach_insight_blocking(current: WindowMetrics, session: WorkoutSession) -> str:
    """Synchronous entrypoint for scripts without an asyncio runner."""

    return asyncio.run(generate_coach_insight(current, session))
