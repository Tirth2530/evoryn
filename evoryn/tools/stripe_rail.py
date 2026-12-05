"""Stripe TEST MODE settlement rail.

Real Stripe API calls with an `sk_test_` key: a PaymentIntent per agent payment, confirmed with Stripe's test
card, keyed by the hold id as Stripe's Idempotency-Key (a retried settle can never double charge), and read
back from Stripe for verification. Live keys are refused in code. Test mode money is not real money and is
always labeled as such; funds are not routed to per agent accounts (that would need Stripe Connect).
"""
from __future__ import annotations

import httpx

from .. import config

API = "https://api.stripe.com/v1"


class StripeRefused(RuntimeError):
    pass


def key() -> str:
    k = config.env("STRIPE_SECRET_KEY")
    if not k:
        raise StripeRefused("STRIPE_SECRET_KEY not set")
    if not k.startswith(("sk_test_", "rk_test_")):  # secret or restricted TEST key; live keys never
        raise StripeRefused("only Stripe TEST keys (sk_test_ or rk_test_) are allowed; live keys are refused")
    return k


def available() -> bool:
    try:
        key()
        return True
    except StripeRefused:
        return False


def fet_to_cents(fet: float) -> int:
    """Fixed demo conversion, shown on every receipt. Not a market rate."""
    return max(50, int(round(fet * float(config.env("EVORYN_FET_USD", "0.50")) * 100)))  # Stripe minimum is $0.50


async def pay(hold_id: str, amount_fet: float, payee_skill: str, payee_wallet: str, job_id: str) -> dict:
    cents = fet_to_cents(amount_fet)
    data = {
        "amount": str(cents), "currency": "usd", "confirm": "true", "payment_method": "pm_card_visa",
        "automatic_payment_methods[enabled]": "true", "automatic_payment_methods[allow_redirects]": "never",
        "description": f"EVORYN agent payment {hold_id} to {payee_skill}", "transfer_group": job_id,
        "metadata[hold_id]": hold_id, "metadata[payee_skill]": payee_skill, "metadata[payee_wallet]": payee_wallet,
        "metadata[amount_fet]": f"{amount_fet:.6f}", "metadata[job_id]": job_id,
    }
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{API}/payment_intents", data=data, auth=(key(), ""), headers={"Idempotency-Key": f"evoryn-{hold_id}"})
    j = r.json()
    if r.status_code >= 400:
        raise RuntimeError(j.get("error", {}).get("message", f"Stripe HTTP {r.status_code}"))
    return {"rail": "stripe_test", "tx": j["id"], "status": j.get("status"), "cents": cents}


async def verify(pi_id: str, hold_id: str, amount_fet: float, payee_skill: str | None = None) -> tuple[bool, str]:
    """Independent readback from Stripe: status, amount, and that the intent belongs to this hold/payee."""
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"{API}/payment_intents/{pi_id}", auth=(key(), ""))
        j = r.json()
    except Exception as e:
        return False, f"Stripe readback failed: {e}"
    if r.status_code >= 400:
        return False, j.get("error", {}).get("message", f"HTTP {r.status_code}")
    md = j.get("metadata", {})
    if j.get("livemode"):
        return False, "intent is in live mode; refused"
    if j.get("status") != "succeeded":
        return False, f"Stripe status {j.get('status')}"
    if md.get("hold_id") != hold_id:
        return False, "intent belongs to a different hold"
    if payee_skill and md.get("payee_skill") != payee_skill:
        return False, "intent is for a different payee"
    if j.get("amount") != fet_to_cents(amount_fet):
        return False, f"amount mismatch ({j.get('amount')} cents)"
    return True, f"Stripe TEST intent succeeded ({j.get('amount')} cents)"
