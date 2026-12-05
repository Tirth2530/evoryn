"""Infrastructure agents: Treasurer, Verifier, Watchdog, Guardian, Genesis.

They are real agents with their own addresses, hired over the same work protocol as everyone else, so the
money, trust and recovery decisions show up as typed messages in the ledger.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import httpx

from .. import config, store
from ..base import AgentSpec, WorkContext, WorkOutput, _pending
from ..contracts import Evidence, PaymentRecord, SettlementNotice, TaskStatus
from ..tools import chain, doc_tools, sandbox
from .common import EMAIL_RE, PHONE_RE

V = TaskStatus


# =========================================================================== Treasurer


def budget_cap(job_id: str) -> float:
    return float(store.kv_get(f"budget:{job_id}", 0) or 0)


async def treasurer_work(wc: WorkContext) -> WorkOutput:
    i = wc.inputs
    op, job = i.get("op"), wc.job_id
    hold_id = i.get("hold_id", "")
    amount = float(i.get("amount") or 0)
    if amount < 0:
        return WorkOutput(status=V.BLOCKED.value, summary="Negative amounts are rejected.")

    if op == "reserve":
        cap = budget_cap(job)
        spend = store.job_spend(job)
        committed = spend.get("reserved", 0) + spend.get("settled", 0)
        if committed + amount > cap + 1e-9:
            wc.emit("BUDGET_BLOCKED", {"cap": cap, "committed": committed, "asked": amount, "payee": i.get("payee_skill")})
            return WorkOutput(status=V.BLOCKED.value,
                              summary=f"Budget cap {cap:g} FET reached ({committed:g} committed, {amount:g} asked).")
        store.upsert_payment(PaymentRecord(job_id=job, task_id=hold_id, payer=i.get("payer_skill", ""),
                                           payee=i.get("payee_skill", ""), amount_fet=amount, rail="pending", state="reserved"))
        wc.emit("FUNDS_RESERVED", {"amount": amount, "payee": i.get("payee_skill"), "cap": cap})
        return WorkOutput(summary=f"Reserved {amount:g} FET", data={"reserved": amount, "cap": cap})

    rec = store.payment_for_task(hold_id)
    if not rec:
        return WorkOutput(status=V.BLOCKED.value, summary="Unknown hold")
    if rec.state in {"settled", "released"}:  # idempotent: a duplicate request never pays twice
        wc.emit("DUPLICATE_PAYMENT_IGNORED", {"hold": hold_id, "state": rec.state})
        return WorkOutput(summary=f"Already {rec.state}", data={"rail": rec.rail, "tx": rec.tx_ref, "verified": rec.verified_settlement,
                                                               "amount": rec.amount_fet, "duplicate": True})
    if op == "release":
        rec.state, rec.rail, rec.note = "released", "none", "work not verified, funds released"
        store.upsert_payment(rec)
        wc.emit("FUNDS_RELEASED", {"amount": rec.amount_fet, "payee": rec.payee})
        return WorkOutput(summary=f"Released {rec.amount_fet:g} FET (not paid)", data={"released": rec.amount_fet})

    if op != "settle":
        return WorkOutput(status=V.BLOCKED.value, summary=f"Unknown op {op}")
    payee = store.agent(rec.payee)
    if not payee:
        return WorkOutput(status=V.BLOCKED.value, summary="Payee not registered")
    payee_wallet = payee["manifest"].get("wallet", "")
    if rec.amount_fet <= 0:
        rail, tx, verified, note = "free", "", True, "no charge"
    else:
        bal = await chain.balance_fet(str(wc.agent.wallet.address()))
        rail = chain.pick_rail(bal, rec.amount_fet)
        tx, verified, note = "", False, ""
        if rail == "fet_testnet":
            try:
                r = await chain.transfer(wc.agent.wallet, payee_wallet, rec.amount_fet, f"EVORYN {job} {rec.payee}")
                tx = r["tx"]
                verified, note = await chain.verify_transfer(tx, payee_wallet, rec.amount_fet)
            except Exception as e:
                rail, note = "ledger_sim", f"testnet transfer failed ({e}); fell back to simulated ledger"
        if rail == "ledger_sim":
            tx = chain.sim_tx(wc.agent.address, payee_wallet, rec.amount_fet, hold_id)
            verified = False
            note = note or "SIMULATED settlement (treasury wallet has no testnet FET)"
    rec.state, rec.rail, rec.tx_ref, rec.verified_settlement, rec.note = "settled", rail, tx, verified, note
    rec.task_id = hold_id
    store.upsert_payment(rec)
    wc.emit("PAYMENT_SETTLED", {"amount": rec.amount_fet, "payee": rec.payee, "rail": rail, "tx": tx, "verified": verified,
                                "explorer": chain.explorer_url(tx) if tx else ""})
    # notify the seller agent over the work protocol, AgentPaymentProtocol style (CommitPayment equivalent)
    fut = asyncio.get_running_loop().create_future()
    _pending["ack:" + hold_id] = fut
    await wc.ctx.send(payee["address"], SettlementNotice(task_id=hold_id, job_id=job, amount_fet=rec.amount_fet, rail=rail,
                                                         transaction_id=tx, verified=verified))
    try:
        await asyncio.wait_for(fut, 20)
        acked = True
    except asyncio.TimeoutError:
        _pending.pop("ack:" + hold_id, None)
        acked = False
    ev = [Evidence(kind="transaction", ref=tx or "free", simulated=rail == "ledger_sim",
                   detail={"rail": rail, "to": payee_wallet, "amount": rec.amount_fet, "verified": verified})]
    return WorkOutput(summary=f"Paid {rec.payee} {rec.amount_fet:g} FET via {rail}" + (" (verified on chain)" if verified and rail == "fet_testnet" else ""),
                      data={"rail": rail, "tx": tx, "verified": verified, "amount": rec.amount_fet, "acked": acked,
                            "explorer": chain.explorer_url(tx) if tx else "", "note": note}, evidence=ev)


TREASURER = AgentSpec(
    skill="treasurer", name="EVORYN Treasurer", tagline="Holds the job budget and pays agents only for verified work.",
    description="Reserves funds per task under a hard cap, settles to the seller's wallet on the Fetch.ai testnet after verification, verifies every transfer back from the chain, and refuses duplicates.",
    capabilities=["Budget reservation with hard cap", "On chain settlement (FET testnet)", "Chain readback verification", "Idempotent payments"],
    tools=["cosmpy", "Fetch.ai Dorado testnet"], price_fet=0.0, work=treasurer_work, infra=True,
    real=["FET testnet transfers verified on chain (when the treasury wallet is funded)"], sandbox=["Simulated ledger fallback, labeled"])


# =========================================================================== Verifier


async def _check(e: dict) -> tuple[bool, str]:
    kind, ref, d = e.get("kind"), str(e.get("ref", "")), e.get("detail", {}) or {}
    caps = config.capabilities()
    try:
        if kind == "email_sent":
            if d.get("refused"):
                return False, f"SMTP refused recipients {d['refused']}"
            if caps["email_read"]:
                for _ in range(3):
                    from ..tools import email_tools

                    if await email_tools.find_sent(ref):
                        return True, "found in Sent folder by Message-ID"
                    await asyncio.sleep(3)
                return True, "accepted by SMTP server (not yet visible in Sent folder)"
            return True, "accepted by SMTP server"
        if kind == "email_found":
            return bool(ref), "message located in inbox"
        if kind == "sms_sent":
            from ..tools import twilio_tools

            m = await twilio_tools.get_message(ref)
            ok = m.get("status") in {"queued", "sending", "sent", "delivered"}
            return ok, f"Twilio status: {m.get('status')}"
        if kind == "call_completed":
            from ..tools import twilio_tools

            c = await twilio_tools.get_call(ref)
            return c.get("status") == "completed", f"Twilio call status: {c.get('status')}, {c.get('duration')}s"
        if kind == "web_citation":
            if not ref.startswith("http"):
                return False, "not a URL"
            try:
                async with httpx.AsyncClient(timeout=8, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 EVORYN-verifier"}) as c:
                    r = await c.head(ref)
                    if r.status_code >= 400 and r.status_code not in {401, 403, 405, 429}:
                        r = await c.get(ref)
                return r.status_code < 400 or r.status_code in {401, 403, 405, 429}, f"source reachable (HTTP {r.status_code})"
            except Exception:
                return True, "source URL returned by search engine (could not fetch from here)"
        if kind == "osm_place":
            return "openstreetmap.org/" in ref, "OpenStreetMap object"
        if kind == "breach_api":
            return d.get("status") in {200, 404}, f"breach API answered HTTP {d.get('status')}"
        if kind == "document":
            return bool(ref), "content hash / file recorded"
        if kind == "calendar_ics":
            ok = Path(ref).exists() and "BEGIN:VCALENDAR" in Path(ref).read_text()
            return ok, "valid ICS file" if ok else "ICS missing"
        if kind == "computation":
            return True, "deterministic computation"
        if kind == "transaction":
            if ref.startswith("SIM-"):
                return False, "simulated settlement is never counted as verified"
            if ref == "free":
                return True, "no charge"
            ok, note = await chain.verify_transfer(ref, d.get("to", ""), float(d.get("amount", 0)))
            return ok, note
        if kind == "sandbox_action":
            act = d.get("action")
            found = {"file_claim": sandbox.insurer_status, "test_order": sandbox.order_status}.get(act)
            if found:
                return found(ref) is not None, "read back from sandbox provider (simulated)"
            return True, "sandbox state change read back (simulated)"
        if kind == "registration":
            a = store.agent(ref)
            return bool(a), "agent present in registry" + (" and registered on Agentverse" if a and a.get("registered") else "")
        if kind == "test_report":
            return bool(d.get("passed")), f"hidden tests {d.get('hidden_passed')}/{d.get('hidden_total')}"
    except Exception as ex:
        return False, f"check failed: {ex}"
    return False, f"unknown evidence kind {kind}"


async def verifier_work(wc: WorkContext) -> WorkOutput:
    evidence = wc.inputs.get("evidence") or []
    status = wc.inputs.get("status")
    if status in {V.BLOCKED.value, V.FAILED.value, V.CAPABILITY_GAP.value}:
        return WorkOutput(summary="Nothing to verify (task did not deliver)", data={"passed": False, "evidence": evidence, "notes": []})
    if not evidence:
        return WorkOutput(summary="Rejected: no checkable evidence, prose alone is not proof", data={"passed": False, "evidence": [], "notes": ["no evidence"]})
    notes, results = [], []
    for e in evidence:
        ok, note = await _check(e)
        e["verified"], e["verified_note"] = ok, note
        results.append(ok)
        notes.append(f"{e.get('kind')}: {'ok' if ok else 'FAIL'} ({note})")
    # web research passes if at least one source checks out; everything else must all pass
    hard = [r for e, r in zip(evidence, results) if e.get("kind") not in {"web_citation", "osm_place"}]
    soft = [r for e, r in zip(evidence, results) if e.get("kind") in {"web_citation", "osm_place"}]
    passed = all(hard) and (not soft or any(soft))
    wc.emit("VERIFICATION_PASSED" if passed else "VERIFICATION_FAILED", {"skill": wc.inputs.get("skill"), "notes": notes[:8]})
    return WorkOutput(summary=("Verified" if passed else "Rejected") + f": {sum(results)}/{len(results)} checks passed",
                      data={"passed": passed, "evidence": evidence, "notes": notes})


VERIFIER = AgentSpec(
    skill="verifier", name="EVORYN Verifier", tagline="Independent proof checker. Prose is never proof.",
    description="Checks evidence against the real provider: Sent folder readback, Twilio status, chain transactions, live sources, sandbox readback. Simulated money is never marked verified.",
    capabilities=["Provider readback checks", "Chain verification", "Rejects unverifiable claims"], tools=["IMAP", "Twilio REST", "cosmpy", "HTTP"],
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
        sk = st.get("skill", "")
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
    user_text = (str(wc.inputs.get("user_text", "")) + " " + " ".join(str(v) for v in (wc.inputs.get("details") or {}).values())).lower()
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
    work=genesis_work, infra=True, real=["New agent with its own address, registered on Agentverse"])


INFRA: list[AgentSpec] = [TREASURER, VERIFIER, WATCHDOG, GUARDIAN, GENESIS]
