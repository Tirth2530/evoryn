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


def run(policy: str, seed: int) -> dict:
    rng = random.Random(seed)
    rep = {a: [0, 0] for a in AGENTS}
    paid = verified = attempts = latency = wasted = 0.0
    for _ in range(TASKS):
        excluded: set[str] = set()
        for _try in range(MAX_ATTEMPTS):
            pool = [a for a in AGENTS if a not in excluded]
            if policy == "fixed":
                pick = "incumbent" if "incumbent" in pool else pool[0]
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
            rep[pick][0 if ok else 1] += 1  # reputation from the judged outcome only
            if ok:
                paid += price  # pay only verified outcomes
                verified += 1
                break
            wasted += lat
            if policy != "fixed":
                excluded.add(pick)  # recovery: re-bid without the agent that failed
    return {"verified_rate": verified / TASKS, "cost_per_verified": paid / max(1, verified), "attempts_per_task": attempts / TASKS,
            "latency_per_task": latency / TASKS, "wasted_latency": wasted / TASKS}


def main():
    policies = ["fixed", "cheapest", "highest_reputation", "evoryn"]
    rows = {}
    for pol in policies:
        res = [run(pol, s) for s in range(SEEDS)]
        rows[pol] = {k: sum(r[k] for r in res) / SEEDS for k in res[0]}
    lines = ["| Policy | Verified within 3 tries | FET per verified outcome | Attempts per task | Seconds per task | Seconds wasted on failures |",
             "|---|---|---|---|---|---|"]
    for pol in policies:
        r = rows[pol]
        lines.append(f"| {pol} | {r['verified_rate']:.1%} | {r['cost_per_verified']:.3f} | {r['attempts_per_task']:.2f} | "
                     f"{r['latency_per_task']:.1f} | {r['wasted_latency']:.1f} |")
    table = "\n".join(lines)
    print(table)
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "BENCHMARK_MARKET.md")
    with open(out, "w") as f:
        f.write("# Market selection benchmark (simulation)\n\n"
                f"{TASKS} tasks x {SEEDS} seeds, 6 agents bidding on the same capability. Real: EVORYN's scoring function, "
                "Beta reputation from judged outcomes, pay only on verified outcomes, re-bid without the failed agent. "
                "Simulated: each agent's true success rate, price and latency, which no policy is told.\n\n"
                f"Agents (true success, price, latency): {AGENTS}\n\n{table}\n\n"
                "Read it as: which selection rule buys the most verified outcomes per FET and per second when nobody "
                "knows in advance who is good. It is not evidence about any real provider.\n")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
