"""Outcome Judge: deterministic evaluation of machine checkable acceptance criteria.

Tool execution is not success. A step is `outcome_verified` only when every one of its criteria holds
against the task's data and the Verifier's evidence checks.
"""
from __future__ import annotations

import operator
from typing import Any

from .contracts import Criterion, EvidenceCheck

OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "==": operator.eq, "!=": operator.ne}


def get_path(data: Any, path: str | None) -> Any:
    if not path:
        return data
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def check(c: Criterion, data: dict, evidence: list[dict], status: str) -> tuple[bool, str]:
    if c.type == "evidence":
        states = c.states or [EvidenceCheck.CONFIRMED.value]
        kinds = set((c.kind or "").split("|")) if c.kind else None
        n = sum(1 for e in evidence if (kinds is None or e.get("kind") in kinds) and e.get("check") in states)
        return n >= c.min, f"{n} {c.kind or 'evidence'} with check in {states} (need {c.min})"
    if c.type == "receipt":  # value must come from a provider readback, never from the agent's own output
        kinds = set((c.kind or "").split("|")) if c.kind else None
        for e in evidence:
            if (kinds is None or e.get("kind") in kinds) and e.get("check") == EvidenceCheck.CONFIRMED.value:
                obs = get_path((e.get("detail") or {}).get("observed") or {}, c.path)
                if (c.op or "") in OPS and _num(obs) is not None and _num(c.value) is not None:
                    if OPS[c.op](_num(obs), _num(c.value)):
                        return True, f"provider says {c.path} = {obs}"
                elif c.value is None and obs not in (None, ""):
                    return True, f"provider says {c.path} = {obs}"
                elif c.value is not None and str(obs).lower() == str(c.value).lower():
                    return True, f"provider says {c.path} = {obs}"
        return False, f"no confirmed {c.kind} receipt with {c.path} = {c.value}"
    v = get_path(data, c.path)
    if c.type == "field":
        return v not in (None, "", [], {}), f"{c.path} = {str(v)[:60]!r}"
    if c.type == "number":
        x, y = _num(v), _num(c.value)
        if x is None or y is None or (c.op or ">=") not in OPS:
            return False, f"{c.path} not numeric ({v!r})"
        return OPS[c.op or ">="](x, y), f"{c.path} = {x:g} {c.op or '>='} {y:g}"
    if c.type == "count":
        n = len(v) if isinstance(v, (list, dict, str)) else 0
        y = _num(c.value) if c.value is not None else 1
        if (c.op or ">=") not in OPS or y is None:
            return False, f"unknown comparison {c.op!r}"
        return OPS[c.op or ">="](n, y), f"len({c.path}) = {n} {c.op or '>='} {y:g}"
    if c.type == "text":
        return str(c.value or "").lower() in str(v or "").lower(), f"{c.path} contains {c.value!r}"
    if c.type == "status":
        allowed = c.value if isinstance(c.value, list) else [c.value]
        return status in allowed, f"status {status} in {allowed}"
    return False, f"unknown criterion type {c.type}"


def judge(criteria: list[Criterion | dict], data: dict, evidence: list[dict], status: str) -> dict:
    results = []
    for raw in criteria:
        try:
            c = raw if isinstance(raw, Criterion) else Criterion(**raw)
        except Exception as e:
            results.append({"criterion": raw, "pass": False, "detail": f"invalid criterion: {e}"})
            continue
        ok, detail = check(c, data or {}, evidence or [], status)
        results.append({"criterion": c.model_dump(exclude_none=True), "pass": ok, "detail": detail})
    passed = bool(results) and all(r["pass"] for r in results)
    return {"passed": passed, "results": results}
