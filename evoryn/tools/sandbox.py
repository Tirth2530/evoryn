"""Sandbox providers. Real state machines EVORYN can act on and read back, always labeled SIMULATED.

Used where no public API exists for a hackathon team (carriers, insurers, device session authorities,
retail checkout). Nothing here is ever presented as a real provider outcome.
"""
from __future__ import annotations

import hashlib
import time

from .. import store

LABEL = "SANDBOX (simulated provider)"


def _state(name: str) -> dict:
    return store.kv_get(f"sandbox:{name}", {})


def _save(name: str, st: dict) -> None:
    store.kv_set(f"sandbox:{name}", st)


def _rid(prefix: str, *parts: str) -> str:
    return f"{prefix}-" + hashlib.sha1(("|".join(parts) + str(time.time())).encode()).hexdigest()[:10].upper()


# --------------------------------------------------------------------------- device session authority


def seed_sessions(user: str) -> list[dict]:
    st = _state("sessions")
    if user not in st:
        st[user] = [
            {"session": _rid("SESS", user, "phone"), "device": "iPhone 15 (reported stolen)", "apps": ["email", "bank", "wallet"], "active": True},
            {"session": _rid("SESS", user, "laptop"), "device": "MacBook (this device)", "apps": ["email"], "active": True},
        ]
        _save("sessions", st)
    return st[user]


def revoke_sessions(user: str, device_hint: str) -> list[dict]:
    st = _state("sessions")
    seed_sessions(user)
    st = _state("sessions")
    revoked = []
    for s in st.get(user, []):
        if device_hint.lower() in s["device"].lower() and s["active"]:
            s["active"] = False
            s["revoked_at"] = time.time()
            revoked.append(s)
    _save("sessions", st)
    return revoked


def probe_session(user: str, session_id: str) -> bool:
    """Try to use a session token. Returns True if access is still granted."""
    for s in _state("sessions").get(user, []):
        if s["session"] == session_id:
            return bool(s["active"])
    return False


# --------------------------------------------------------------------------- carrier


def carrier_suspend(user: str, phone: str, reason: str) -> dict:
    st = _state("carrier")
    ticket = _rid("CARRIER", user, phone)
    st[ticket] = {"phone": phone, "status": "line_suspended", "reason": reason, "at": time.time()}
    _save("carrier", st)
    return {"ticket": ticket, **st[ticket], "label": LABEL}


def carrier_status(ticket: str) -> dict | None:
    return _state("carrier").get(ticket)


# --------------------------------------------------------------------------- insurer


def insurer_file_claim(user: str, policy_ref: str, summary: str, evidence: list[str]) -> dict:
    st = _state("insurer")
    claim = _rid("CLM", user, policy_ref)
    st[claim] = {"policy": policy_ref, "status": "submitted", "summary": summary[:500], "evidence": evidence, "at": time.time()}
    _save("insurer", st)
    return {"claim_id": claim, **st[claim], "label": LABEL}


def insurer_status(claim_id: str) -> dict | None:
    return _state("insurer").get(claim_id)


# --------------------------------------------------------------------------- retail checkout


def store_order(user: str, item: str, price: float, vendor: str) -> dict:
    st = _state("orders")
    oid = _rid("ORD", user, item)
    st[oid] = {"item": item, "price": price, "vendor": vendor, "status": "test_order_placed", "at": time.time()}
    _save("orders", st)
    return {"order_id": oid, **st[oid], "label": LABEL}


def order_status(order_id: str) -> dict | None:
    return _state("orders").get(order_id)
