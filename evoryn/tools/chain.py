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


def to_atto(fet) -> int:
    from ..money import to_atto as _a

    return _a(fet)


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


def _sends(raw) -> list[dict]:
    """Decode every MsgSend in the transaction body (not cosmpy's merged event dict, which also contains fee
    transfers and keeps only the last attribute set per event type)."""
    from cosmpy.protos.cosmos.bank.v1beta1.tx_pb2 import MsgSend

    out = []
    for any_ in raw.tx.body.messages:
        if any_.type_url.endswith("cosmos.bank.v1beta1.MsgSend"):
            m = MsgSend.FromString(any_.value)
            out.append({"from": m.from_address, "to": m.to_address, "coins": [(c.denom, int(c.amount)) for c in m.amount]})
    return out


def match_send(sends: list[dict], to: str, amount_atto: int, denom: str, sender: str | None = None) -> tuple[bool, str]:
    ok, note, _ = match_send_at(sends, to, amount_atto, denom, sender)
    return ok, note


def match_send_at(sends: list[dict], to: str, amount_atto: int, denom: str, sender: str | None = None) -> tuple[bool, str, int]:
    hits = [i for i, s in enumerate(sends) if s["to"] == to and s["coins"] == [(denom, amount_atto)] and (sender is None or s["from"] == sender)]
    if len(hits) == 1:
        return True, "exact match", hits[0]
    if not hits:
        seen = "; ".join(f"{s['from'][:12]}->{s['to'][:12]} {s['coins']}" for s in sends) or "no MsgSend"
        return False, f"no send of exactly {amount_atto}{denom} to {to[:14]}" + (f" from {sender[:14]}" if sender else "") + f" (saw {seen})", -1
    return False, "ambiguous: several matching sends", -1


async def verify_transfer(tx_hash: str, to_address: str, amount_fet, sender: str | None = None,
                          memo_contains: str | None = None) -> tuple[bool, str]:
    r = await find_transfer(tx_hash, to_address, amount_fet, sender, memo_contains)
    return r["ok"], r["note"]


async def find_transfer(tx_hash: str, to_address: str, amount_fet, sender: str | None = None,
                        memo_contains: str | None = None, min_confirmations: int = 0) -> dict:
    """{ok, note, index, unknown}. unknown=True means we could not read the chain: NOT evidence that nothing moved."""
    from cosmpy.protos.cosmos.tx.v1beta1.service_pb2 import GetTxRequest

    from ..money import to_atto as atto

    def _q():
        return ledger().txs.GetTx(GetTxRequest(hash=tx_hash))

    try:
        raw = await asyncio.wait_for(asyncio.to_thread(_q), 30)
    except Exception as e:
        missing = "NotFound" in type(e).__name__ or "not found" in str(e).lower()
        return {"ok": False, "index": -1, "unknown": not missing,
                "note": ("tx not found on chain" if missing else f"chain unreadable: {type(e).__name__}")}
    if raw.tx_response.code != 0:
        return {"ok": False, "index": -1, "unknown": False, "note": f"tx failed with code {raw.tx_response.code}"}
    ok, note, idx = match_send_at(_sends(raw), to_address, atto(amount_fet), config.FET_DENOM, sender)
    if not ok:
        return {"ok": False, "index": -1, "unknown": False, "note": note}
    if memo_contains and memo_contains not in (raw.tx.body.memo or ""):
        return {"ok": False, "index": -1, "unknown": False, "note": "transfer is not bound to this payment (memo mismatch)"}
    if min_confirmations:
        try:
            tip = await asyncio.to_thread(lambda: ledger().query_height())
            if tip - raw.tx_response.height < min_confirmations:
                return {"ok": False, "index": idx, "unknown": True, "note": f"only {tip - raw.tx_response.height} confirmations"}
        except Exception:
            pass
    return {"ok": True, "index": idx, "unknown": False, "note": f"exact transfer on chain at height {raw.tx_response.height}"}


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
