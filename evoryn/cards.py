"""ASI:One Interactive Card builders (official uagents_core card helpers, card protocol v1)."""
from __future__ import annotations

from uuid import uuid4

from uagents_core.contrib.protocols.chat import MetadataContent
from uagents_core.contrib.protocols.chat.cards import (
    BadgeNode,
    ButtonAction,
    ButtonNode,
    CarouselBadge,
    CarouselCardPayload,
    CarouselItem,
    CtaAction,
    CustomCardPayload,
    DividerNode,
    FormCardPayload,
    FormField,
    GroupNode,
    HeadingNode,
    ListItem,
    ListNode,
    ReviewCardPayload,
    ReviewSummaryRow,
    SectionNode,
    TextNode,
    create_card_content,
)

from .contracts import OutcomeContract


def _short(s: str, n: int = 140) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def contract_review(c: OutcomeContract, crew: list[dict]) -> MetadataContent:
    rows = [
        ReviewSummaryRow(label="Outcome", value=_short(c.outcome, 220)),
        ReviewSummaryRow(label="Done means", value=_short("; ".join(s.description for s in c.success_criteria), 600)),
        ReviewSummaryRow(label="Crew", value=_short(", ".join(f"{m['name']} ({m['price_fet']:g} FET)" for m in crew), 300)),
        ReviewSummaryRow(label="Budget cap", value=f"{c.budget_fet:g} FET, nothing spent above this"),
    ]
    for i, a in enumerate(c.approvals_required[:6], 1):
        rows.append(ReviewSummaryRow(label=f"Action {i}", value=_short(a, 200)))
    if c.exclusions:
        rows.append(ReviewSummaryRow(label="Not promised", value=_short("; ".join(c.exclusions), 220)))
    payload = ReviewCardPayload(
        title="Outcome contract",
        summary_rows=rows,
        approve_cta=CtaAction(label="Hire EVORYN", selection={"action": "approve", "job_id": c.job_id}, primary=True),
        reject_cta=CtaAction(label="Cancel", selection={"action": "reject", "job_id": c.job_id}),
    )
    return create_card_content(payload, card_id=uuid4(), preferred_drawer_width_px=560)


def missing_info_form(job_id: str, fields: list[dict]) -> MetadataContent:
    ff = []
    for f in fields[:8]:
        kind = f.get("kind", "text")
        if kind not in {"text", "number", "email", "checkbox"}:
            kind = "text"
        ff.append(FormField(name=f["name"], kind=kind, label=f.get("label", f["name"]), required=True,
                            placeholder=f.get("placeholder")))
    payload = FormCardPayload(
        title="A few details so the crew can act",
        fields=ff,
        submit_cta=CtaAction(label="Continue", selection={"action": "details", "job_id": job_id}, primary=True),
    )
    return create_card_content(payload, card_id=uuid4())


def genesis_alert(job_id: str, capability: str, reason: str, fee: float) -> MetadataContent:
    payload = ReviewCardPayload(
        title="No agent can do this yet. Build one?",
        summary_rows=[
            ReviewSummaryRow(label="Missing capability", value=_short(capability, 200)),
            ReviewSummaryRow(label="Why", value=_short(reason, 220)),
            ReviewSummaryRow(label="Safety", value="Template only, no network, no secrets, hidden tests must pass"),
            ReviewSummaryRow(label="Build fee", value=f"{fee:g} FET from the job budget"),
        ],
        approve_cta=CtaAction(label="Build the agent", selection={"action": "genesis_ok", "job_id": job_id}, primary=True),
        reject_cta=CtaAction(label="Skip", selection={"action": "genesis_no", "job_id": job_id}),
    )
    return create_card_content(payload, card_id=uuid4())


def crew_carousel(results: list[dict]) -> MetadataContent:
    items = []
    for r in results[:10]:
        badge = {"verified": "success", "awaiting_external": "warning"}.get(r["status"], "info")
        status_label = {"awaiting_external": "waiting", "needs_reconciliation": "checking"}.get(r["status"], r["status"].replace("_", " "))
        items.append(CarouselItem(
            id=r["task_id"],
            title=r["name"],
            subtitle=_short(r["summary"], 90),
            badges=[CarouselBadge(label=status_label, variant=badge),
                    CarouselBadge(label=r.get("pay_badge") or (f"{r['paid']:g} FET" if r.get("paid") else "not paid"), variant="info")],
            secondary_text=_short(r.get("proof", ""), 80),
            primary_cta=CtaAction(label="Show proof", selection={"action": "proof", "task_id": r["task_id"]}),
        ))
    if not items:
        items.append(CarouselItem(id="none", title="No tasks ran",
                                  primary_cta=CtaAction(label="OK", selection={"action": "noop"})))
    return create_card_content(CarouselCardPayload(title="Your crew", subtitle="Who did what, and proof", items=items),
                               card_id=uuid4(), is_terminal=True)


def outcome_receipt(job_id: str, outcome: str, verified: list[str], pending: list[str], blocked: list[str],
                    spend: dict, simulated: list[str]) -> MetadataContent:
    def bullet_list(lines: list[str], variant: str) -> list:
        return [ListItem(children=[GroupNode(type="group", direction="row", gap=8, children=[
            BadgeNode(type="badge", label=variant, variant={"done": "success", "waiting": "warning", "blocked": "warning"}.get(variant, "info")),
            TextNode(type="text", value=_short(l, 160))])]) for l in lines[:8]]

    children: list = [TextNode(type="text", value=_short(outcome, 240), style="emphasis"), DividerNode(type="divider")]
    if verified:
        children.append(SectionNode(type="section", title=f"Verified ({len(verified)})",
                                    children=[ListNode(type="list", items=bullet_list(verified, "done"))]))
    if pending:
        children.append(SectionNode(type="section", title=f"Waiting on others ({len(pending)})",
                                    children=[ListNode(type="list", items=bullet_list(pending, "waiting"))]))
    if blocked:
        children.append(SectionNode(type="section", title=f"Blocked ({len(blocked)})",
                                    children=[ListNode(type="list", items=bullet_list(blocked, "blocked"))]))
    parts = [(spend.get("settled_onchain", 0), "paid in testnet FET"), (spend.get("settled_test", 0), "in Stripe test charges"),
             (spend.get("settled_simulated", 0), "in simulated credits (no money moved)"), (spend.get("released", 0), "held back (not verified, not paid)")]
    money = "  ·  ".join(f"{float(v):g} FET {label}" if "FET" not in label else f"{float(v):g} {label}" for v, label in parts if v) or "Nothing paid"
    children.append(SectionNode(type="section", title="Money", children=[TextNode(type="text", value=money, style="muted")]))
    if simulated:
        children.append(TextNode(type="text", value="Sandbox (labeled): " + _short(", ".join(simulated), 200), style="muted"))
    children.append(GroupNode(type="group", direction="row", gap=8, children=[
        ButtonNode(type="button", label="Who got paid?", action=ButtonAction(selection={"action": "ledger", "job_id": job_id})),
        ButtonNode(type="button", label="Show all proof", primary=True, action=ButtonAction(selection={"action": "proof_all", "job_id": job_id})),
    ]))
    root = SectionNode(type="section", title="Outcome receipt", subtitle=job_id, children=[
        HeadingNode(type="heading", value="EVORYN", level=3), *children])
    return create_card_content(CustomCardPayload(root=root), card_id=uuid4(), preferred_drawer_width_px=600)
