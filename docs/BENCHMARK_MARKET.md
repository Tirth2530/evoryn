# Market selection benchmark (simulation)

400 tasks x 20 seeds. Real: EVORYN's scoring function, Beta reputation from judged outcomes, pay only on accepted outcomes, re-bid without the failed agent. Simulated and ASSUMED: every agent's true success rate, price, latency, and how often a failing agent claims success anyway; the Verifier's miss rate. No policy is told the true values.

Specialists (true success, price, latency): {'incumbent': (0.7, 0.5, 25), 'cheapfake': (0.25, 0.15, 8), 'solid': (0.92, 0.8, 30), 'fast': (0.82, 0.6, 10), 'pricey': (0.95, 1.6, 40), 'newcomer': (0.88, 0.4, 20)}

Baselines: single orchestrator holding every tool (0.8, 0.9, 45); LLM as agent (0.6, 0.05, 15) with no external verification; fixed team ['incumbent', 'fast']. A failing agent claims success 30% of the time (the fabricator: always). Verifier miss rate 2%.

| Policy | Truly done (accepted and real) | FET per real success | Attempts/task | Seconds/task | Seconds wasted | Misactions /100 (paid, not done) | Recovered after a failure /100 |
|---|---|---|---|---|---|---|---|
| single_orchestrator | 98.8% | 0.902 | 1.24 | 55.7 | 11.1 | 0.2 | 18.7 |
| llm_as_agent | 82.1% | 0.060 | 1.35 | 20.3 | 5.6 | 15.8 | 21.4 |
| fixed | 97.3% | 0.502 | 1.38 | 34.5 | 10.1 | 0.3 | 26.8 |
| fixed_team | 98.1% | 0.526 | 1.34 | 29.2 | 8.2 | 0.3 | 27.3 |
| cheapest | 95.6% | 0.344 | 1.82 | 24.9 | 8.3 | 1.7 | 70.6 |
| highest_reputation | 99.3% | 0.533 | 1.15 | 23.8 | 3.0 | 0.2 | 11.8 |
| evoryn | 98.6% | 0.426 | 1.16 | 22.2 | 3.1 | 0.2 | 11.4 |

**Where EVORYN does not win** (reported, not hidden): verified_rate: best is highest_reputation; cost_per_verified: best is llm_as_agent; latency_per_task: best is llm_as_agent; misactions_per_100: best is highest_reputation.

Read it as: which selection rule buys the most real outcomes per FET and per second, with the fewest paid non-outcomes, when nobody knows in advance who is good. It is not evidence about any real provider, and the baselines' parameters are assumptions that change the ranking if changed.
