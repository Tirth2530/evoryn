"""Durable execution runtime.

JobRunner persists every plan step as a row in `tasks`, schedules the dependency graph with bounded
parallelism, and resumes after a crash. External side effects go through `external_once`, which records
intent before acting and the provider reference after, so a resumed job never repeats an email, SMS,
call or payment it may already have made.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Awaitable, Callable

from . import store
from .contracts import dumps

DONE_STATES = {"verified", "outcome_verified", "awaiting_external", "blocked", "rejected", "failed", "cancelled",
               "capability_gap", "delivered", "needs_reconciliation"}

StepFn = Callable[[dict, dict[str, dict]], Awaitable[dict]]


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
        done, pending = self.state()
        if done:
            store.emit(self.job_id, "runtime", "JOB_RESUMED" if pending else "JOB_REPLAYED",
                       {"done": sorted(done), "pending": sorted(pending)})
        steps = {sid: t["step"] for sid, t in pending.items()}
        all_ids = set(steps) | set(done)

        async def one(sid: str) -> None:
            step = steps[sid]
            async with self.sem:
                if cancelled and cancelled():
                    row = {"step": sid, "skill": step.get("skill"), "status": "cancelled", "summary": "Cancelled before it started", "price": 0}
                else:
                    t = next(x for x in store.tasks(self.job_id) if x["step_id"] == sid)
                    store.update_task(self.job_id, sid, status="running", attempts=t["attempts"] + 1, started=time.time())
                    ctx_rows = {d: done[d] for d in step.get("depends_on", []) if d in done}
                    try:
                        row = await step_fn({**step, "_idem": t["idem"]}, ctx_rows)
                    except Exception as e:  # a step crash is a failed step, never a crashed job
                        row = {"step": sid, "skill": step.get("skill"), "status": "failed", "summary": f"crashed: {e}", "price": 0}
                status = row.get("status", "failed")
                if status not in DONE_STATES:
                    status = "failed"
                store.update_task(self.job_id, sid, status=status, result=row, claims=row.get("claims", {}), finished=time.time())
                done[sid] = row
            if on_done:
                await on_done(step, row)

        while steps:
            ready = [sid for sid, st in steps.items()
                     if all(d in done or d not in all_ids for d in st.get("depends_on", []))]
            if not ready:  # cycle or dangling dependency: run the rest rather than deadlock
                ready = list(steps)
                store.emit(self.job_id, "runtime", "DEPENDENCY_CYCLE_BROKEN", {"steps": ready})
            await asyncio.gather(*[one(sid) for sid in ready])
            for sid in ready:
                steps.pop(sid, None)
        return done


# --------------------------------------------------------------------------- exactly once side effects


class NeedsReconciliation(RuntimeError):
    """An earlier attempt recorded intent but no provider reference. We will not repeat the action."""


async def external_once(idem: str, action: str, fn: Callable[[], Awaitable[dict]],
                        reconcile: Callable[[], Awaitable[dict | None]] | None = None) -> dict:
    """Run a side effect at most once per idempotency key.

    intent -> provider call -> done(ref). If a previous attempt crashed between intent and done we try
    `reconcile` (e.g. look the deterministic Message-ID up in the Sent folder); if that can't prove what
    happened we raise NeedsReconciliation instead of acting again.
    """
    key = f"ext:{idem}:{action}"
    rec = store.kv_get(key)
    if rec and rec.get("state") == "done":
        return {**rec["result"], "_replayed": True}
    if rec and rec.get("state") == "intent":
        if reconcile:
            found = await reconcile()
            if found:
                store.kv_set(key, {"state": "done", "result": found, "at": time.time()})
                return {**found, "_reconciled": True}
        raise NeedsReconciliation(f"{action} may already have happened (intent recorded {time.ctime(rec['at'])}); not repeating it")
    store.kv_set(key, {"state": "intent", "at": time.time()})
    result = await fn()
    store.kv_set(key, {"state": "done", "result": result, "at": time.time()})
    return result


def deterministic_message_id(idem: str) -> str:
    return f"<evoryn-{idem}@evoryn.agent>"

