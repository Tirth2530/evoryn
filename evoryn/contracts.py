"""Shared contracts every EVORYN agent builds against.

Two layers:
  * Pydantic domain models (OutcomeContract, Evidence, PaymentRecord...) used for state and the ledger.
  * uAgents wire models (TaskRequest, TaskResult, ...) sent agent to agent over the EVORYN work protocol.
JSON payload fields are carried as strings so every message has a stable schema digest.
"""
from __future__ import annotations

import json
import time
import uuid
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from uagents import Model


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def now() -> float:
    return time.time()


# --------------------------------------------------------------------------- domain


class JobStatus(str, Enum):
    DRAFT = "draft"
    AWAITING_CONSENT = "awaiting_consent"
    AWAITING_PAYMENT = "awaiting_payment"
    RUNNING = "running"
    AWAITING_EXTERNAL = "awaiting_external"
    PARTIALLY_VERIFIED = "partially_verified"
    VERIFIED_COMPLETE = "verified_complete"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DELIVERED = "delivered"
    VERIFIED = "verified"
    REJECTED = "rejected"
    AWAITING_EXTERNAL = "awaiting_external"
    BLOCKED = "blocked"
    FAILED = "failed"
    CAPABILITY_GAP = "capability_gap"


EvidenceKind = Literal[
    "email_sent",
    "email_found",
    "sms_sent",
    "call_completed",
    "web_citation",
    "osm_place",
    "breach_api",
    "document",
    "calendar_ics",
    "transaction",
    "sandbox_action",
    "test_report",
    "registration",
    "computation",
    "booking_confirmed",
]


class EvidenceCheck(str, Enum):
    """Verifier outcome for one piece of evidence. Only CONFIRMED counts as provider confirmation."""

    CONFIRMED = "confirmed"      # independently read back from the provider / chain / registry API
    UNCONFIRMED = "unconfirmed"  # plausible but could not be checked (fail closed: does not count)
    FAILED = "failed"            # checked and contradicted
    SIMULATED = "simulated"      # sandbox provider: real state change in our sandbox, never a real world claim


class Evidence(BaseModel):
    """Something a verifier can check without trusting agent prose."""

    evidence_id: str = Field(default_factory=lambda: new_id("ev"))
    kind: EvidenceKind
    ref: str  # provider id: message id, call sid, url, tx hash, file path...
    detail: dict[str, Any] = Field(default_factory=dict)
    simulated: bool = False  # sandbox providers are always labeled
    check: str | None = None  # EvidenceCheck value set by the Verifier
    verified: bool | None = None  # kept for v1 compatibility: check == confirmed
    verified_note: str = ""


class PaymentState(str, Enum):
    NONE = "none"
    RESERVED = "reserved"
    SETTLED_ONCHAIN = "settled_onchain"      # chain readback confirmed recipient, amount, success
    SETTLED_TEST = "settled_test"            # Stripe TEST mode intent read back as succeeded (test money, labeled)
    SETTLED_SIMULATED = "settled_simulated"  # labeled simulation, never counted as settled FET
    RELEASED = "released"
    FAILED = "failed"


class Claims(BaseModel):
    """Four independent claims about a task. Never collapse them into one 'done'."""

    executed: bool = False            # the agent performed the action (tool call returned)
    provider_confirmed: bool = False  # an external system acknowledged it, checked by the Verifier
    outcome_verified: bool = False    # the step's machine checkable criteria evaluated true
    payment: str = PaymentState.NONE.value
    simulated: bool = False           # at least part of the evidence is sandbox
    target_outcome: bool = False
    acceptance_mode: str = ""         # simulation_verified | test_provider_verified | real_provider_verified | computational_verified      # the user's actual goal for this step is reached (not just the service performed)
    notes: list[str] = Field(default_factory=list)


class Lenient(BaseModel):
    """Model output is not a schema guarantee: a null where we expect a value means "use the default" (or "" for a
    required string), never a crash in front of the user."""

    @model_validator(mode="before")
    @classmethod
    def _nulls_to_defaults(cls, data):
        if not isinstance(data, dict):
            return data
        out = {}
        for k, v in data.items():
            f = cls.model_fields.get(k)
            if v is None and f is not None:
                if f.is_required():
                    out[k] = ""
                continue  # optional field: fall back to its default
            out[k] = v
        return out


OP_ALIASES = {"=": "==", "eq": "==", "equals": "==", "is": "==", "gte": ">=", "≥": ">=", "=>": ">=", "lte": "<=", "≤": "<=", "=<": "<=",
              "gt": ">", "lt": "<", "ne": "!=", "≠": "!=", "<>": "!="}


class Criterion(Lenient):
    """Machine checkable acceptance criterion, evaluated deterministically by the Outcome Judge.

    type=evidence: count evidence of `kind` whose check is in `states` (default confirmed) >= `min`
    type=field:    value at dotted `path` in task data exists / is truthy
    type=number:   numeric value at `path` compared with `op` (<,<=,>,>=,==) against `value`
    type=count:    len(value at `path`) compared with `op` against `value`
    type=text:     str(value at `path`) contains `value` (case insensitive)
    type=status:   task status in `value` (list)
    """

    type: Literal["evidence", "field", "number", "count", "text", "status", "receipt"]
    description: str = ""
    kind: str | None = None
    states: list[str] | None = None
    min: int = 1
    path: str | None = None
    op: str | None = None
    value: Any = None

    @model_validator(mode="before")
    @classmethod
    def _ops(cls, data):
        """Models write '=' or 'gte'; normalize. An operator we don't know stays unknown and the check fails, never crashes."""
        if isinstance(data, dict) and isinstance(data.get("op"), str):
            data = {**data, "op": OP_ALIASES.get(data["op"].strip().lower(), data["op"].strip())}
        return data


class PlanStep(Lenient):
    step_id: str
    skill: str = ""  # specialist skill id (or "genesis:<capability>"); empty when capability is set
    capability: str | None = None  # let the market pick: agents bid for this capability tag
    goal: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    external_action: str | None = None  # e.g. "send email to x@y.com" (needs approval)
    max_price_fet: float = 0.0
    criteria: list[Criterion] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _clean(cls, data):
        if isinstance(data, dict):
            data = dict(data)
            ok = {"evidence", "field", "number", "count", "text", "status", "receipt"}
            data["criteria"] = [c for c in (data.get("criteria") or []) if isinstance(c, dict) and c.get("type") in ok]
            for k in ("inputs",):
                if not isinstance(data.get(k), dict):
                    data.pop(k, None)
            if not isinstance(data.get("depends_on"), list):
                data.pop("depends_on", None)
        return data


class SuccessCriterion(Lenient):
    criterion_id: str
    description: str
    evidence_kinds: list[str] = Field(default_factory=list)


class OutcomeContract(BaseModel):
    job_id: str
    user_goal: str
    outcome: str
    success_criteria: list[SuccessCriterion]
    scope: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    approvals_required: list[str] = Field(default_factory=list)
    budget_fet: float = 5.0
    plan: list[PlanStep] = Field(default_factory=list)
    missing_info: list[dict[str, str]] = Field(default_factory=list)  # [{name,label,kind}]
    status: JobStatus = JobStatus.DRAFT


class Proposal(BaseModel):
    skill: str
    price_fet: float
    eta_s: float
    confidence: float
    reputation: float = 0.5
    accepts: bool = True
    note: str = ""
    score: float = 0.0


class Commitment(BaseModel):
    commitment_id: str = Field(default_factory=lambda: new_id("cmt"))
    user: str
    kind: Literal["time", "monitor"]
    goal: str
    next_at: float | None = None  # epoch seconds for time triggers / next check for monitors
    interval_s: float | None = None
    monitor_skill: str | None = None
    monitor_inputs: dict[str, Any] = Field(default_factory=dict)
    condition: list[Criterion] = Field(default_factory=list)
    status: Literal["active", "fired", "cancelled"] = "active"


class AgentVersion(BaseModel):
    skill: str
    version: int
    archetype: str
    status: Literal["active", "candidate", "rejected", "retired"]
    score: dict[str, Any] = Field(default_factory=dict)
    code_sha256: str = ""
    parent: int | None = None


class CapabilityManifest(BaseModel):
    agent_id: str  # skill id
    name: str
    address: str = ""
    version: str = "1.0.0"
    tagline: str
    capabilities: list[str]
    tools: list[str]
    price_fet: float
    subcontracts: list[str] = Field(default_factory=list)
    generated: bool = False


class PaymentRecord(BaseModel):
    payment_id: str = Field(default_factory=lambda: new_id("pay"))
    job_id: str
    task_id: str
    payer: str
    payee: str
    amount_fet: float
    rail: str
    state: str  # PaymentState value (plus "payment_pending" while the protocol is in flight)
    tx_ref: str = ""
    verified_settlement: bool = False
    note: str = ""


# --------------------------------------------------------------------------- wire (uAgents)


class TaskRequest(Model):
    task_id: str
    job_id: str
    skill: str
    goal: str
    inputs_json: str = "{}"
    budget_fet: float = 0.0
    hirer: str = ""
    depth: int = 0  # recursion guard: subcontract depth
    grant: str = ""  # signed capability grant (evoryn.grants); required on every hop


class TaskResult(Model):
    task_id: str
    job_id: str
    skill: str
    status: str  # TaskStatus value
    summary: str
    data_json: str = "{}"
    evidence_json: str = "[]"
    price_fet: float = 0.0
    seller_wallet: str = ""
    subcontract_cost_fet: float = 0.0


class SettlementNotice(Model):
    """Buyer to seller: payment for a verified task, mirrors AgentPaymentProtocol CommitPayment."""

    task_id: str
    job_id: str
    amount_fet: float
    rail: str
    transaction_id: str
    verified: bool


class SettlementAck(Model):
    task_id: str
    accepted: bool
    note: str = ""


class CallForProposals(Model):
    cfp_id: str
    job_id: str
    capability: str
    goal: str
    max_price_fet: float = 0.0
    buyer: str = ""


class ProposalMsg(Model):
    cfp_id: str
    skill: str
    price_fet: float
    eta_s: float
    confidence: float
    accepts: bool = True
    note: str = ""


class SettlementDue(Model):
    """Treasurer to seller: work verified, invoice me with AgentPaymentProtocol RequestPayment now."""

    hold_id: str
    job_id: str
    amount_fet: float
    task_id: str = ""


class HealthPing(Model):
    nonce: str


class HealthPong(Model):
    nonce: str
    skill: str
    ok: bool = True


# --------------------------------------------------------------------------- helpers


def dumps(obj: Any) -> str:
    def default(o: Any):
        if isinstance(o, BaseModel):
            return o.model_dump()
        if isinstance(o, Enum):
            return o.value
        return str(o)

    return json.dumps(obj, default=default)


def loads(s: str | None, fallback: Any = None) -> Any:
    if not s:
        return fallback
    try:
        return json.loads(s)
    except Exception:
        return fallback
