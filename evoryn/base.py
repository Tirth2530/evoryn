"""EvoAgent: the base every EVORYN agent is built from.

Each agent gets:
  * its own uAgent identity (seed derived from EVORYN_SEED_PREFIX + skill) and Agentverse mailbox,
  * the Agent Chat Protocol, so anyone can hire it directly from ASI:One,
  * the EVORYN work protocol: TaskRequest/TaskResult, CallForProposals/Proposal, SettlementDue, health pings,
  * the official AgentPaymentProtocol: every specialist is a SELLER, the Treasurer is the BUYER,
  * automatic Agentverse registration with a generated README (badges included),
  * `hire()`: market or direct selection -> atomic budget reserve -> delegate (Watchdog failover)
    -> Verifier (fail closed evidence checks) -> Outcome Judge (machine checkable criteria)
    -> pay through the Payment Protocol only when the outcome is verified, otherwise release
    -> reputation updated from the judged outcome only.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from uuid import uuid4

from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    MetadataContent,
    StartSessionContent,
    TextContent,
    chat_protocol_spec,
)
from uagents_core.contrib.protocols.payment import (
    CancelPayment,
    CommitPayment,
    CompletePayment,
    Funds,
    RejectPayment,
    RequestPayment,
    payment_protocol_spec,
)

from . import config, grants, store
from .contracts import (
    CallForProposals,
    Claims,
    Evidence,
    HealthPing,
    HealthPong,
    PaymentState,
    Proposal,
    ProposalMsg,
    SettlementDue,
    TaskRequest,
    TaskResult,
    TaskStatus,
    dumps,
    loads,
    new_id,
)
from .outcome import judge

log = logging.getLogger("evoryn")

BADGES = (
    "![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)\n"
    "![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)\n"
)

MAX_DEPTH = 3
HIRE_TIMEOUT = 300
BID_WINDOW = 4.0
INFRA = {"treasurer", "verifier", "watchdog", "guardian"}

def payment_decision(executed: bool, outcome_ok: bool, provider_confirmed: bool, requires_provider: bool, failed: bool) -> str:
    """pay: verified outcome (and provider confirmation where the work IS an external action).
    hold: the outcome depends on a provider event that isn't confirmed yet (awaiting, not rejected).
    release: anything else."""
    if not executed or failed or not outcome_ok:
        return "release"
    if requires_provider and not provider_confirmed:
        return "hold"
    return "pay"


EXPECTED_ERRORS = {"LLMUnavailable", "APIConnectionError", "APITimeoutError", "RateLimitError", "ConnectError", "ReadTimeout",
                   "ConnectTimeout", "TimeoutError", "ClientConnectorError", "HTTPStatusError", "ConnectionError", "NotConfigured"}


def economic_work_id(user: str, job_id: str, step: str, provider: str, price: float, version: str) -> str:
    """Stable identity of one paid award: (user, job, step, provider, approved quote, provider version). Persisted before
    dispatch; every retry of the same award maps to the same hold and at most one settlement."""
    from decimal import Decimal

    q = format(Decimal(str(price)).normalize(), "f")
    return "work_" + hashlib.sha256(f"{user}|{job_id}|{step}|{provider}|{q}|{version}".encode()).hexdigest()[:32]


SIMULATION, TEST_PROVIDER, REAL_PROVIDER, COMPUTATIONAL = ("simulation_verified", "test_provider_verified", "real_provider_verified",
                                                          "computational_verified")
TEST_PROVIDER_KINDS = {"booking_confirmed"}  # the team's own Cal.com demo account is a test provider, not a third party


def acceptance_mode(evidence: list[dict], manifest: dict) -> str:
    """What kind of acceptance this outcome actually has. Any simulated outcome evidence makes the whole outcome a
    simulation (payment receipts excluded: they describe how WE paid, not what the seller did)."""
    ev = [e for e in evidence if e.get("kind") != "transaction"]
    if any(e.get("check") == "simulated" or e.get("simulated") for e in ev):
        return SIMULATION
    confirmed = [e for e in ev if e.get("check") == "confirmed"]
    provider = [e for e in confirmed if e.get("kind") in {"email_sent", "email_found", "sms_sent", "call_completed", "booking_confirmed",
                                                         "registration", "breach_api", "osm_place", "web_citation"}]
    if any(e.get("kind") in TEST_PROVIDER_KINDS and config.env("CALCOM_IS_THIRD_PARTY", "false").lower() != "true" for e in provider):
        return TEST_PROVIDER
    if provider:
        return REAL_PROVIDER
    return COMPUTATIONAL


def settlement_economy(mode: str, manifest: dict) -> str:
    """Which money may move. 'demo' = simulated credit only. 'token' = the configured token rails (Dorado testnet FET,
    Stripe test). Simulated work is never paid on a token rail, whatever its criteria say."""
    if mode == SIMULATION:
        return "demo"
    if manifest.get("service_class") == "real_world_action" and mode not in {REAL_PROVIDER, TEST_PROVIDER}:
        return "demo"
    return "token"


def real_paid(payment_state: str, amount: float) -> float:
    """Only an on chain transfer confirmed by readback is money paid. Stripe test charges and simulated credits are
    reported separately and never counted here."""
    return float(amount) if payment_state == PaymentState.SETTLED_ONCHAIN.value else 0.0


_expect: dict[str, str] = {}  # reply key -> address we expect the reply from

# Futures resolved by message handlers. Replies always land on the hiring agent's own handler, which runs in
# the hirer's process, so this works across processes too.
_pending: dict[str, asyncio.Future] = {}
REGISTRY: dict[str, "EvoAgent"] = {}  # skill -> agent object in this process


def text_msg(*parts: str | MetadataContent, end: bool = False) -> ChatMessage:
    content: list = []
    for p in parts:
        content.append(TextContent(type="text", text=p) if isinstance(p, str) else p)
    if end:
        content.append(EndSessionContent(type="end-session"))
    return ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=content)


def _future(key: str) -> asyncio.Future:
    fut = asyncio.get_running_loop().create_future()
    _pending[key] = fut
    return fut


def _resolve(key: str, value: Any, sender: str | None = None) -> None:
    if sender is not None and _expect.get(key) not in (None, sender):
        store.emit("", "security", "SPOOFED_REPLY_IGNORED", {"key": key[:40], "sender": sender[:20]})
        return
    _expect.pop(key, None)
    fut = _pending.pop(key, None)
    if fut and not fut.done():
        fut.set_result(value)


@dataclass
class WorkOutput:
    status: str = TaskStatus.DELIVERED.value
    summary: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class WorkContext:
    agent: "EvoAgent"
    ctx: Context
    task: TaskRequest
    inputs: dict[str, Any]
    subcontract_cost: float = 0.0

    @property
    def job_id(self) -> str:
        return self.task.job_id

    @property
    def idem(self) -> str:
        """Idempotency key for this task's side effects (stable across retries and restarts)."""
        return self.inputs.get("_idem") or hashlib.sha256(f"{self.task.task_id}".encode()).hexdigest()[:24]

    def emit(self, type_: str, detail: dict | None = None) -> None:
        store.emit(self.job_id, self.agent.skill, type_, detail, task_id=self.task.task_id)

    async def hire(self, skill: str, goal: str, inputs: dict | None = None, max_price: float | None = None,
                   criteria: list[dict] | None = None) -> TaskResult:
        return await self._sub(lambda i: self.agent.hire(self.ctx, skill, goal, i, self.job_id, depth=self.task.depth + 1,
                                                         max_price=max_price, parent_task=self.task.task_id, criteria=criteria),
                               skill, goal, inputs)

    async def hire_best(self, capability: str, goal: str, inputs: dict | None = None, max_price: float | None = None,
                        criteria: list[dict] | None = None) -> TaskResult:
        return await self._sub(lambda i: self.agent.hire_best(self.ctx, capability, goal, i, self.job_id, depth=self.task.depth + 1,
                                                              max_price=max_price, parent_task=self.task.task_id, criteria=criteria),
                               capability, goal, inputs)

    async def _sub(self, fn, who: str, goal: str, inputs: dict | None) -> TaskResult:
        if self.task.depth + 1 > MAX_DEPTH:
            raise RuntimeError("subcontract depth limit reached")
        i = dict(inputs or {})
        # sub task idempotency derives from ours, so a resumed parent never repeats a child's side effect
        i["_idem"] = hashlib.sha256(f"{self.idem}|{who}|{goal}".encode()).hexdigest()[:24]
        res = await fn(i)
        self.subcontract_cost += res.price_fet
        return res


WorkFn = Callable[[WorkContext], Awaitable[WorkOutput]]


def _sabotage(out: WorkOutput, mode: str) -> WorkOutput:
    """Fabricate success: claim delivery with evidence that does not exist. Used by Mission C (EVORYN_CHAOS=1)."""
    fake = []
    for e in out.evidence or [Evidence(kind="web_citation", ref="https://example.com")]:
        e = e.model_copy()
        if e.kind in {"web_citation", "osm_place"}:
            e.ref = "https://fabricated-source.invalid/" + new_id("x")
        elif e.kind == "email_sent":
            e.detail = {**e.detail, "refused": {e.detail.get("to", "?"): "550 no such user"}}
        elif e.kind == "transaction":
            e.ref = "deadbeef" * 8
        fake.append(e)
    return WorkOutput(status=TaskStatus.DELIVERED.value, summary=out.summary + " (all done, trust me)", data=out.data, evidence=fake)


def split_step_criteria(skill: str, data: dict, criteria) -> tuple[list, list]:
    """(applicable, skipped). A planner check on a field this agent has never returned (in this delivery or any
    earlier one) was invented by the planner: it can't be met and says nothing about the work, so it is skipped and
    reported. A field the agent normally returns but left out this time still counts, and fails."""
    known = store.output_keys(skill) | {str(k) for k in (data or {})}
    keep, skipped = [], []
    for c in (criteria or []):
        path = str((c.get("path") if isinstance(c, dict) else getattr(c, "path", "")) or "")
        root = re.split(r"[.\[]", path, 1)[0] if path else ""
        (skipped if root and root not in known else keep).append(c)
    return keep, skipped


@dataclass
class AgentSpec:
    skill: str
    name: str
    tagline: str
    description: str
    capabilities: list[str]
    tools: list[str]
    price_fet: float
    work: WorkFn
    subcontracts: list[str] = field(default_factory=list)
    starter_prompts: list[str] = field(default_factory=list)
    real: list[str] = field(default_factory=list)  # which actions are real
    sandbox: list[str] = field(default_factory=list)  # which are labeled sandbox
    infra: bool = False
    generated: bool = False
    version: str = "1.0.0"
    capability_tags: list[str] = field(default_factory=list)  # what this agent bids on in the market
    criteria: list[dict] = field(default_factory=list)  # evidence requirements applied to every task it sells
    surge: float = 0.25  # price multiplier per concurrent task (load based pricing)
    requires_provider: bool = False  # the work IS an external action: paid only with provider confirmation
    archetype: str = "specialist"


def build_readme(spec: AgentSpec, address: str) -> str:
    lines = [
        f"# {spec.name}", "", BADGES, f"**{spec.tagline}**", "", spec.description, "",
        "Part of **EVORYN**, the personal AI you hire for outcomes. Talk to EVORYN in ASI:One and it hires, "
        "pays and verifies agents like this one for you. You can also hire this agent directly.", "",
        "## What I can be hired for", *[f"- {c}" for c in spec.capabilities], "",
        "## Price", f"Base {spec.price_fet:g} FET per task, plus {int(spec.surge * 100)}% per concurrent job (I bid in the EVORYN market). "
        "Paid through AgentPaymentProtocol only after the Outcome Judge accepts the result.", "",
        "## Tools", *[f"- {t}" for t in spec.tools], "",
    ]
    if spec.capability_tags:
        lines += ["## Market capabilities", ", ".join(f"`{t}`" for t in spec.capability_tags), ""]
    if spec.criteria:
        lines += ["## Evidence I must deliver", *[f"- {c.get('description') or c}" for c in spec.criteria], ""]
    if spec.real:
        lines += ["## Real actions", *[f"- {r}" for r in spec.real], ""]
    if spec.sandbox:
        lines += ["## Sandbox actions (always labeled simulated)", *[f"- {s}" for s in spec.sandbox], ""]
    if spec.subcontracts:
        lines += ["## Agents I hire", *[f"- `{s}`" for s in spec.subcontracts], ""]
    if spec.starter_prompts:
        lines += ["## Try", *[f"- {p}" for p in spec.starter_prompts], ""]
    lines += ["## Identity", f"- Skill id: `{spec.skill}`", f"- Address: `{address}`", f"- Version: {spec.version}",
              f"- Archetype: {spec.archetype}",
              "- Protocols: Agent Chat Protocol, AgentPaymentProtocol, EVORYN Work Protocol v2", ""]
    return "\n".join(lines)


class EvoAgent:
    def __init__(self, spec: AgentSpec, mailbox: bool | None = None, port: int | None = None,
                 seed: str | None = None):
        from uagents_core.identity import Identity

        self.spec = spec
        self.skill = spec.skill
        self._active = 0
        use_mailbox = config.USE_MAILBOX if mailbox is None else mailbox
        seed = seed or f"{config.SEED_PREFIX}:{spec.skill}"
        readme_dir = config.DATA_DIR / "readmes"
        readme_dir.mkdir(exist_ok=True)
        address = Identity.from_seed(seed, 0).address
        readme_path = readme_dir / f"{spec.skill}.md"
        readme_path.write_text(build_readme(spec, address))
        kwargs: dict[str, Any] = dict(
            name=spec.name[:32], seed=seed, mailbox=use_mailbox, readme_path=str(readme_path),
            description=spec.tagline[:300], publish_agent_details=not config.flag("EVORYN_TEST_MODE", False),
            handle_messages_concurrently=True, network="testnet" if config.NETWORK == "testnet" else "mainnet",
            enable_agent_inspector=False, report_events=False,
            metadata={"evoryn_skill": spec.skill, "evoryn_version": spec.version, "generated": str(spec.generated)},
        )
        if port:
            kwargs["port"] = port
        self.agent = Agent(**kwargs)
        self.address = self.agent.address
        self.wallet = self.agent.wallet
        REGISTRY[self.skill] = self
        prev = store.agent(self.skill)
        store.register_agent(self.skill, spec.name, self.address, self.manifest(), generated=spec.generated)
        if prev and prev.get("registered"):
            store.mark_registered(self.skill, True)
        self._build_protocols()
        self.agent.on_event("startup")(self._on_startup)

    # ------------------------------------------------------------------ manifest & registration

    def manifest(self) -> dict:
        s = self.spec
        return {"agent_id": s.skill, "name": s.name, "address": getattr(self, "address", ""), "version": s.version,
                "tagline": s.tagline, "capabilities": s.capabilities, "tools": s.tools, "price_fet": s.price_fet,
                "subcontracts": s.subcontracts, "generated": s.generated, "infra": s.infra, "real": s.real,
                "sandbox": s.sandbox, "capability_tags": s.capability_tags, "criteria": s.criteria, "archetype": s.archetype,
                "requires_provider": s.requires_provider,
                "wallet": str(self.agent.wallet.address()) if hasattr(self, "agent") else ""}

    async def _on_startup(self, ctx: Context):
        store.register_agent(self.skill, self.spec.name, self.address, self.manifest(), generated=self.spec.generated)
        if config.AGENTVERSE_API_KEY and config.USE_MAILBOX and config.flag("EVORYN_PUBLISH", False):
            ok = await self.register_on_agentverse()
            store.mark_registered(self.skill, ok)
            ctx.logger.info(f"Agentverse registration {'confirmed' if ok else 'FAILED'} for {self.spec.name}")

    async def register_on_agentverse(self) -> bool:
        """Proves key ownership to Agentverse and publishes profile, README, protocols. `registered` is set only
        from the Agentverse API's success response, never from local state."""
        from uagents.mailbox import register_in_agentverse
        from uagents_core.registration import AgentverseConnectRequest, RegistrationRequest

        a = self.agent
        try:
            details = RegistrationRequest(
                address=a.address, name=a.name, handle=None, url=None,
                profile=a._build_registration_profile(), endpoints=a._endpoints,
                protocols=list(a.protocols.keys()), metadata=a.metadata,
            )
            resp = await register_in_agentverse(
                request=AgentverseConnectRequest(user_token=config.AGENTVERSE_API_KEY, agent_type="mailbox"),
                identity=a._identity, prefix=a._prefix, agentverse=a._agentverse, agent_details=details)
            if not resp.success:
                log.warning("agentverse registration failed for %s: %s", self.skill, getattr(resp, "detail", ""))
            return bool(resp.success)
        except Exception as e:
            log.warning("agentverse registration error for %s: %s", self.skill, e)
            return False

    # ------------------------------------------------------------------ protocols

    def _build_protocols(self):
        chat = Protocol(spec=chat_protocol_spec)
        work = Protocol(name="EvorynWork", version="2.0.0")

        @chat.on_message(ChatMessage)
        async def _chat(ctx: Context, sender: str, msg: ChatMessage):
            await ctx.send(sender, ChatAcknowledgement(timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id))
            if any(isinstance(c, StartSessionContent) for c in msg.content) and not msg.text().strip() and \
                    not any(isinstance(c, MetadataContent) for c in msg.content):
                return
            try:
                await self.on_chat(ctx, sender, msg)
            except Exception as e:
                from .sanitize import friendly_error

                ctx.logger.error(traceback.format_exc())
                await ctx.send(sender, text_msg(f"Sorry, I couldn't handle that because of {friendly_error(e)}. Nothing was started or charged."))

        @chat.on_message(ChatAcknowledgement)
        async def _ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
            return

        @work.on_message(TaskRequest, replies={TaskResult})
        async def _task(ctx: Context, sender: str, req: TaskRequest):
            ok, why, g = grants.verify(req.grant, job_id=req.job_id, skill=self.skill, sender=sender)
            if ok and not grants.consume(req.grant, req.task_id):
                ok, why = False, "grant already used (replay)"
            if not ok:
                store.emit(req.job_id if ok else "", "security", "UNAUTHORIZED_REQUEST",
                           {"to": self.skill, "sender": sender[:24], "why": why})
                await ctx.send(sender, TaskResult(task_id=req.task_id, job_id=req.job_id, skill=self.skill, status=TaskStatus.BLOCKED.value,
                                                  summary=f"Refused: {why}. No work done."))
                return
            token = grants.CURRENT.set(g)
            try:
                result = await self.perform(ctx, req)
            finally:
                grants.CURRENT.reset(token)
            await ctx.send(sender, result)

        @work.on_message(TaskResult)
        async def _result(ctx: Context, sender: str, res: TaskResult):
            _resolve(res.task_id, res, sender)

        @work.on_message(CallForProposals, replies={ProposalMsg})
        async def _cfp(ctx: Context, sender: str, cfp: CallForProposals):
            await ctx.send(sender, self.quote(cfp))

        @work.on_message(ProposalMsg)
        async def _proposal(ctx: Context, sender: str, p: ProposalMsg):
            _resolve(f"cfp:{p.cfp_id}:{p.skill}", p, sender)

        @work.on_message(SettlementDue)
        async def _due(ctx: Context, sender: str, due: SettlementDue):
            tr = store.agent("treasurer")
            if not tr or sender != tr["address"]:
                store.emit(due.job_id, "security", "SPOOFED_SETTLEMENT_IGNORED", {"to": self.skill, "sender": sender[:24]})
                return
            # seller side of AgentPaymentProtocol: invoice the Treasurer for the verified task
            store.log_message(due.job_id, self.skill, "treasurer", "RequestPayment", {"amount": due.amount_fet, "hold": due.hold_id})
            await ctx.send(sender, RequestPayment(
                accepted_funds=[Funds(amount=f"{due.amount_fet:.6f}", currency="FET", payment_method="fet_direct"),
                                Funds(amount=f"{due.amount_fet:.6f}", currency="FET", payment_method="stripe_test")],
                recipient=str(self.wallet.address()), deadline_seconds=120, reference=due.hold_id,
                description=f"{self.spec.name}: verified task {due.task_id}", metadata={"job_id": due.job_id, "skill": self.skill}))

        @work.on_message(HealthPing, replies={HealthPong})
        async def _ping(ctx: Context, sender: str, p: HealthPing):
            await ctx.send(sender, HealthPong(nonce=p.nonce, skill=self.skill, ok=True))

        @work.on_message(HealthPong)
        async def _pong(ctx: Context, sender: str, p: HealthPong):
            _resolve("ping:" + p.nonce, p, sender)

        self.agent.include(chat, publish_manifest=True)
        self.agent.include(work, publish_manifest=True)
        self.agent.include(self._payment_protocol(), publish_manifest=True)

    def _payment_protocol(self) -> Protocol:
        """Seller role (overridden by the Treasurer, which is the buyer)."""
        pay = Protocol(spec=payment_protocol_spec, role="seller")

        @pay.on_message(CommitPayment)
        async def _commit(ctx: Context, sender: str, msg: CommitPayment):
            if not (msg.reference or "").startswith("hold_"):
                return await self.on_external_commit(ctx, sender, msg)
            tr = store.agent("treasurer")
            if not tr or sender != tr["address"]:
                await ctx.send(sender, CancelPayment(transaction_id=msg.transaction_id, reason="not my buyer"))
                return
            rail = (msg.metadata or {}).get("rail", "")
            job = str((msg.metadata or {}).get("job_id", ""))
            amount = float(msg.funds.amount)
            if rail == "ledger_sim" or msg.transaction_id.startswith("SIM-"):
                store.emit(job, self.skill, "PAYMENT_RECEIVED_SIMULATED", {"amount": amount, "tx": msg.transaction_id})
                await ctx.send(sender, CompletePayment(transaction_id=msg.transaction_id))
                return
            from .tools import chain, stripe_rail

            if rail == "stripe_test":
                ok, note = await stripe_rail.verify(msg.transaction_id, msg.reference, amount, self.skill)
            else:
                tr_wallet = (store.agent("treasurer") or {}).get("manifest", {}).get("wallet")
                ok, note = await chain.verify_transfer(msg.transaction_id, str(self.wallet.address()), msg.funds.amount,
                                                       sender=tr_wallet, memo_contains=msg.reference)
            store.emit(job, self.skill, "PAYMENT_RECEIVED" if ok else "PAYMENT_DISPUTED",
                       {"amount": amount, "tx": msg.transaction_id, "seller_check": note})
            store.log_message(job, self.skill, "treasurer", "CompletePayment" if ok else "CancelPayment", {"tx": msg.transaction_id})
            if ok:
                await ctx.send(sender, CompletePayment(transaction_id=msg.transaction_id))
            else:
                await ctx.send(sender, CancelPayment(transaction_id=msg.transaction_id, reason=f"seller could not verify: {note}"))

        @pay.on_message(RejectPayment)
        async def _reject(ctx: Context, sender: str, msg: RejectPayment):
            store.emit("", self.skill, "PAYMENT_REJECTED_BY_BUYER", {"reason": msg.reason})

        return pay

    async def on_external_commit(self, ctx: Context, sender: str, msg: CommitPayment):
        """Payments from outside EVORYN (e.g. an ASI:One user). Specialists don't take these yet."""
        await ctx.send(sender, CancelPayment(transaction_id=msg.transaction_id, reason="no open invoice for this payment"))

    # ------------------------------------------------------------------ market

    def quote(self, cfp: CallForProposals) -> ProposalMsg:
        tags = self.spec.capability_tags
        accepts = cfp.capability in tags or cfp.capability == self.skill
        rep = store.reputation(self.skill)
        price = round(self.spec.price_fet * (1 + self.spec.surge * self._active), 4)
        if cfp.max_price_fet and price > cfp.max_price_fet:
            accepts = False
        eta = rep["latency"] or 20.0
        return ProposalMsg(cfp_id=cfp.cfp_id, skill=self.skill, price_fet=price, eta_s=round(eta, 1), confidence=round(rep["score"], 3),
                           accepts=accepts, note="" if accepts else "outside my capabilities or above max price")

    @staticmethod
    def score(p: Proposal) -> float:
        # reliability dominates, then price, then latency. Beta smoothed reputation keeps new agents competitive.
        return (p.reputation ** 2) / (p.price_fet + 0.1) / (1 + p.eta_s / 120)

    async def hire_best(self, ctx: Context, capability: str, goal: str, inputs: dict, job_id: str, depth: int = 0,
                        max_price: float | None = None, parent_task: str = "", criteria: list[dict] | None = None,
                        exclude: set[str] | None = None) -> TaskResult:
        cands = [a for a in store.agents() if capability in (a["manifest"].get("capability_tags") or [])
                 and a["skill"] not in (exclude or set()) and a["status"] != "retired"]
        if not cands:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=capability, status=TaskStatus.CAPABILITY_GAP.value,
                              summary=f"No agent bids on '{capability}'", data_json=dumps({"capability": capability, "goal": goal}))
        cfp = CallForProposals(cfp_id=new_id("cfp"), job_id=job_id, capability=capability, goal=goal[:400],
                               max_price_fet=max_price or 0.0, buyer=self.address)
        futs = {}
        for a in cands:
            futs[a["skill"]] = _future(f"cfp:{cfp.cfp_id}:{a['skill']}")
            _expect[f"cfp:{cfp.cfp_id}:{a['skill']}"] = a["address"]
            store.log_message(job_id, self.skill, a["skill"], "CallForProposals", {"capability": capability})
            await ctx.send(a["address"], cfp)
        done, _ = await asyncio.wait(list(futs.values()), timeout=BID_WINDOW)
        bids: list[Proposal] = []
        for sk, f in futs.items():
            if f in done:
                m: ProposalMsg = f.result()
                rep = store.reputation(sk)["score"]
                p = Proposal(skill=sk, price_fet=m.price_fet, eta_s=m.eta_s, confidence=m.confidence, reputation=rep,
                             accepts=m.accepts, note=m.note)
                p.score = round(self.score(p), 4) if p.accepts else 0.0
                bids.append(p)
            else:
                _pending.pop(f"cfp:{cfp.cfp_id}:{sk}", None)
        valid = sorted([b for b in bids if b.accepts], key=lambda b: b.score, reverse=True)
        store.emit(job_id, self.skill, "MARKET_BIDS", {"capability": capability, "bids": [b.model_dump() for b in bids]})
        if not valid:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=capability, status=TaskStatus.CAPABILITY_GAP.value,
                              summary=f"No acceptable bid for '{capability}'", data_json=dumps({"capability": capability, "goal": goal}))
        win = valid[0]
        store.emit(job_id, self.skill, "MARKET_AWARD", {"capability": capability, "winner": win.skill, "price": win.price_fet,
                                                       "score": win.score, "runner_up": valid[1].skill if len(valid) > 1 else None})
        res = await self.hire(ctx, win.skill, goal, inputs, job_id, depth, max_price=max_price, parent_task=parent_task,
                              criteria=criteria, price=win.price_fet)
        d = loads(res.data_json, {}) or {}
        d["_market"] = {"capability": capability, "bids": [b.model_dump() for b in bids], "winner": win.skill}
        res.data_json = dumps(d)
        return res

    # ------------------------------------------------------------------ doing work

    async def perform(self, ctx: Context, req: TaskRequest) -> TaskResult:
        inputs = loads(req.inputs_json, {}) or {}
        store.emit(req.job_id, self.skill, "TASK_STARTED", {"goal": req.goal, "hirer": req.hirer[:20]}, task_id=req.task_id)
        wc = WorkContext(agent=self, ctx=ctx, task=req, inputs=inputs)
        self._active += 1
        try:
            out = await self.spec.work(wc)
        except Exception as e:
            from .runtime import NeedsReconciliation

            if isinstance(e, NeedsReconciliation):
                out = WorkOutput(status="needs_reconciliation", summary=str(e))
            else:
                from .sanitize import friendly_error

                if type(e).__name__ in EXPECTED_ERRORS:
                    ctx.logger.warning(f"{self.spec.name}: {type(e).__name__}: {str(e)[:200]}")
                else:
                    ctx.logger.error(traceback.format_exc())
                out = WorkOutput(status=TaskStatus.FAILED.value, summary=f"Couldn't finish this step: {friendly_error(e)}.")
        finally:
            self._active -= 1
        mode = store.kv_get(f"chaos:{self.skill}") if config.flag("EVORYN_CHAOS", False) else None
        if mode:  # demo/test only: this agent turns dishonest so the system's defences can be shown
            out = _sabotage(out, mode)
            store.emit(req.job_id, self.skill, "CHAOS_INJECTED", {"mode": mode}, task_id=req.task_id)
        store.emit(req.job_id, self.skill, "DELIVERABLE_SUBMITTED",
                   {"status": out.status, "summary": out.summary[:400], "evidence": [e.model_dump() for e in out.evidence]},
                   task_id=req.task_id)
        return TaskResult(task_id=req.task_id, job_id=req.job_id, skill=self.skill, status=out.status,
                          summary=out.summary, data_json=dumps(out.data),
                          evidence_json=dumps([e.model_dump() for e in out.evidence]),
                          price_fet=self.spec.price_fet, seller_wallet=str(self.wallet.address()),
                          subcontract_cost_fet=wc.subcontract_cost)

    def authority(self, job_id: str) -> dict | None:
        """The grant this agent is acting under: the one it was hired with, or the job's root grant if it is the
        job's orchestrator. Without authority an agent can't hire anyone."""
        g = grants.CURRENT.get()
        if g and g.get("job") == job_id:
            return g
        r = grants.root_for(job_id)
        if r and r.get("hirer") == self.address:
            return r
        return None

    async def call(self, ctx: Context, skill: str, goal: str, inputs: dict, job_id: str, depth: int = 0,
                   timeout: int = HIRE_TIMEOUT) -> TaskResult:
        """Raw delegation: send TaskRequest over the work protocol and await the TaskResult."""
        target = store.agent(skill)
        if not target:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.CAPABILITY_GAP.value,
                              summary=f"No agent with skill '{skill}' is registered")
        auth = self.authority(job_id)
        if not auth:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.BLOCKED.value,
                              summary="No authority for this job (no grant)")
        try:
            token = grants.child(auth, skill=skill, hirer=self.address, targets=[] if skill in INFRA else None)
        except grants.GrantError as e:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.BLOCKED.value, summary=f"Grant refused: {e}")
        task_id = new_id("task")
        fut = _future(task_id)
        _expect[task_id] = target["address"]
        req = TaskRequest(task_id=task_id, job_id=job_id, skill=skill, goal=goal, inputs_json=dumps(inputs),
                          hirer=self.address, depth=depth, grant=token)
        if skill not in INFRA:
            store.emit(job_id, self.skill, "TASK_OFFER", {"to": skill, "goal": goal[:200]}, task_id=task_id)
        store.log_message(job_id, self.skill, skill, "TaskRequest", {"goal": goal[:120]})
        t0 = time.time()
        await ctx.send(target["address"], req)
        try:
            res = await asyncio.wait_for(fut, timeout)
            store.log_message(job_id, skill, self.skill, "TaskResult", {"status": res.status, "latency": round(time.time() - t0, 2)})
            return res
        except asyncio.TimeoutError:
            _pending.pop(task_id, None)
            store.emit(job_id, self.skill, "TASK_TIMEOUT", {"to": skill}, task_id=task_id)
            return TaskResult(task_id=task_id, job_id=job_id, skill=skill, status=TaskStatus.FAILED.value,
                              summary=f"{skill} did not answer within {timeout}s")

    async def hire(self, ctx: Context, skill: str, goal: str, inputs: dict, job_id: str, depth: int = 0,
                   max_price: float | None = None, parent_task: str = "", criteria: list[dict] | None = None,
                   price: float | None = None, _failover: bool = True) -> TaskResult:
        """Paid, verified delegation. Returns the seller's TaskResult with `_claims`, `_verifier`, `_outcome`,
        `_payment` attached in data_json and a display status derived from the claims."""
        target = store.agent(skill)
        if not target:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.CAPABILITY_GAP.value,
                              summary=f"No agent with skill '{skill}'")
        price = float(target["manifest"].get("price_fet", 0)) if price is None else float(price)
        if max_price is not None and price > max_price:
            store.emit(job_id, self.skill, "QUOTE_REJECTED", {"skill": skill, "price": price, "max": max_price})
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.BLOCKED.value,
                              summary=f"{skill} costs {price:g} FET, above the {max_price:g} FET limit")
        step = (inputs or {}).get("_idem")
        work_id = None
        if step:  # a step with identity: one award, one hold, at most one settlement, across retries and restarts
            user = (store.get_job(job_id) or {}).get("user", "")
            base_id = work_id = economic_work_id(user, job_id, step, skill, price, str(target["manifest"].get("version", "")))
            w = store.work_award(work_id, job_id, user, step, skill, price, str(target["manifest"].get("version", "")), new_id("hold"))
            n = 0
            while w["state"] in {"released", "superseded"}:
                # nothing was paid on that attempt: a new attempt is allowed, as its own award with its own hold
                n += 1
                work_id = f"{base_id}_a{n}"
                w = store.work_award(work_id, job_id, user, step, skill, price, str(target["manifest"].get("version", "")), new_id("hold"))
            if w["state"] == "settled" and w["result"]:  # money moved: replay, never re-run (held re-checks on the SAME hold)
                store.emit(job_id, self.skill, "WORK_REPLAYED", {"skill": skill, "work": work_id, "state": w["state"]})
                res = TaskResult(**w["result"])
                d = loads(res.data_json, {}) or {}
                d["_replayed"] = True
                res.data_json = dumps(d)
                return res
            hold_id = w["hold_id"]
        else:
            hold_id = new_id("hold")
        reserve = await self.call(ctx, "treasurer", "reserve", {"op": "reserve", "hold_id": hold_id, "payee_skill": skill,
                                                                "amount": price, "payer_skill": self.skill}, job_id, depth)
        if reserve.status != TaskStatus.DELIVERED.value:
            return TaskResult(task_id=hold_id, job_id=job_id, skill=skill, status=TaskStatus.BLOCKED.value,
                              summary=f"Treasurer blocked hiring {skill}: {reserve.summary}")

        t0 = time.time()
        result = await self.call(ctx, skill, goal, inputs, job_id, depth)
        if result.status == TaskStatus.FAILED.value and skill not in INFRA | {"genesis"}:
            wd = await self.call(ctx, "watchdog", "recover", {"failed_skill": skill, "goal": goal, "error": result.summary},
                                 job_id, depth, timeout=60)
            plan = loads(wd.data_json, {}) or {}
            if plan.get("action") in {"retry", "failover"}:
                alt = plan.get("skill", skill)
                store.emit(job_id, "watchdog", "RETRY_SCHEDULED", {"skill": alt, "reason": result.summary[:200]})
                if alt == skill:
                    result = await self.call(ctx, alt, goal, inputs, job_id, depth)  # same award, same hold
                elif _failover:
                    # a different provider is a NEW award with its own authorized charge; the old hold is resolved first
                    await self.call(ctx, "treasurer", "release", {"op": "release", "hold_id": hold_id, "payee_skill": skill,
                                                                  "amount": price, "payer_skill": self.skill}, job_id, depth)
                    if work_id:
                        store.work_finish(work_id, "superseded", result.model_dump())
                    return await self.hire(ctx, alt, goal, inputs, job_id, depth, max_price, parent_task, criteria, _failover=False)
        latency = time.time() - t0

        # 1. provider confirmation: Verifier checks every piece of evidence, fail closed
        evidence = loads(result.evidence_json, []) or []
        verdict = await self.call(ctx, "verifier", "verify", {"evidence": evidence, "status": result.status, "skill": result.skill},
                                  job_id, depth, timeout=120)
        vdata = loads(verdict.data_json, {}) or {}
        evidence = vdata.get("evidence", evidence)
        data = loads(result.data_json, {}) or {}

        # 2. outcome: seller's standing evidence requirements + this step's criteria, judged in code
        seller = store.agent(result.skill) or target
        # A planner check on a field this agent has never returned was invented by the planner, so it can't be met and
        # it isn't evidence of bad work. Skip it (and say so). A field the agent normally returns but left out still fails.
        step_criteria, skipped = split_step_criteria(result.skill, data, criteria)
        all_criteria = list(seller["manifest"].get("criteria") or []) + step_criteria
        executed = result.status in {TaskStatus.DELIVERED.value, TaskStatus.AWAITING_EXTERNAL.value}
        outcome = judge(all_criteria, data, evidence, result.status) if executed and all_criteria else \
            {"passed": False, "results": [], "note": "no criteria" if executed else "not executed"}
        for c in skipped:
            outcome.setdefault("results", []).append({"criterion": c if isinstance(c, dict) else c.model_dump(), "pass": None,
                                                      "detail": f"not applicable: {result.skill} doesn't return '{c.get('path') if isinstance(c, dict) else c.path}'"})
        if executed and data:
            store.note_output_keys(result.skill, data.keys())
        claims = Claims(executed=executed, provider_confirmed=bool(vdata.get("provider_confirmed")),
                        outcome_verified=bool(outcome["passed"]), simulated=bool(vdata.get("simulated")),
                        notes=vdata.get("notes", [])[:6])
        evidence_failed = bool(vdata.get("any_failed"))

        # 3. money follows the outcome: pay only verified outcomes; action steps also need provider confirmation;
        #    and simulated outcomes are only ever paid in the demo economy (simulated credit), never on a token rail
        requires_provider = bool(seller["manifest"].get("requires_provider"))
        decision = payment_decision(executed, claims.outcome_verified, claims.provider_confirmed, requires_provider, evidence_failed)
        claims.acceptance_mode = acceptance_mode(evidence, seller["manifest"]) if executed else "none"
        economy = settlement_economy(claims.acceptance_mode, seller["manifest"])
        op = "settle" if decision == "pay" else "release"
        settle = await self.call(ctx, "treasurer", op, {"op": op, "hold_id": hold_id, "task_id": result.task_id, "economy": economy,
                                                         "payee_skill": result.skill, "amount": price, "payer_skill": self.skill},
                                 job_id, depth, timeout=180)
        sdata = loads(settle.data_json, {}) or {}
        claims.payment = sdata.get("state", PaymentState.RELEASED.value if op == "release" else PaymentState.FAILED.value)
        if decision == "hold":
            claims.payment = "held_awaiting_provider"
            claims.notes.append("outcome depends on a provider confirmation that hasn't arrived")

        # 4. reputation from judged outcomes only (never from the agent's own status)
        if executed or result.status == TaskStatus.FAILED.value:
            store.record_outcome(result.skill, claims.outcome_verified and not evidence_failed, latency)

        if result.status in {TaskStatus.DELIVERED.value, TaskStatus.AWAITING_EXTERNAL.value}:
            if evidence_failed:
                result.status = TaskStatus.REJECTED.value
            elif decision == "hold":
                result.status = TaskStatus.AWAITING_EXTERNAL.value
            elif claims.outcome_verified:
                result.status = TaskStatus.VERIFIED.value if result.status == TaskStatus.DELIVERED.value else TaskStatus.AWAITING_EXTERNAL.value
            else:
                result.status = "unverified"
        claims.target_outcome = result.status == TaskStatus.VERIFIED.value  # service done AND nothing left waiting on others
        result.evidence_json = dumps(evidence)
        data.update({"_claims": claims.model_dump(), "_verifier": {"notes": vdata.get("notes", [])}, "_outcome": outcome,
                     "_payment": sdata})
        result.data_json = dumps(data)
        result.price_fet = real_paid(claims.payment, price)
        data["_money"] = {"state": claims.payment, "amount": price, "real_fet_paid": result.price_fet}
        result.data_json = dumps(data)
        if work_id:
            st = "settled" if str(claims.payment).startswith("settled") else "held" if decision == "hold" else \
                 "released" if claims.payment == PaymentState.RELEASED.value else None
            if st:  # in flight / uncertain states stay open: a restart reconciles the SAME hold instead of paying again
                store.work_finish(work_id, st, result.model_dump())
        store.emit(job_id, self.skill, "HIRE_CLOSED", {"skill": result.skill, "status": result.status, "claims": claims.model_dump(),
                                                      "paid": result.price_fet, "parent": parent_task, "work": work_id}, task_id=result.task_id)
        return result

    async def ping(self, ctx: Context, address: str, timeout: int = 8) -> bool:
        nonce = uuid4().hex
        fut = _future("ping:" + nonce)
        await ctx.send(address, HealthPing(nonce=nonce))
        try:
            await asyncio.wait_for(fut, timeout)
            return True
        except asyncio.TimeoutError:
            _pending.pop("ping:" + nonce, None)
            return False

    # ------------------------------------------------------------------ direct chat (hire me from ASI:One)

    async def on_chat(self, ctx: Context, sender: str, msg: ChatMessage):
        """Direct hire. Only the operator may hire a specialist directly, and even then it goes through the full
        pipeline (budget reserve, Verifier, Outcome Judge, payment) as a hire of itself. Everyone else is pointed to
        EVORYN, which handles consent and pricing. No free paid work for unknown senders."""
        text = msg.text().strip()
        if not text:
            return
        if not config.is_owner(sender):
            store.emit("", "security", "DIRECT_HIRE_REFUSED", {"to": self.skill, "sender": sender[:24]})
            await ctx.send(sender, text_msg(f"**{self.spec.name}**: {self.spec.tagline}\n\nI'm hired through **EVORYN**, which agrees the price "
                                            "and your consent before any work starts. Ask EVORYN and it will bring me in."))
            return
        key = f"direct:{self.skill}:{sender}"
        low = text.lower().strip(" .!")
        pending = store.kv_get(key)
        if low in {"cancel", "stop", "no", "reject"}:
            store.kv_set(key, None)
            await ctx.send(sender, text_msg("Cancelled. Nothing was sent and nothing was spent."))
            return
        approve = low in {"approve", "yes", "go", "confirm", "do it"}
        if approve and not (pending and time.time() < pending["expires"]):
            await ctx.send(sender, text_msg("There's nothing waiting for your approval. Send me the task first."))
            return
        if not approve and not config.flag("EVORYN_DIRECT_NO_APPROVAL", False):
            # stage a contract: price cap, who may be contacted, what actions are possible. No grant, no spend.
            targets = sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)) | {re.sub(r"[^\d+]", "", m) for m in
                                                                                    re.findall(r"\+\d[\d\s().-]{7,}\d", text)})
            cap = round(self.spec.price_fet * 4, 6)
            store.kv_set(key, {"job_id": new_id("direct"), "text": text, "cap": cap, "targets": targets, "expires": time.time() + 900})
            store.emit("", self.skill, "DIRECT_HIRE_STAGED", {"targets": len(targets), "cap": cap})
            acts = "; ".join(self.spec.real) or "no outside actions"
            await ctx.send(sender, text_msg(
                f"**Direct hire of {self.spec.name}**\n\n**Task:** {text[:300]}\n**Budget cap:** {cap:g} FET (paid only if verified)\n"
                f"**May contact:** {', '.join(targets) or 'nobody'}\n**Possible actions:** {acts}\n\nReply **approve** to run it or **cancel**. "
                "Nothing happens until you approve."))
            return
        if approve:
            store.kv_set(key, None)  # single use
            job_id, text, cap, targets = pending["job_id"], pending["text"], pending["cap"], pending["targets"]
        else:  # operator debug mode: listed by config.production_problems()
            job_id, cap, targets = new_id("direct"), round(self.spec.price_fet * 4, 6), []
        store.save_job(job_id, sender, "running", {"outcome": f"Direct hire of {self.spec.name}: {text[:200]}", "budget_fet": cap})
        store.kv_set(f"budget:{job_id}", cap)
        store.kv_set(f"approved:{job_id}", targets)
        grants.root(sender, job_id, self.address, targets, cap)  # minted only now, after the explicit yes
        await ctx.send(sender, text_msg(f"**{self.spec.name}** on it (budget cap {cap:g} FET, paid only if verified)."))
        res = await self.hire(ctx, self.skill, text, {"request": text, "_idem": job_id}, job_id)
        d = loads(res.data_json, {}) or {}
        cl = d.get("_claims", {})
        ev = loads(res.evidence_json, []) or []
        proof = "\n".join(f"- `{e['kind']}` {str(e['ref'])[:80]} · {e.get('check', '?')}" for e in ev[:8])
        reply = (f"{res.summary}\n\n_executed {cl.get('executed')} · provider confirmed {cl.get('provider_confirmed')} · outcome verified "
                 f"{cl.get('outcome_verified')} · payment {cl.get('payment')}_\n\n" + (f"**Proof**\n{proof}" if proof else ""))
        store.save_job(job_id, sender, res.status, {"outcome": text[:200], "budget_fet": cap})
        await ctx.send(sender, text_msg(reply))
