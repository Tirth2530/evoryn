"""EvoAgent: the base every EVORYN agent is built from.

Each agent gets:
  * its own uAgent identity (seed derived from EVORYN_SEED_PREFIX + skill) and Agentverse mailbox,
  * the Agent Chat Protocol, so anyone can hire it directly from ASI:One,
  * the EVORYN work protocol (TaskRequest / TaskResult / SettlementNotice) for agent to agent hiring,
  * automatic Agentverse registration with a generated README (badges included),
  * `hire()`: reserve budget with the Treasurer, delegate, verify with the Verifier, settle on chain.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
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

from . import config, store
from .contracts import (
    Evidence,
    HealthPing,
    HealthPong,
    SettlementAck,
    SettlementNotice,
    TaskRequest,
    TaskResult,
    TaskStatus,
    dumps,
    loads,
    new_id,
)

log = logging.getLogger("evoryn")

BADGES = (
    "![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)\n"
    "![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)\n"
)

MAX_DEPTH = 3
HIRE_TIMEOUT = 300

# task_id -> Future resolved when the TaskResult / SettlementAck arrives (works across processes because
# the reply is delivered to the hiring agent's own handler, which lives in the hirer's process)
_pending: dict[str, asyncio.Future] = {}
REGISTRY: dict[str, "EvoAgent"] = {}  # skill -> agent object in this process


def text_msg(*parts: str | MetadataContent, end: bool = False) -> ChatMessage:
    content: list = []
    for p in parts:
        content.append(TextContent(type="text", text=p) if isinstance(p, str) else p)
    if end:
        content.append(EndSessionContent(type="end-session"))
    return ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=content)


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

    def emit(self, type_: str, detail: dict | None = None) -> None:
        store.emit(self.job_id, self.agent.skill, type_, detail, task_id=self.task.task_id)

    async def hire(self, skill: str, goal: str, inputs: dict | None = None, max_price: float | None = None) -> TaskResult:
        if self.task.depth + 1 > MAX_DEPTH:
            raise RuntimeError("subcontract depth limit reached")
        res = await self.agent.hire(self.ctx, skill, goal, inputs or {}, self.job_id, depth=self.task.depth + 1,
                                    max_price=max_price, parent_task=self.task.task_id)
        self.subcontract_cost += res.price_fet if res.status == TaskStatus.VERIFIED.value else 0
        return res


WorkFn = Callable[[WorkContext], Awaitable[WorkOutput]]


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


def build_readme(spec: AgentSpec, address: str) -> str:
    lines = [
        f"# {spec.name}", "", BADGES, f"**{spec.tagline}**", "", spec.description, "",
        "Part of **EVORYN**, the personal AI you hire for outcomes. Talk to EVORYN in ASI:One and it hires, "
        "pays and verifies agents like this one for you. You can also hire this agent directly.", "",
        "## What I can be hired for", *[f"- {c}" for c in spec.capabilities], "",
        "## Price", f"{spec.price_fet:g} FET per verified task. You only pay after the Verifier accepts the evidence.", "",
        "## Tools", *[f"- {t}" for t in spec.tools], "",
    ]
    if spec.real:
        lines += ["## Real actions", *[f"- {r}" for r in spec.real], ""]
    if spec.sandbox:
        lines += ["## Sandbox actions (always labeled simulated)", *[f"- {s}" for s in spec.sandbox], ""]
    if spec.subcontracts:
        lines += ["## Agents I hire", *[f"- `{s}`" for s in spec.subcontracts], ""]
    if spec.starter_prompts:
        lines += ["## Try", *[f"- {p}" for p in spec.starter_prompts], ""]
    lines += ["## Identity", f"- Skill id: `{spec.skill}`", f"- Address: `{address}`", f"- Version: {spec.version}",
              "- Protocols: Agent Chat Protocol, EVORYN Work Protocol v1, AgentPaymentProtocol models", ""]
    return "\n".join(lines)


class EvoAgent:
    def __init__(self, spec: AgentSpec, mailbox: bool | None = None, port: int | None = None,
                 seed: str | None = None):
        self.spec = spec
        self.skill = spec.skill
        use_mailbox = config.USE_MAILBOX if mailbox is None else mailbox
        seed = seed or f"{config.SEED_PREFIX}:{spec.skill}"
        readme_dir = config.DATA_DIR / "readmes"
        readme_dir.mkdir(exist_ok=True)
        # address is derived from the seed; write README after we know it
        from uagents_core.identity import Identity

        address = Identity.from_seed(seed, 0).address
        readme_path = readme_dir / f"{spec.skill}.md"
        readme_path.write_text(build_readme(spec, address))
        kwargs: dict[str, Any] = dict(
            name=spec.name[:32], seed=seed, mailbox=use_mailbox, readme_path=str(readme_path),
            description=spec.tagline[:300], publish_agent_details=True, handle_messages_concurrently=True,
            enable_agent_inspector=False,
            metadata={"evoryn_skill": spec.skill, "evoryn_version": spec.version, "generated": str(spec.generated)},
        )
        if port:
            kwargs["port"] = port
        self.agent = Agent(**kwargs)
        self.address = self.agent.address
        self.wallet = self.agent.wallet
        REGISTRY[self.skill] = self
        store.register_agent(self.skill, spec.name, self.address, self.manifest(), generated=spec.generated)
        self._build_protocols()
        self.agent.on_event("startup")(self._on_startup)

    # ------------------------------------------------------------------ manifest & registration

    def manifest(self) -> dict:
        s = self.spec
        return {"agent_id": s.skill, "name": s.name, "address": getattr(self, "address", ""), "version": s.version,
                "tagline": s.tagline, "capabilities": s.capabilities, "tools": s.tools, "price_fet": s.price_fet,
                "subcontracts": s.subcontracts, "generated": s.generated, "infra": s.infra, "real": s.real,
                "sandbox": s.sandbox, "wallet": str(self.agent.wallet.address()) if hasattr(self, "agent") else ""}

    async def _on_startup(self, ctx: Context):
        store.register_agent(self.skill, self.spec.name, self.address, self.manifest(), generated=self.spec.generated)
        if config.AGENTVERSE_API_KEY and config.USE_MAILBOX:
            ok = await self.register_on_agentverse()
            store.mark_registered(self.skill, ok)
            ctx.logger.info(f"Agentverse registration {'ok' if ok else 'FAILED'} for {self.spec.name}")

    async def register_on_agentverse(self) -> bool:
        """Proves key ownership to Agentverse and publishes profile, README, protocols. Same flow as the
        Agentverse inspector 'Connect' button, done in code so all agents publish themselves."""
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
        work = Protocol(name="EvorynWork", version="1.0.0")

        @chat.on_message(ChatMessage)
        async def _chat(ctx: Context, sender: str, msg: ChatMessage):
            await ctx.send(sender, ChatAcknowledgement(timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id))
            if any(isinstance(c, StartSessionContent) for c in msg.content) and not msg.text().strip() and \
                    not any(isinstance(c, MetadataContent) for c in msg.content):
                return
            try:
                await self.on_chat(ctx, sender, msg)
            except Exception as e:
                ctx.logger.error(traceback.format_exc())
                await ctx.send(sender, text_msg(f"Something broke on my side: {e}. Nothing was charged."))

        @chat.on_message(ChatAcknowledgement)
        async def _ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
            return

        @work.on_message(TaskRequest, replies={TaskResult})
        async def _task(ctx: Context, sender: str, req: TaskRequest):
            result = await self.perform(ctx, req)
            await ctx.send(sender, result)

        @work.on_message(TaskResult)
        async def _result(ctx: Context, sender: str, res: TaskResult):
            fut = _pending.pop(res.task_id, None)
            if fut and not fut.done():
                fut.set_result(res)

        @work.on_message(SettlementNotice, replies={SettlementAck})
        async def _settled(ctx: Context, sender: str, n: SettlementNotice):
            store.emit(n.job_id, self.skill, "PAYMENT_RECEIVED",
                       {"amount_fet": n.amount_fet, "rail": n.rail, "tx": n.transaction_id, "verified": n.verified},
                       task_id=n.task_id)
            await ctx.send(sender, SettlementAck(task_id=n.task_id, accepted=True, note="thanks"))

        @work.on_message(SettlementAck)
        async def _settle_ack(ctx: Context, sender: str, a: SettlementAck):
            fut = _pending.pop("ack:" + a.task_id, None)
            if fut and not fut.done():
                fut.set_result(a)

        @work.on_message(HealthPing, replies={HealthPong})
        async def _ping(ctx: Context, sender: str, p: HealthPing):
            await ctx.send(sender, HealthPong(nonce=p.nonce, skill=self.skill, ok=True))

        @work.on_message(HealthPong)
        async def _pong(ctx: Context, sender: str, p: HealthPong):
            fut = _pending.pop("ping:" + p.nonce, None)
            if fut and not fut.done():
                fut.set_result(p)

        self.agent.include(chat, publish_manifest=True)
        self.agent.include(work, publish_manifest=True)

    # ------------------------------------------------------------------ doing work

    async def perform(self, ctx: Context, req: TaskRequest) -> TaskResult:
        inputs = loads(req.inputs_json, {}) or {}
        store.emit(req.job_id, self.skill, "TASK_STARTED", {"goal": req.goal, "hirer": req.hirer}, task_id=req.task_id)
        wc = WorkContext(agent=self, ctx=ctx, task=req, inputs=inputs)
        try:
            out = await self.spec.work(wc)
        except Exception as e:
            ctx.logger.error(traceback.format_exc())
            out = WorkOutput(status=TaskStatus.FAILED.value, summary=f"{self.spec.name} failed: {e}")
        store.emit(req.job_id, self.skill, "DELIVERABLE_SUBMITTED",
                   {"status": out.status, "summary": out.summary, "evidence": [e.model_dump() for e in out.evidence]},
                   task_id=req.task_id)
        return TaskResult(task_id=req.task_id, job_id=req.job_id, skill=self.skill, status=out.status,
                          summary=out.summary, data_json=dumps(out.data),
                          evidence_json=dumps([e.model_dump() for e in out.evidence]),
                          price_fet=self.spec.price_fet, seller_wallet=str(self.wallet.address()),
                          subcontract_cost_fet=wc.subcontract_cost)

    async def call(self, ctx: Context, skill: str, goal: str, inputs: dict, job_id: str, depth: int = 0,
                   timeout: int = HIRE_TIMEOUT) -> TaskResult:
        """Raw delegation: send TaskRequest over the work protocol and await the TaskResult."""
        target = store.agent(skill)
        if not target:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.CAPABILITY_GAP.value,
                              summary=f"No agent with skill '{skill}' is registered")
        task_id = new_id("task")
        fut = asyncio.get_running_loop().create_future()
        _pending[task_id] = fut
        req = TaskRequest(task_id=task_id, job_id=job_id, skill=skill, goal=goal, inputs_json=dumps(inputs),
                          hirer=self.address, depth=depth)
        store.emit(job_id, self.skill, "TASK_OFFER", {"to": skill, "goal": goal}, task_id=task_id)
        await ctx.send(target["address"], req)
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            _pending.pop(task_id, None)
            store.emit(job_id, self.skill, "TASK_TIMEOUT", {"to": skill}, task_id=task_id)
            return TaskResult(task_id=task_id, job_id=job_id, skill=skill, status=TaskStatus.FAILED.value,
                              summary=f"{skill} did not answer within {timeout}s")

    async def hire(self, ctx: Context, skill: str, goal: str, inputs: dict, job_id: str, depth: int = 0,
                   max_price: float | None = None, parent_task: str = "") -> TaskResult:
        """Paid, verified delegation: reserve -> delegate (with Watchdog failover) -> verify -> settle/release."""
        target = store.agent(skill)
        if not target:
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.CAPABILITY_GAP.value,
                              summary=f"No agent with skill '{skill}'")
        price = float(target["manifest"].get("price_fet", 0))
        if max_price is not None and price > max_price:
            store.emit(job_id, self.skill, "QUOTE_REJECTED", {"skill": skill, "price": price, "max": max_price})
            return TaskResult(task_id=new_id("task"), job_id=job_id, skill=skill, status=TaskStatus.BLOCKED.value,
                              summary=f"{skill} costs {price:g} FET, above the {max_price:g} FET limit")
        hold_id = new_id("hold")
        reserve = await self.call(ctx, "treasurer", "reserve", {"op": "reserve", "hold_id": hold_id, "payee_skill": skill,
                                                                "amount": price, "payer_skill": self.skill}, job_id, depth)
        if reserve.status != TaskStatus.DELIVERED.value:
            return TaskResult(task_id=hold_id, job_id=job_id, skill=skill, status=TaskStatus.BLOCKED.value,
                              summary=f"Treasurer blocked hiring {skill}: {reserve.summary}")

        result = await self.call(ctx, skill, goal, inputs, job_id, depth)
        if result.status == TaskStatus.FAILED.value and skill not in {"watchdog", "treasurer", "verifier"}:
            # Watchdog decides: retry same agent once, or fail over to a backup skill
            wd = await self.call(ctx, "watchdog", "recover", {"failed_skill": skill, "goal": goal, "inputs": inputs,
                                                              "error": result.summary}, job_id, depth, timeout=60)
            plan = loads(wd.data_json, {}) or {}
            if plan.get("action") in {"retry", "failover"}:
                alt = plan.get("skill", skill)
                store.emit(job_id, "watchdog", "RETRY_SCHEDULED", {"skill": alt, "reason": result.summary})
                result = await self.call(ctx, alt, goal, inputs, job_id, depth)

        evidence = loads(result.evidence_json, []) or []
        verdict = await self.call(ctx, "verifier", "verify", {"evidence": evidence, "status": result.status,
                                                              "skill": skill, "summary": result.summary}, job_id, depth, timeout=120)
        vdata = loads(verdict.data_json, {}) or {}
        passed = bool(vdata.get("passed"))
        if result.status in {TaskStatus.DELIVERED.value, TaskStatus.AWAITING_EXTERNAL.value} and passed:
            result.status = TaskStatus.VERIFIED.value if result.status == TaskStatus.DELIVERED.value else result.status
        elif result.status == TaskStatus.DELIVERED.value and not passed:
            result.status = TaskStatus.REJECTED.value
        result.evidence_json = dumps(vdata.get("evidence", evidence))

        op = "settle" if result.status in {TaskStatus.VERIFIED.value, TaskStatus.AWAITING_EXTERNAL.value} else "release"
        settle = await self.call(ctx, "treasurer", op, {"op": op, "hold_id": hold_id, "task_id": result.task_id,
                                                         "payee_skill": result.skill, "amount": price, "payer_skill": self.skill},
                                 job_id, depth, timeout=150)
        sdata = loads(settle.data_json, {}) or {}
        d = loads(result.data_json, {}) or {}
        d["_payment"] = sdata
        d["_verifier"] = {"passed": passed, "notes": vdata.get("notes", [])}
        result.data_json = dumps(d)
        if op == "release":
            result.price_fet = 0.0
        store.emit(job_id, self.skill, "HIRE_CLOSED", {"skill": result.skill, "status": result.status,
                                                      "paid": result.price_fet, "parent": parent_task}, task_id=result.task_id)
        return result

    async def ping(self, ctx: Context, address: str, timeout: int = 8) -> bool:
        nonce = uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        _pending["ping:" + nonce] = fut
        await ctx.send(address, HealthPing(nonce=nonce))
        try:
            await asyncio.wait_for(fut, timeout)
            return True
        except asyncio.TimeoutError:
            _pending.pop("ping:" + nonce, None)
            return False

    # ------------------------------------------------------------------ direct chat (hire me from ASI:One)

    async def on_chat(self, ctx: Context, sender: str, msg: ChatMessage):
        text = msg.text().strip()
        if not text:
            return
        job_id = new_id("direct")
        store.save_job(job_id, sender, "running", {"outcome": f"Direct hire of {self.spec.name}: {text[:200]}",
                                                   "budget_fet": self.spec.price_fet * 4})
        store.kv_set(f"budget:{job_id}", self.spec.price_fet * 4)
        await ctx.send(sender, text_msg(f"**{self.spec.name}** on it. {self.spec.tagline}"))
        req = TaskRequest(task_id=new_id("task"), job_id=job_id, skill=self.skill, goal=text,
                          inputs_json=dumps({"request": text}), hirer=sender)
        res = await self.perform(ctx, req)
        ev = loads(res.evidence_json, []) or []
        proof = "\n".join(f"- `{e['kind']}` {e['ref']}{' (sandbox)' if e.get('simulated') else ''}" for e in ev[:8])
        reply = f"{res.summary}\n\n" + (f"**Proof**\n{proof}\n\n" if proof else "") + \
                "_Want this done end to end with other specialists? Ask **EVORYN**._"
        store.save_job(job_id, sender, res.status, {"outcome": text[:200]})
        await ctx.send(sender, text_msg(reply))


def is_coroutine_fn(f) -> bool:
    return inspect.iscoroutinefunction(f)
