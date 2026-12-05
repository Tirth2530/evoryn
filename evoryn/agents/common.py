"""Helpers shared by specialist agents."""
from __future__ import annotations

import json
import re
from typing import Any

from .. import config, llm, store
from ..base import WorkContext, WorkOutput
from ..contracts import Evidence, TaskStatus, loads

PHONE_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


async def params(wc: WorkContext, schema: dict[str, str], hint: str = "") -> dict[str, Any]:
    """Get structured params: explicit inputs win; anything missing is extracted from the free text request
    and from the outputs of earlier steps (`_context`)."""
    out = {k: wc.inputs.get(k) for k in schema if wc.inputs.get(k) not in (None, "", [])}
    missing = [k for k in schema if k not in out]
    if not missing:
        return out
    source = "\n".join(str(x) for x in [wc.task.goal, wc.inputs.get("request", ""), json.dumps(wc.inputs.get("_context", {}))[:6000]] if x)
    if llm.available():
        try:
            got = await llm.json_call(
                "Extract parameters for an agent task. Use null when a value is truly unknown; never invent "
                "phone numbers, emails, prices or confirmation codes. " + hint,
                f"Parameters wanted (name: meaning):\n{json.dumps({k: schema[k] for k in missing}, indent=1)}\n\nSource:\n{source}")
            for k in missing:
                if isinstance(got, dict) and got.get(k) not in (None, "", []):
                    out[k] = got[k]
        except Exception:
            pass
    # cheap deterministic fallbacks
    for k in missing:
        if k in out:
            continue
        if "email" in k:
            m = EMAIL_RE.search(source)
            if m:
                out[k] = m.group(0)
        elif "phone" in k or k == "to_phone":
            m = PHONE_RE.search(source)
            if m:
                out[k] = re.sub(r"[^\d+]", "", m.group(0))
    return out


def approved(job_id: str, target: str) -> bool:
    """Code layer permission check. A destination is contactable only if the user approved it for this job
    (the outcome contract card lists every destination). Prompts cannot grant this."""
    from .. import grants

    allowed = store.kv_get(f"approved:{job_id}", []) or []
    g = grants.CURRENT.get()
    if g is not None:  # the signed grant is authoritative: the destination must be in it too
        if g.get("job") != job_id:
            return False
        allowed = [a for a in allowed if a in g.get("targets", []) or "*" in g.get("targets", [])] if "*" not in allowed else g.get("targets", [])
    t = (target or "").lower().strip()
    if not t:
        return False
    digits = re.sub(r"\D", "", t)
    for a in allowed:
        a = str(a).lower().strip()
        if a == "*":
            return True
        if t == a or (digits and len(digits) >= 7 and digits[-10:] == re.sub(r"\D", "", a)[-10:]):
            return True
    return False


def needs_approval(target: str, action: str) -> WorkOutput:
    return WorkOutput(status=TaskStatus.BLOCKED.value,
                      summary=f"Needs your approval first: {action} ({target}). Nothing was sent.",
                      data={"approval_required": {"target": target, "action": action}})


def not_configured(what: str, env_vars: str) -> WorkOutput:
    return WorkOutput(status=TaskStatus.BLOCKED.value,
                      summary=f"{what} is not connected yet (set {env_vars}). I did not pretend to do it.",
                      data={"missing_integration": what})


def sub_data(res) -> dict:
    return loads(res.data_json, {}) or {}


def sub_evidence(res) -> list[dict]:
    return loads(res.evidence_json, []) or []


def claim_terms(text: str, limit: int = 6) -> list[str]:
    """Distinctive figures from an answer (prices, statute numbers, day counts) the cited page should contain."""
    nums = re.findall(r"\$?\d[\d,]*(?:\.\d+)?", text or "")
    out = []
    for n in nums:
        n = n.replace("$", "").replace(",", "")
        if len(n.replace(".", "")) >= 2 and n not in out:
            out.append(n)
    return out[:limit]


STOP = {"should", "would", "could", "their", "there", "these", "those", "about", "which", "other", "within", "without", "between"}


def claims_from(answer: str, limit: int = 6) -> list[list[str]]:
    """Structured claims: one per sentence, as the set of figures (or, failing that, distinctive words) that a source
    must state TOGETHER to support it."""
    out = []
    for sent in re.split(r"(?<=[.!?;])\s+", answer or ""):
        terms = claim_terms(sent)
        if not terms:
            words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]{6,}", sent) if w.lower() not in STOP]
            terms = list(dict.fromkeys(words))[:3] if len(words) >= 2 else []
        if terms:
            out.append(terms)
    return out[:limit]


def citations_to_evidence(citations: list[dict], limit: int = 6, answer: str = "") -> list[Evidence]:
    claims = claims_from(answer)
    return [Evidence(kind="web_citation", ref=c["url"], detail={"title": c.get("title", ""), "claims": claims}) for c in citations[:limit]]


def user_of(job_id: str) -> str:
    j = store.get_job(job_id)
    return (j or {}).get("user", "anonymous")


def caps() -> dict[str, bool]:
    return config.capabilities()


def owner_ok(job_id: str) -> bool:
    """Operator credentials (the configured Gmail/SMTP/IMAP and Twilio accounts) act only for the operator's own
    ASI:One address. Anyone else must connect their own account; we never use one person's inbox for another."""
    owner = config.env("EVORYN_OWNER_ADDRESS")
    j = store.get_job(job_id) or {}
    return bool(owner) and j.get("user") == owner


def not_owner() -> WorkOutput:
    return WorkOutput(status=TaskStatus.BLOCKED.value,
                      summary="That needs an account connection. The connected email/phone accounts belong to the operator, so I "
                              "won't use them for anyone else. Nothing was sent or read.",
                      data={"missing_integration": "per-user account"})
