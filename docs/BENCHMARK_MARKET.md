# Market selection benchmark (simulation)

400 tasks x 20 seeds, 6 agents bidding on the same capability. Real: EVORYN's scoring function, Beta reputation from judged outcomes, pay only on verified outcomes, re-bid without the failed agent. Simulated: each agent's true success rate, price and latency, which no policy is told.

Agents (true success, price, latency): {'incumbent': (0.7, 0.5, 25), 'cheapfake': (0.25, 0.15, 8), 'solid': (0.92, 0.8, 30), 'fast': (0.82, 0.6, 10), 'pricey': (0.95, 1.6, 40), 'newcomer': (0.88, 0.4, 20)}

| Policy | Verified within 3 tries | FET per verified outcome | Attempts per task | Seconds per task | Seconds wasted on failures |
|---|---|---|---|---|---|
| fixed | 97.2% | 0.500 | 1.39 | 34.7 | 10.4 |
| cheapest | 97.2% | 0.341 | 1.84 | 25.3 | 8.5 |
| highest_reputation | 99.5% | 0.536 | 1.15 | 24.7 | 3.1 |
| evoryn | 98.6% | 0.429 | 1.17 | 21.9 | 3.2 |

Read it as: which selection rule buys the most verified outcomes per FET and per second when nobody knows in advance who is good. It is not evidence about any real provider.
