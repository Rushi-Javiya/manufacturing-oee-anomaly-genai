"""Grounded weekly KPI summaries.

`generate_summary` asks an LLM (Anthropic Claude) to turn the weekly facts into a
short plain-English paragraph, then *verifies* it: every number in the text must
appear in the facts. If the check fails the model gets one chance to correct
itself, after which a deterministic template summary is returned instead. With no
API key the template is used directly, so the dashboard always works offline.

Limits of the check: it verifies numbers, not meaning. A summary can still pair a
real number with the wrong word (e.g. "up" instead of "down"), so it is a guard
rail, not a proof of correctness.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

DEFAULT_MODEL = "claude-sonnet-4-5"
MODEL_ENV = "MFGKPI_LLM_MODEL"
MAX_TOKENS = 500

SYSTEM_PROMPT = """You write the weekly KPI summary for a manufacturing plant, for plant managers.

Rules:
- Use ONLY the facts in the JSON you are given. Do not use outside knowledge.
- Quote numbers exactly as they appear in the JSON. Do not round, convert units,
  add, subtract, or compute anything new (changes are already given in percentage points).
- Do not speculate about causes. Describe what the data shows; you may say what looks
  worth investigating, but never state a cause as fact.
- If a field is null or missing, do not mention it.
- Write 4 to 6 sentences of plain prose: no bullet points, no headings, no markdown.
- Cover, in order: overall OEE and its change, the strongest and weakest line,
  the main downtime and defect drivers, and the anomaly alerts."""

_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    """All numeric tokens in `text` (thousands separators removed, sign ignored)."""
    return [float(m.replace(",", "")) for m in _NUMBER.findall(text)]


def allowed_numbers(facts: Any) -> set[float]:
    """Every number a faithful summary could quote: values, numbers inside labels
    and dates (e.g. the 2 in "Line-2"), and the length of each list."""
    found: set[float] = set()

    def walk(node: Any) -> None:
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, (int, float)):
            found.add(abs(float(node)))
        elif isinstance(node, str):
            found.update(numbers_in(node))
        elif isinstance(node, dict):
            for k, v in node.items():
                found.update(numbers_in(str(k)))
                walk(v)
        elif isinstance(node, (list, tuple)):
            found.add(float(len(node)))
            for v in node:
                walk(v)

    walk(facts)
    return found


@dataclass
class GroundingReport:
    ok: bool
    ungrounded: list[float] = field(default_factory=list)


def check_grounding(text: str, facts: dict) -> GroundingReport:
    allowed = allowed_numbers(facts)
    bad = [n for n in numbers_in(text) if not any(abs(n - a) < 1e-6 for a in allowed)]
    return GroundingReport(ok=not bad, ungrounded=sorted(set(bad)))


SENSOR_LABELS = {
    "temperature_c": "temperature",
    "vibration_mm_s": "vibration",
    "pressure_bar": "pressure",
    "motor_current_a": "motor current",
}


def _label(s: str) -> str:
    return SENSOR_LABELS.get(s, s.replace("_", " "))


def _direction(delta: float | None) -> str:
    if delta is None:
        return ""
    if delta > 0:
        return f", up {delta} points on the prior week"
    if delta < 0:
        return f", down {abs(delta)} points on the prior week"
    return ", unchanged from the prior week"


def template_summary(facts: dict) -> str:
    """Deterministic summary built straight from the facts (no LLM)."""
    p = facts["plant"]
    change = facts.get("plant_change_vs_prior_week_pts", {}).get("oee")
    parts = [
        f"For {facts['week_start']} to {facts['week_end']}, plant OEE was {p['oee_pct']}% "
        f"(availability {p['availability_pct']}%, performance {p['performance_pct']}%, "
        f"quality {p['quality_pct']}%){_direction(change)}."
    ]

    by_name = {r["line"]: r for r in facts["lines"]}
    hi, lo = by_name[facts["highest_oee_line"]], by_name[facts["lowest_oee_line"]]
    lo_move = _direction(lo.get("oee_change_vs_prior_week_pts")).replace(" on the prior week", " week on week")
    parts.append(
        f"{hi['line']} ran best at {hi['oee_pct']}% OEE, while {lo['line']} was lowest at "
        f"{lo['oee_pct']}%{lo_move}."
    )

    if facts["top_downtime_reasons"]:
        d = ", ".join(
            f"{_label(r['reason'])} ({r['minutes']} min, {r['share_pct']}%)"
            for r in facts["top_downtime_reasons"]
        )
        parts.append(f"Plant downtime totalled {p['downtime_hours']} hours, led by {d}.")

    if facts["top_defect_types"]:
        d = ", ".join(
            f"{_label(r['defect_type'])} ({r['count']}, {r['share_pct']}%)" for r in facts["top_defect_types"]
        )
        parts.append(f"Of {p['defective_units']} defective units, the most common types were {d}.")

    a = facts["anomaly_alerts"]
    if a["total"] == 0:
        parts.append("The anomaly detector raised no alerts this week.")
    else:
        by_line = ", ".join(f"{k}: {v}" for k, v in a["by_line"].items())
        s = a["strongest"][0]
        noun = "alert" if a["total"] == 1 else "alerts"
        parts.append(
            f"The anomaly detector raised {a['total']} {noun} ({by_line}); the strongest was on "
            f"{s['line']} at {s['start']}, lasting {s['duration_min']} minutes, driven by "
            f"{_label(s['sensor'])}."
        )
    return " ".join(parts)


@dataclass
class SummaryResult:
    text: str
    provider: str  # what actually produced the text: "anthropic" or "template"
    grounded: bool
    ungrounded_numbers: list[float] = field(default_factory=list)
    model: str | None = None
    attempts: int = 0
    note: str = ""


def _call_llm(client: Any, model: str, facts: dict, feedback: str | None) -> str:
    user = "Weekly KPI facts (JSON):\n" + json.dumps(facts, indent=2)
    if feedback:
        user += "\n\n" + feedback
    resp = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user}],
    )
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()


def _make_client() -> Any:
    import anthropic

    return anthropic.Anthropic()


def generate_summary(
    facts: dict,
    provider: str = "auto",
    client: Any = None,
    model: str | None = None,
    max_attempts: int = 2,
) -> SummaryResult:
    """Summarise `facts`. provider: "auto" | "anthropic" | "template"."""
    if provider not in ("auto", "anthropic", "template"):
        raise ValueError(f"unknown provider {provider!r}")

    use_llm = provider == "anthropic" or (
        provider == "auto" and (client is not None or os.environ.get("ANTHROPIC_API_KEY"))
    )
    if not use_llm:
        text = template_summary(facts)
        note = "" if provider == "template" else "No ANTHROPIC_API_KEY set; used the template summary."
        return SummaryResult(text, "template", check_grounding(text, facts).ok, [], None, 0, note)

    model = model or os.environ.get(MODEL_ENV, DEFAULT_MODEL)
    feedback, report, attempts = None, GroundingReport(False), 0
    try:
        client = client or _make_client()
        for attempts in range(1, max_attempts + 1):
            text = _call_llm(client, model, facts, feedback)
            report = check_grounding(text, facts)
            if text and report.ok:
                return SummaryResult(text, "anthropic", True, [], model, attempts)
            bad = ", ".join(f"{n:g}" for n in report.ungrounded) or "none (the reply was empty)"
            feedback = (
                f"Your previous summary contained numbers that are not in the facts: {bad}. "
                "Rewrite it using only numbers that appear in the JSON, quoted exactly."
            )
        note = f"LLM output failed the number check after {attempts} attempts ({bad}); used the template summary."
    except Exception as exc:  # network, auth, missing package: never break the dashboard
        note = f"LLM call failed ({type(exc).__name__}: {exc}); used the template summary."

    text = template_summary(facts)
    return SummaryResult(text, "template", check_grounding(text, facts).ok, [], model, attempts, note)
