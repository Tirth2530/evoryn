"""Write docs/PROOF_LEDGER.md from a data directory: every task's four claims, evidence checks and payment state.

    EVORYN_DATA_DIR=/path/to/data python benchmarks/proof_ledger.py [label]
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from evoryn import store  # noqa: E402

label = sys.argv[1] if len(sys.argv) > 1 else "run"
yes = lambda b: "✓" if b else "✗"  # noqa: E731
out = [f"# Proof ledger ({label})", "", "E executed · P provider confirmed · O outcome verified · $ payment state. Evidence checks: "
       "confirmed / unconfirmed / failed / simulated.", ""]
for j in reversed(store.list_jobs(200)):
    if j["job_id"].startswith(("direct", "monitor")):
        continue
    tasks = store.tasks(j["job_id"])
    if not tasks:
        continue
    out += [f"## {j['outcome'] or j['job_id']}", f"`{j['job_id']}` · **{j['status']}** · spend {store.job_spend(j['job_id'])}", "",
            "| Step | Agent | Status | E | P | O | $ | Evidence |", "|---|---|---|---|---|---|---|---|"]
    for t in tasks:
        c, r = t["claims"] or {}, t["result"] or {}
        ev = "; ".join(f"{e.get('kind')}:{e.get('check')}" for e in (r.get("evidence") or [])[:4])
        out.append(f"| {t['step_id']} | {r.get('skill') or t['skill']} | {t['status']} | {yes(c.get('executed'))} | {yes(c.get('provider_confirmed'))} | "
                   f"{yes(c.get('outcome_verified'))} | {c.get('payment', '-')} | {ev or '-'} |")
    pays = store.payments(j["job_id"])
    if pays:
        out += ["", "| Payee | FET | State | Rail | Ref |", "|---|---|---|---|---|"]
        out += [f"| {p['payee']} | {p['amount']} | {p['state']} | {p['rail']} | {(p['tx_ref'] or '')[:24]} |" for p in pays]
    out.append("")
path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "PROOF_LEDGER.md")
open(path, "w").write("\n".join(out))
print(f"wrote {path}")
