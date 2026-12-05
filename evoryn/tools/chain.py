"""Settlement rails.

fet_testnet: real on chain FET transfer on the Fetch.ai Dorado testnet between agent wallets, verified by
             querying the transaction back from the chain (recipient, amount, success code).
ledger_sim:  used only when the paying wallet has no testnet funds. Every record is labeled SIMULATED and
             is never shown as a verified settlement.
"""
from __future__ import annotations

import asyncio
import hashlib
import time

from .. import config

ATTO = 10**18
_ledger = None


def ledger():
    global _ledger
    if _ledger is None:
        from uagents.network import get_ledger

        _ledger = get_ledger(config.NETWORK)
    return _ledger


def to_atto(fet: float) -> int:
    return int(round(fet * ATTO))


async def balance_fet(address: str) -> float:
    def _b():
        return ledger().query_bank_balance(address, config.FET_DENOM) / ATTO

    try:
        return await asyncio.wait_for(asyncio.to_thread(_b), 15)
    except Exception:
        return -1.0  # unknown (offline)


async def faucet(address: str) -> bool:
    """Ask the Dorado faucet for testnet FET (best effort)."""
    def _f():
        from uagents.setup import fund_agent_if_low

        fund_agent_if_low(address, min_balance=to_atto(5))
        return True

    try:
        return await asyncio.wait_for(asyncio.to_thread(_f), 60)
    except Exception:
        return False


def pick_rail(payer_balance: float, amount: float) -> str:
    """fet_testnet when the treasury can pay on chain, else Stripe TEST mode when a test key exists, else labeled sim."""
    from . import stripe_rail

    if config.PAYMENT_RAIL in {"fet_testnet", "ledger_sim"}:
        return config.PAYMENT_RAIL
    if config.PAYMENT_RAIL == "stripe_test":
        return "stripe_test" if stripe_rail.available() else "ledger_sim"
    if payer_balance >= amount + 0.01:
        return "fet_testnet"
    return "stripe_test" if stripe_rail.available() else "ledger_sim"


async def transfer(wallet, to_address: str, amount_fet: float, memo: str) -> dict:
    """Real transfer. `wallet` is a cosmpy LocalWallet (every uAgent has one)."""
    def _send():
        tx = ledger().send_tokens(to_address, to_atto(amount_fet), config.FET_DENOM, wallet, memo=memo[:200])
        tx.wait_to_complete(timeout=90)
        return tx.tx_hash

    tx_hash = await asyncio.to_thread(_send)
    return {"rail": "fet_testnet", "tx": tx_hash}


async def verify_transfer(tx_hash: str, to_address: str, amount_fet: float) -> tuple[bool, str]:
    """Independent check against the chain. Never trusts a CommitPayment message on its own."""
    def _q():
        return ledger().query_tx(tx_hash)

    try:
        resp = await asyncio.wait_for(asyncio.to_thread(_q), 30)
    except Exception as e:
        return False, f"tx not found on chain: {e}"
    if not resp.is_successful():
        return False, f"tx failed with code {resp.code}"
    transfer_ev = resp.events.get("transfer", {})
    recipient = transfer_ev.get("recipient", "")
    amount = transfer_ev.get("amount", "")
    want = f"{to_atto(amount_fet)}{config.FET_DENOM}"
    if recipient != to_address:
        return False, f"recipient mismatch ({recipient} != {to_address})"
    if want not in amount:
        return False, f"amount mismatch ({amount} != {want})"
    return True, f"on chain at height {resp.height}"


def sim_tx(payer: str, payee: str, amount: float, task_id: str) -> str:
    """Deterministic, clearly fake reference for the simulated rail."""
    return "SIM-" + hashlib.sha256(f"{payer}{payee}{amount}{task_id}{time.time()}".encode()).hexdigest()[:20]


def explorer_url(tx_hash: str) -> str:
    if tx_hash.startswith("SIM-") or not tx_hash or tx_hash == "none":
        return ""
    if tx_hash.startswith("pi_"):
        return f"https://dashboard.stripe.com/test/payments/{tx_hash}"
    base = "https://explore-dorado.fetch.ai" if config.NETWORK == "testnet" else "https://www.mintscan.io/fetchai"
    return f"{base}/transactions/{tx_hash}"
