"""EVORYN: the one agent the user talks to in ASI:One.

Goal -> outcome contract with machine checkable criteria (LLM proposes, Guardian checks) -> consent card
(+ optional AgentPaymentProtocol fee) -> durable dependency graph (JobRunner) of paid, verified hires, where
steps either name a specialist or let the market pick by capability -> recovery (re-bid without the failing
agent, or evolve a Genesis agent) -> Genesis when no agent can do a step -> receipt built from the four
claims (executed / provider confirmed / outcome verified / paid).

Also a persistent assistant: consent based memory, standing approvals, monthly limits, commitments that ask
for consent when they fire, and jobs that resume after a restart.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import traceback
from datetime import datetime
from uuid import uuid4

from uagents import Context
from uagents_core.contrib.protocols.chat import ChatMessage, MetadataContent
from uagents_core.contrib.protocols.chat.cards import (
    CtaAction,
    ReviewCardPayload,
    ReviewSummaryRow,
    create_card_content,
    extract_card_response,
)
from uagents_core.contrib.protocols.payment import CancelPayment, CommitPayment, CompletePayment, Funds, RequestPayment

from .. import cards, config, grants, intents, llm, memory, sanitize, store
from ..base import AgentSpec, EvoAgent, WorkContext, WorkOutput, text_msg
from ..contracts import JobStatus, OutcomeContract, TaskStatus, dumps, loads, new_id
from ..outcome import judge
from ..runtime import JobRunner
from ..tools import chain

V = TaskStatus
BOOT_TIME = time.time()
INFRA_SKILLS = {"treasurer", "verifier", "watchdog", "guardian", "genesis", "evoryn"}
DISPLAY_OK = {V.VERIFIED.value}

PLANNER_SYSTEM = """You are EVORYN, a personal AI people hire to get real outcomes, not answers.
You turn the user's message into an OUTCOME CONTRACT executed by specialist agents you hire and pay.

Rules:
- Each step either names a "skill" from the catalog, or a market "capability" tag (agents bid; the best reliable
  price wins). Prefer "capability" when several agents share the tag. If nothing can do a step, use
  skill "genesis:<capability in a few words>" and put the fields you need in inputs.fields.
- Never invent phone numbers, emails, prices, policy numbers or confirmation codes. If an action needs one the user did
  not give, add it to missing_info (name, label, kind: text|email|number) and reference it in inputs as "{{name}}".
- If the user pasted a document (policy, bill, lease, itinerary, quote), pass it as inputs.text = "{{USER_DOC}}".
- Every step that contacts the outside world (sends, books, calls, pays, files) must state external_action as one short plain
  sentence with the exact destination, and be listed in approvals_required. Reading or searching public information is NOT an
  outside action: leave external_action null for it. Never put {{placeholders}} in external_action or approvals_required.
- Booking steps (skill "booker"): bookings go through the connected booking integration, so never ask for a booking link.
  Use exactly these inputs: business (the business the user named, or ""), service, name, email, after, before.
  after/before are ISO 8601 with the user's UTC offset bounding the window they asked for (e.g. "Sunday 12 to 5 pm" in
  California -> "2026-12-06T12:00:00-08:00" and "2026-12-06T17:00:00-08:00"). If name or email is missing, the
  missing_info names must be exactly "name" and "email".
- Steps run in parallel unless depends_on says otherwise. Use the FEWEST steps that get the outcome: 1 step when one
  agent can do it. Never add steps that only check, verify, read back, preflight, validate, cross-check, summarize or
  rewrite another step's result: the Verifier checks every delivery and you write the final answer yourself.
- Never ask the user for a time zone or UTC offset; assume America/Los_Angeles unless they name another place.
- If the user explicitly asks you to build, create or make a NEW agent, plan exactly one step with skill
  "genesis:<what the agent does, in a few words>" and inputs {"fields": [the output field names], "sample": the user's
  example or ""}. Put the user's worked examples in inputs.examples as [{"input": ..., "output": ...}] when they gave any.
- Give each step "criteria" only on fields listed in that agent's "returns". If its "returns" is empty, give no
  criteria for that step (the agent's own evidence checks still apply). Criteria are machine checkable conditions, e.g.
  {"type":"count","path":"places","op":">=","value":3} or {"type":"number","path":"band.typical_usd","op":">","value":0}.
  The agent's own evidence requirements are added automatically; only add criteria that encode the USER's goal.
- success_criteria: what done means to the user in plain words. exclusions: what you will NOT promise.
- budget_fet: sum of step prices times 1.5, rounded up, minimum 3.
- Use the user's saved context when relevant (it is theirs and consented).
- If the message is small talk or a question about you, return {"type":"chat","reply":"..."} instead.

Return JSON: {"type":"task","outcome":str,"success_criteria":[{"description":str}],"scope":[str],"exclusions":[str],
"budget_fet":number,"missing_info":[{"name":str,"label":str,"kind":str}],"approvals_required":[str],
"plan":[{"step_id":"s1","skill":str|null,"capability":str|null,"goal":str,"inputs":{},"depends_on":[],"external_action":str|null,"criteria":[]}]}"""


def summarize_money(rows: list[dict]) -> dict:
    """Mutually exclusive money buckets. Simulated credits and Stripe test charges are never 'paid'."""
    out = {"real_fet_paid": 0.0, "paid_count": 0, "stripe_test_charges": 0.0, "simulated_credits": 0.0, "pending_or_uncertain": 0.0,
           "released_unpaid": 0.0, "test_token_transferred": 0.0, "mainnet_token_transferred": 0.0, "customer_revenue_usd": 0.0}
    for r in rows:
        st = str((r.get("claims") or {}).get("payment", ""))
        amt = float(r.get("amount", r.get("price", 0)) or 0)
        if st == "settled_onchain":
            out["real_fet_paid"] += amt  # an on chain transfer confirmed by readback (see the network split below)
            out["paid_count"] += 1
            out["test_token_transferred" if config.NETWORK == "testnet" else "mainnet_token_transferred"] += amt
        elif st == "settled_test":
            out["stripe_test_charges"] += amt
        elif st == "settled_simulated":
            out["simulated_credits"] += amt
        elif st in {"provider_confirmed", "settlement_unknown", "manual_reconciliation", "held_awaiting_provider", "submitted", "submitting"}:
            out["pending_or_uncertain"] += amt
        elif st == "released":
            out["released_unpaid"] += amt
    return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in out.items()}


def catalog() -> list[dict]:
    out = []
    for a in store.agents():
        m = a["manifest"]
        if a["skill"] in INFRA_SKILLS or m.get("infra"):
            continue
        rep = store.reputation(a["skill"])
        out.append({"skill": a["skill"], "name": a["name"], "job": m.get("tagline"), "tags": m.get("capability_tags"),
                    "price_fet": m.get("price_fet"), "reliability": round(rep["score"], 2), "generated": bool(a["generated"]),
                    "real": m.get("real"), "sandbox": m.get("sandbox"), "returns": sorted(store.output_keys(a["skill"]))})
    return out


PAY_LABEL = {
    "settled_onchain": "paid in testnet FET ✅", "settled_test": "Stripe test charge (not real money)",
    "settled_simulated": "simulated credit (no money moved)", "released": "not paid (not verified)", "reserved": "on hold",
    "payment_pending": "payment in progress", "submitting": "payment in progress", "submitted": "payment in progress",
    "provider_confirmed": "payment sent, waiting for the agent to confirm", "settlement_unknown": "payment being double checked",
    "manual_reconciliation": "payment needs a manual check", "disputed": "payment disputed by the agent",
    "failed": "not paid (payment failed, nothing sent)", "failed_no_transfer": "not paid (nothing was sent)",
    "held_awaiting_provider": "payment held until the provider confirms", "none": "", "": ""}


PROOF_KIND = {"web_citation": "source", "email_sent": "email sent", "email_found": "email found", "sms_sent": "text sent",
              "call_completed": "call", "booking_confirmed": "booking", "document": "document", "computation": "calculation",
              "transaction": "payment", "osm_place": "map listing", "breach_api": "breach database", "calendar_ics": "calendar file",
              "sandbox_action": "sandbox action", "test_report": "test report", "registration": "agent registration"}


def _proof_ref(e: dict) -> str:
    """Human readable proof: a link, a short id, or a file name; never a local path."""
    kind = PROOF_KIND.get(e.get("kind"), str(e.get("kind", "proof")).replace("_", " "))
    ref = str(e.get("ref") or "")
    if ref.startswith("http"):
        title = str((e.get("detail") or {}).get("title") or "").strip()
        return f"{kind}: [{(title or ref)[:70]}]({ref})"
    if "/" in ref:
        ref = ref.rsplit("/", 1)[-1].split("_", 1)[-1]
    return f"{kind}: `{ref[:60]}`"


def sanitize_num(v) -> float:
    from ..sanitize import num

    return num(v, 0.0)


def pay_label(state, amount=0.0) -> str:
    s = str(state or "")
    base = PAY_LABEL.get(s, s.replace("_", " "))
    if s in {"settled_onchain", "settled_test", "settled_simulated"} and amount:
        base = f"{base} · {float(amount):g} FET"
    return base


def _norm_row(r: dict) -> dict:
    """Rows from older runs or crashed steps may lack display fields; fill them so a receipt can always be written."""
    r = dict(r or {})
    r["name"] = r.get("name") or (store.agent(r.get("skill", "")) or {}).get("name", "").replace("EVORYN ", "") or r.get("skill") or r.get("step") or "step"
    r.setdefault("summary", "")
    r.setdefault("status", "failed")
    for k, d in (("claims", {}), ("evidence", []), ("data", {}), ("price", 0), ("amount", 0)):
        if r.get(k) is None:
            r[k] = d
    return r


def _sub(v, values: dict):
    if isinstance(v, str):
        return re.sub(r"\{\{(\w+)\}\}", lambda m: str(values.get(m.group(1), m.group(0))), v)
    if isinstance(v, dict):
        return {k: _sub(x, values) for k, x in v.items()}
    if isinstance(v, list):
        return [_sub(x, values) for x in v]
    return v


def _review(title: str, rows: list[tuple[str, str]], ok: dict, no: dict, ok_label: str = "Confirm") -> MetadataContent:
    return create_card_content(ReviewCardPayload(
        title=title, summary_rows=[ReviewSummaryRow(label=k, value=v[:300]) for k, v in rows],
        approve_cta=CtaAction(label=ok_label, selection=ok, primary=True), reject_cta=CtaAction(label="Cancel", selection=no)),
        card_id=uuid4())


class EvorynCore(EvoAgent):
    def __init__(self):
        spec = AgentSpec(
            skill="evoryn", name="EVORYN", tagline="The personal AI you hire for outcomes. It hires, pays and verifies a crew of agents for you.",
            description=("Tell EVORYN what needs to happen. It writes an outcome contract with checkable criteria and a budget cap, asks for "
                         "your yes, runs a market where specialist agents bid, pays them through AgentPaymentProtocol only when the "
                         "outcome is verified, builds or evolves agents with Genesis when needed, remembers what you allow it to, keeps "
                         "ongoing commitments, and hands back a receipt that separates executed, confirmed, verified and paid."),
            capabilities=["Outcome contracts with consent and budget", "Agent market with bidding and reputation", "Genesis agent foundry",
                          "Consent based memory and commitments", "Durable jobs that survive restarts", "Works entirely inside ASI:One"],
            tools=["All EVORYN specialists", "Treasurer", "Verifier", "Watchdog", "Guardian", "Genesis"], price_fet=0.0,
            work=self._noop_work, archetype="orchestrator",
            starter_prompts=[
                "My phone was stolen and I fly tomorrow. Lock down my accounts, find my flight, and get me a replacement under $500 in San Jose.",
                "My mechanic quoted $780 for brakes in San Jose. Is that fair? Find shops nearby and get me a better price.",
                "Remember that my insurance renews in January. Remind me on 2027-01-05 to compare the renewal with my current policy.",
            ])
        super().__init__(spec)
        self._live: set[str] = set()

    async def background(self):
        """Own scheduler loop (independent of uAgents startup hooks, which wait on Agentverse network calls):
        resume interrupted jobs once, then check commitments every EVORYN_TICK_S seconds."""
        await asyncio.sleep(2)
        ctx = self.agent._build_context()
        try:
            await self._resume_all(ctx)
        except Exception:
            ctx.logger.error(traceback.format_exc())
        tick = float(config.env("EVORYN_TICK_S", "30"))
        while True:
            await asyncio.sleep(tick)
            try:
                await self._tick(ctx)
            except Exception:
                ctx.logger.error(traceback.format_exc())

    @staticmethod
    def _allow(sender: str) -> bool:
        """Per sender rate limit on new requests (each costs model calls). The operator is not limited."""
        if config.is_owner(sender):
            return True
        key = f"rate:{sender}:{int(time.time() // 3600)}"
        n = int(store.kv_get(key, 0) or 0)
        if n >= int(config.env("EVORYN_RATE_PER_HOUR", "20")):
            return False
        store.kv_set(key, n + 1)
        return True

    @staticmethod
    async def _noop_work(wc: WorkContext) -> WorkOutput:
        return WorkOutput(summary="EVORYN is hired through chat.")

    # ------------------------------------------------------------------ user payments (AgentPaymentProtocol, EVORYN as seller)

    async def on_external_commit(self, ctx: Context, sender: str, msg: CommitPayment):
        """User fee. The transfer must match ONE open invoice exactly (this user, this job, exact amount in atto, our
        wallet, invoice reference in the memo, not expired) and its (chain, tx, message index) may be consumed once.
        A chain we can't read is uncertainty, not failure: nothing starts, nothing is cancelled, no second charge."""
        inv = store.invoice(msg.reference or "")
        sess = store.get_session(sender)
        problems = []
        if not inv:
            problems.append("no such invoice")
        else:
            if inv["user"] != sender:
                problems.append("invoice belongs to someone else")
            if sess.get("stage") != "payment" or sess.get("job_id") != inv["job_id"]:
                problems.append("invoice is not for your open contract")
            if inv["state"] not in {"open", "pending_readback"}:
                problems.append(f"invoice already {inv['state']}")
            if time.time() > float(inv["expires"]) and inv["state"] == "open":
                problems.append("invoice expired")
            if msg.recipient and msg.recipient != inv["wallet"]:
                problems.append("wrong recipient")
        if problems:
            store.emit(inv["job_id"] if inv else "", "evoryn", "USER_PAYMENT_REJECTED", {"tx": msg.transaction_id[:24], "problems": problems})
            await ctx.send(sender, CancelPayment(transaction_id=msg.transaction_id, reason="; ".join(problems)))
            return
        await self._settle_invoice(ctx, sender, inv, msg.transaction_id)

    async def _settle_invoice(self, ctx: Context, sender: str, inv: dict, tx: str):
        from .. import money

        job_id, ref = inv["job_id"], inv["reference"]
        r = await chain.find_transfer(tx, inv["wallet"], money.from_atto(int(inv["amount_atto"])), memo_contains=ref)
        store.emit(job_id, "evoryn", "USER_PAYMENT_COMMITTED", {"tx": tx[:24], "verified": r["ok"], "note": r["note"], "unknown": r["unknown"]})
        if r["unknown"]:
            store.invoice_set(ref, "pending_readback", tx)
            await ctx.send(sender, text_msg("I can't read the chain right now, so I can't confirm your payment yet. It's recorded against this "
                                            "invoice and I'll check again automatically. **Please don't pay again.** Nothing starts until it's confirmed."))
            return
        if not r["ok"]:
            await ctx.send(sender, CancelPayment(transaction_id=tx, reason=r["note"]))
            await ctx.send(sender, text_msg(f"That transfer doesn't match this invoice ({r['note']}). Nothing started."))
            return
        other = store.payment_consume("fetch-" + config.NETWORK, tx, r["index"], ref, job_id)
        if other:
            store.emit(job_id, "security", "PAYMENT_REUSE_BLOCKED", {"tx": tx[:24], "first_job": other})
            await ctx.send(sender, CancelPayment(transaction_id=tx, reason="this transfer already paid for another job"))
            return
        store.invoice_set(ref, "paid", tx)
        await ctx.send(sender, CompletePayment(transaction_id=tx))
        await self._start(ctx, sender, job_id)

    async def _recheck_invoices(self, ctx: Context):
        for r in store._q("SELECT * FROM invoices WHERE state='pending_readback'"):
            inv = dict(r)
            await self._settle_invoice(ctx, inv["user"], inv, inv["tx_hash"])

    # ------------------------------------------------------------------ chat entry

    async def on_chat(self, ctx: Context, sender: str, msg: ChatMessage):
        ctx.logger.info(f"chat from {sender}" + (" (owner)" if config.is_owner(sender) else
                                                  "  <- not an owner; add it to EVORYN_OWNER_ADDRESS (comma separated) if it's you"))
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
            m = re.search(r"action\W{0,3}(approve|reject|details|proof_all|proof|ledger|commit_ok|standing_ok)\b", text)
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
        if sess.get("stage") == "consent" and re.fullmatch(r"(approve substitution|book (the )?demo( account)? instead|yes,? book (the )?demo instead)", low):
            return await self._on_selection(ctx, sender, {"action": "approve_substitution", "job_id": sess.get("job_id")}, sess)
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
        if not self._allow(sender):
            await ctx.send(sender, text_msg("You've hit the request limit for this hour. Try again a little later."))
            return
        intent = memory.detect(text)
        if intent:
            return await self._memory(ctx, sender, intent, text, sess)
        await self._plan(ctx, sender, text)

    # ------------------------------------------------------------------ personal context

    async def _memory(self, ctx: Context, sender: str, intent: tuple[str, str], text: str, sess: dict):
        kind, x = intent
        if kind == "remember":
            store.add_fact(sender, x)
            store.emit("", "evoryn", "FACT_SAVED", {"user": sender[:16]})
            await ctx.send(sender, text_msg(f"Saved, because you asked: _{x}_. Say \"forget {x[:24]}…\" any time to delete it."))
        elif kind == "forget":
            n = store.forget_facts(sender, x)
            await ctx.send(sender, text_msg(f"Deleted {n} saved fact(s)." if n else "I had nothing saved matching that."))
        elif kind == "recall":
            ctxu = memory.context_for(sender)
            lines = [f"- {f}" for f in ctxu["facts"]] or ["- (nothing saved)"]
            extra = []
            if ctxu["standing_contacts"]:
                extra.append("Always OK to contact: " + ", ".join(ctxu["standing_contacts"]))
            if ctxu["monthly_cap_fet"] is not None:
                extra.append(f"Monthly agent spend limit: {ctxu['monthly_cap_fet']:g} FET")
            if ctxu["commitments"]:
                extra.append("Commitments: " + "; ".join(ctxu["commitments"]))
            await ctx.send(sender, text_msg("**What I keep for you (only because you asked)**\n" + "\n".join(lines) + ("\n\n" + "\n".join(extra) if extra else "")))
        elif kind == "limit":
            store.set_monthly_cap(sender, float(x))
            await ctx.send(sender, text_msg(f"Done. Agents can't spend more than {float(x):g} FET for you in any 30 day window."))
        elif kind == "commitments":
            cs = store.commitments(sender)
            await ctx.send(sender, text_msg("**Commitments**\n" + ("\n".join(f"- {memory.describe(c)}" for c in cs) or "- none")))
        elif kind == "standing":
            targets = memory.standing_targets(x)
            if not targets:
                await ctx.send(sender, text_msg("Which email or phone number should I always be allowed to contact?"))
                return
            sess["pending_standing"] = targets
            store.set_session(sender, sess)
            await ctx.send(sender, text_msg("Confirm a standing approval:", _review(
                "Standing approval", [("Always OK to contact", ", ".join(targets)), ("Still shown", "Every contract lists them before running")],
                {"action": "standing_ok"}, {"action": "noop"})))
        elif kind == "commit":
            skills = [a["skill"] for a in store.agents() if a["skill"] not in INFRA_SKILLS]
            c = await memory.parse_commitment(sender, text, skills)
            sess["pending_commitment"] = c.model_dump()
            store.set_session(sender, sess)
            await ctx.send(sender, text_msg("Here's the commitment I'd keep. It will ask you before acting:", _review(
                "New commitment", [("When", memory.describe(c.model_dump())), ("Then", "I draft a contract and ask for your yes")],
                {"action": "commit_ok"}, {"action": "noop"}, "Keep it")))

    # ------------------------------------------------------------------ planning

    async def _plan(self, ctx: Context, sender: str, text: str, origin: str = "chat"):
        if not llm.available():
            await ctx.send(sender, text_msg("My reasoning engine isn't connected (set OPENAI_API_KEY). I won't guess."))
            return
        job_id = new_id("job")
        store.save_job(job_id, sender, JobStatus.DRAFT.value, {"outcome": text[:200], "budget_fet": 0})
        store.emit(job_id, "evoryn", "GOAL_RECEIVED", {"text": text[:500], "origin": origin})
        tags = sorted({t for a in catalog() for t in (a["tags"] or [])})
        grants.root(sender, job_id, self.address, [], 0.0)  # planning authority: may consult Guardian, may not spend or contact
        from .. import sanitize

        prompt = (f"Catalog:\n{json.dumps(catalog())}\nMarket capability tags: {tags}\n"
                  f"Connected integrations: {json.dumps([k for k, v in config.capabilities().items() if v])}\n"
                  f"User's saved context: {json.dumps(memory.context_for(sender))}\n"
                  f"Today: {datetime.now():%Y-%m-%d %A}\n\nUser message:\n{text}")
        raw = None
        for attempt in range(2):  # one retry: models occasionally return text that isn't JSON
            try:
                raw = await llm.json_call(PLANNER_SYSTEM, prompt, max_tokens=3500)
                break
            except Exception as e:
                ctx.logger.warning(f"planner attempt {attempt + 1} failed: {type(e).__name__}: {e}")
        if raw is None:
            store.save_job(job_id, sender, JobStatus.CANCELLED.value, {"outcome": text[:200], "budget_fet": 0})
            await ctx.send(sender, text_msg("I couldn't put a plan together just now (the AI service didn't answer cleanly). "
                                            "Nothing was started or charged. Please send that again in a moment."))
            return
        known_skills = {a["skill"] for a in store.agents()}
        raw = sanitize.planner_output(raw, text, known_skills, set(tags))
        if raw["type"] == "chat":
            store.save_job(job_id, sender, JobStatus.CANCELLED.value, {"outcome": text[:200], "budget_fet": 0})
            await ctx.send(sender, text_msg(raw.get("reply") or self._intro()))
            return
        await ctx.send(sender, text_msg("Got it. Drafting an outcome contract and checking who can do it…"))
        review = await self.call(ctx, "guardian", "review contract", {"contract": raw, "user_text": text, "standing": store.standing(sender)}, job_id)
        rd = loads(review.data_json, {}) or {}
        if isinstance(rd.get("plan"), list) and rd["plan"]:
            raw = sanitize.planner_output({**raw, "plan": rd["plan"]}, text, known_skills | {s["skill"] for s in rd["plan"]
                                                                                            if isinstance(s, dict) and str(s.get("skill", "")).startswith("genesis:")}, set(tags))
            if raw["type"] == "chat":
                await ctx.send(sender, text_msg(self._intro()))
                return
        est = sanitize.num(rd.get("estimated_cost"), 0.0, 0, 100)
        budget = max(raw["budget_fet"], round(est * 1.5 + 0.49), 3)
        contract = OutcomeContract(
            job_id=job_id, user_goal=text[:4000], outcome=raw["outcome"],
            success_criteria=[{"criterion_id": f"c{i + 1}", **c} for i, c in enumerate(raw["success_criteria"])],
            scope=raw["scope"], exclusions=raw["exclusions"], budget_fet=budget,
            approvals_required=list(dict.fromkeys(raw["approvals_required"] + [f"Contact {t}" for t in rd.get("targets", []) if isinstance(t, str)])),
            plan=raw["plan"], missing_info=raw["missing_info"], status=JobStatus.AWAITING_CONSENT)
        if any((s.skill or "").startswith("genesis:") for s in contract.plan):
            contract.approvals_required.append("Build a new specialist agent if none can do a step (isolated, tested, from this budget)")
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
            if s.capability and not s.skill:
                bidders = [a for a in store.agents() if s.capability in (a["manifest"].get("capability_tags") or [])]
                prices = [float(a["manifest"].get("price_fet", 0)) for a in bidders] or [1.0]
                crew.append({"skill": f"market:{s.capability}", "name": f"Best bid for {s.capability} ({len(bidders)} bidder{'' if len(bidders) == 1 else 's'})", "price_fet": max(prices)})
                continue
            a = store.agent(s.skill)
            crew.append({"skill": s.skill, "name": a["name"].replace("EVORYN ", "") if a else "New agent (Genesis)",
                         "price_fet": float(a["manifest"].get("price_fet", 0)) if a else 1.5})
        return crew

    @staticmethod
    def _booking_drafts(contract: OutcomeContract, sess: dict) -> list[dict]:
        out = []
        for s in contract.plan:
            if (s.skill or "") == "booker" or s.capability in {"booking", "scheduling"}:
                d = intents.draft_booking(dict(s.inputs or {}), sess.get("details") or {})
                if sess.get("substitution_ok") == d["requested_business"] and d["requested_business"]:
                    d["substitution_approved"] = True
                out.append(d)
        return out[:1]

    async def _send_contract(self, ctx: Context, sender: str, contract: OutcomeContract, updated: str = ""):
        sess = store.get_session(sender)
        drafts = self._booking_drafts(contract, sess)
        sess["intents"] = drafts  # exactly what the card shows is what gets frozen on approval
        store.set_session(sender, sess)
        booking_note = ""
        for d in drafts:
            who = " ".join(x for x in (d.get("attendee_name"), f"<{d['attendee']}>" if d.get("attendee") else "") if x) or "(email needed)"
            booking_note += (f"\n\n**Booking terms you're approving:** {d['service'] or 'appointment'} at **{d['provider_name']}**, for "
                             f"{who}, {intents.describe_window(d)}.")
            if intents.needs_substitution(d):
                booking_note += (f"\n⚠️ **{d['requested_business']}** isn't connected to any booking system I can use. Approving this contract does "
                                 f"NOT book anywhere else. Reply **book demo instead** to separately approve booking with {d['provider_name']}; "
                                 f"otherwise the booking step stops without booking.")
        details = sess.get("details") or {}
        tidy = lambda t: re.sub(r"\{\{\w+\}\}", "(not given)", _sub(t or "", details))
        attendees = {d["attendee"] for d in drafts if d.get("attendee")}
        actions = []
        for a in contract.approvals_required:
            a = tidy(a)
            if a.startswith("Contact booking:") or sanitize.read_only(a) or "(not given)" in a:
                continue  # the booking terms above already show the provider; reading public pages needs no OK
            t = a[len("Contact "):] if a.startswith("Contact ") else ""
            actions.append(f"Send the booking confirmation to {t}" if t in attendees else a)
        if drafts and not any(a.lower().startswith(("book", "submit", "schedule", "reserve")) for a in actions):
            actions.insert(0, f"Book with {drafts[0]['provider_name']} inside the window shown")
        contract = contract.model_copy(update={"outcome": tidy(contract.outcome), "approvals_required": list(dict.fromkeys(actions))})
        crew = self._crew(contract)
        def ext(s):
            a = tidy(s.external_action)
            if drafts and ((s.skill or "") == "booker" or s.capability in {"booking", "scheduling"}):
                return f"book with {drafts[0]['provider_name']} in the window below"
            return a if "(not given)" not in a else ""
        steps = "\n".join(f"{i}. **{c['name']}**: {tidy(s.goal)}" + (f"  _(needs your OK: {ext(s)})_" if s.external_action and ext(s) else "")
                          + (f"  ✓ {len(s.criteria)} check(s)" if s.criteria else "")
                          for i, (s, c) in enumerate(zip(contract.plan, crew), 1))
        note = ""
        issues = [i for i in store.get_session(sender).get("guardian", []) if "removed" in i or "injection" in i or "instructions" in i]
        if issues:
            note += "\n\n**Guardian:** " + "; ".join(issues[:4])
        if updated:  # same contract, one term changed: don't repeat the whole plan
            await ctx.send(sender, text_msg(f"{updated}{booking_note}", cards.contract_review(contract, crew)))
            return
        await ctx.send(sender, text_msg(
            f"**Outcome:** {contract.outcome}\n\n**Plan**\n{steps}\n\n**Budget cap:** {contract.budget_fet:g} FET. Agents get paid only when "
            f"their outcome is verified.{note}{booking_note}", cards.contract_review(contract, crew)))

    async def _details_from_text(self, ctx: Context, sender: str, text: str, sess: dict):
        job = store.get_job(sess["job_id"])
        fields = job["contract"].get("missing_info", [])
        got = await llm.json_call("Map the user's reply to the requested fields. Use null if a field isn't given. Only fill a "
                                  "field with a value of the right kind (a URL for a link, an email address for an email, a "
                                  "name for a name). If the user says something doesn't exist or isn't available, use null "
                                  "for it; never put a sentence where a value belongs.",
                                  f"Fields: {json.dumps(fields)}\nReply: {text}") if llm.available() else {}
        got = got if isinstance(got, dict) else {}
        names = {f.get("name") for f in fields if isinstance(f, dict)}
        if not any(got.get(n) not in (None, "") for n in names):
            # Not an answer to the open question: it's a new request. Drop the half-finished draft and handle it fresh.
            if job:
                store.save_job(sess["job_id"], sender, JobStatus.CANCELLED.value, job["contract"])
            sess["stage"] = "idle"
            store.set_session(sender, sess)
            intent = memory.detect(text)
            if intent:
                return await self._memory(ctx, sender, intent, text, sess)
            return await self._plan(ctx, sender, text)
        await self._on_selection(ctx, sender, {"action": "details", "job_id": sess["job_id"], **got}, sess)

    # ------------------------------------------------------------------ card actions

    async def _on_selection(self, ctx: Context, sender: str, sel: dict, sess: dict):
        action = sel.get("action")
        job_id = sel.get("job_id") or sess.get("job_id")
        if action == "noop":
            sess.pop("pending_commitment", None)
            sess.pop("pending_standing", None)
            store.set_session(sender, sess)
            return await ctx.send(sender, text_msg("OK, nothing saved."))
        if action == "commit_ok" and sess.get("pending_commitment"):
            c = sess.pop("pending_commitment")
            store.save_commitment(c)
            store.set_session(sender, sess)
            store.emit("", "evoryn", "COMMITMENT_SAVED", {"kind": c["kind"]})
            return await ctx.send(sender, text_msg(f"Kept: {memory.describe(c)}. I'll ask before doing anything."))
        if action == "standing_ok" and sess.get("pending_standing"):
            for t in sess.pop("pending_standing"):
                store.add_standing(sender, t)
            store.set_session(sender, sess)
            return await ctx.send(sender, text_msg("Saved as standing approvals. They still appear on every contract."))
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
            grants.root(sender, job_id, self.address, [], 0.0)
            review = await self.call(ctx, "guardian", "review contract", {"contract": c.model_dump(), "user_text": sess.get("user_text", ""),
                                                                           "details": sess.get("details", {}), "standing": store.standing(sender)}, job_id)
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
            if fee > 0:  # payment request first, before any LLM call (ASI:One renders the payment card)
                from .. import money

                ref = "inv_" + uuid4().hex[:20]  # unique per invoice; must appear in the transfer memo
                store.invoice_open(ref, sender, job_id, money.to_atto(fee), str(self.wallet.address()), ttl=900)
                sess["stage"], sess["invoice"] = "payment", ref
                store.set_session(sender, sess)
                await ctx.send(sender, RequestPayment(
                    accepted_funds=[Funds(amount=f"{fee:g}", currency="FET", payment_method="fet_direct")],
                    recipient=str(self.wallet.address()), deadline_seconds=900, reference=ref,
                    description=f"EVORYN outcome contract {job_id}. Put {ref} in the transfer memo."))
                return
            return await self._start(ctx, sender, job_id)
        if action == "approve_substitution":
            if sess.get("stage") != "consent" or job_id != sess.get("job_id"):
                return
            req = next((d["requested_business"] for d in sess.get("intents") or [] if d.get("requested_business")), "")
            if not req:
                return
            sess["substitution_ok"] = req
            store.set_session(sender, sess)
            store.emit(job_id, "evoryn", "SUBSTITUTION_APPROVED", {"instead_of": req})
            job = store.get_job(job_id)
            return await self._send_contract(ctx, sender, OutcomeContract(**job["contract"]),
                                             updated="Okay. Here's the updated contract with that change; approve it to start.")
        if action == "reject":
            sess["stage"] = "idle"
            store.set_session(sender, sess)
            if job_id and (job := store.get_job(job_id)):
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
        if not job_id or sess.get("stage") not in {"running", "consent", "details", "payment"}:
            await ctx.send(sender, text_msg("Nothing is running right now, so there's nothing to stop."))
            return
        store.emit(job_id or "", "evoryn", "CONSENT_REVOKED", {})
        if sess.get("stage") != "running":
            sess["stage"] = "idle"
            store.set_session(sender, sess)
            await ctx.send(sender, text_msg("Cancelled. That contract never started, so nothing was sent or spent."))
            return
        await ctx.send(sender, text_msg("Stopped. No new actions will start; anything already done stays in the receipt."))

    # ------------------------------------------------------------------ execution (durable)

    async def _start(self, ctx: Context, sender: str, job_id: str):
        job = store.get_job(job_id)
        c = OutcomeContract(**job["contract"])
        sess = store.get_session(sender)
        sess["stage"] = "running"
        store.set_session(sender, sess)
        store.kv_set(f"budget:{job_id}", c.budget_fet)
        store.kv_set(f"approved:{job_id}", sorted(set(sess.get("targets", [])) | set(store.standing(sender))))
        store.kv_set(f"jobsess:{job_id}", {"user_text": sess.get("user_text", ""), "details": sess.get("details", {})})
        frozen = intents.freeze(job_id, sess.get("intents") or [])  # the approved terms become immutable here
        if frozen:
            store.emit(job_id, "evoryn", "INTENTS_FROZEN", {"ids": frozen})
        grants.root(sender, job_id, self.address, store.kv_get(f"approved:{job_id}") or [], c.budget_fet)  # the user's yes, as a signed grant
        c.status = JobStatus.RUNNING
        store.save_job(job_id, sender, c.status.value, c.model_dump())
        store.emit(job_id, "evoryn", "CONTRACT_APPROVED", {"budget": c.budget_fet, "approved_targets": store.kv_get(f"approved:{job_id}")})
        crew = ", ".join(x["name"] for x in self._crew(c))
        await ctx.send(sender, text_msg(f"Hired. Crew: {crew}. Updates will land here as each one delivers."))
        await self._run_job(ctx, sender, c)

    async def _run_job(self, ctx: Context, sender: str, c: OutcomeContract):
        if c.job_id in self._live:
            return
        self._live.add(c.job_id)
        try:
            await self._execute(ctx, sender, c)
        except Exception as e:
            from ..sanitize import friendly_error

            ctx.logger.error(traceback.format_exc())
            job = store.get_job(c.job_id) or {}
            store.save_job(c.job_id, sender, JobStatus.FAILED.value, job.get("contract") or {})
            await ctx.send(sender, text_msg(f"I had to stop **{c.outcome}** because of {friendly_error(e)}. Nothing unverified was paid; "
                                            "anything already done is in the receipt. Send the request again to retry."))
        finally:
            self._live.discard(c.job_id)

    async def _resume_all(self, ctx: Context):
        for job in store.jobs_with_status((JobStatus.RUNNING.value,)):
            if not job or job["job_id"].startswith(("direct", "monitor")) or job.get("updated", 0) >= BOOT_TIME \
                    or job["job_id"] in self._live:
                continue  # only jobs interrupted by a previous process
            c = OutcomeContract(**job["contract"])
            store.emit(c.job_id, "evoryn", "JOB_RESUME_SCHEDULED", {})
            await ctx.send(job["user"], text_msg(f"I restarted. Resuming **{c.outcome}** from where it stopped; finished steps won't run again."))
            asyncio.create_task(self._run_job(ctx, job["user"], c))

    async def _execute(self, ctx: Context, sender: str, c: OutcomeContract):
        job_id = c.job_id
        js = store.kv_get(f"jobsess:{job_id}", {}) or {}
        user_doc = js.get("user_text", c.user_goal)
        values = {"USER_DOC": user_doc, **js.get("details", {})}
        runner = JobRunner(job_id, sender)
        runner.ensure_tasks([s.model_dump() for s in c.plan])

        async def step_fn(step: dict, ctx_rows: dict) -> dict:
            inputs = _sub(dict(step.get("inputs") or {}), values)
            inputs.update({"_context": {d: {"summary": r.get("summary"), "data": r.get("data", {})} for d, r in ctx_rows.items()},
                           "request": c.user_goal[:3000], "user_details": js.get("details", {}), "_idem": step["_idem"]})
            skill, cap = step.get("skill") or "", step.get("capability")
            crit = step.get("criteria") or []
            if skill.startswith("genesis:"):
                return await self._genesis_step(ctx, sender, step, inputs, skill.split(":", 1)[1], user_doc, job_id=job_id)
            if cap and not skill:
                res = await self.hire_best(ctx, cap, step["goal"], inputs, job_id, criteria=crit)
            else:
                res = await self.hire(ctx, skill, step["goal"], inputs, job_id, criteria=crit)
            row = self._row(step, res)
            if res.status == V.CAPABILITY_GAP.value:
                d = loads(res.data_json, {}) or {}
                await ctx.send(sender, text_msg(f"🧬 **No agent can do this yet:** {res.summary}\nGenesis is designing one."))
                g = await self._genesis_step(ctx, sender, step, inputs, d.get("capability", step["goal"]), d.get("sample", user_doc),
                                             fields=d.get("fields"), job_id=job_id)
                if g["status"] in DISPLAY_OK and skill and skill not in {"lexicon"} and not cap:
                    res2 = await self.hire(ctx, skill, step["goal"], {**inputs, "coverage": g.get("data", {}).get("fields", {})}, job_id, criteria=crit)
                    row = {**self._row(step, res2), "genesis": g.get("genesis")}
                else:
                    row = g
            if row["status"] in {"rejected", "unverified", V.FAILED.value}:
                row = await self._recover(ctx, sender, step, inputs, row, job_id)
            return row

        sent_lines: set[str] = set()

        async def on_done(step: dict, row: dict):
            row = _norm_row(row)
            icon = {"verified": "✅", "awaiting_external": "⏳", "blocked": "⛔", "rejected": "❌", "unverified": "❔",
                    "failed": "⚠️", "cancelled": "⏹", "needs_reconciliation": "🔁"}.get(row["status"], "•")
            cl = row.get("claims") or {}
            lbl = pay_label(cl.get("payment"), row.get("amount", 0))
            tag = f" · {lbl}" if lbl else ""
            if cl.get("outcome_verified") and not cl.get("target_outcome"):
                tag += " · service done, your goal still waiting on others"
            summary = (row.get("summary") or "").strip() or "finished"
            line = f"{icon} **{row['name']}**: {summary[:600]}{tag}"
            if line in sent_lines:  # the same agent on two steps: say which step, never repeat a line verbatim
                line = f"{icon} **{row['name']}** ({str(step.get('goal') or step.get('step_id'))[:70]}): {summary[:600]}{tag}"
            if line in sent_lines:
                return
            sent_lines.add(line)
            await ctx.send(sender, text_msg(line))

        done = await runner.run(step_fn, on_done, cancelled=lambda: bool(store.kv_get(f"cancel:{job_id}")))
        await self._finish(ctx, sender, c, done)

    async def _recover(self, ctx: Context, sender: str, step: dict, inputs: dict, row: dict, job_id: str) -> dict:
        """Failure handling that changes something: evolve a Genesis agent that got it wrong, or re-bid without the
        agent that failed. Never just re-asks the same agent to try harder."""
        skill = row.get("skill", "")
        a = store.agent(skill) or {}
        m = a.get("manifest", {})
        attempts = [{k: row.get(k) for k in ("skill", "status", "summary")}]
        if a.get("generated") and m.get("archetype") in {"transform", "verifier", "optimizer"} and row["status"] == "unverified":
            text = (row.get("data") or {}).get("input_text") or inputs.get("text") or ""
            await ctx.send(sender, text_msg(f"🧬 {a['name']} got this one wrong. Genesis is evolving a new version against the failing case."))
            ev = await self.hire(ctx, "genesis", f"Evolve {skill}", {"op": "evolve", "skill": skill, "failing_inputs": [{"text": text}]}, job_id)
            if ev.status == V.VERIFIED.value:
                res = await self.hire(ctx, skill, step["goal"], inputs, job_id, criteria=step.get("criteria"))
                new = self._row(step, res)
                new["recovery"] = {"kind": "evolved", "from": attempts, "evolution": ev.summary}
                store.emit(job_id, "evoryn", "RECOVERY", {"step": step["step_id"], "kind": "evolved", "result": new["status"]})
                return new
        tags = m.get("capability_tags") or []
        cap = step.get("capability") or (tags[0] if tags else None)
        exclude = {skill}
        if not step.get("capability") and cap:
            # a named agent failed: only true substitutes (same PRIMARY capability) may take over, never a neighbour
            # that merely shares a secondary tag (a breach lookup is not a device lockdown)
            exclude |= {a["skill"] for a in store.agents() if cap in (a["manifest"].get("capability_tags") or [])
                        and (a["manifest"].get("capability_tags") or [None])[0] != cap}
        if cap and row["status"] in {"rejected", "unverified", V.FAILED.value}:
            res = await self.hire_best(ctx, cap, step["goal"], inputs, job_id, criteria=step.get("criteria"), exclude=exclude)
            if res.status != V.CAPABILITY_GAP.value:
                new = self._row(step, res)
                new["recovery"] = {"kind": "rebid", "excluded": skill, "from": attempts}
                store.emit(job_id, "evoryn", "RECOVERY", {"step": step["step_id"], "kind": "rebid", "excluded": skill, "winner": res.skill, "result": new["status"]})
                await ctx.send(sender, text_msg(f"🔁 {row.get('name')} failed verification. Re-opened bidding without it; **{new['name']}** took the job."))
                return new
        return row

    def _row(self, step: dict, res) -> dict:
        a = store.agent(res.skill) or {}
        data = loads(res.data_json, {}) or {}
        return {"step": step["step_id"], "task_id": res.task_id, "skill": res.skill, "name": (a.get("name") or res.skill).replace("EVORYN ", ""),
                "status": res.status, "summary": res.summary, "price": res.price_fet, "amount": (data.get("_money") or {}).get("amount", 0),
                "data": {k: v for k, v in data.items() if not k.startswith("_")}, "evidence": loads(res.evidence_json, []) or [],
                "claims": data.get("_claims", {}), "outcome": data.get("_outcome", {}), "payment": data.get("_payment", {}),
                "market": data.get("_market")}

    async def _genesis_step(self, ctx: Context, sender: str, step: dict, inputs: dict, capability: str, sample: str,
                            fields: list | None = None, job_id: str = "") -> dict:
        fields = fields or inputs.get("fields") or []
        if not sample:  # no pasted document: give Genesis the user's own words and worked examples to design and test from
            ex = inputs.get("examples")
            sample = "\n".join(x for x in (str(inputs.get("sample") or ""), json.dumps(ex) if ex else "",
                                            str(store.get_session(sender).get("user_text") or "")) if x).strip()
        g = await self.hire(ctx, "genesis", f"Build an agent: {capability}", {"capability": capability, "sample": sample, "fields": fields}, job_id)
        gd = loads(g.data_json, {}) or {}
        if g.status != V.VERIFIED.value or not gd.get("skill"):
            return self._row(step, g)
        man = gd.get("manifest") or {}
        verb = "Reused" if gd.get("reused") else f"Launched ({man.get('archetype', '?')})"
        await ctx.send(sender, text_msg(f"🧬 {verb} **{man.get('name') or gd['skill']}** · `{gd.get('address', '')}`\n{g.summary}"))
        res = await self.hire(ctx, gd["skill"], step["goal"], {**inputs, "text": sample}, job_id, criteria=step.get("criteria"))
        row = self._row(step, res)
        row["genesis"] = {"skill": gd["skill"], "address": gd.get("address"), "reused": gd.get("reused", False), "build_paid": g.price_fet,
                          "archetype": man.get("archetype")}
        if row["status"] in {"rejected", "unverified", V.FAILED.value}:
            row = await self._recover(ctx, sender, step, {**inputs, "text": sample}, row, job_id)
        return row

    async def _finish(self, ctx: Context, sender: str, c: OutcomeContract, done: dict[str, dict]):
        job_id = c.job_id
        rows = [_norm_row(r) for r in done.values()]
        cl = lambda r: r.get("claims") or {}  # noqa: E731
        verified = [f"{r['name']}: {r['summary'][:150]}" for r in rows if r["status"] == V.VERIFIED.value]
        pending = [f"{r['name']}: {r['summary'][:150]}" for r in rows if r["status"] == V.AWAITING_EXTERNAL.value]
        blocked = [f"{r['name']}: {r['summary'][:150]}" for r in rows if r["status"] not in {V.VERIFIED.value, V.AWAITING_EXTERNAL.value}]
        spend = store.job_spend(job_id)
        rails = sorted({p["rail"] for p in store.payments(job_id) if str(p["state"]).startswith("settled")})
        spend["rail"] = ", ".join(rails) or "none"
        money_view = summarize_money(rows)
        claims_summary = {
            "executed": sum(bool(cl(r).get("executed")) for r in rows),
            "provider_confirmed": sum(bool(cl(r).get("provider_confirmed")) for r in rows),
            "outcome_verified": sum(bool(cl(r).get("outcome_verified")) for r in rows),
            "target_outcome": sum(bool(cl(r).get("target_outcome")) for r in rows),
            "paid": money_view["paid_count"], "steps": len(rows), "money": money_view}
        simulated = sorted({f"{r['name']} ({e['kind']})" for r in rows for e in r.get("evidence", []) if e.get("simulated")})
        status = JobStatus.VERIFIED_COMPLETE if rows and not pending and not blocked else (
            JobStatus.PARTIALLY_VERIFIED if verified else (JobStatus.AWAITING_EXTERNAL if pending else JobStatus.BLOCKED))
        c.status = status
        store.save_job(job_id, sender, status.value, c.model_dump())
        sess = store.get_session(sender)
        sess["stage"] = "done"
        sess["results"] = {r.get("task_id", r["step"]): {k: r[k] for k in ("name", "status", "summary", "evidence", "claims") if k in r} for r in rows}
        store.set_session(sender, sess)
        store.emit(job_id, "evoryn", "JOB_CLOSED", {"status": status.value, "claims": claims_summary, "spend": spend})
        try:
            wrap = await llm.text_call(
                "Write a 2 to 4 sentence wrap up for the user. Be concrete. Never claim something is done unless its status is verified; "
                "an email sent is not a problem solved. Say what is waiting on others, what is blocked, and what the user should do next. No hype.",
                json.dumps([{k: r[k] for k in ("name", "status", "summary")} for r in rows])[:6000])
        except Exception:
            wrap = f"{len(verified)} verified, {len(pending)} waiting, {len(blocked)} blocked."
        carousel_rows = [{"task_id": r.get("task_id", r["step"]), "name": r["name"], "status": r["status"], "summary": r["summary"],
                          "paid": r.get("price", 0), "pay_badge": {"settled_onchain": f"{r.get('amount', 0):g} testnet FET",
                                                                    "settled_test": "Stripe test", "settled_simulated": "simulated credit"}.get(
                              str((r.get("claims") or {}).get("payment")), "not paid"),
                          "proof": ", ".join(f"{PROOF_KIND.get(e.get('kind'), e.get('kind'))}: {e.get('check', '?')}" for e in r.get("evidence", [])[:3])}
                         for r in rows]
        mv = money_view
        money = [f"{mv['test_token_transferred']:g} testnet FET paid" if mv["test_token_transferred"] else "",
                 f"{mv['real_fet_paid']:g} FET paid on chain" if config.NETWORK != "testnet" and mv["real_fet_paid"] else "",
                 f"{mv['stripe_test_charges']:g} in Stripe test charges" if mv["stripe_test_charges"] else "",
                 f"{mv['simulated_credits']:g} in simulated credits (no money moved)" if mv["simulated_credits"] else ""]
        money = [m for m in money if m] or ["nothing paid"]
        claims_line = (f"{len(rows)} step{'s' if len(rows) != 1 else ''}: {claims_summary['executed']} done, "
                       f"{claims_summary['provider_confirmed']} confirmed by the provider, {claims_summary['outcome_verified']} verified · "
                       + " · ".join(money))
        headline = {"verified_complete": "Done ✅", "partially_verified": "Partly done", "awaiting_external": "Waiting on others ⏳",
                    "blocked": "Couldn't finish"}.get(status.value, status.value.replace("_", " ").capitalize())
        await ctx.send(sender, text_msg(f"**{headline}.** {wrap}\n\n_{claims_line}_",
                                        cards.outcome_receipt(job_id, c.outcome, verified, pending, blocked, spend, simulated)))
        await ctx.send(sender, text_msg("Tap any agent to see its proof.", cards.crew_carousel(carousel_rows)))

    # ------------------------------------------------------------------ commitments (event driven, consent first)

    async def _tick(self, ctx: Context):
        try:
            await self._recheck_invoices(ctx)
        except Exception:
            ctx.logger.error(traceback.format_exc())
        for c in store.commitments(due_before=time.time()):
            try:
                if c["kind"] == "monitor" and c.get("monitor_skill"):
                    job_id = f"monitor_{c['commitment_id']}_{int(time.time())}"
                    store.save_job(job_id, c["user"], "running", {"outcome": f"Monitor check: {c['goal'][:120]}", "budget_fet": 2})
                    store.kv_set(f"budget:{job_id}", 2.0)
                    grants.root(c["user"], job_id, self.address, [], 2.0)
                    res = await self.hire(ctx, c["monitor_skill"], f"monitor: {c['goal']}", c.get("monitor_inputs") or {}, job_id)
                    verdict = judge(c.get("condition") or [], loads(res.data_json, {}) or {}, loads(res.evidence_json, []) or [], res.status)
                    store.save_job(job_id, c["user"], "verified_complete" if res.status == V.VERIFIED.value else res.status, {"outcome": c["goal"][:120]})
                    store.emit(job_id, "evoryn", "MONITOR_CHECKED", {"met": verdict["passed"], "commitment": c["commitment_id"]})
                    if not verdict["passed"]:
                        memory.reschedule(c, fired=False)
                        continue
                memory.reschedule(c, fired=True)
                store.emit("", "evoryn", "COMMITMENT_FIRED", {"commitment": c["commitment_id"], "kind": c["kind"]})
                await ctx.send(c["user"], text_msg(f"⏰ **Commitment due:** {c['goal']}\nI've drafted a contract. Nothing happens until you approve it."))
                await self._plan(ctx, c["user"], c["goal"], origin="commitment")
            except Exception:
                ctx.logger.error(traceback.format_exc())
                memory.reschedule(c, fired=False)

    # ------------------------------------------------------------------ transparency

    async def _proof(self, ctx: Context, sender: str, task_id: str, job_id: str | None):
        r = (store.get_session(sender).get("results") or {}).get(task_id)
        if not r:
            await ctx.send(sender, text_msg("I don't have that task in this conversation."))
            return
        icon = {"confirmed": "✅", "unconfirmed": "❔", "failed": "❌", "simulated": "🧪"}
        lines = [f"- {_proof_ref(e)} {icon.get(e.get('check'), '')} {e.get('check', '')} {e.get('verified_note', '')}".rstrip()
                 for e in r.get("evidence", [])]
        cl = r.get("claims") or {}
        claims = (f"done {'✓' if cl.get('executed') else '✗'} · provider confirmed {'✓' if cl.get('provider_confirmed') else '✗'} · "
                  f"verified {'✓' if cl.get('outcome_verified') else '✗'}" + (f" · {pay_label(cl.get('payment'))}" if pay_label(cl.get('payment')) else ""))
        await ctx.send(sender, text_msg(f"**{r['name']}** ({r['status']})\n{r['summary']}\n\n_{claims}_\n\n" + ("\n".join(lines) or "_No evidence attached._")))

    async def _proof_all(self, ctx: Context, sender: str, job_id: str):
        res = store.get_session(sender).get("results") or {}
        out = []
        for tid, r in res.items():
            for e in r.get("evidence", [])[:4]:
                out.append(f"- **{r['name']}** {_proof_ref(e)} · {e.get('check', 'unchecked')}")
        await ctx.send(sender, text_msg("**All proof for your last job**\n" + ("\n".join(out) or "_No proof yet: nothing has finished._")))

    async def _ledger(self, ctx: Context, sender: str, job_id: str):
        rows = store.payments(job_id)
        lines = []
        for p in rows:
            tx = p["tx_ref"] or ""
            url = chain.explorer_url(tx) if tx and not tx.startswith("SIM") else ""
            who = ((store.agent(p["payee"]) or {}).get("name") or p["payee"]).replace("EVORYN ", "")
            lines.append(f"- **{who}** {float(p['amount']):g} FET · {pay_label(p['state'])}" + (f" · [proof]({url})" if url else ""))
        spend = store.job_spend(job_id)
        cap = sanitize_num(store.kv_get(f"budget:{job_id}", 0))
        parts = [f"{label} {spend.get(k, 0):g} FET" for k, label in (("settled_onchain", "paid in testnet FET"), ("settled_test", "Stripe test"),
                                                                     ("settled_simulated", "simulated")) if spend.get(k)]
        await ctx.send(sender, text_msg(f"**Money trail** (budget cap {cap:g} FET)\n" + ("\n".join(lines) or "_No payments yet._") +
                                        ("\n\n" + " · ".join(parts) if parts else "")))

    async def _status(self, ctx: Context, sender: str, job_id: str):
        job = store.get_job(job_id) or {}
        rows = store.tasks(job_id)
        icon = {"verified": "✅", "awaiting_external": "⏳", "blocked": "⛔", "rejected": "❌", "unverified": "❔", "failed": "⚠️",
                "running": "🔄", "pending": "•", "cancelled": "⏹"}
        lines = [f"{icon.get(r.get('status'), '•')} {((r.get('step') or {}).get('goal') or r.get('step_id') or 'step')[:90]} · {str(r.get('status') or 'pending').replace('_', ' ')}"
                 for r in rows]
        title = (job.get("contract") or {}).get("outcome") or "your job"
        await ctx.send(sender, text_msg(f"**{title}** · {str(job.get('status') or '').replace('_', ' ')}\n" + ("\n".join(lines) or "_No steps yet._")))

    def _intro(self) -> str:
        names = ", ".join(a["name"].replace("EVORYN ", "") for a in store.agents() if a["skill"] not in INFRA_SKILLS)
        return ("I'm **EVORYN**. You hire me for an outcome, not an answer. I write a contract with a budget cap, you approve it, "
                f"and I hire and pay specialist agents ({names}) only after their work is verified. If no agent can do something, "
                "I build one. Try: *\"My phone was stolen and I fly tomorrow\"* or *\"Is $780 for brakes fair? Get me a better price.\"*")
