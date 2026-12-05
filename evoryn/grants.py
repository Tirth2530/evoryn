"""Capability grants: signed, scoped authority attached to every TaskRequest.

A grant says: on behalf of USER, for JOB, agent HIRER may ask agent SKILL to work, may contact only TARGETS, may
commit at most CAP FET, until EXP. Grants are HMAC-SHA256 signed with a key that never leaves the operator's
machine, are single use (bound to one task id), and can only be narrowed when a hired agent subcontracts.
An agent with a public Agentverse address therefore cannot be driven by anyone who merely knows its address.
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid

from . import config, store

MAX_DEPTH = 4
DEFAULT_TTL = 6 * 3600
CURRENT: contextvars.ContextVar[dict | None] = contextvars.ContextVar("evoryn_grant", default=None)


class GrantError(ValueError):
    pass


def _key() -> bytes:
    k = os.getenv("EVORYN_GRANT_KEY", "").strip()
    if k:
        return k.encode()
    f = config.DATA_DIR / "grant_key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip().encode()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def encode(payload: dict) -> str:
    body = _b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def decode(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
    except ValueError as e:
        raise GrantError("malformed grant") from e
    want = _b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(want, sig):
        raise GrantError("bad signature")
    return json.loads(_unb64(body))


def mint(user: str, job_id: str, skill: str, hirer: str, targets: list[str], max_price: float,
         ttl: int = DEFAULT_TTL, depth: int = 0, parent: str = "") -> str:
    return encode({"v": 1, "user": user, "job": job_id, "skill": skill, "hirer": hirer,
                   "targets": sorted({t.lower().strip() for t in targets}), "cap": round(float(max_price), 6),
                   "exp": int(time.time() + ttl), "depth": depth, "parent": parent, "nonce": uuid.uuid4().hex[:12]})


def child(parent: dict, skill: str, hirer: str, targets: list[str] | None = None, max_price: float | None = None) -> str:
    """Derive a narrower grant for a subcontract. Scope, money and time can only shrink."""
    targets = parent["targets"] if targets is None else sorted({t.lower().strip() for t in targets})
    wider = set(targets) - set(parent["targets"])
    if wider and "*" not in parent["targets"]:
        raise GrantError(f"subcontract cannot add destinations {sorted(wider)}")
    cap = parent["cap"] if max_price is None else float(max_price)
    if cap > parent["cap"] + 1e-9:
        raise GrantError(f"subcontract cap {cap:g} exceeds parent cap {parent['cap']:g}")
    if parent["depth"] + 1 > MAX_DEPTH:
        raise GrantError("subcontract depth limit")
    ttl = max(1, int(parent["exp"] - time.time()))
    return mint(parent["user"], parent["job"], skill, hirer, targets, cap, ttl, parent["depth"] + 1, parent.get("nonce", ""))


def verify(token: str, job_id: str, skill: str, sender: str) -> tuple[bool, str, dict | None]:
    if not token:
        return False, "missing grant", None
    try:
        g = decode(token)
    except GrantError as e:
        return False, str(e), None
    if g.get("exp", 0) < time.time():
        return False, "grant expired", None
    if g.get("job") != job_id:
        return False, "grant is for a different job", None
    if g.get("skill") not in (skill, "*"):
        return False, f"grant is for {g.get('skill')}, not {skill}", None
    if g.get("hirer") != sender:
        return False, "sender is not the agent this grant was issued to", None
    return True, "ok", g


def consume(token: str, task_id: str) -> bool:
    """Single use: a grant authorizes exactly one task. Replays (any task id) are refused, across processes."""
    key = "grant:" + hashlib.sha256(token.encode()).hexdigest()[:32]
    if store.effect_claim(key, task_id):
        store.effect_set(key, "used", {"task_id": task_id})
        return True
    return False


def root(user: str, job_id: str, hirer: str, targets: list[str], cap: float) -> dict:
    """Authority for a whole job, created when the user approves the contract (or for a direct hire)."""
    g = decode(mint(user, job_id, "*", hirer, targets, cap))
    store.kv_set(f"root_grant:{job_id}", g)
    return g


def root_for(job_id: str) -> dict | None:
    return store.kv_get(f"root_grant:{job_id}")
