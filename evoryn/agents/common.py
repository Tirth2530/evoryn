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
                v = got.get(k) if isinstance(got, dict) else None
                if isinstance(v, str):
                    v = v.strip()
                    if v.lower() in {"", "null", "none", "unknown", "n/a", "na", "not provided", "not specified"}:
                        v = None
                if isinstance(v, (str, int, float)) and not isinstance(v, bool) and v not in ("",):
                    out[k] = v  # scalars only: a dict or list where a value belongs is not a value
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


def _clean_claim(s: str) -> str:
    s = re.sub(r"\(?\[([^\]]*)\]\((https?://[^)]+)\)\)?", " ", s)  # drop markdown citation links
    s = re.sub(r"https?://\S+", " ", s).replace("**", "").replace("|", " ")
    return re.sub(r"\s+", " ", s).strip(" -:")


def claims_from(answer: str, limit: int = 6, url: str = "") -> list[dict]:
    """Structured claims (text, figures with units, years, subject words, negation, direction). With a url, only the
    sentences the answer attributes to that source (they link or name it) are used, so a page is never judged against
    what a different source said. Sentences with figures come first. The Verifier needs ONE source sentence that
    states a claim (see entail.py)."""
    from urllib.parse import urlparse

    from ..entail import make_claim, sentences

    def build(ss):
        out = [make_claim(_clean_claim(x)) for x in ss]
        out = [c for c in out if c["text"] and c["subject"] and (c["figures"] or len(c["subject"]) >= 2)
               and not re.match(r"(?i)(as of|i found|here (is|are)|these are|below|note:?)\b", c["text"])]
        out.sort(key=lambda c: not c["figures"])
        return out[:limit]

    sents = sentences(answer or "")
    if url:  # a link that only follows a bare citation ("Civil Code 1950.5.") still supports the answer around it
        base = url.split("?")[0].rstrip("/")
        dom = urlparse(url).netloc.lower().removeprefix("www.")
        idx = [i for i, x in enumerate(sents) if base in x or (dom and dom in x.lower())]
        # the cited sentence, plus the one before it when that sentence cites nothing itself (a citation that closes it)
        near = sorted({j for i in idx for j in (i - 1, i) if j >= 0 and (j == i or not re.search(r"https?://", sents[j]))})
        mine = build([sents[j] for j in near])
        if mine:
            return mine
        # nothing usable next to the link: fall back only to sentences that cite no other source
        return build([x for x in sents if base in x or not re.search(r"https?://", x)])
    return build(sents)


def citations_to_evidence(citations: list[dict], limit: int = 6, answer: str = "") -> list[Evidence]:
    ans = answer if isinstance(answer, str) else ""
    good = [c for c in (citations if isinstance(citations, list) else []) if isinstance(c, dict) and str(c.get("url", "")).startswith("http")]
    return [Evidence(kind="web_citation", ref=c["url"], detail={"title": str(c.get("title") or ""), "claims": claims_from(ans, url=c["url"])})
            for c in good[:limit]]


def user_of(job_id: str) -> str:
    j = store.get_job(job_id)
    return (j or {}).get("user", "anonymous")


def caps() -> dict[str, bool]:
    return config.capabilities()


def owner_ok(job_id: str) -> bool:
    """Operator credentials (the configured Gmail/SMTP/IMAP and Twilio accounts) act only for the operator's own
    ASI:One address. Anyone else must connect their own account; we never use one person's inbox for another."""
    j = store.get_job(job_id) or {}
    return config.is_owner(j.get("user"))


def not_owner() -> WorkOutput:
    return WorkOutput(status=TaskStatus.BLOCKED.value,
                      summary="That needs an account connection. The connected email/phone accounts belong to the operator, so I "
                              "won't use them for anyone else. Nothing was sent or read.",
                      data={"missing_integration": "per-user account"})


def usd(v) -> float | None:
    """'$480', '480 USD', 480, None -> 480.0 or None. Never raises."""
    from ..sanitize import num

    x = num(v, -1.0, 0, 10_000_000)
    return None if x < 0 else x


def fmt_usd(v) -> str:
    x = usd(v)
    if x is None:
        return "an unknown amount"
    return f"${x:,.0f}" if x >= 100 or x == int(x) else f"${x:,.2f}"
