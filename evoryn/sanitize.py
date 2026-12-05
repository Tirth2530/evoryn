"""One place where model output becomes trusted shape.

A language model is not a schema. Everything the planner returns goes through `planner_output` before any other
code (Guardian, contract, runtime) sees it, so a null, a "$3", an unknown skill or a broken dependency list can never
crash the conversation. Values we can't use are replaced by safe defaults or dropped, never guessed into actions.
"""
from __future__ import annotations

import re
from typing import Any

_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")


def num(v: Any, default: float = 0.0, lo: float | None = None, hi: float | None = None) -> float:
    """'$3', '3 USD', 'about 3', 3, None -> float. Out of range -> default."""
    if isinstance(v, bool) or v is None:
        x = None
    elif isinstance(v, (int, float)):
        x = float(v)
    else:
        m = _NUM.search(str(v).replace(",", ""))
        x = float(m.group(0)) if m else None
    if x is None or x != x or (lo is not None and x < lo) or (hi is not None and x > hi):
        return default
    return x


def text(v: Any, default: str = "", limit: int = 4000) -> str:
    if v is None:
        return default
    if isinstance(v, (dict, list)):
        return default
    s = str(v).strip()
    return (s or default)[:limit]


def str_list(v: Any, limit: int = 20) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [text(x)[:300] for x in v if text(x)][:limit]


CRIT_TYPES = {"evidence", "field", "number", "count", "text", "status", "receipt"}


def criteria(v: Any) -> list[dict]:
    if isinstance(v, dict):
        v = [v]
    if not isinstance(v, list):
        return []
    out = []
    for c in v:
        if isinstance(c, dict) and c.get("type") in CRIT_TYPES:
            c = {k: x for k, x in c.items() if x is not None}
            if "min" in c:
                c["min"] = int(num(c["min"], 1, 0, 1000))
            out.append(c)
    return out[:8]


_READ_ONLY = re.compile(r"^\s*(read|query|search|look\s*up|fetch|browse|check|research|find|compare|review|verify|scan)\b", re.I)
_ACTS = re.compile(r"\b(book|send|email|text|sms|call|pay|submit|file|post|cancel|order|purchase|contact|message|schedule|reserve)\b|@|\+?\d[\d\s().-]{8,}\d", re.I)


def read_only(action: str) -> bool:
    """Reading or searching public information is not an outside action and needs no approval."""
    a = action or ""
    return bool(_READ_ONLY.search(a)) and not _ACTS.search(a)


def planner_output(raw: Any, user_text: str, known_skills: set[str], known_tags: set[str]) -> dict:
    """Return {"type": "chat", "reply": str} or a fully shaped task dict whose plan is a valid DAG."""
    if not isinstance(raw, dict):
        return {"type": "chat", "reply": ""}
    plan_in = raw.get("plan") if isinstance(raw.get("plan"), list) else []
    if raw.get("type") == "chat" or (raw.get("type") != "task" and not plan_in):
        return {"type": "chat", "reply": text(raw.get("reply"))}
    steps, ids = [], set()
    for i, st in enumerate(x for x in plan_in if isinstance(x, dict)):
        sid = re.sub(r"[^\w-]", "", text(st.get("step_id")))[:20] or f"s{i + 1}"
        while sid in ids:
            sid += "x"
        skill = text(st.get("skill"))
        cap = text(st.get("capability")) or None
        if skill and skill not in known_skills and not skill.startswith("genesis:"):
            skill = ""  # an invented skill name: let the market (or the Guardian) decide instead
        if not skill and not cap:
            cap = None
            goal_hint = text(st.get("goal")).lower()
            cap = next((t for t in known_tags if t in goal_hint), None)
            if not cap:
                continue  # nothing anyone could be hired for: drop the step instead of guessing
        deps = st.get("depends_on")
        deps = [deps] if isinstance(deps, str) else deps if isinstance(deps, list) else []
        deps = [d for d in (text(x) for x in deps) if d in ids]  # only earlier steps: no dangling ids, no cycles
        steps.append({"step_id": sid, "skill": skill, "capability": cap if not skill else None,
                      "goal": text(st.get("goal")) or text(cap) or skill or "step", "inputs": st.get("inputs") if isinstance(st.get("inputs"), dict) else {},
                      "depends_on": list(dict.fromkeys(deps)),
                      "external_action": (None if read_only(text(st.get("external_action"))) else text(st.get("external_action")) or None),
                      "max_price_fet": num(st.get("max_price_fet"), 0.0, 0, 100), "criteria": criteria(st.get("criteria"))})
        ids.add(sid)
        if len(steps) >= 8:
            break
    if not steps:
        return {"type": "chat", "reply": text(raw.get("reply"))}
    sc = raw.get("success_criteria")
    sc = [sc] if isinstance(sc, (str, dict)) else sc if isinstance(sc, list) else []
    sc = [{"description": text(x if isinstance(x, str) else (x or {}).get("description"), "outcome delivered")} for x in sc][:8] \
        or [{"description": "outcome delivered"}]
    missing = []
    for m in raw.get("missing_info") if isinstance(raw.get("missing_info"), list) else []:
        if isinstance(m, dict):
            key = re.sub(r"\W+", "_", text(m.get("name") or m.get("key") or m.get("label")).lower()).strip("_")[:40]
            if key and key not in {x["name"] for x in missing}:
                kind = text(m.get("kind"), "text")
                missing.append({"name": key, "label": text(m.get("label"), key.replace("_", " ").capitalize(), 80),
                                "kind": kind if kind in {"text", "email", "number"} else "text"})
    # the user's time zone is known (America/Los_Angeles default); never ask for it
    missing = [m for m in missing if not re.search(r"time\s*zone|timezone|utc|offset", m["name"] + " " + m["label"].lower())]
    booking = any(st["skill"] == "booker" or st["capability"] in {"booking", "scheduling"} for st in steps)
    if booking:  # bookings go through the connected booking integration: never ask the user for a booking link
        missing = [m for m in missing if not re.search(r"link|url|website", m["name"] + " " + m["label"].lower())]
    approvals = [a for a in str_list(raw.get("approvals_required")) if not read_only(a) and "{{" not in a]
    return {"type": "task", "outcome": text(raw.get("outcome"), user_text[:200] or "your request", 300), "success_criteria": sc,
            "scope": str_list(raw.get("scope")), "exclusions": str_list(raw.get("exclusions")), "budget_fet": num(raw.get("budget_fet"), 3.0, 0.5, 50),
            "missing_info": missing[:6], "approvals_required": approvals, "plan": steps}


def friendly_error(e: BaseException) -> str:
    """What a user may see about a failure. Details go to the log, never to the chat."""
    name = type(e).__name__
    if name in {"LLMUnavailable", "APIConnectionError", "APITimeoutError", "RateLimitError"}:
        return "the AI service didn't respond in time"
    if name in {"ConnectError", "ReadTimeout", "ConnectTimeout", "TimeoutError", "ClientConnectorError", "HTTPStatusError", "ConnectionError"}:
        return "an outside service didn't respond"
    if name in {"NotConfigured", "StripeRefused"}:
        return str(e)[:160]
    return "an unexpected problem on my side (it's logged)"
