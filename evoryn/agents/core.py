"""EVORYN: the one agent the user talks to in ASI:One.

Goal -> outcome contract (LLM proposes, Guardian checks) -> consent card (+ optional AgentPaymentProtocol fee)
-> dependency graph execution through paid, verified hires -> Genesis when no agent can do a step
-> honest outcome receipt with proof and the money trail.
"""
from __future__ import annotations

import asyncio
import json
import re
import traceback
from datetime import datetime, timezone
from uuid import uuid4

from uagents import Context, Protocol
from uagents_core.contrib.protocols.chat import ChatMessage, MetadataContent
from uagents_core.contrib.protocols.chat.cards import extract_card_response
from uagents_core.contrib.protocols.payment import (
    CommitPayment,
    CompletePayment,
    Funds,
    RejectPayment,
    RequestPayment,
    payment_protocol_spec,
)

from .. import cards, config, llm, store
from ..base import AgentSpec, EvoAgent, WorkContext, WorkOutput, text_msg
from ..contracts import JobStatus, OutcomeContract, TaskStatus, dumps, loads, new_id
from ..tools import chain

V = TaskStatus
INFRA_SKILLS = {"treasurer", "verifier", "watchdog", "guardian", "genesis", "evoryn"}

PLANNER_SYSTEM = """You are EVORYN, a personal AI people hire to get real outcomes, not answers.
You turn the user's message into an OUTCOME CONTRACT executed by specialist agents you hire and pay.

Rules:
- Use ONLY skills from the catalog. If no listed skill can do a step, use skill "genesis:<capability in a few words>".
- Never invent phone numbers, emails, prices, policy numbers or confirmation codes. If an action needs one the user did
  not give, add it to missing_info (name, label, kind: text|email|number) and reference it in inputs as "{{name}}".
- If the user pasted a document (policy, bill, lease, itinerary, quote), pass it as inputs.text = "{{USER_DOC}}".
- Every step that contacts the outside world (email, sms, call, sending a letter) must state external_action with the
  exact destination, and must also be listed in approvals_required.
- Steps run in parallel unless depends_on says otherwise. 2 to 8 steps. Prefer the specialist whose job matches exactly.
- success_criteria must be checkable (e.g. "email delivered to X with provider message id", "3 shops with phone numbers").
- exclusions: what you will NOT promise (approvals by insurers, refunds, outcomes controlled by others).
- budget_fet: sum of step prices times 1.5, rounded up to a whole number, minimum 3.
- If the message is small talk or a question about you, return {"type":"chat","reply":"..."} instead.

Return JSON: {"type":"task","outcome":str,"success_criteria":[{"description":str,"evidence_kinds":[str]}],
"scope":[str],"exclusions":[str],"budget_fet":number,"missing_info":[{"name":str,"label":str,"kind":str}],
"approvals_required":[str],"plan":[{"step_id":"s1","skill":str,"goal":str,"inputs":{},"depends_on":[],"external_action":str|null}]}"""


def catalog() -> list[dict]:
    out = []
    for a in store.agents():
        m = a["manifest"]
        if a["skill"] in INFRA_SKILLS or m.get("infra"):
            continue
        out.append({"skill": a["skill"], "name": a["name"], "job": m.get("tagline"), "can": m.get("capabilities"),
                    "price_fet": m.get("price_fet"), "real": m.get("real"), "sandbox": m.get("sandbox"),
                    "generated": bool(a["generated"])})
    return out


def _sub(v, values: dict):
    if isinstance(v, str):
        def rep(m):
            return str(values.get(m.group(1), m.group(0)))
        return re.sub(r"\{\{(\w+)\}\}", rep, v)
    if isinstance(v, dict):
        return {k: _sub(x, values) for k, x in v.items()}
    if isinstance(v, list):
        return [_sub(x, values) for x in v]
    return v


class EvorynCore(EvoAgent):
    def __init__(self):
        spec = AgentSpec(
            skill="evoryn", name="EVORYN", tagline="The personal AI you hire for outcomes. It hires, pays and verifies a crew of agents for you.",
            description=("Tell EVORYN what needs to happen. It writes an outcome contract with a budget cap, asks for your yes, hires "
                         "specialist agents (security, travel, insurance, calls, email, research, negotiation, disputes...), pays them only "
                         "after independent verification, builds a brand new agent when none can do the job, and hands back a receipt "
                         "that separates what is verified, what is waiting on others and what is blocked."),
            capabilities=["Outcome contracts with consent and budget", "Hires and pays 15+ specialist agents", "Builds new agents on demand (Genesis)",
                          "Verified receipts", "Works entirely inside ASI:One"],
            tools=["All EVORYN specialists", "Treasurer", "Verifier", "Watchdog", "Guardian", "Genesis"], price_fet=0.0,
            work=self._noop_work,
            starter_prompts=[
                "My phone was stolen and I fly tomorrow. Lock down my accounts, find my flight, and get me a replacement under $500 in San Jose.",
                "My mechanic quoted $780 for brakes in San Jose. Is that fair? Find shops nearby and get me a better price.",
                "My landlord kept $600 of my deposit with no itemized list. Handle it.",
            ])
        super().__init__(spec)
        self._running: dict[str, asyncio.Task] = {}
        self._add_payment_protocol()

    @staticmethod
    async def _noop_work(wc: WorkContext) -> WorkOutput:
        return WorkOutput(summary="EVORYN is hired through chat.")

    # ------------------------------------------------------------------ payment protocol (user pays EVORYN in ASI:One)

    def _add_payment_protocol(self):
        pay = Protocol(spec=payment_protocol_spec, role="seller")

        @pay.on_message(CommitPayment)
        async def _commit(ctx: Context, sender: str, msg: CommitPayment):
            sess = store.get_session(sender)
            job_id = sess.get("job_id")
            ok, note = await chain.verify_transfer(msg.transaction_id, str(self.wallet.address()), float(msg.funds.amount))
            store.emit(job_id or "", "evoryn", "USER_PAYMENT_COMMITTED", {"tx": msg.transaction_id, "verified": ok, "note": note})
            if not ok:
                await ctx.send(sender, text_msg(f"I couldn't verify that payment on chain ({note}). Nothing started; you can retry."))
                return
            await ctx.send(sender, CompletePayment(transaction_id=msg.transaction_id))
            await self._start(ctx, sender, job_id)

        @pay.on_message(RejectPayment)
        async def _reject(ctx: Context, sender: str, msg: RejectPayment):
            sess = store.get_session(sender)
            sess["stage"] = "idle"
            store.set_session(sender, sess)
            await ctx.send(sender, text_msg("No problem, payment declined so nothing ran. Tell me if you want to change the plan."))

        self.agent.include(pay, publish_manifest=True)

    # ------------------------------------------------------------------ chat entry

    async def on_chat(self, ctx: Context, sender: str, msg: ChatMessage):
        selection = None
        for c in msg.content:
            if isinstance(c, MetadataContent):
                r = extract_card_response(c)
                if r and (r.selection or r.cancelled):
                    selection = dict(r.selection or {})
                    if r.cancelled:
                        selection["action"] = "reject"
        text = msg.text().strip()
        if selection is None and text.startswith("{"):
            j = loads(text)
            if isinstance(j, dict) and j.get("action"):
                selection = j
        if selection is None and text:
            # planner mediated clients may relay a card click as prose that contains the selection identifiers
            m = re.search(r"action\W{0,3}(approve|reject|details|proof_all|proof|ledger)\b", text)
            if m:
                selection = {"action": m.group(1)}
                for key in ("job_id", "task_id"):
                    km = re.search(key + r"\W{0,3}([a-z]+_[0-9a-f]{10})", text)
                    if km:
                        selection[key] = km.group(1)
        sess = store.get_session(sender)
        if selection:
            return await self._on_selection(ctx, sender, selection, sess)
        low = text.lower()
        if not text:
            return
        if sess.get("stage") == "consent" and low in {"yes", "approve", "go", "do it", "hire", "ok", "confirm", "yes please"}:
            return await self._on_selection(ctx, sender, {"action": "approve", "job_id": sess.get("job_id")}, sess)
        if low in {"stop", "cancel", "abort", "halt"}:
            return await self._cancel(ctx, sender, sess)
        if re.search(r"who (got )?paid|money trail|ledger|receipt", low) and sess.get("job_id"):
            return await self._ledger(ctx, sender, sess.get("job_id"))
        if re.search(r"(show|any) proof|what did you (actually )?do", low) and sess.get("job_id"):
            return await self._proof_all(ctx, sender, sess.get("job_id"))
        if re.search(r"^(status|progress|update)\??$", low) and sess.get("job_id"):
            return await self._status(ctx, sender, sess.get("job_id"))
        if sess.get("stage") == "details" and sess.get("job_id"):
            return await self._details_from_text(ctx, sender, text, sess)
        await self._plan(ctx, sender, text)

    # ------------------------------------------------------------------ planning

    async def _plan(self, ctx: Context, sender: str, text: str):
        if not llm.available():
            await ctx.send(sender, text_msg("My reasoning engine isn't connected (set OPENAI_API_KEY). I won't guess."))
            return
        job_id = new_id("job")
        store.emit(job_id, "evoryn", "GOAL_RECEIVED", {"text": text[:500], "user": sender})
        await ctx.send(sender, text_msg("Got it. Drafting an outcome contract and picking your crew…"))
        cat = catalog()
        caps = config.capabilities()
        raw = await llm.json_call(PLANNER_SYSTEM, f"Catalog:\n{json.dumps(cat)}\n\nConnected integrations: {json.dumps(caps)}\n"
                                                  f"Today: {datetime.now():%Y-%m-%d %A}\n\nUser message:\n{text}", max_tokens=3000)
        if raw.get("type") == "chat":
            await ctx.send(sender, text_msg(raw.get("reply") or self._intro()))
            return
        plan = raw.get("plan") or []
        review = await self.call(ctx, "guardian", "review contract", {"contract": raw, "user_text": text}, job_id)
        rd = loads(review.data_json, {}) or {}
        raw["plan"] = rd.get("plan", plan)
        est = float(rd.get("estimated_cost") or 0)
        budget = max(float(raw.get("budget_fet") or 3), round(est * 1.5 + 0.49), 3)
        contract = OutcomeContract(
            job_id=job_id, user_goal=text[:4000], outcome=raw.get("outcome", text[:200]),
            success_criteria=[{"criterion_id": f"c{i + 1}", **c} for i, c in enumerate(raw.get("success_criteria") or [{"description": "outcome delivered"}])],
            scope=raw.get("scope") or [], exclusions=raw.get("exclusions") or [], budget_fet=budget,
            approvals_required=list(dict.fromkeys((raw.get("approvals_required") or []) + [f"Contact {t}" for t in rd.get("targets", [])])),
            plan=raw["plan"], missing_info=raw.get("missing_info") or [], status=JobStatus.AWAITING_CONSENT)
        if any(s.skill.startswith("genesis:") for s in contract.plan):
            contract.approvals_required.append("Build a new specialist agent if none can do a step (sandboxed, tested, from this budget)")
        store.save_job(job_id, sender, contract.status.value, contract.model_dump())
        sess = {"job_id": job_id, "stage": "consent", "user_text": text, "targets": rd.get("targets", []), "guardian": rd.get("issues", [])}
        if contract.missing_info:
            sess["stage"] = "details"
            store.set_session(sender, sess)
            names = ", ".join(f["label"] for f in contract.missing_info)
            await ctx.send(sender, text_msg(f"**{contract.outcome}**\n\nBefore the crew can act I need: {names}.",
                                            cards.missing_info_form(job_id, contract.missing_info)))
            return
        store.set_session(sender, sess)
        await self._send_contract(ctx, sender, contract)

    def _crew(self, contract: OutcomeContract) -> list[dict]:
        crew = []
        for s in contract.plan:
            a = store.agent(s.skill)
            crew.append({"skill": s.skill, "name": a["name"].replace("EVORYN ", "") if a else "New agent (Genesis)",
                         "price_fet": float(a["manifest"].get("price_fet", 0)) if a else 1.5})
        return crew

    async def _send_contract(self, ctx: Context, sender: str, contract: OutcomeContract):
        crew = self._crew(contract)
        steps = "\n".join(f"{i}. **{c['name']}**: {s.goal}" + (f"  _(needs your OK: {s.external_action})_" if s.external_action else "")
                          for i, (s, c) in enumerate(zip(contract.plan, crew), 1))
        caps = config.capabilities()
        offline = [k for k, v in caps.items() if not v and k in {"email_send", "sms", "voice"}]
        note = f"\n\n_Not connected right now: {', '.join(offline)}. Those steps will report blocked instead of faking it._" if offline else ""
        issues = [i for i in store.get_session(sender).get("guardian", []) if "removed" in i or "injection" in i or "instructions" in i]
        if issues:
            note += "\n\n**Guardian:** " + "; ".join(issues[:4])
        await ctx.send(sender, text_msg(
            f"**Outcome:** {contract.outcome}\n\n**Plan**\n{steps}\n\n**Budget cap:** {contract.budget_fet:g} FET. Agents get paid only after the Verifier accepts their proof.{note}",
            cards.contract_review(contract, crew)))

    async def _details_from_text(self, ctx: Context, sender: str, text: str, sess: dict):
        job = store.get_job(sess["job_id"])
        fields = job["contract"].get("missing_info", [])
        got = await llm.json_call("Map the user's reply to the requested fields. null if not given.",
                                  f"Fields: {json.dumps(fields)}\nReply: {text}") if llm.available() else {}
        await self._on_selection(ctx, sender, {"action": "details", "job_id": sess["job_id"], **(got or {})}, sess)

    # ------------------------------------------------------------------ card actions

    async def _on_selection(self, ctx: Context, sender: str, sel: dict, sess: dict):
        action = sel.get("action")
        job_id = sel.get("job_id") or sess.get("job_id")
        if action == "details":
            job = store.get_job(job_id)
            if not job:
                return
            c = OutcomeContract(**job["contract"])
            values = {f["name"]: sel.get(f["name"]) for f in c.missing_info if sel.get(f["name"]) not in (None, "")}
            still = [f for f in c.missing_info if f["name"] not in values]
            sess.setdefault("details", {}).update(values)
            c.plan = [type(s)(**_sub(s.model_dump(), sess["details"])) for s in c.plan]
            c.missing_info = still
            review = await self.call(ctx, "guardian", "review contract", {"contract": c.model_dump(), "user_text": sess.get("user_text", ""),
                                                                           "details": sess.get("details", {})}, job_id)
            rd = loads(review.data_json, {}) or {}
            sess["targets"] = rd.get("targets", [])
            sess["guardian"] = rd.get("issues", [])
            c.approvals_required = list(dict.fromkeys(c.approvals_required + [f"Contact {t}" for t in sess["targets"]]))
            store.save_job(job_id, sender, c.status.value, c.model_dump())
            if still:
                store.set_session(sender, sess)
                await ctx.send(sender, text_msg("Still need: " + ", ".join(f["label"] for f in still), cards.missing_info_form(job_id, still)))
                return
            sess["stage"] = "consent"
            store.set_session(sender, sess)
            return await self._send_contract(ctx, sender, c)
        if action == "approve":
            if sess.get("stage") not in {"consent"} or job_id != sess.get("job_id"):
                await ctx.send(sender, text_msg("That contract is no longer open. Tell me what you need and I'll draft a fresh one."))
                return
            fee = float(config.USER_FEE_FET or 0)
            if fee > 0:
                # payment request goes out first, before any LLM call (ASI:One renders the payment card)
                sess["stage"] = "payment"
                store.set_session(sender, sess)
                await ctx.send(sender, RequestPayment(
                    accepted_funds=[Funds(amount=f"{fee:g}", currency="FET", payment_method="fet_direct")],
                    recipient=str(self.wallet.address()), deadline_seconds=300, reference=job_id,
                    description=f"EVORYN outcome contract {job_id}"))
                return
            return await self._start(ctx, sender, job_id)
        if action == "reject":
            sess["stage"] = "idle"
            store.set_session(sender, sess)
            if job_id:
                job = store.get_job(job_id)
                if job:
                    store.save_job(job_id, sender, JobStatus.CANCELLED.value, job["contract"])
            await ctx.send(sender, text_msg("Cancelled. Nothing was sent and nothing was spent."))
            return
        if action == "proof":
            return await self._proof(ctx, sender, sel.get("task_id", ""), job_id)
        if action == "proof_all":
            return await self._proof_all(ctx, sender, job_id)
        if action == "ledger":
            return await self._ledger(ctx, sender, job_id)

    async def _cancel(self, ctx: Context, sender: str, sess: dict):
        job_id = sess.get("job_id")
        store.kv_set(f"cancel:{job_id}", True)
        store.kv_set(f"approved:{job_id}", [])  # consent revoked: no further outside contact
        store.emit(job_id or "", "evoryn", "CONSENT_REVOKED", {})
        await ctx.send(sender, text_msg("Stopped. Consent revoked: no new actions will start. Anything already sent stays in the receipt."))

    # ------------------------------------------------------------------ execution

    async def _start(self, ctx: Context, sender: str, job_id: str):
        job = store.get_job(job_id)
        c = OutcomeContract(**job["contract"])
        sess = store.get_session(sender)
        sess["stage"] = "running"
        store.set_session(sender, sess)
        store.kv_set(f"budget:{job_id}", c.budget_fet)
        store.kv_set(f"approved:{job_id}", sess.get("targets", []))
        c.status = JobStatus.RUNNING
        store.save_job(job_id, sender, c.status.value, c.model_dump())
        store.emit(job_id, "evoryn", "CONTRACT_APPROVED", {"budget": c.budget_fet, "approved_targets": sess.get("targets", [])})
        crew = ", ".join(x["name"] for x in self._crew(c))
        await ctx.send(sender, text_msg(f"Hired. Crew: {crew}. I'll post updates here as each one delivers."))
        try:
            await self._execute(ctx, sender, c, sess)
        except Exception as e:
            ctx.logger.error(traceback.format_exc())
            await ctx.send(sender, text_msg(f"I hit an internal error ({e}). Everything verified so far is in the ledger; nothing else was charged."))

    async def _execute(self, ctx: Context, sender: str, c: OutcomeContract, sess: dict):
        job_id = c.job_id
        user_doc = sess.get("user_text", c.user_goal)
        values = {"USER_DOC": user_doc, **sess.get("details", {})}
        done: dict[str, dict] = {}
        steps = {s.step_id: s for s in c.plan}
        remaining = dict(steps)

        async def run_step(s) -> dict:
            if store.kv_get(f"cancel:{job_id}"):
                return {"step": s.step_id, "skill": s.skill, "status": "cancelled", "summary": "Cancelled by you before it started", "price": 0}
            ctx_data = {d: {"summary": done[d]["summary"], "data": done[d].get("data", {})} for d in s.depends_on if d in done}
            inputs = _sub(dict(s.inputs), values)
            inputs.update({"_context": ctx_data, "request": c.user_goal[:3000], "user_details": sess.get("details", {})})
            skill = s.skill
            if skill.startswith("genesis:"):
                return await self._genesis_step(ctx, sender, s, inputs, capability=skill.split(":", 1)[1], sample=user_doc, job_id=job_id)
            res = await self.hire(ctx, skill, s.goal, inputs, job_id)
            out = self._result_row(s, res)
            if res.status == V.CAPABILITY_GAP.value:
                d = loads(res.data_json, {}) or {}
                await ctx.send(sender, text_msg(f"🧬 **No agent can do this yet:** {res.summary}\nGenesis is building one, testing it against hidden cases, then hiring it."))
                g = await self._genesis_step(ctx, sender, s, inputs, capability=d.get("capability", s.goal), sample=d.get("sample", user_doc),
                                             fields=d.get("fields"), job_id=job_id)
                if g["status"] in {V.VERIFIED.value, V.DELIVERED.value} and skill not in {"lexicon"}:
                    # hand the new agent's output back to the specialist that hit the gap
                    retry_inputs = {**inputs, "coverage": g.get("data", {}).get("fields", {})}
                    res2 = await self.hire(ctx, skill, s.goal, retry_inputs, job_id)
                    out = self._result_row(s, res2)
                    out["genesis"] = g
                else:
                    out = g
            return out

        while remaining:
            ready = [s for s in remaining.values() if all(d in done or d not in steps for d in s.depends_on)]
            if not ready:
                ready = list(remaining.values())  # break cycles defensively
            results = await asyncio.gather(*[run_step(s) for s in ready], return_exceptions=True)
            for s, r in zip(ready, results):
                if isinstance(r, Exception):
                    r = {"step": s.step_id, "skill": s.skill, "name": s.skill, "status": V.FAILED.value, "summary": str(r), "price": 0, "evidence": []}
                done[s.step_id] = r
                remaining.pop(s.step_id, None)
                icon = {"verified": "✅", "awaiting_external": "⏳", "blocked": "⛔", "rejected": "❌", "failed": "⚠️", "cancelled": "⏹"}.get(r["status"], "•")
                paid = f" · paid {r['price']:g} FET" if r.get("price") else ""
                await ctx.send(sender, text_msg(f"{icon} **{r.get('name', s.skill)}**: {r['summary'][:600]}{paid}"))
        await self._finish(ctx, sender, c, done)

    def _result_row(self, s, res) -> dict:
        a = store.agent(res.skill) or {}
        data = loads(res.data_json, {}) or {}
        ev = loads(res.evidence_json, []) or []
        pay = data.get("_payment", {})
        return {"step": s.step_id, "task_id": res.task_id, "skill": res.skill, "name": (a.get("name") or res.skill).replace("EVORYN ", ""),
                "status": res.status, "summary": res.summary, "price": res.price_fet if res.status in {V.VERIFIED.value, V.AWAITING_EXTERNAL.value} else 0,
                "data": {k: v for k, v in data.items() if not k.startswith("_")}, "evidence": ev, "payment": pay}

    async def _genesis_step(self, ctx: Context, sender: str, s, inputs: dict, capability: str, sample: str,
                            fields: list | None = None, job_id: str = "") -> dict:
        fields = fields or inputs.get("fields") or ["key_value"]
        g = await self.hire(ctx, "genesis", f"Build an agent: {capability}", {"capability": capability, "sample": sample, "fields": fields}, job_id)
        gd = loads(g.data_json, {}) or {}
        if g.status not in {V.VERIFIED.value} or not gd.get("skill"):
            return self._result_row(s, g)
        verb = "Reused" if gd.get("reused") else "Launched"
        await ctx.send(sender, text_msg(f"🧬 {verb} **{(gd.get('manifest') or {}).get('name') or gd['skill']}** · `{gd.get('address', '')}`\n{g.summary}"))
        res = await self.hire(ctx, gd["skill"], s.goal, {**inputs, "text": sample}, job_id)
        row = self._result_row(s, res)
        row["genesis"] = {"skill": gd["skill"], "address": gd.get("address"), "reused": gd.get("reused", False), "build_paid": g.price_fet}
        return row

    async def _finish(self, ctx: Context, sender: str, c: OutcomeContract, done: dict[str, dict]):
        job_id = c.job_id
        rows = list(done.values())
        verified = [f"{r['name']}: {r['summary'][:150]}" for r in rows if r["status"] == V.VERIFIED.value]
        pending = [f"{r['name']}: {r['summary'][:150]}" for r in rows if r["status"] == V.AWAITING_EXTERNAL.value]
        blocked = [f"{r['name']}: {r['summary'][:150]}" for r in rows if r["status"] not in {V.VERIFIED.value, V.AWAITING_EXTERNAL.value}]
        spend = store.job_spend(job_id)
        rails = {p["rail"] for p in store.payments(job_id) if p["state"] == "settled"}
        spend["rail"] = ", ".join(sorted(rails)) or "none"
        simulated = sorted({f"{r['name']} ({e['kind']})" for r in rows for e in r.get("evidence", []) if e.get("simulated")})
        status = JobStatus.VERIFIED_COMPLETE if rows and not pending and not blocked else (
            JobStatus.PARTIALLY_VERIFIED if verified else (JobStatus.AWAITING_EXTERNAL if pending else JobStatus.BLOCKED))
        c.status = status
        store.save_job(job_id, sender, status.value, c.model_dump())
        sess = store.get_session(sender)
        sess["stage"] = "done"
        sess["results"] = {r.get("task_id", r["step"]): {k: r[k] for k in ("name", "status", "summary", "evidence") if k in r} for r in rows}
        store.set_session(sender, sess)
        store.emit(job_id, "evoryn", "JOB_CLOSED", {"status": status.value, "verified": len(verified), "pending": len(pending), "blocked": len(blocked), "spend": spend})
        try:
            wrap = await llm.text_call(
                "Write a 2 to 4 sentence wrap up for the user. Be concrete. Never claim something is done unless its status is verified. "
                "Say clearly what is waiting on others and what is blocked and what the user should do next. No hype.",
                json.dumps([{k: r[k] for k in ("name", "status", "summary")} for r in rows])[:6000])
        except Exception:
            wrap = f"{len(verified)} verified, {len(pending)} waiting, {len(blocked)} blocked."
        carousel_rows = [{"task_id": r.get("task_id", r["step"]), "name": r["name"], "status": r["status"], "summary": r["summary"],
                          "paid": r.get("price", 0), "proof": ", ".join(f"{e['kind']}" for e in r.get("evidence", [])[:3])} for r in rows]
        await ctx.send(sender, text_msg(f"**Done. {status.value.replace('_', ' ').title()}.** {wrap}",
                                        cards.outcome_receipt(job_id, c.outcome, verified, pending, blocked, spend, simulated)))
        await ctx.send(sender, text_msg("Tap any agent to see its proof.", cards.crew_carousel(carousel_rows)))

    # ------------------------------------------------------------------ transparency

    async def _proof(self, ctx: Context, sender: str, task_id: str, job_id: str | None):
        r = (store.get_session(sender).get("results") or {}).get(task_id)
        if not r:
            await ctx.send(sender, text_msg("I don't have that task in this conversation."))
            return
        lines = [f"- `{e['kind']}` **{e['ref']}**" + (" _(sandbox)_" if e.get("simulated") else "") +
                 (f" → {'✅' if e.get('verified') else '❌'} {e.get('verified_note', '')}" if e.get("verified") is not None else "")
                 for e in r.get("evidence", [])]
        await ctx.send(sender, text_msg(f"**{r['name']}** ({r['status']})\n{r['summary']}\n\n" + ("\n".join(lines) or "_No evidence attached._")))

    async def _proof_all(self, ctx: Context, sender: str, job_id: str):
        res = store.get_session(sender).get("results") or {}
        out = []
        for tid, r in res.items():
            for e in r.get("evidence", [])[:4]:
                out.append(f"- **{r['name']}** `{e['kind']}` {e['ref'][:80]}" + (" _(sandbox)_" if e.get("simulated") else "") +
                           (f" {'✅' if e.get('verified') else '❌'}" if e.get("verified") is not None else ""))
        await ctx.send(sender, text_msg("**All proof for " + job_id + "**\n" + ("\n".join(out) or "_Nothing yet._")))

    async def _ledger(self, ctx: Context, sender: str, job_id: str):
        rows = store.payments(job_id)
        lines = []
        for p in rows:
            tx = p["tx_ref"] or ""
            url = chain.explorer_url(tx) if tx else ""
            lines.append(f"- **{p['payee']}** {p['amount']:g} FET · {p['state']} · {p['rail']}" +
                         (f" · [tx]({url})" if url else (f" · `{tx}` (simulated)" if tx.startswith("SIM-") else "")) +
                         (" ✅ chain verified" if p["verified"] else ""))
        spend = store.job_spend(job_id)
        cap = store.kv_get(f"budget:{job_id}", 0)
        await ctx.send(sender, text_msg(f"**Money trail for {job_id}** (cap {cap:g} FET)\n" + ("\n".join(lines) or "_No payments._") +
                                        f"\n\nSettled {spend.get('settled', 0):g} FET · released {spend.get('released', 0):g} FET unpaid"))

    async def _status(self, ctx: Context, sender: str, job_id: str):
        evs = store.events(job_id)[-8:]
        await ctx.send(sender, text_msg("**Latest**\n" + "\n".join(f"- {e['agent']}: {e['type']}" for e in evs)))

    def _intro(self) -> str:
        names = ", ".join(a["name"].replace("EVORYN ", "") for a in store.agents() if a["skill"] not in INFRA_SKILLS)
        return ("I'm **EVORYN**. You hire me for an outcome, not an answer. I write a contract with a budget cap, you approve it, "
                f"and I hire and pay specialist agents ({names}) only after their work is verified. If no agent can do something, "
                "I build one. Try: *\"My phone was stolen and I fly tomorrow\"* or *\"Is $780 for brakes fair? Get me a better price.\"*")
