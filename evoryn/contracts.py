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

from pydantic import BaseModel, Field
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
]


class Evidence(BaseModel):
    """Something a verifier can check without trusting agent prose."""

    evidence_id: str = Field(default_factory=lambda: new_id("ev"))
    kind: EvidenceKind
    ref: str  # provider id: message id, call sid, url, tx hash, file path...
    detail: dict[str, Any] = Field(default_factory=dict)
    simulated: bool = False  # sandbox providers are always labeled
    verified: bool | None = None
    verified_note: str = ""


class PlanStep(BaseModel):
    step_id: str
    skill: str  # specialist skill id (or "genesis:<capability>")
    goal: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    external_action: str | None = None  # e.g. "send email to x@y.com" (needs approval)
    max_price_fet: float = 0.0


class SuccessCriterion(BaseModel):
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
    state: Literal["reserved", "requested", "committed", "settled", "released", "failed"]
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
