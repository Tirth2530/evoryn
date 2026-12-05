"""Approved intents: the exact terms the user said yes to, frozen at approval time.

Agents act inside an intent and the Verifier compares provider readback against the intent, never against what the
agent says it did. A frozen intent is immutable (INSERT only); changing provider, attendee or time means a new contract.

Booking intent fields:
  event_type, provider_name   which provider account the booking goes to (shown on the approval card)
  requested_business          the business the user named ("" if none)
  substitution_approved       True only if the user explicitly approved booking with provider_name INSTEAD of
                              requested_business (a separate yes, not the contract yes)
  service, attendee           what and for whom
  window_start, window_end    the approved search window (an exact slot is a window of one instant)
  busy                        [[start, end], ...] the user's own busy times to avoid
  timezone
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from . import config, store


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(ts) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def provider_matches(requested: str, provider_name: str) -> bool:
    r = (requested or "").strip().lower()
    return not r or r in (provider_name or "").lower()


_EMAIL = __import__("re").compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _pick(d: dict, *names: str) -> str:
    """First filled value whose key is one of `names` or contains one of them. Unfilled {{placeholders}} don't count."""
    for want in names:
        for k, v in d.items():
            kl = k.lower()
            if want == "name" and any(x in kl for x in ("business", "shop", "provider", "company", "service", "event")):
                continue
            if (kl == want or want in kl) and isinstance(v, (str, int, float)) and str(v).strip() and "{{" not in str(v):
                return str(v).strip()
    return ""


def draft_booking(step_inputs: dict, details: dict) -> dict:
    """Build the booking terms shown on the approval card from the plan and the user's details. Planners don't always use
    the exact key names, so fall back to keys that contain the name, and to any email address the user gave."""
    si, de = dict(step_inputs or {}), dict(details or {})
    both = {**de, **si}
    now = datetime.now(timezone.utc)
    after = parse(_pick(si, "after", "window_start", "start", "earliest", "from")) or now
    before = parse(_pick(si, "before", "window_end", "end", "latest", "until")) or (after + timedelta(days=7))
    if before <= after:
        before = after + timedelta(days=7)
    provider = config.env("CALCOM_BUSINESS_NAME") or "the configured Cal.com account (team demo)"
    requested = _pick(si, "business") or _pick(de, "business")
    email = _pick(si, "email") or _pick(de, "email")
    if not _EMAIL.fullmatch(email or ""):
        found = _EMAIL.findall(" ".join(str(v) for v in both.values() if isinstance(v, str) and "{{" not in v))
        email = found[0] if found else ""
    name = _pick(si, "attendee_name", "name") or _pick(de, "name")
    return {"kind": "booking", "event_type": int(config.env("CALCOM_EVENT_TYPE_ID") or 0), "provider_name": provider,
            "requested_business": requested, "substitution_approved": False,
            "service": _pick(si, "service") or _pick(de, "service"),
            "attendee": email.strip().lower(), "attendee_name": name,
            "window_start": _iso(after), "window_end": _iso(before), "busy": si.get("busy") or de.get("busy") or [],
            "timezone": si.get("timezone") or de.get("timezone") or "America/Los_Angeles"}


def describe_window(intent: dict) -> str:
    """'Sun Dec 6, 12:00 PM to 5:00 PM (America/Los_Angeles)' instead of raw UTC timestamps."""
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(intent.get("timezone") or "America/Los_Angeles")
        a, b = parse(intent["window_start"]).astimezone(tz), parse(intent["window_end"]).astimezone(tz)
        f = lambda d: d.strftime("%a %b %-d, %-I:%M %p")
        end = b.strftime("%-I:%M %p") if a.date() == b.date() else f(b)
        return f"{f(a)} to {end} ({tz.key})"
    except Exception:
        return f"{intent.get('window_start')} to {intent.get('window_end')}"


def needs_substitution(intent: dict) -> bool:
    return not provider_matches(intent.get("requested_business", ""), intent.get("provider_name", "")) and not intent.get("substitution_approved")


def freeze(job_id: str, drafts: list[dict]) -> list[str]:
    """Called once, when the user approves. Returns intent ids. Never updates an existing intent."""
    ids = []
    for i, d in enumerate(drafts):
        body = {k: v for k, v in d.items() if k != "intent_id"}
        iid = "int_" + hashlib.sha256(f"{job_id}|{i}|{sorted(body.items())}".encode()).hexdigest()[:20]
        store.intent_insert(iid, job_id, body.get("kind", "booking"), body)
        ids.append(iid)
    return ids


def booking(job_id: str) -> dict | None:
    rows = store.intents_for(job_id, "booking")
    return rows[0] if rows else None


def slot_allowed(intent: dict, start: str) -> tuple[bool, str]:
    s = parse(start)
    lo, hi = parse(intent.get("window_start")), parse(intent.get("window_end"))
    if not s or not lo or not hi:
        return False, "unparseable time"
    if not (lo <= s <= hi):
        return False, f"{start} is outside the approved window {intent.get('window_start')} .. {intent.get('window_end')}"
    for b in intent.get("busy") or []:
        bs, be = parse(b[0]), parse(b[1])
        if bs and be and bs <= s < be:
            return False, f"{start} conflicts with your calendar ({b[0]} .. {b[1]})"
    return True, "inside the approved window"


def check_booking_readback(intent: dict, readback: dict) -> tuple[bool, str]:
    """Compare what Cal.com says exists against what the user approved."""
    if not intent:
        return False, "no approved booking intent for this job"
    if needs_substitution(intent):
        return False, f"provider substitution ({intent['requested_business']} -> {intent['provider_name']}) was never approved"
    ev = readback.get("eventTypeId") or (readback.get("eventType") or {}).get("id")
    if ev is not None and int(ev) != int(intent.get("event_type") or 0):
        return False, f"event type {ev} is not the approved provider event {intent.get('event_type')}"
    emails = {str(a.get("email", "")).lower() for a in (readback.get("attendees") or [])}
    if intent.get("attendee") and intent["attendee"] not in emails:
        return False, "attendee is not the person the user approved"
    ok, why = slot_allowed(intent, readback.get("start") or "")
    if not ok:
        return False, why
    return True, "matches the approved intent"
