"""Personal context: consent based facts, ongoing commitments, standing approvals, spending limits.

Everything is keyed by the ASI:One user address. Facts are stored only when the user explicitly asks
("remember ..."), deleted on "forget ...", and only that user's jobs can read them. Commitments never act
on their own: when one fires, EVORYN drafts a contract and asks for consent.
"""
from __future__ import annotations

import re
import time
from datetime import datetime

from . import llm, store
from .contracts import Commitment, Criterion

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")

INTENTS = [
    ("forget", re.compile(r"^\s*(please\s+)?forget\s+(about\s+)?(?P<x>.+)$", re.I)),
    ("recall", re.compile(r"what do you (know|remember) about me|what have you saved|my (saved )?(facts|memory)", re.I)),
    ("limit", re.compile(r"(limit|cap)\s+(my\s+)?(spend(ing)?|budget)\s+(to|at)\s+(?P<x>[\d.]+)\s*fet", re.I)),
    ("standing", re.compile(r"^\s*(always\s+)?(allow|trust|you can always|ok to)\s+(contact(ing)?|email(ing)?|text(ing)?|call(ing)?)\s+(?P<x>.+)$", re.I)),
    ("commitments", re.compile(r"(list|show)\s+(my\s+)?(commitments|reminders|watches)", re.I)),
    ("commit", re.compile(r"^\s*(remind me|every\s+\w+|when\s+|watch\s+|monitor\s+|keep an eye|in \d+\s*(min|minute|hour|day)s?\b)", re.I)),
    ("remember", re.compile(r"^\s*(please\s+)?remember\s+(that\s+)?(?P<x>.+)$", re.I)),
]


_QUESTION = re.compile(r"^\s*when\s+(does|do|did|is|are|was|were|will|would|should|can|could|must|has|have|had)\b", re.I)


def is_question(text: str) -> bool:
    """'When does my landlord have to…?' asks something now; 'when the price drops, tell me' sets up a commitment."""
    t = text.strip()
    return bool(_QUESTION.search(t)) or (t.endswith("?") and not re.match(r"^\s*(remind me|watch|monitor|keep an eye)\b", t, re.I))


def detect(text: str) -> tuple[str, str] | None:
    for name, rx in INTENTS:
        m = rx.search(text)
        if m:
            if name == "commit" and is_question(text):
                continue
            return name, (m.groupdict().get("x") or text).strip()
    return None


def context_for(user: str) -> dict:
    """What a job for this user may see. Never another user's data."""
    return {"facts": [f["fact"] for f in store.facts(user)], "standing_contacts": store.standing(user),
            "monthly_cap_fet": store.monthly_cap(user),
            "commitments": [c["goal"] for c in store.commitments(user)]}


def _fallback_time(text: str) -> float | None:
    m = re.search(r"in (\d+)\s*(min|minute|hour|day)s?", text, re.I)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        return time.time() + n * {"min": 60, "minute": 60, "hour": 3600, "day": 86400}[unit]
    m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if m:
        return datetime.fromisoformat(m.group(1) + "T09:00:00").timestamp()
    return None


async def parse_commitment(user: str, text: str, skills: list[str]) -> Commitment:
    parsed: dict = {}
    if llm.available():
        try:
            parsed = await llm.json_call(
                "Turn a user's ongoing request into a commitment for a personal AI. kind 'time' fires once at `at` "
                "(or repeats every interval_s); kind 'monitor' checks an agent's output every interval_s and fires when the "
                "condition holds. condition is a list of criteria objects like {type:'number',path:'band.typical_usd',op:'<',value:500}. "
                f"monitor_skill must be one of {skills}. goal is what EVORYN should propose to do when it fires.",
                f"Now: {datetime.now():%Y-%m-%d %H:%M %A}\nRequest: {text}\n"
                "Return {kind, at (ISO local or null), interval_s (number or null), goal, monitor_skill, monitor_inputs, condition}")
        except Exception:
            parsed = {}
    kind = parsed.get("kind") if parsed.get("kind") in {"time", "monitor"} else "time"
    at = None
    if parsed.get("at"):
        try:
            at = datetime.fromisoformat(str(parsed["at"]).replace("Z", "")).timestamp()
        except ValueError:
            at = None
    at = at or _fallback_time(text) or (time.time() + 86400)
    cond = []
    for c in parsed.get("condition") or []:
        try:
            cond.append(Criterion(**c))
        except Exception:
            pass
    return Commitment(user=user, kind=kind, goal=parsed.get("goal") or text, next_at=at if kind == "time" else time.time(),
                      interval_s=parsed.get("interval_s") or (3600.0 if kind == "monitor" else None),
                      monitor_skill=parsed.get("monitor_skill") if parsed.get("monitor_skill") in skills else None,
                      monitor_inputs=parsed.get("monitor_inputs") or {}, condition=cond)


def describe(c: dict) -> str:
    when = datetime.fromtimestamp(c["next_at"]).strftime("%b %d %I:%M %p") if c.get("next_at") else "?"
    if c["kind"] == "monitor":
        return f"Watch with {c.get('monitor_skill')} every {int((c.get('interval_s') or 3600) / 60)} min; when it holds: {c['goal']}"
    return f"{when}: {c['goal']}" + (f" (repeats every {int(c['interval_s'] / 3600)}h)" if c.get("interval_s") else "")


def reschedule(c: dict, fired: bool) -> None:
    if fired and not c.get("interval_s"):
        c["status"] = "fired"
    else:
        c["next_at"] = time.time() + float(c.get("interval_s") or 3600)
    store.save_commitment(c)


def standing_targets(text: str) -> list[str]:
    return [m.lower() for m in EMAIL_RE.findall(text)] + [re.sub(r"[^\d+]", "", m) for m in PHONE_RE.findall(text)]

