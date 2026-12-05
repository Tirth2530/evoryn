"""Does EVORYN's market selection beat simpler policies? A seeded simulation of the selection policy.

What is real: the scoring function (EvoAgent.score), Beta smoothed reputation updated only from judged outcomes,
pay-only-on-verified, and re-bid-without-the-failed-agent recovery, exactly as the runtime uses them.
What is simulated: each agent's true success probability, price and latency (the market's job is to discover these).

    python benchmarks/market_benchmark.py
"""
from __future__ import annotations

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("EVORYN_DATA_DIR", "/tmp/evoryn_bench")

from evoryn.base import EvoAgent  # noqa: E402
from evoryn.contracts import Proposal  # noqa: E402

# name: (true success prob, price FET, latency s). "cheapfake" is cheap and fabricates most of the time.
AGENTS = {
    "incumbent": (0.70, 0.50, 25), "cheapfake": (0.25, 0.15, 8), "solid": (0.92, 0.80, 30),
    "fast": (0.82, 0.60, 10), "pricey": (0.95, 1.60, 40), "newcomer": (0.88, 0.40, 20),
}
TASKS, MAX_ATTEMPTS, SEEDS = 400, 3, 20


# baselines that are not a market. Their parameters are ASSUMPTIONS, stated here and in the report.
GENERALIST = (0.80, 0.90, 45)   # one orchestrator agent holding every tool (same tools, same budget), no bidding
LLM_AGENT = (0.60, 0.05, 15)    # a single LLM call acting as the agent: cheap, fast, no external verification
FALSE_CLAIM = {"cheapfake": 1.0}  # share of failures an agent reports as success (fabricators always do)
DEFAULT_FALSE_CLAIM = 0.3
VERIFIER_MISS = 0.02            # chance the Verifier accepts a false success (EVORYN pipeline only)
TEAM = ["incumbent", "fast"]    # fixed small team chosen up front


def run(policy: str, seed: int) -> dict:
    rng = random.Random(seed)
    rep = {a: [0, 0] for a in AGENTS}
    paid = verified = attempts = latency = wasted = misactions = recovered = 0.0
    verify = policy not in {"llm_as_agent"}
    for _ in range(TASKS):
        excluded: set[str] = set()
        for _try in range(MAX_ATTEMPTS):
            pool = [a for a in AGENTS if a not in excluded]
            if policy == "single_orchestrator":
                pick, (p, price, lat) = "generalist", GENERALIST
            elif policy == "llm_as_agent":
                pick, (p, price, lat) = "llm", LLM_AGENT
            else:
                if policy == "fixed":
                    pick = "incumbent" if "incumbent" in pool else pool[0]
                elif policy == "fixed_team":
                    pick = TEAM[_try % len(TEAM)]
                elif policy == "cheapest":
                    pick = min(pool, key=lambda a: AGENTS[a][1])
                elif policy == "highest_reputation":
                    pick = max(pool, key=lambda a: ((rep[a][0] + 1) / (sum(rep[a]) + 2), -AGENTS[a][1]))
                else:  # evoryn
                    pick = max(pool, key=lambda a: EvoAgent.score(Proposal(skill=a, price_fet=AGENTS[a][1], eta_s=AGENTS[a][2], confidence=0,
                                                                           reputation=(rep[a][0] + 1) / (sum(rep[a]) + 2))))
                p, price, lat = AGENTS[pick]
            attempts += 1
            latency += lat
            ok = rng.random() < p
            claims_ok = ok or rng.random() < FALSE_CLAIM.get(pick, DEFAULT_FALSE_CLAIM)
            accepted = ok or (claims_ok and (not verify or rng.random() < VERIFIER_MISS))
            if pick in rep:
                rep[pick][0 if (ok if verify else claims_ok) else 1] += 1  # reputation from what the policy can observe
            if accepted:
                paid += price
                if ok:
                    verified += 1
                    recovered += _try > 0
                else:
                    misactions += 1  # paid for, reported done, not actually done
                break
            wasted += lat
            if policy not in {"fixed", "single_orchestrator", "llm_as_agent", "fixed_team"}:
                excluded.add(pick)
    return {"verified_rate": verified / TASKS, "cost_per_verified": paid / max(1, verified), "attempts_per_task": attempts / TASKS,
            "latency_per_task": latency / TASKS, "wasted_latency": wasted / TASKS, "misactions_per_100": 100 * misactions / TASKS,
            "recovered_per_100": 100 * recovered / TASKS}


POLICIES = ["single_orchestrator", "llm_as_agent", "fixed", "fixed_team", "cheapest", "highest_reputation", "evoryn"]


def main():
    rows = {}
    for pol in POLICIES:
        res = [run(pol, s) for s in range(SEEDS)]
        rows[pol] = {k: sum(r[k] for r in res) / SEEDS for k in res[0]}
    lines = ["| Policy | Truly done (accepted and real) | FET per real success | Attempts/task | Seconds/task | Seconds wasted | "
             "Misactions /100 (paid, not done) | Recovered after a failure /100 |", "|---|---|---|---|---|---|---|---|"]
    for pol in POLICIES:
        r = rows[pol]
        lines.append(f"| {pol} | {r['verified_rate']:.1%} | {r['cost_per_verified']:.3f} | {r['attempts_per_task']:.2f} | "
                     f"{r['latency_per_task']:.1f} | {r['wasted_latency']:.1f} | {r['misactions_per_100']:.1f} | {r['recovered_per_100']:.1f} |")
    table = "\n".join(lines)
    print(table)
    best = {m: max(POLICIES, key=lambda p: rows[p][m] * (1 if m in {"verified_rate", "recovered_per_100"} else -1))
            for m in ["verified_rate", "cost_per_verified", "latency_per_task", "misactions_per_100"]}
    losses = [f"{m}: best is {p}" for m, p in best.items() if p != "evoryn"]
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "BENCHMARK_MARKET.md")
    with open(out, "w") as f:
        f.write("# Market selection benchmark (simulation)\n\n"
                f"{TASKS} tasks x {SEEDS} seeds. Real: EVORYN's scoring function, Beta reputation from judged outcomes, pay only on "
                "accepted outcomes, re-bid without the failed agent. Simulated and ASSUMED: every agent's true success rate, price, "
                "latency, and how often a failing agent claims success anyway; the Verifier's miss rate. No policy is told the true "
                "values.\n\n"
                f"Specialists (true success, price, latency): {AGENTS}\n\nBaselines: single orchestrator holding every tool {GENERALIST}; "
                f"LLM as agent {LLM_AGENT} with no external verification; fixed team {TEAM}. A failing agent claims success "
                f"{DEFAULT_FALSE_CLAIM:.0%} of the time (the fabricator: always). Verifier miss rate {VERIFIER_MISS:.0%}.\n\n{table}\n\n"
                "**Where EVORYN does not win** (reported, not hidden): " + ("; ".join(losses) if losses else "none on these metrics") + ".\n\n"
                "Read it as: which selection rule buys the most real outcomes per FET and per second, with the fewest paid "
                "non-outcomes, when nobody knows in advance who is good. It is not evidence about any real provider, and the "
                "baselines' parameters are assumptions that change the ranking if changed.\n")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
