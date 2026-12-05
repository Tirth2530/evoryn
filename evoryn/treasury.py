"""Payment execution with reconciliation. Never guesses whether money moved.

State machine for one hold (payments.state):
  reserved -> payment_pending -> submitting -> submitted(tx) -> provider_confirmed -> settled_onchain | settled_test
                                         \\-> failed_no_transfer   (provably nothing sent: safe to try another rail)
                                         \\-> settlement_unknown   (may have been sent: reconcile from the saved attempt,
                                                                    never retry on another rail, never call it simulated)
  settlement_unknown -> provider_confirmed | manual_reconciliation
  ledger_sim rail -> settled_simulated (labeled, never counted as paid)
A seller's CompletePayment is required for `settled_*` but is never sufficient: provider readback comes first.
"""
from __future__ import annotations

from typing import Awaitable, Callable

from . import store

IN_FLIGHT = ("payment_pending", "submitting", "submitted", "settlement_unknown")


class KnownNoTransfer(RuntimeError):
    """Raised by a rail when it is certain no funds left (e.g. insufficient balance checked before broadcast,
    card declined synchronously). Only this error permits falling back to another rail."""


def _set(hold: str, frm: tuple[str, ...], to: str, **f) -> bool:
    return store.transition_payment(hold, frm, to, **f)


async def execute(hold: str, rail: str, pay_fn: Callable[..., Awaitable[dict]]) -> dict:
    """Run one payment attempt. pay_fn(on_submitted=cb) must call cb(provider_ref) the moment the provider has the
    request (tx hash / PaymentIntent id) and return {"tx", "verified", "note"} after readback."""
    if not _set(hold, ("payment_pending",), "submitting", rail=rail, note=f"attempt on {rail}"):
        rec = store.payment_for_task(hold)
        return {"state": rec.state if rec else "unknown", "tx": rec.tx_ref if rec else "", "duplicate": True}

    def on_submitted(ref: str):
        _set(hold, ("submitting",), "submitted", tx_ref=ref)

    try:
        r = await pay_fn(on_submitted=on_submitted)
    except KnownNoTransfer as e:
        _set(hold, ("submitting",), "failed_no_transfer", note=f"no transfer: {e}")
        return {"state": "failed_no_transfer", "tx": "", "note": str(e)}
    except Exception as e:  # the request may have reached the provider: hold for reconciliation
        _set(hold, ("submitting", "submitted"), "settlement_unknown", note=f"uncertain: {type(e).__name__}: {str(e)[:160]}")
        rec = store.payment_for_task(hold)
        return {"state": "settlement_unknown", "tx": rec.tx_ref, "note": str(e)}
    tx = r.get("tx", "")
    rec = store.payment_for_task(hold)
    if not rec.tx_ref and tx:
        _set(hold, ("submitting",), "submitted", tx_ref=tx)
    if r.get("verified"):
        _set(hold, ("submitted", "submitting"), "provider_confirmed", tx_ref=tx, verified=True, note=r.get("note", ""))
        return {"state": "provider_confirmed", "tx": tx, "note": r.get("note", "")}
    _set(hold, ("submitted", "submitting"), "settlement_unknown", tx_ref=tx, note="readback did not confirm: " + r.get("note", ""))
    return {"state": "settlement_unknown", "tx": tx, "note": r.get("note", "")}


async def reconcile(hold: str, verify_fet=None, stripe_replay=None) -> str:
    """Resolve an uncertain payment from the saved attempt. Stripe: replay with the same idempotency key (Stripe
    returns the original intent, it never charges twice). FET: read the saved tx back from the chain."""
    rec = store.payment_for_task(hold)
    if not rec or rec.state != "settlement_unknown":
        return rec.state if rec else "unknown"
    payee = store.agent(rec.payee) or {}
    wallet = payee.get("manifest", {}).get("wallet", "")
    if rec.rail == "fet_testnet" and rec.tx_ref:
        if verify_fet is None:
            from .tools.chain import verify_transfer as verify_fet
        tr = (store.agent("treasurer") or {}).get("manifest", {}).get("wallet")
        ok, note = await verify_fet(rec.tx_ref, wallet, rec.amount_fet, sender=tr, memo_contains=hold)
        if ok:
            _set(hold, ("settlement_unknown",), "provider_confirmed", verified=True, note="reconciled: " + note)
            store.emit(rec.job_id, "treasurer", "PAYMENT_RECONCILED", {"hold": hold, "tx": rec.tx_ref})
            return "provider_confirmed"
        return "settlement_unknown"
    if rec.rail == "stripe_test":
        from .tools import stripe_rail

        replay = stripe_replay or stripe_rail.pay
        r = await replay(hold, rec.amount_fet, rec.payee, wallet, rec.job_id)
        ok, note = await stripe_rail.verify(r["tx"], hold, rec.amount_fet, rec.payee)
        if ok:
            _set(hold, ("settlement_unknown",), "provider_confirmed", tx_ref=r["tx"], verified=True, note="reconciled: " + note)
            return "provider_confirmed"
        return "settlement_unknown"
    _set(hold, ("settlement_unknown",), "manual_reconciliation", note="no provider reference saved; needs a human")
    store.emit(rec.job_id, "treasurer", "MANUAL_RECONCILIATION", {"hold": hold})
    return "manual_reconciliation"


def complete_allowed(hold: str, sender: str, tx: str) -> bool:
    """A CompletePayment counts only from the registered payee and only for the tx we recorded for this hold."""
    rec = store.payment_for_task(hold)
    if not rec or not tx or rec.tx_ref != tx:
        return False
    payee = store.agent(rec.payee)
    return bool(payee) and payee["address"] == sender


def final_state(rail: str, provider_confirmed: bool) -> str:
    if rail == "ledger_sim":
        return "settled_simulated"
    if not provider_confirmed:
        return "settlement_unknown"
    return {"fet_testnet": "settled_onchain", "stripe_test": "settled_test"}.get(rail, "settlement_unknown")


async def sweep(stale_s: float = 600, verify_fet=None, stripe_replay=None) -> dict:
    """Run periodically. An attempt left in submitting/submitted by a crashed process is NOT assumed to have sent
    nothing: it becomes settlement_unknown and is reconciled from the saved provider reference (chain readback, or a
    Stripe replay with the same idempotency key). Only a confirmed readback moves it forward."""
    import time as _t

    out = {"stale": 0, "reconciled": 0, "still_unknown": 0, "manual": 0}
    for p in store.payments():
        if p["state"] in {"submitting", "submitted"} and _t.time() - float(p.get("at") or 0) > stale_s:
            if _set(p["task_id"], ("submitting", "submitted"), "settlement_unknown", note="attempt interrupted (process restart); reconciling"):
                out["stale"] += 1
    for p in store.payments():
        if p["state"] == "settlement_unknown":
            st = await reconcile(p["task_id"], verify_fet=verify_fet, stripe_replay=stripe_replay)
            out["reconciled" if st == "provider_confirmed" else "manual" if st == "manual_reconciliation" else "still_unknown"] += 1
    return out
