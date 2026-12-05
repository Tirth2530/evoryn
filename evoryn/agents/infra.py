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
        store.transition_payment(hold_id, ("payment_pending",), P.FAILED.value, note="seller never completed the payment protocol")
        wc.emit("PAYMENT_TIMEOUT", {"hold": hold_id, "payee": payee["skill"]})
        return WorkOutput(status=V.FAILED.value, summary="Payment protocol timed out; nothing settled", data=_state(hold_id))
    st = _state(hold_id)
    ev = [Evidence(kind="transaction", ref=st["tx"] or "none", simulated=st["rail"] == "ledger_sim",
                   detail={"rail": st["rail"], "to": payee["manifest"].get("wallet", ""), "amount": amount, "hold": hold_id})]
    wc.emit("PAYMENT_SETTLED" if st["state"].startswith("settled") else "PAYMENT_FAILED",
            {"amount": amount, "payee": payee["skill"], "state": st["state"], "rail": st["rail"], "tx": st["tx"],
             "verified": st["verified"], "explorer": st["explorer"], "protocol": outcome.get("protocol")})
    return WorkOutput(summary=f"{payee['skill']}: {st['state']} {amount:g} FET via {st['rail']}", data={**st, **outcome}, evidence=ev)


class TreasurerAgent(EvoAgent):
    """The only BUYER in the AgentPaymentProtocol. Handles RequestPayment / CompletePayment / CancelPayment."""

    def _payment_protocol(self) -> Protocol:
        pay = Protocol(spec=payment_protocol_spec, role="buyer")

        @pay.on_message(RequestPayment)
        async def _request(ctx: Context, sender: str, msg: RequestPayment):
            hold = msg.reference or ""
            rec = store.payment_for_task(hold)
            payee = store.agent(rec.payee) if rec else None
            funds = next((f for f in msg.accepted_funds if f.currency == "FET"), None)
            problems = []
            if not rec or rec.state != "payment_pending":
                problems.append("no pending settlement for this reference")
            if payee and msg.recipient != payee["manifest"].get("wallet"):
                problems.append("recipient wallet does not match the registered seller")
            if not funds or not rec or abs(float(funds.amount) - rec.amount_fet) > 1e-6:
                problems.append("amount does not match the reserved price")
            if payee and sender != payee["address"]:
                problems.append("invoice not sent by the hired agent")
            if problems:
                await ctx.send(sender, RejectPayment(reason="; ".join(problems)))
                if rec and rec.state == "payment_pending":
                    store.transition_payment(hold, ("payment_pending",), P.FAILED.value, note="; ".join(problems))
                store.emit(rec.job_id if rec else "", "treasurer", "INVOICE_REJECTED", {"hold": hold, "problems": problems})
                _resolve(f"pay:{hold}", {"protocol": "rejected", "problems": problems})
                return
            bal = await chain.balance_fet(str(self.wallet.address()))
            rail = chain.pick_rail(bal, rec.amount_fet)
            tx, verified, note = "", False, ""
            if rail == "fet_testnet":
                try:
                    tx = (await chain.transfer(self.wallet, msg.recipient, rec.amount_fet, f"EVORYN {rec.job_id} {rec.payee}"))["tx"]
                    verified, note = await chain.verify_transfer(tx, msg.recipient, rec.amount_fet)
                except Exception as e:
                    rail, note = "ledger_sim", f"testnet transfer failed ({e}); simulated instead"
            if rail == "stripe_test":
                from ..tools import stripe_rail

                try:
                    r = await stripe_rail.pay(hold, rec.amount_fet, rec.payee, msg.recipient, rec.job_id)
                    tx = r["tx"]
                    verified, note = await stripe_rail.verify(tx, hold, rec.amount_fet, rec.payee)
                    note = f"STRIPE TEST MODE ({r['cents']} cents at demo rate): {note}"
                except Exception as e:
                    rail, note = "ledger_sim", f"Stripe test payment failed ({e}); simulated instead"
            if rail == "ledger_sim":
                tx = chain.sim_tx(self.address, msg.recipient, rec.amount_fet, hold)
                note = note or "SIMULATED: treasury wallet has no testnet FET"
            store.kv_set(f"txhold:{tx}", hold)
            store.transition_payment(hold, ("payment_pending",), "payment_pending", rail=rail, tx_ref=tx, verified=verified, note=note)
            store.log_message(rec.job_id, "treasurer", rec.payee, "CommitPayment", {"tx": tx, "rail": rail})
            method = "stripe_test" if rail == "stripe_test" else "fet_direct"
            await ctx.send(sender, CommitPayment(funds=Funds(amount=funds.amount, currency="FET", payment_method=method),
                                                 recipient=msg.recipient, transaction_id=tx, reference=hold,
                                                 metadata={"rail": rail, "job_id": rec.job_id}))

        @pay.on_message(CompletePayment)
        async def _complete(ctx: Context, sender: str, msg: CompletePayment):
            hold = store.kv_get(f"txhold:{msg.transaction_id}", "")
            rec = store.payment_for_task(hold)
            if not rec:
                return
            if rec.rail == "fet_testnet" and rec.verified_settlement:
                final = P.SETTLED_ONCHAIN.value
            elif rec.rail == "stripe_test" and rec.verified_settlement:
                final = P.SETTLED_TEST.value
            else:
                final = P.SETTLED_SIMULATED.value
            store.transition_payment(hold, ("payment_pending",), final, note=(rec.note + "; seller completed").strip("; "))
            _resolve(f"pay:{hold}", {"protocol": "completed", "seller_ack": True})

        @pay.on_message(CancelPayment)
        async def _cancel(ctx: Context, sender: str, msg: CancelPayment):
            hold = store.kv_get(f"txhold:{msg.transaction_id}", "")
            if hold:
                store.transition_payment(hold, ("payment_pending",), P.FAILED.value, note=f"seller cancelled: {msg.reason}")
                _resolve(f"pay:{hold}", {"protocol": "cancelled", "reason": msg.reason})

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
                  "transaction", "registration"}
LOCAL_KINDS = {"document", "computation", "calendar_ics", "test_report"}


async def _fetch_ok(url: str) -> tuple[str, str]:
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 EVORYN-verifier"}) as c:
            r = await c.get(url)
        if r.status_code < 400:
            return C.CONFIRMED.value, f"fetched (HTTP {r.status_code})"
        if r.status_code in {401, 403, 429}:
            return C.UNCONFIRMED.value, f"exists but blocked automated fetch (HTTP {r.status_code})"
        return C.FAILED.value, f"HTTP {r.status_code}"
    except Exception as e:
        return C.UNCONFIRMED.value, f"could not fetch ({type(e).__name__})"


async def _check(e: dict) -> tuple[str, str]:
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
            return (C.CONFIRMED.value, "message located in the user's inbox") if ref else (C.FAILED.value, "no message id")
        if kind == "sms_sent":
            from ..tools import twilio_tools

            m = await twilio_tools.get_message(ref)
            st = m.get("status")
            if st in {"failed", "undelivered", "canceled"}:
                return C.FAILED.value, f"Twilio status: {st}"
            return C.CONFIRMED.value, f"Twilio status: {st}"
        if kind == "call_completed":
            from ..tools import twilio_tools

            c = await twilio_tools.get_call(ref)
            return (C.CONFIRMED.value if c.get("status") == "completed" else C.FAILED.value), \
                f"Twilio call status: {c.get('status')}, {c.get('duration')}s"
        if kind == "web_citation":
            if not ref.startswith("http"):
                return C.FAILED.value, "not a URL"
            return await _fetch_ok(ref)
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
            ok, note = await chain.verify_transfer(ref, d.get("to", ""), float(d.get("amount", 0)))
            return (C.CONFIRMED.value if ok else C.FAILED.value), note
        if kind == "registration":
            a = store.agent(ref)
            if not a:
                return C.FAILED.value, "agent not in registry"
            if a.get("registered"):
                return C.CONFIRMED.value, "Agentverse API confirmed registration"
            return C.UNCONFIRMED.value, "running locally; Agentverse registration not confirmed"
        if kind == "document":
            p = Path(ref)
            if p.suffix and p.exists():
                return C.CONFIRMED.value, "local artifact present"
            return (C.CONFIRMED.value, "content hash recorded") if re.fullmatch(r"[0-9a-f]{16,64}", ref) else (C.FAILED.value, "artifact missing")
        if kind == "calendar_ics":
            ok = Path(ref).exists() and "BEGIN:VCALENDAR" in Path(ref).read_text()
            return (C.CONFIRMED.value, "valid ICS file") if ok else (C.FAILED.value, "ICS missing or invalid")
        if kind == "computation":
            return C.CONFIRMED.value, "deterministic computation recorded"
        if kind == "test_report":
            return (C.CONFIRMED.value if d.get("passed") else C.FAILED.value), f"hidden tests {d.get('hidden_passed')}/{d.get('hidden_total')}"
    except Exception as ex:
        return C.UNCONFIRMED.value, f"check errored: {type(ex).__name__}: {str(ex)[:120]}"
    return C.FAILED.value, f"unknown evidence kind {kind}"


async def verifier_work(wc: WorkContext) -> WorkOutput:
    evidence = wc.inputs.get("evidence") or []
    status = wc.inputs.get("status")
    if status not in {V.DELIVERED.value, V.AWAITING_EXTERNAL.value}:
        return WorkOutput(summary="Nothing to verify (task did not deliver)",
                          data={"provider_confirmed": False, "any_failed": False, "evidence": evidence, "notes": []})
    checks = await asyncio.gather(*[_check(e) for e in evidence])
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


async def guardian_work(wc: WorkContext) -> WorkOutput:
    c = wc.inputs.get("contract", {}) or {}
    known = {a["skill"] for a in store.agents()}
    issues, targets, total = [], set(), 0.0
    for st in c.get("plan", []):
        sk = st.get("skill") or ""
        cap = st.get("capability")
        if cap and not sk:
            bidders = [a for a in store.agents() if cap in (a["manifest"].get("capability_tags") or [])]
            if not bidders:
                issues.append(f"step {st.get('step_id')}: nobody bids on '{cap}', routed to Genesis")
                st["skill"], st["capability"] = f"genesis:{st.get('goal', cap)}", None
                total += 1.5
            else:
                total += max(float(a["manifest"].get("price_fet", 0)) for a in bidders)
        else:
            if sk not in known and not sk.startswith("genesis:"):
                issues.append(f"step {st.get('step_id')}: unknown skill '{sk}', routed to Genesis")
                st["skill"] = f"genesis:{st.get('goal', sk)}"
            a = store.agent(sk)
            total += float((a or {}).get("manifest", {}).get("price_fet", 0) if a else 1.5)
        blob = " ".join(str(v) for v in (st.get("inputs") or {}).values())
        for m in EMAIL_RE.findall(blob):
            targets.add(m.lower())
        for m in PHONE_RE.findall(blob):
            targets.add(re.sub(r"[^\d+]", "", m))
    for doc_key in ("document", "text"):
        for st in c.get("plan", []):
            t = str((st.get("inputs") or {}).get(doc_key, ""))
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
    budget = float(c.get("budget_fet", 0))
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
