"""Infrastructure agents: Treasurer, Verifier, Watchdog, Guardian, Genesis.

They are real agents with their own addresses, hired over the same work protocol as everyone else, so the
money, trust and recovery decisions show up as typed messages in the ledger.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import httpx
from uagents import Context, Protocol
from uagents_core.contrib.protocols.payment import (
    CancelPayment,
    CommitPayment,
    CompletePayment,
    Funds,
    RejectPayment,
    RequestPayment,
    payment_protocol_spec,
)

from .. import config, store
from ..base import AgentSpec, EvoAgent, WorkContext, WorkOutput, _future, _pending, _resolve
from ..contracts import Evidence, EvidenceCheck, PaymentState, SettlementDue, TaskStatus
from ..tools import chain, doc_tools, sandbox
from .common import EMAIL_RE, PHONE_RE

V = TaskStatus
C = EvidenceCheck
P = PaymentState
PAYMENT_TIMEOUT = 90


# =========================================================================== Treasurer


def budget_cap(job_id: str) -> float:
    return float(store.kv_get(f"budget:{job_id}", 0) or 0)


def _state(hold_id: str) -> dict:
    rec = store.payment_for_task(hold_id)
    return {"state": rec.state if rec else "unknown", "rail": rec.rail if rec else "", "tx": rec.tx_ref if rec else "",
            "verified": rec.verified_settlement if rec else False, "amount": rec.amount_fet if rec else 0,
            "explorer": chain.explorer_url(rec.tx_ref) if rec and rec.tx_ref else ""}


async def treasurer_work(wc: WorkContext) -> WorkOutput:
    i = wc.inputs
    op, job = i.get("op"), wc.job_id
    hold_id = i.get("hold_id", "")
    amount = float(i.get("amount") or 0)
    if amount < 0:
        return WorkOutput(status=V.BLOCKED.value, summary="Negative amounts are rejected.")

    if op == "reserve":
        cap = budget_cap(job)
        j = store.get_job(job) or {}
        user = j.get("user")
        ok, why = store.reserve_atomic(job, hold_id, i.get("payer_skill", ""), i.get("payee_skill", ""), amount, cap,
                                       user=user, monthly_cap=store.monthly_cap(user) if user else None)
        if not ok:
            wc.emit("BUDGET_BLOCKED", {"why": why, "payee": i.get("payee_skill")})
            return WorkOutput(status=V.BLOCKED.value, summary=f"Blocked: {why}")
        wc.emit("FUNDS_RESERVED", {"amount": amount, "payee": i.get("payee_skill"), "cap": cap})
        return WorkOutput(summary=f"Reserved {amount:g} FET", data={"reserved": amount, "cap": cap, "state": P.RESERVED.value})

    if op == "release":
        if store.transition_payment(hold_id, (P.RESERVED.value,), P.RELEASED.value, rail="none", note="outcome not verified, released"):
            wc.emit("FUNDS_RELEASED", {"hold": hold_id, "payee": i.get("payee_skill")})
        return WorkOutput(summary="Released (not paid)", data=_state(hold_id))

    if op != "settle":
        return WorkOutput(status=V.BLOCKED.value, summary=f"Unknown op {op}")
    record_economy(hold_id, i.get("economy") or "token")
    if not store.transition_payment(hold_id, (P.RESERVED.value,), "payment_pending"):
        st = _state(hold_id)  # duplicate or in flight: never pay twice
        wc.emit("DUPLICATE_PAYMENT_IGNORED", {"hold": hold_id, "state": st["state"]})
        return WorkOutput(summary=f"Already {st['state']}", data={**st, "duplicate": True})
    payee = store.agent(i.get("payee_skill", ""))
    if not payee:
        store.transition_payment(hold_id, ("payment_pending",), P.FAILED.value, note="payee not registered")
        return WorkOutput(status=V.BLOCKED.value, summary="Payee not registered", data=_state(hold_id))
    # AgentPaymentProtocol: we (buyer) ask the seller to invoice; the RequestPayment handler pays and commits
    fut = _future(f"pay:{hold_id}")
    store.log_message(job, "treasurer", payee["skill"], "SettlementDue", {"amount": amount})
    await wc.ctx.send(payee["address"], SettlementDue(hold_id=hold_id, job_id=job, amount_fet=amount, task_id=i.get("task_id", "")))
    try:
        outcome = await asyncio.wait_for(fut, PAYMENT_TIMEOUT)
    except asyncio.TimeoutError:
        _pending.pop(f"pay:{hold_id}", None)
        # only safe to fail if no attempt was made; anything in flight stays for reconciliation
        if store.transition_payment(hold_id, ("payment_pending",), P.FAILED.value, note="seller never invoiced"):
            wc.emit("PAYMENT_TIMEOUT", {"hold": hold_id, "payee": payee["skill"]})
        return WorkOutput(status=V.FAILED.value, summary="Payment protocol timed out", data=_state(hold_id))
    st = _state(hold_id)
    if st["state"] == "provider_confirmed" and outcome.get("protocol") != "completed":
        st["note"] = "funds confirmed; seller has not acknowledged yet"
    ev = [Evidence(kind="transaction", ref=st["tx"] or "none", simulated=st["rail"] == "ledger_sim",
                   detail={"rail": st["rail"], "to": payee["manifest"].get("wallet", ""), "amount": amount, "hold": hold_id})]
    wc.emit("PAYMENT_SETTLED" if st["state"].startswith("settled") else "PAYMENT_FAILED",
            {"amount": amount, "payee": payee["skill"], "state": st["state"], "rail": st["rail"], "tx": st["tx"],
             "verified": st["verified"], "explorer": st["explorer"], "protocol": outcome.get("protocol")})
    return WorkOutput(summary=f"{payee['skill']}: {st['state']} {amount:g} FET via {st['rail']}", data={**st, **outcome}, evidence=ev)


def record_economy(hold: str, economy: str) -> None:
    """Can only get stricter: once a hold is in the demo economy it stays there."""
    if store.kv_get(f"economy:{hold}") != "demo":
        store.kv_set(f"economy:{hold}", "demo" if economy == "demo" else "token")


def choose_rails(hold: str, balance_fet: float, amount: float) -> list[str]:
    """Rails the Treasurer will try, in order. A hold in the demo economy (simulation verified work) only ever gets a
    simulated credit, no matter how well funded the treasury is."""
    if store.kv_get(f"economy:{hold}") == "demo":
        return ["ledger_sim"]
    rails = [chain.pick_rail(balance_fet, amount)]
    if rails[0] == "fet_testnet":
        rails += ["stripe_test" if chain.pick_rail(-1, amount) == "stripe_test" else "ledger_sim"]
    if rails[-1] != "ledger_sim":
        rails.append("ledger_sim")
    return list(dict.fromkeys(rails))


class TreasurerAgent(EvoAgent):
    """The only BUYER in the AgentPaymentProtocol. Handles RequestPayment / CompletePayment / CancelPayment."""

    @staticmethod
    def _hold_for_tx(tx: str) -> str:
        for p in store.payments():
            if p.get("tx_ref") == tx and tx:
                return p["task_id"]
        return ""

    def _rail_fn(self, rail: str, rec, recipient: str):
        from .. import money, treasury
        from ..tools import stripe_rail

        async def fet(on_submitted):
            bal = await chain.balance_fet(str(self.wallet.address()))
            if 0 <= bal < float(rec.amount_fet) + 0.01:
                raise treasury.KnownNoTransfer(f"treasury balance {bal} FET")

            def _broadcast():
                return chain.ledger().send_tokens(recipient, money.to_atto(rec.amount_fet), config.FET_DENOM, self.wallet,
                                                  memo=f"EVORYN {rec.job_id} {rec.task_id}"[:200])

            try:
                tx = await asyncio.to_thread(_broadcast)
            except Exception as e:
                raise RuntimeError(f"broadcast outcome unknown: {e}") from e
            on_submitted(tx.tx_hash)
            await asyncio.to_thread(tx.wait_to_complete, 90)
            ok, note = await chain.verify_transfer(tx.tx_hash, recipient, rec.amount_fet, sender=str(self.wallet.address()),
                                                   memo_contains=rec.task_id)
            return {"tx": tx.tx_hash, "verified": ok, "note": note}

        async def stripe(on_submitted):
            r = await stripe_rail.pay(rec.task_id, rec.amount_fet, rec.payee, recipient, rec.job_id)
            on_submitted(r["tx"])
            ok, note = await stripe_rail.verify(r["tx"], rec.task_id, rec.amount_fet, rec.payee)
            return {"tx": r["tx"], "verified": ok, "note": f"Stripe TEST charge (no payout to the agent): {note}"}

        return {"fet_testnet": fet, "stripe_test": stripe}[rail]

    def _payment_protocol(self) -> Protocol:
        pay = Protocol(spec=payment_protocol_spec, role="buyer")

        @pay.on_message(RequestPayment)
        async def _request(ctx: Context, sender: str, msg: RequestPayment):
            from .. import money, treasury

            hold = msg.reference or ""
            rec = store.payment_for_task(hold)
            payee = store.agent(rec.payee) if rec else None
            funds = next((f for f in msg.accepted_funds if f.currency == "FET"), None)
            problems = []
            if not rec or rec.state != "payment_pending":
                problems.append("no pending settlement for this reference")
            if payee and msg.recipient != payee["manifest"].get("wallet"):
                problems.append("recipient wallet does not match the registered seller")
            if not funds or not rec or not money.eq(funds.amount, rec.amount_fet):
                problems.append("amount does not match the reserved price")
            if not payee or sender != payee["address"]:
                problems.append("invoice not sent by the hired agent")
            if problems:
                await ctx.send(sender, RejectPayment(reason="; ".join(problems)))
                if rec and rec.state == "payment_pending" and payee and sender == payee["address"]:
                    store.transition_payment(hold, ("payment_pending",), P.FAILED.value, note="; ".join(problems))
                store.emit(rec.job_id if rec else "", "treasurer", "INVOICE_REJECTED", {"hold": hold, "problems": problems})
                if payee and sender == payee["address"]:
                    _resolve(f"pay:{hold}", {"protocol": "rejected", "problems": problems})
                return
            bal = await chain.balance_fet(str(self.wallet.address()))
            rails = choose_rails(hold, bal, rec.amount_fet)
            result = {"state": "failed_no_transfer"}
            for rail in rails:
                if rail == "ledger_sim":
                    tx = chain.sim_tx(self.address, msg.recipient, rec.amount_fet, hold)
                    store.transition_payment(hold, ("payment_pending",), "provider_confirmed", rail="ledger_sim", tx_ref=tx, verified=False,
                                             note="SIMULATED: no funds moved")
                    result = {"state": "provider_confirmed", "tx": tx, "rail": rail}
                    break
                result = await treasury.execute(hold, rail, self._rail_fn(rail, rec, msg.recipient))
                result["rail"] = rail
                if result["state"] != "failed_no_transfer":
                    break  # confirmed, or UNCERTAIN: never try another rail while money may have moved
                store.transition_payment(hold, ("failed_no_transfer",), "payment_pending", note=f"{rail} sent nothing; next rail")
            if result["state"] != "provider_confirmed":
                store.emit(rec.job_id, "treasurer", "PAYMENT_UNCERTAIN" if result["state"] == "settlement_unknown" else "PAYMENT_FAILED",
                           {"hold": hold, "state": result["state"], "tx": result.get("tx", "")})
                _resolve(f"pay:{hold}", {"protocol": result["state"]})
                return
            tx = result["tx"]
            store.log_message(rec.job_id, "treasurer", rec.payee, "CommitPayment", {"tx": tx, "rail": result["rail"]})
            method = {"stripe_test": "stripe_test"}.get(result["rail"], "fet_direct")
            await ctx.send(sender, CommitPayment(funds=Funds(amount=funds.amount, currency="FET", payment_method=method),
                                                 recipient=msg.recipient, transaction_id=tx, reference=hold,
                                                 metadata={"rail": result["rail"], "job_id": rec.job_id}))

        @pay.on_message(CompletePayment)
        async def _complete(ctx: Context, sender: str, msg: CompletePayment):
            from .. import treasury

            hold = store.kv_get(f"txhold:{msg.transaction_id}", "") or self._hold_for_tx(msg.transaction_id)
            if not hold or not treasury.complete_allowed(hold, sender, msg.transaction_id):
                store.emit("", "treasurer", "COMPLETE_PAYMENT_IGNORED", {"sender": sender[:20], "tx": (msg.transaction_id or "")[:20]})
                return
            rec = store.payment_for_task(hold)
            final = treasury.final_state(rec.rail, rec.verified_settlement or rec.rail == "ledger_sim")
            if final.startswith("settled"):
                store.transition_payment(hold, ("provider_confirmed",), final, note=(rec.note + "; seller completed").strip("; "))
            _resolve(f"pay:{hold}", {"protocol": "completed", "seller_ack": True})

        @pay.on_message(CancelPayment)
        async def _cancel(ctx: Context, sender: str, msg: CancelPayment):
            hold = self._hold_for_tx(msg.transaction_id or "")
            rec = store.payment_for_task(hold) if hold else None
            payee = store.agent(rec.payee) if rec else None
            if hold and payee and payee["address"] == sender:  # money may have moved: dispute, don't mark failed
                store.transition_payment(hold, ("provider_confirmed",), "disputed", note=f"seller disputes: {msg.reason}")
                store.emit(rec.job_id, "treasurer", "PAYMENT_DISPUTED", {"hold": hold, "reason": msg.reason})
                _resolve(f"pay:{hold}", {"protocol": "disputed", "reason": msg.reason})

        return pay


TREASURER = AgentSpec(
    skill="treasurer", name="EVORYN Treasurer", tagline="Holds the job budget and pays agents only for verified outcomes.",
    description="Atomic budget reservations under the job cap and the user's monthly limit. Settles through the official "
                "AgentPaymentProtocol as the buyer: the seller invoices (RequestPayment), the Treasurer pays on the Fetch.ai "
                "testnet and commits the tx (CommitPayment), the seller verifies it on chain and completes. Simulated "
                "settlements are labeled and never counted as settled FET.",
    capabilities=["Atomic budget reservation", "AgentPaymentProtocol buyer", "On chain settlement (FET testnet)", "Idempotent payments"],
    tools=["cosmpy", "Fetch.ai Dorado testnet"], price_fet=0.0, work=treasurer_work, infra=True,
    real=["FET testnet transfers verified on chain (when the treasury wallet is funded)"], sandbox=["Simulated ledger fallback, labeled"])


# =========================================================================== Verifier

PROVIDER_KINDS = {"email_sent", "email_found", "sms_sent", "call_completed", "web_citation", "osm_place", "breach_api",
                  "transaction", "registration", "booking_confirmed"}
LOCAL_KINDS = {"document", "computation", "calendar_ics", "test_report"}


async def _fetch_page(url: str) -> tuple[str, str, str]:
    """(state, note, page text). Reachability alone never proves a claim; callers check the text."""
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 EVORYN-verifier"}) as c:
            r = await c.get(url)
        if r.status_code < 400:
            import html as _html

            raw = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", r.text[:600_000])
            raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section|article)>", ". ", raw)  # keep sentence boundaries
            text = _html.unescape(re.sub(r"<[^>]+>", " ", raw)).replace("\xa0", " ")
            return C.CONFIRMED.value, f"fetched (HTTP {r.status_code})", re.sub(r"\s+", " ", text)
        if r.status_code in {401, 403, 429}:
            return C.UNCONFIRMED.value, f"exists but blocked automated fetch (HTTP {r.status_code})", ""
        return C.FAILED.value, f"HTTP {r.status_code}", ""
    except Exception as e:
        return C.UNCONFIRMED.value, f"could not fetch ({type(e).__name__})", ""


async def _fetch_ok(url: str) -> tuple[str, str]:
    st, note, _ = await _fetch_page(url)
    return st, note


def _positions(text: str, term: str) -> list[int]:
    t = re.escape(term.lower())
    pat = rf"(?<![\d.]){t}(?![\d])" if re.fullmatch(r"[\d.]+", term) else rf"\b{t}\b"
    return [m.start() for m in re.finditer(pat, text)]


def supports(text: str, terms: list[str], window: int = 400) -> bool:
    """A source supports a claim only if ALL of the claim's terms occur together (within `window` characters).
    Numbers match as whole numbers (480 never matches 1480 or 4805)."""
    low = (text or "").lower()
    pos = [_positions(low, t) for t in terms]
    if any(not p for p in pos):
        return False
    for anchor in pos[0]:
        if all(any(abs(q - anchor) <= window for q in p) for p in pos[1:]):
            return True
    return False


def _same_instant(a, b) -> bool:
    from datetime import datetime

    try:
        pa = datetime.fromisoformat(str(a).replace("Z", "+00:00"))
        pb = datetime.fromisoformat(str(b).replace("Z", "+00:00"))
        return abs((pa - pb).total_seconds()) < 60
    except Exception:
        return False


def sms_state(status: str | None) -> str:
    """queued/sent only mean Twilio accepted it; only 'delivered' (or 'received') confirms delivery."""
    if status in {"delivered", "received", "read"}:
        return C.CONFIRMED.value
    if status in {"failed", "undelivered", "canceled"}:
        return C.FAILED.value
    return C.UNCONFIRMED.value


RECEIPT_KINDS = {"email_sent", "email_found", "sms_sent", "call_completed", "transaction", "booking_confirmed"}


async def _recompute(spec: dict | None) -> tuple[str, str]:
    """Re-derive a computation from its inputs. An agent saying 'I computed it' proves nothing."""
    from .. import money

    if not spec:
        return C.UNCONFIRMED.value, "nothing to recompute (computation recorded without inputs)"
    op = spec.get("op")
    try:
        if op == "sum":
            got = money.add(*spec.get("values", []))
            return ((C.CONFIRMED.value, f"recomputed sum = {got}") if money.eq(got, spec.get("result")) else
                    (C.FAILED.value, f"recomputed sum {got} != claimed {spec.get('result')}"))
        if op == "pct":
            q, t = float(spec["quoted"]), float(spec["typical"])
            got = round((q - t) / t * 100)
            return ((C.CONFIRMED.value, f"recomputed {got}%") if got == spec.get("result") else (C.FAILED.value, f"recomputed {got}% != {spec.get('result')}"))
        if op == "genesis_run":
            from ..genesis.sandbox_run import compare, run_code

            text = doc_tools.blob_get(spec.get("input", ""))
            folder = config.GENERATED_DIR / spec.get("skill", "")
            hv = folder / f"handler_v{spec.get('version')}.py"
            code_path = hv if hv.exists() else folder / "handler.py"
            if text is None or not code_path.exists():
                return C.UNCONFIRMED.value, "inputs or code version not available to rerun"
            r = (await asyncio.to_thread(run_code, code_path.read_text(), [{"text": text.decode(errors="replace")}]))[0]
            if not r.get("ok"):
                return C.FAILED.value, f"rerun crashed: {r.get('error')}"
            ok, diffs = compare({k: v for k, v in (spec.get("output") or {}).items()}, r["result"])
            return (C.CONFIRMED.value, "re-ran the generated code in the sandbox: same output") if ok else (C.FAILED.value, "rerun differs: " + "; ".join(diffs[:2]))
    except Exception as ex:
        return C.UNCONFIRMED.value, f"could not recompute: {ex}"
    return C.UNCONFIRMED.value, f"unknown recompute op {op!r}"


async def _rerun_tests(skill: str, d: dict) -> tuple[str, str]:
    """The Verifier runs the agent's test suite itself (trusted executor) instead of reading a 'passed' flag."""
    import json as _j

    folder = config.GENERATED_DIR / skill
    man = folder / "manifest.json"
    if not man.exists():
        return C.UNCONFIRMED.value, "no test suite available to re-run"
    m = _j.loads(man.read_text())
    arch = m.get("archetype", "transform")
    if arch in {"composite", "monitor"}:
        from ..genesis.forge import validate_monitor, validate_workflow

        probs = validate_workflow(m.get("workflow") or {}) if arch == "composite" else validate_monitor(m.get("monitor") or {})
        return (C.CONFIRMED.value, f"re-validated {arch} design") if not probs else (C.FAILED.value, "; ".join(probs[:2]))
    tests = folder / "tests.json"
    if not tests.exists() or not (folder / "handler.py").exists():
        return C.UNCONFIRMED.value, "suite or code missing"
    from ..genesis.forge import PASS_RATIO, score

    hidden = _j.loads(tests.read_text()).get("hidden", [])
    s = await asyncio.to_thread(score, (folder / "handler.py").read_text(), hidden)
    ok = s["ratio"] >= PASS_RATIO
    return (C.CONFIRMED.value if ok else C.FAILED.value), f"Verifier re-ran the hidden suite: {s['passed']}/{s['total']}"


async def _check_email_found(ref: str, job_id: str) -> tuple[str, str]:
    from .common import owner_ok

    if not ref:
        return C.FAILED.value, "no message id"
    if not config.capabilities().get("email_read") or not owner_ok(job_id):
        return C.UNCONFIRMED.value, "no authorized mailbox to read the message back from"
    from ..tools import email_tools

    m = await email_tools.find_message(ref)
    if not m:
        return C.FAILED.value, "no such message in the owner's mailbox"
    return C.CONFIRMED.value, f"message read back from the owner's mailbox ({str(m.get('subject', ''))[:60]})"


async def _check(e: dict, job_id: str = "") -> tuple[str, str]:
    state, note = await _check_one(e, job_id)
    if state == C.CONFIRMED.value and e.get("kind") in RECEIPT_KINDS and job_id:
        other = store.evidence_bind(f"{e.get('kind')}:{e.get('ref')}", job_id)
        if other:  # one provider receipt can't prove two different jobs
            return C.FAILED.value, f"receipt already used as proof for {other}"
    return state, note


async def _check_one(e: dict, job_id: str = "") -> tuple[str, str]:
    """Return (EvidenceCheck, note). Fail closed: anything we can't independently read back is UNCONFIRMED."""
    kind, ref, d = e.get("kind"), str(e.get("ref", "")), e.get("detail", {}) or {}
    caps = config.capabilities()
    if e.get("simulated") and kind != "transaction":
        if kind == "sandbox_action":
            act = d.get("action")
            found = {"file_claim": sandbox.insurer_status, "test_order": sandbox.order_status}.get(act)
            if found and found(ref) is None:
                return C.FAILED.value, "sandbox provider has no record"
        return C.SIMULATED.value, "sandbox provider state read back (simulated, not a real world claim)"
    try:
        if kind == "email_sent":
            if d.get("refused"):
                return C.FAILED.value, f"SMTP refused recipients {d['refused']}"
            if caps["email_read"]:
                from ..tools import email_tools

                for _ in range(3):
                    if await email_tools.find_sent(ref):
                        return C.CONFIRMED.value, "found in Sent folder by Message-ID"
                    await asyncio.sleep(3)
                return C.UNCONFIRMED.value, "accepted by SMTP but not visible in Sent folder yet"
            return C.UNCONFIRMED.value, "accepted by SMTP; no IMAP readback configured"
        if kind == "email_found":
            return await _check_email_found(ref, job_id)
        if kind == "sms_sent":
            from ..tools import twilio_tools

            m = await twilio_tools.get_message(ref)
            st = m.get("status")
            e.setdefault("detail", {})["observed"] = {"status": st, "to": m.get("to")}
            return sms_state(st), f"Twilio status: {st}"
        if kind == "booking_confirmed":
            from ..tools import calcom

            b = await calcom.get_booking(ref)
            if not b:
                return C.FAILED.value, "Cal.com has no such booking"
            ev_id = b.get("eventTypeId") or (b.get("eventType") or {}).get("id")
            emails = [str(a.get("email", "")).lower() for a in b.get("attendees") or []]
            e.setdefault("detail", {})["observed"] = {"status": b.get("status"), "start": b.get("start"), "uid": b.get("uid"),
                                                      "event_type": ev_id, "attendees": emails}
            from .. import intents

            configured = config.env("CALCOM_EVENT_TYPE_ID")
            problems = []
            # 1. against the user approved intent (the contract), not the agent's own account of what it did
            intent = intents.booking(job_id) if job_id else None
            if not intent:
                return C.UNCONFIRMED.value, "no approved booking intent for this job: nothing to compare the booking against"
            ok_i, why_i = intents.check_booking_readback(intent, b)
            if not ok_i:
                problems.append(why_i)
            # 2. the agent's claim must also agree with the provider (a mismatch means the agent misreported)
            if str(ev_id) != str(configured):
                problems.append(f"event type {ev_id} is not the configured provider event {configured}")
            if d.get("start") and not _same_instant(b.get("start"), d.get("start")):
                problems.append(f"start {b.get('start')} differs from what the agent reported ({d.get('start')})")
            if d.get("attendee") and str(d.get("attendee", "")).lower() not in emails:
                problems.append("agent reported a different attendee than Cal.com shows")
            if problems:
                return C.FAILED.value, "; ".join(problems)
            e["detail"]["intent_id"] = intent["intent_id"]
            if str(b.get("status", "")).lower() == "accepted":
                return C.CONFIRMED.value, f"Cal.com booking {b.get('uid')} accepted for {b.get('start')}, matching the approved intent"
            if str(b.get("status", "")).lower() in {"cancelled", "rejected"}:
                return C.FAILED.value, f"Cal.com booking {b.get('status')}"
            return C.UNCONFIRMED.value, f"Cal.com booking status {b.get('status')}"
        if kind == "call_completed":
            from ..tools import twilio_tools

            c = await twilio_tools.get_call(ref)
            return (C.CONFIRMED.value if c.get("status") == "completed" else C.FAILED.value), \
                f"Twilio call status: {c.get('status')}, {c.get('duration')}s"
        if kind == "web_citation":
            if not ref.startswith("http"):
                return C.FAILED.value, "not a URL"
            from .. import entail

            raw = d.get("claims") or ([d["claim_terms"]] if d.get("claim_terms") else [])
            claims = [c for c in raw if isinstance(c, dict) and c.get("text")]
            state, note, text = await _fetch_page(ref)  # a source that doesn't exist is a failure whatever is claimed
            if state != C.CONFIRMED.value:
                return state, note
            if not raw:
                return C.UNCONFIRMED.value, "no claim attached: a page that loads is not support for anything"
            if not claims:
                return C.UNCONFIRMED.value, "claim is a bare list of terms with no statement or subject: co-occurrence is not support"
            last = ""
            for c in claims:
                st, why, passage = await entail.supported(text, c)
                if st == C.CONFIRMED.value:
                    e.setdefault("detail", {}).update({"passage": passage[:500], "supported_claim": c["text"][:300], "method": entail.mode()})
                    return C.CONFIRMED.value, f"{why}: \"{passage[:140]}\""
                if st == C.FAILED.value:
                    return C.FAILED.value, why
                last = why
            return C.UNCONFIRMED.value, f"no source sentence states an attached claim ({last})"
        if kind == "osm_place":
            if "openstreetmap.org/" not in ref:
                return C.FAILED.value, "not an OpenStreetMap object"
            return await _fetch_ok(ref)
        if kind == "breach_api":
            from ..tools import web_tools

            email = d.get("email") or ref.rsplit("/", 1)[-1]
            if "@" not in email:
                return C.UNCONFIRMED.value, "cannot re-query (no email in evidence)"
            again = await web_tools.email_breaches(email)
            same = len(again.get("breaches", [])) == int(d.get("count", -1))
            return (C.CONFIRMED.value if same else C.FAILED.value), f"re-queried breach API: {len(again.get('breaches', []))} breaches"
        if kind == "transaction":
            if ref.startswith("pi_"):
                from ..tools import stripe_rail

                ok, note = await stripe_rail.verify(ref, d.get("hold", ""), float(d.get("amount", 0)))
                return (C.CONFIRMED.value if ok else C.FAILED.value), "TEST MODE " + note
            if ref.startswith("SIM-"):
                return C.SIMULATED.value, "simulated settlement is never counted as verified"
            tr = store.agent("treasurer") or {}
            ok, note = await chain.verify_transfer(ref, d.get("to", ""), d.get("amount", 0), sender=tr.get("manifest", {}).get("wallet"),
                                                   memo_contains=d.get("hold") or None)
            return (C.CONFIRMED.value if ok else C.FAILED.value), note
        if kind == "registration":
            a = store.agent(ref)
            if not a:
                return C.FAILED.value, "agent not in registry"
            if a.get("registered"):
                return C.CONFIRMED.value, "Agentverse API confirmed registration"
            return C.UNCONFIRMED.value, "running locally; Agentverse registration not confirmed"
        if kind == "document":
            import hashlib as _h

            # only job bound artifacts count: written through doc_tools for THIS job, full hash recorded at write time
            if "/" in ref or ref.endswith((".json", ".txt", ".pdf", ".ics", ".md")):
                p = Path(ref).resolve()
                want = str(d.get("sha256") or "")
                if len(want) != 64:
                    return C.UNCONFIRMED.value, "document has no full content hash: existence of a file proves nothing"
                rec = store.artifact_for(job_id, want) if job_id else None
                if not rec:
                    return C.FAILED.value, "not an artifact of this job (no write record for this job and hash)"
                if Path(rec["path"]).resolve() != p or not str(p).startswith(str(doc_tools.ARTIFACTS.resolve())):
                    return C.FAILED.value, "path is outside this job's artifact store"
                data = p.read_bytes() if p.exists() else b""
                if _h.sha256(data).hexdigest() != want:
                    return C.FAILED.value, "artifact content changed since it was recorded"
                missing = [m for m in d.get("must_contain") or [] if m.encode() not in data]
                if not data or missing:
                    return C.FAILED.value, f"artifact lacks the promised content {missing}" if missing else "artifact is empty"
                return C.CONFIRMED.value, f"job artifact by {rec['agent'] or '?'} re-hashed and matches"
            blob = doc_tools.blob_get(ref)
            if blob is None:
                return C.UNCONFIRMED.value, "content hash with no stored content to re-hash"
            sha = _h.sha256(blob).hexdigest()
            if not sha.startswith(ref):
                return C.FAILED.value, "stored content hash mismatch"
            if not (job_id and store.artifact_for(job_id, sha)):
                return C.UNCONFIRMED.value, "stored content exists but was not recorded for this job"
            return C.CONFIRMED.value, "job bound content re-hashed and matches"
        if kind == "calendar_ics":
            ok = Path(ref).exists() and "BEGIN:VCALENDAR" in Path(ref).read_text()
            return (C.CONFIRMED.value, "valid ICS file") if ok else (C.FAILED.value, "ICS missing or invalid")
        if kind == "computation":
            return await _recompute(d.get("recompute"))
        if kind == "test_report":
            return await _rerun_tests(ref, d)
    except Exception as ex:
        return C.UNCONFIRMED.value, f"check errored: {type(ex).__name__}: {str(ex)[:120]}"
    return C.FAILED.value, f"unknown evidence kind {kind}"


async def verifier_work(wc: WorkContext) -> WorkOutput:
    evidence = wc.inputs.get("evidence") or []
    status = wc.inputs.get("status")
    if status not in {V.DELIVERED.value, V.AWAITING_EXTERNAL.value}:
        return WorkOutput(summary="Nothing to verify (task did not deliver)",
                          data={"provider_confirmed": False, "any_failed": False, "evidence": evidence, "notes": []})
    checks = await asyncio.gather(*[_check(e, wc.job_id) for e in evidence])
    notes = []
    for e, (state, note) in zip(evidence, checks):
        e["check"], e["verified_note"], e["verified"] = state, note, state == C.CONFIRMED.value
        notes.append(f"{e.get('kind')}: {state} ({note})")
    states = [s for s, _ in checks]
    provider = [e for e in evidence if e.get("kind") in PROVIDER_KINDS and not e.get("simulated")]
    data = {
        "evidence": evidence, "notes": notes,
        "any_failed": C.FAILED.value in states,
        "provider_confirmed": bool(provider) and any(e["check"] == C.CONFIRMED.value for e in provider)
                              and not any(e["check"] == C.FAILED.value for e in provider),
        "simulated": C.SIMULATED.value in states,
        "counts": {s: states.count(s) for s in set(states)},
    }
    wc.emit("EVIDENCE_CHECKED", {"skill": wc.inputs.get("skill"), "counts": data["counts"], "notes": notes[:6]})
    return WorkOutput(summary=f"evidence {data['counts']}", data=data)


VERIFIER = AgentSpec(
    skill="verifier", name="EVORYN Verifier", tagline="Independent proof checker. Fails closed. Prose is never proof.",
    description="Re-checks every piece of evidence against its source: Sent folder readback, Twilio status, chain transaction, "
                "fetched sources, re-queried breach API, Agentverse confirmation. Each item ends confirmed, unconfirmed, failed "
                "or simulated; only confirmed counts as provider confirmation.",
    capabilities=["Provider readback checks", "Chain verification", "Fail closed evidence states"], tools=["IMAP", "Twilio REST", "cosmpy", "HTTP"],
    price_fet=0.0, work=verifier_work, infra=True, real=["All checks hit real providers"])


# =========================================================================== Watchdog

BACKUPS = {"locus": "scholar", "market": "scholar", "pricescout": "scholar", "voyager": "scholar"}


async def watchdog_work(wc: WorkContext) -> WorkOutput:
    failed, err = wc.inputs.get("failed_skill", ""), str(wc.inputs.get("error", "")).lower()
    retries = store.kv_get(f"retries:{wc.job_id}:{failed}", 0) or 0
    transient = any(w in err for w in ["timeout", "did not answer", "temporar", "connection", "503", "502", "429", "reset"])
    if retries >= 1:
        alt = BACKUPS.get(failed)
        if alt:
            wc.emit("FAILOVER", {"from": failed, "to": alt})
            return WorkOutput(summary=f"Failing over {failed} to {alt}", data={"action": "failover", "skill": alt})
        return WorkOutput(summary=f"{failed} failed twice, marking blocked", data={"action": "give_up"})
    store.kv_set(f"retries:{wc.job_id}:{failed}", retries + 1)
    if transient or failed in BACKUPS:
        return WorkOutput(summary=f"Retrying {failed}", data={"action": "retry", "skill": failed})
    alt = BACKUPS.get(failed)
    if alt:
        return WorkOutput(summary=f"Failing over {failed} to {alt}", data={"action": "failover", "skill": alt})
    return WorkOutput(summary=f"{failed} failed in a non transient way, not retrying", data={"action": "give_up"})


WATCHDOG = AgentSpec(
    skill="watchdog", name="EVORYN Watchdog", tagline="Keeps the crew alive: health checks, retries, failover.",
    description="Pings every agent on an interval, retries transient failures once, fails over to backup specialists and marks the rest as blocked instead of pretending.",
    capabilities=["Health checks", "Retry policy", "Failover"], tools=["EVORYN work protocol pings"], price_fet=0.0,
    work=watchdog_work, infra=True)


# =========================================================================== Guardian


def num_(v) -> float:
    from ..sanitize import num

    return num(v, 0.0)


async def guardian_work(wc: WorkContext) -> WorkOutput:
    c = wc.inputs.get("contract", {}) or {}
    known = {a["skill"] for a in store.agents()}
    issues, targets, total = [], set(), 0.0
    for st in [s for s in (c.get("plan") or []) if isinstance(s, dict)]:
        sk = st.get("skill") or ""
        cap = st.get("capability")
        if cap and not sk:
            bidders = [a for a in store.agents() if cap in (a["manifest"].get("capability_tags") or [])]
            if not bidders:
                issues.append(f"step {st.get('step_id')}: nobody bids on '{cap}', routed to Genesis")
                st["skill"], st["capability"] = f"genesis:{st.get('goal', cap)}", None
                total += 1.5
            else:
                total += max(num_(a["manifest"].get("price_fet")) for a in bidders)
        else:
            if sk not in known and not sk.startswith("genesis:"):
                issues.append(f"step {st.get('step_id')}: unknown skill '{sk}', routed to Genesis")
                st["skill"] = f"genesis:{st.get('goal', sk)}"
            a = store.agent(sk)
            total += num_((a or {}).get("manifest", {}).get("price_fet")) if a else 1.5
        inp = st.get("inputs") if isinstance(st.get("inputs"), dict) else {}
        blob = " ".join(str(v) for v in inp.values())
        for m in EMAIL_RE.findall(blob):
            targets.add(m.lower())
        for k, v in inp.items():  # phone numbers only where a phone number belongs, never dates, ZIPs or years
            if not isinstance(v, (str, int)):
                continue
            v = str(v)
            phoney = re.search(r"phone|tel|mobile|sms|call|number|recipient|contact|to$", str(k), re.I) or \
                re.fullmatch(r"\s*\+?[\d\s().-]{10,}\s*", v)
            if not phoney:
                continue
            for m in PHONE_RE.findall(v):
                d = re.sub(r"[^\d+]", "", m)
                if re.search(r"\d{4}-\d{2}-\d{2}", m) or not (10 <= len(d.lstrip("+")) <= 15):
                    continue
                targets.add(d)
    for doc_key in ("document", "text"):
        for st in c.get("plan", []):
            t = str((st.get("inputs") if isinstance(st.get("inputs"), dict) else {}).get(doc_key, ""))
            if t and doc_tools.screen_injection(t):
                issues.append(f"step {st.get('step_id')}: document contains instructions aimed at agents; treated as data only")
    # a destination is approvable only if the USER supplied it (message or form), and not only inside text
    # that looks like an injected instruction. Anything the planner or a document invented is dropped.
    user_text = (str(wc.inputs.get("user_text", "")) + " " + " ".join(str(v) for v in (wc.inputs.get("details") or {}).values())
                 + " " + " ".join(wc.inputs.get("standing", []) or [])).lower()
    flagged = " ".join(doc_tools.screen_injection(user_text)).lower()
    user_digits = re.sub(r"\D", "", user_text)
    clean = set()
    for t in targets:
        from_user = t in user_text if "@" in t else (len(re.sub(r"\D", "", t)) >= 7 and re.sub(r"\D", "", t)[-10:] in user_digits)
        if not from_user:
            issues.append(f"destination {t} was not provided by you; removed from approvals")
        elif t in flagged:
            issues.append(f"destination {t} only appears inside instructions embedded in a document; removed")
        else:
            clean.add(t)
    targets = clean
    # operator configured providers (not invented by the planner or a document) are approvable destinations
    if any((st.get("skill") or "") == "booker" or st.get("capability") in {"booking", "scheduling"} for st in c.get("plan", [])):
        ev = config.env("CALCOM_EVENT_TYPE_ID")
        if ev:
            targets.add(f"booking:{ev}")
    from ..sanitize import num

    budget = num(c.get("budget_fet"), 3.0)
    if total > budget:
        issues.append(f"estimated crew cost {total:.2f} FET is above budget {budget:g} FET; raising budget suggestion")
    wc.emit("CONTRACT_REVIEWED", {"issues": issues, "targets": sorted(targets), "estimated_cost": round(total, 2)})
    return WorkOutput(summary=f"{len(issues)} issue(s); {len(targets)} external destination(s) need approval",
                      data={"issues": issues, "targets": sorted(targets), "estimated_cost": round(total, 2), "plan": c.get("plan", [])})


GUARDIAN = AgentSpec(
    skill="guardian", name="EVORYN Guardian", tagline="Policy gate: every outside action needs your yes.",
    description="Reviews each outcome contract before anything runs: unknown skills, budget versus estimate, every external destination that needs approval, and prompt injection in documents.",
    capabilities=["Contract review", "Approval target extraction", "Injection screening"], tools=["Deterministic policy rules"],
    price_fet=0.0, work=guardian_work, infra=True)


# =========================================================================== Genesis


async def genesis_work(wc: WorkContext) -> WorkOutput:
    from ..genesis.forge import forge_agent

    return await forge_agent(wc)


GENESIS = AgentSpec(
    skill="genesis", name="EVORYN Genesis", tagline="Builds, tests and launches a new specialist agent when none exists.",
    description="Designs a narrow new agent from a capability gap, generates it inside a locked template, rejects unsafe code statically, runs hidden adversarial tests in a sandbox, then launches it with its own identity and registers it on Agentverse.",
    capabilities=["Capability gap to new agent", "Static safety checks", "Hidden test suites", "Launch and register new agents"],
    tools=["LLM builder + independent examiner", "Python sandbox subprocess", "Agentverse registration"], price_fet=1.5,
    work=genesis_work, infra=True, real=["New agent with its own address (Agentverse registration when publishing is enabled)"],
    criteria=[{"type": "evidence", "kind": "test_report", "states": ["confirmed"], "min": 1, "description": "hidden tests / validation passed"}])


INFRA: list[AgentSpec] = [TREASURER, VERIFIER, WATCHDOG, GUARDIAN, GENESIS]


def make_agent(spec: AgentSpec) -> EvoAgent:
    """Treasurer gets the buyer side of the payment protocol; everyone else is a seller."""
    return TreasurerAgent(spec) if spec.skill == "treasurer" else EvoAgent(spec)
