"""Durable execution runtime.

JobRunner persists every plan step as a row in `tasks`, schedules the dependency graph with bounded
parallelism, and resumes after a crash. External side effects go through `external_once`, which records
intent before acting and the provider reference after, so a resumed job never repeats an email, SMS,
call or payment it may already have made.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
import uuid
from typing import Awaitable, Callable

from . import store
from .contracts import dumps

DONE_STATES = {"verified", "outcome_verified", "awaiting_external", "blocked", "rejected", "failed", "cancelled",
               "capability_gap", "delivered", "needs_reconciliation", "unverified"}

StepFn = Callable[[dict, dict[str, dict]], Awaitable[dict]]
SATISFIED = {"verified"}  # a dependent runs only when every prerequisite's OUTCOME is verified


class PlanInvalid(ValueError):
    pass


def validate_plan(plan: list[dict]) -> None:
    """Unique ids, every dependency exists, no cycles. Invalid graphs are refused, never 'repaired'."""
    ids = [s.get("step_id") for s in plan]
    if any(not i for i in ids):
        raise PlanInvalid("every step needs a step_id")
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise PlanInvalid(f"duplicate step ids: {sorted(dup)}")
    known = set(ids)
    for s in plan:
        missing = [d for d in s.get("depends_on") or [] if d not in known]
        if missing:
            raise PlanInvalid(f"step {s['step_id']} depends on unknown steps {missing}")
    indeg = {i: 0 for i in ids}
    for s in plan:
        indeg[s["step_id"]] = len(set(s.get("depends_on") or []))
    queue = [i for i, d in indeg.items() if d == 0]
    seen = 0
    while queue:
        cur = queue.pop()
        seen += 1
        for s in plan:
            if cur in (s.get("depends_on") or []):
                indeg[s["step_id"]] -= 1
                if indeg[s["step_id"]] == 0:
                    queue.append(s["step_id"])
    if seen != len(ids):
        raise PlanInvalid("dependency cycle")


def idem_key(job_id: str, step: dict) -> str:
    base = f"{job_id}|{step['step_id']}|{step.get('skill') or step.get('capability')}|{dumps(step.get('inputs', {}))}"
    return hashlib.sha256(base.encode()).hexdigest()[:24]


class JobRunner:
    def __init__(self, job_id: str, user: str, concurrency: int = 4):
        self.job_id = job_id
        self.user = user
        self.sem = asyncio.Semaphore(concurrency)

    def ensure_tasks(self, plan: list[dict]) -> None:
        for step in plan:
            store.upsert_task(self.job_id, self.user, step, idem_key(self.job_id, step))

    def state(self) -> tuple[dict[str, dict], dict[str, dict]]:
        done, pending = {}, {}
        for t in store.tasks(self.job_id):
            if t["status"] in DONE_STATES:
                done[t["step_id"]] = {**t["result"], "status": t["status"]}
            else:
                pending[t["step_id"]] = t
        return done, pending

    async def run(self, step_fn: StepFn, on_done: Callable[[dict, dict], Awaitable[None]] | None = None,
                  cancelled: Callable[[], bool] | None = None) -> dict[str, dict]:
        validate_plan([t["step"] for t in store.tasks(self.job_id)])
        done, pending = self.state()
        if done:
            store.emit(self.job_id, "runtime", "JOB_RESUMED" if pending else "JOB_REPLAYED",
                       {"done": sorted(done), "pending": sorted(pending)})
        steps = {sid: t["step"] for sid, t in pending.items()}

        async def one(sid: str) -> None:
            step = steps[sid]
            unmet = [d for d in step.get("depends_on", []) if done.get(d, {}).get("status") not in
                     (SATISFIED | ({"awaiting_external"} if step.get("allow_pending") else set()))]
            async with self.sem:
                if unmet:
                    row = {"step": sid, "skill": step.get("skill") or "", "status": "blocked", "price": 0,
                           "name": step.get("goal") or step.get("capability") or sid,
                           "summary": "Not started, because an earlier step it depends on wasn't verified"}
                elif cancelled and cancelled():
                    row = {"step": sid, "skill": step.get("skill") or "", "status": "cancelled", "summary": "Cancelled before it started", "price": 0,
                           "name": step.get("goal") or step.get("capability") or sid}
                else:
                    t = next(x for x in store.tasks(self.job_id) if x["step_id"] == sid)
                    store.update_task(self.job_id, sid, status="running", attempts=t["attempts"] + 1, started=time.time())
                    ctx_rows = {d: done[d] for d in step.get("depends_on", []) if d in done}
                    try:
                        row = await step_fn({**step, "_idem": t["idem"]}, ctx_rows)
                    except Exception as e:  # a step crash is a failed step, never a crashed job
                        row = {"step": sid, "skill": step.get("skill") or "", "name": step.get("skill") or step.get("capability") or sid,
                               "status": "failed", "summary": "Couldn't finish this step: an unexpected problem on my side (it's logged).", "price": 0, "amount": 0,
                               "claims": {}, "evidence": [], "data": {}}
                status = row.get("status", "failed")
                if status not in DONE_STATES:
                    status = "failed"
                store.update_task(self.job_id, sid, status=status, result=row, claims=row.get("claims", {}), finished=time.time())
                done[sid] = row
            if on_done:
                await on_done(step, row)

        while steps:
            ready = [sid for sid, st in steps.items() if all(d in done for d in st.get("depends_on", []))]
            if not ready:  # unreachable after validate_plan; refuse rather than run out of order
                raise PlanInvalid(f"unschedulable steps {sorted(steps)}")
            await asyncio.gather(*[one(sid) for sid in ready])
            for sid in ready:
                steps.pop(sid, None)
        return done


# --------------------------------------------------------------------------- exactly once side effects


class NeedsReconciliation(RuntimeError):
    """An earlier attempt recorded intent but no provider reference. We will not repeat the action."""


class ConsentRevoked(RuntimeError):
    """Consent was withdrawn (or the destination is no longer approved) before this side effect started."""


_OWNER = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
_inflight: dict[str, asyncio.Event] = {}


async def external_once(idem: str, action: str, fn: Callable[[], Awaitable[dict]],
                        reconcile: Callable[[], Awaitable[dict | None]] | None = None,
                        guard: Callable[[], bool] | None = None) -> dict:
    """Run a side effect at most once per (idempotency key, action), across coroutines AND processes.

    1. guard(): consent / approval re-checked right before acting.
    2. Atomic claim (INSERT OR IGNORE on the effects table): exactly one caller wins.
    3. Winner: intent -> provider call -> done(result) | unknown (exception after the call may have happened).
    4. Losers: same process waits for the winner's result; anything else (another process, or a crashed earlier
       attempt) tries `reconcile` (e.g. deterministic Message-ID lookup in the Sent folder) and otherwise raises
       NeedsReconciliation instead of acting again.
    """
    key = f"{idem}:{action}"
    if guard is not None and not guard():
        raise ConsentRevoked(f"{action}: consent revoked or destination not approved")
    if store.effect_claim(key, _OWNER):
        ev = _inflight[key] = asyncio.Event()
        try:
            result = await fn()
        except Exception as e:
            store.effect_set(key, "unknown", {"error": f"{type(e).__name__}: {str(e)[:200]}"})  # durable first ...
            _inflight.pop(key, None)
            ev.set()  # ... then wake waiters
            raise
        store.effect_set(key, "done", result)  # durable first ...
        _inflight.pop(key, None)
        ev.set()  # ... then wake waiters
        return result
    if key in _inflight:  # same process, someone else is doing it right now
        await _inflight[key].wait()
    rec = store.effect_get(key) or {}
    if rec.get("state") == "done":
        return {**rec["result"], "_replayed": True}
    if reconcile:
        found = await reconcile()
        if found:
            store.effect_set(key, "done", found)
            return {**found, "_reconciled": True}
    raise NeedsReconciliation(f"{action} may already have happened (state {rec.get('state')}); not repeating it")


def email_message_id(idem: str, to: str) -> str:
    """Deterministic across processes and restarts (SHA-256, never Python's randomized hash())."""
    h = hashlib.sha256(f"{idem}|{to.strip().lower()}".encode()).hexdigest()[:32]
    return f"<evoryn-{h}@evoryn.agent>"


def deterministic_message_id(idem: str) -> str:  # v2 name, kept for compatibility
    return f"<evoryn-{hashlib.sha256(idem.encode()).hexdigest()[:32]}@evoryn.agent>"
