"""Cal.com API v2: real availability, real bookings, independent readback.

A booking here is a provider-confirmed outcome: Cal.com returns a uid and the Verifier re-reads the booking from
Cal.com (status, start, attendee) before anything counts as done. In the demo the "business" is a Cal.com event
type owned by the team, and is labeled as a demo business account.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx

from .. import config

API = "https://api.cal.com/v2"
V_SLOTS = "2024-09-04"
V_BOOKINGS = "2026-02-25"


class CalNotConfigured(RuntimeError):
    pass


def _key() -> str:
    k = config.env("CALCOM_API_KEY")
    if not k:
        raise CalNotConfigured("CALCOM_API_KEY not set")
    return k


def available() -> bool:
    return bool(config.env("CALCOM_API_KEY")) and bool(config.env("CALCOM_EVENT_TYPE_ID"))


def _h(version: str) -> dict:
    return {"Authorization": f"Bearer {_key()}", "cal-api-version": version, "Content-Type": "application/json"}


async def slots(event_type_id: int, days: int = 7, tz: str = "America/Los_Angeles") -> list[str]:
    start = datetime.now(timezone.utc).date()
    params = {"eventTypeId": event_type_id, "start": start.isoformat(), "end": (start + timedelta(days=days)).isoformat(), "timeZone": tz}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{API}/slots", params=params, headers=_h(V_SLOTS))
    r.raise_for_status()
    out = []
    for day in sorted((r.json().get("data") or {}).items()):
        for s in day[1]:
            out.append(s["start"] if isinstance(s, dict) else s)
    return out


async def book(event_type_id: int, start_iso_utc: str, name: str, email: str, tz: str, idem: str, notes: str = "") -> dict:
    body = {"start": start_iso_utc, "eventTypeId": int(event_type_id), "attendee": {"name": name, "email": email, "timeZone": tz},
            "metadata": {"evoryn_idem": idem[:40]}}
    if notes:
        body["bookingFieldsResponses"] = {"notes": notes[:500]}
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{API}/bookings", json=body, headers=_h(V_BOOKINGS))
    j = r.json()
    if r.status_code >= 400 or j.get("status") != "success":
        raise RuntimeError(str(j.get("error") or j)[:300])
    d = j["data"][0] if isinstance(j["data"], list) else j["data"]
    return {"uid": d.get("uid"), "status": d.get("status"), "start": d.get("start")}


async def get_booking(uid: str) -> dict:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{API}/bookings/{uid}", headers=_h(V_BOOKINGS))
    r.raise_for_status()
    d = r.json().get("data") or {}
    return d[0] if isinstance(d, list) else d


async def find_by_idem(idem: str, email: str | None = None, after: str | None = None, before: str | None = None,
                       page_size: int = 100, max_pages: int = 20) -> dict | None:
    """Reconciliation after a lost response: find the booking we already made by its EVORYN metadata. Pages through
    every result (bounded by attendee and time window). Exactly one match -> that booking; none -> None; several ->
    raises AmbiguousBooking, because guessing which one is ours could double book or cancel the wrong one."""
    params = {"take": page_size}
    if email:
        params["attendeeEmail"] = email
    if after:
        params["afterStart"] = after
    if before:
        params["beforeEnd"] = before
    hits = []
    async with httpx.AsyncClient(timeout=20) as c:
        for page in range(max_pages):
            r = await c.get(f"{API}/bookings", params={**params, "skip": page * page_size}, headers=_h(V_BOOKINGS))
            r.raise_for_status()
            data = r.json().get("data") or []
            hits += [b for b in data if (b.get("metadata") or {}).get("evoryn_idem") == idem[:40]]
            if len(data) < page_size:
                break
        else:
            raise AmbiguousBooking(f"more than {max_pages * page_size} bookings in range; narrow the window to reconcile")
    live = [b for b in hits if str(b.get("status", "")).lower() not in {"cancelled", "rejected"}] or hits
    if len(live) > 1:
        raise AmbiguousBooking(f"{len(live)} bookings carry this EVORYN key: {[b.get('uid') for b in live]}")
    if not live:
        return None
    b = live[0]
    return {"uid": b.get("uid"), "status": b.get("status"), "start": b.get("start")}


class AmbiguousBooking(RuntimeError):
    pass
