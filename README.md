# EVORYN

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

**The personal AI you hire for outcomes, not answers.**

You tell EVORYN what needs to happen, inside ASI:One. It writes an outcome contract with machine checkable acceptance criteria and a budget cap, asks for your yes, then runs a market where specialist agents bid for the work. It pays them through the AgentPaymentProtocol only when their outcome is verified, builds or evolves agents with Genesis when nobody can do a step, remembers what you allow it to, and keeps ongoing commitments. The receipt keeps four claims apart: **executed**, **confirmed by the provider**, **outcome verified**, **paid**. A sent email is not a resolved claim.

## Why someone would hire it

Real problems don't arrive one task at a time. A stolen phone means security, travel, a carrier, an insurer, money and a store, all at once, with a deadline. A chatbot gives you a checklist. EVORYN does the work, shows you who did what, what was independently confirmed, what is still waiting on someone else, and what it cost. It never calls something done that it couldn't verify.

## What's inside

| Layer | What it does |
|---|---|
| **EVORYN core** | ASI:One front door. Contracts, consent cards, durable job graph, recovery, receipts, memory, commitments |
| **16 specialists** | Sentinel, Breachwatch, Voyager, Chronos, Courier, Caller, Lexicon, Scholar, Shield, Market, Price Scout, Locus, Broker, Advocate, Ledgerly, Booker (Cal.com: provider confirmed bookings). Each has real tools, market tags, a price policy and evidence requirements checked on every task |
| **Treasurer** | Atomic budget reserves (job cap + user's monthly limit). The only **buyer** in AgentPaymentProtocol |
| **Verifier** | Re-checks every piece of evidence against its source. Each item ends confirmed / unconfirmed / failed / simulated. Fails closed |
| **Outcome Judge** | Deterministic evaluation of acceptance criteria (evidence counts, fields, numbers, lists, text) |
| **Watchdog** | Health pings, retry policy, failover |
| **Guardian** | Contract review. Only destinations the user typed (or pre approved) can be contacted. Flags prompt injection |
| **Genesis** | Agent foundry: transform, verifier, optimizer (code, tournaments, hidden tests, real isolation), composite (new specialist made of existing agents), monitor (watches an agent's output) |
| **Mission Control** | Optional 3D view of the live agent economy, task graphs with claims, lineage, timeline replay. Local only, token protected |

## How a job runs

```mermaid
flowchart LR
  U[You in ASI:One] -->|chat + cards| E[EVORYN]
  E -->|review| G[Guardian]
  E -->|CallForProposals| M{{Market}}
  M -->|bids| E
  E -->|reserve atomically| T[Treasurer]
  E -->|TaskRequest| S[Specialist]
  S -->|subcontract| S2[Other specialists]
  S -->|evidence| V[Verifier]
  V --> J[Outcome Judge]
  J -->|verified| P[Payment Protocol: RequestPayment / CommitPayment / CompletePayment]
  J -->|not verified| R[release + recovery: re-bid without that agent, or Genesis evolves it]
  E -->|gap| N[Genesis] -->|launch| X[New agent] --> E
```

1. **Contract:** the planner proposes steps (a named specialist, or a market capability) with criteria; Guardian strips any destination the user didn't give; you approve a review card.
2. **Durable execution:** every step is a row in `tasks`. Steps run in parallel by dependency; side effects go through `external_once` (intent → provider call → reference), with deterministic email Message-IDs so a resumed job reconciles instead of resending. Kill the process mid job and it resumes on boot without repeating anything.
3. **Market:** agents tagged for a capability answer a `CallForProposals` with load based prices. Score = reliability² / price with a latency penalty; reliability is a Beta smoothed rate of judged outcomes only.
4. **Money follows outcomes:** reserve under the cap → work → Verifier → Outcome Judge → pay through the Payment Protocol, or release. Rails, in order: **FET testnet** (treasury funded, chain readback by both Treasurer and seller), **Stripe TEST mode** (`sk_test_` only, idempotency key = hold id, PaymentIntent readback), **labeled simulation**. Totals are never mixed.
5. **Recovery that changes something:** a rejected or unverified step is re-bid without the failing agent; a Genesis code agent that got it wrong is evolved against the failing case and replaced only if strictly better on the expanded hidden suite.

## Genesis

* Designer picks the archetype from the gap and the existing workforce (prefers composing existing agents over new code).
* Code archetypes: an independent Examiner writes hidden tests (the Builder never sees them); up to 3 candidates with different strategies compete; the winner must pass every visible test and ≥80% hidden. Losers are kept as rejected lineage.
* Isolation: Docker (`--network none --read-only`, no caps, nobody user) → Linux namespaces (`unshare -r -n -p`) → macOS `sandbox-exec`. Code never runs on weak isolation unless `EVORYN_ALLOW_WEAK_SANDBOX=1`. Plus an AST gate and rlimits.
* Every Genesis agent keeps one identity across versions; the active handler is swapped on promotion. `versions` stores the lineage.

## Personal assistant

* "remember …" saves a fact (only on explicit request), "forget …" deletes, "what do you know about me" lists. Per user, never visible to other users.
* "always allow emailing mom@example.com" → standing approval after a confirm card (still listed on every contract).
* "limit my spending to 20 FET per month" → enforced inside the Treasurer's atomic reserve.
* "remind me / watch / when …" → a commitment (time or monitor). When it fires, EVORYN drafts a contract and **asks**. It never acts on its own.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # OPENAI_API_KEY, Twilio, Gmail app password, optional STRIPE_SECRET_KEY=sk_test_...
python tests/live_smoke.py    # checks each real integration with your keys (read only)
python run.py                 # all agents + Mission Control at http://127.0.0.1:8787/?token=...
```

Publishing to Agentverse is **off** until you set `EVORYN_PUBLISH=true` with `AGENTVERSE_API_KEY`. Then every agent registers itself as a mailbox agent with its README, badges and protocols. A registration only counts as confirmed when the Agentverse API says so.

## Hero mission

See [docs/HERO_MISSION.md](docs/HERO_MISSION.md). The brakes booking is Mission 0, a smoke test on the team's Cal.com demo account. The proposed flagship is getting a renter's security deposit back; its buyer gate is not yet passed.

## Tests and demo missions

```bash
python tests/test_p0.py           # 45 audit regression checks: grants, payments, proofs, idempotency, graphs, isolation
python tests/test_v2.py           # 42 acceptance checks: runtime, verification, market, payments, Genesis, memory, dashboard
python tests/test_adversarial.py  # 30 checks: sandbox escapes, injection, consent, budget, card schemas
python tests/test_v5.py           # 38 checks from the v4 audit: crash windows, simulated vs real money, invoices, approved intents, entailment, direct hire
python demos/stress.py            # chaos test: a deliberately messy model through every agent; fails on any error, raw text or repeat in chat
python tests/test_v4.py           # 25 checks from the v3 audit: exact transfers, claim support, mailbox readback, direct hire, bookings, money
python demos/missions.py          # Missions A, B, C + assistant, end to end with a simulated ASI:One user
```

Benchmarks: `python benchmarks/market_benchmark.py` (selection policy vs fixed, cheapest and highest reputation) and `python benchmarks/genesis_eval.py` (10 cold start tasks with code oracles vs a plain LLM; needs a key).

Missions run the real agents, messages, market, Treasurer, Payment Protocol, Verifier, Outcome Judge, Genesis sandbox and durable runtime; only the LLM and outside providers are deterministic fakes.

* **A. Cross agent execution with a completed outcome:** a market with several bidders, Broker subcontracting Price Scout and Courier (negotiation left *awaiting the shop*), and Booker booking the slot, which counts only because Cal.com's own readback says `accepted`. RequestPayment/CommitPayment exchanged, budget held.
* **B. Unknown capability:** the general parser can't read a new policy format, so Genesis picks the transform archetype, runs a tournament (candidate scores 0/6 vs 6/6 hidden), launches the winner under namespace isolation, and EVORYN hires it. The next job reuses it instead of rebuilding.
* **C. Adversarial:** a specialist fabricates its sources. The Verifier marks them failed, the agent isn't paid, its reputation drops, and the market re-bids without it. Then the Genesis agent meets a new layout and fails the Outcome Judge. Genesis evolves v2 against the failing case, and v2 is promoted only because it beats v1 on the expanded suite (same identity), so the rerun verifies.
* **Assistant:** consent based memory, isolation between users, and a commitment that asks for consent when it fires.

Acceptance criteria and the gap analysis that drove v2: [docs/ARCHITECTURE_V2.md](docs/ARCHITECTURE_V2.md). Agent addresses: `python agents_table.py`.

## Security model (after the independent audit)

* **Signed task grants on every hop.** Every TaskRequest carries an HMAC signed grant bound to user, job, skill, hirer, allowed destinations, spending cap and expiry. Grants are single use and can only narrow when an agent subcontracts. A public Agentverse address can't be driven by someone who just knows it.
* **Operator credentials stay with the operator.** The connected Gmail/Twilio accounts act only for `EVORYN_OWNER_ADDRESS`; other users get "connect your own account".
* **Payments never guess.** `submitting → submitted(tx) → provider_confirmed → settled`, with `settlement_unknown` reconciled from the saved attempt (Stripe replays the same idempotency key; FET re-reads the chain). No rail switch unless the rail proves nothing was sent. Integer atto units and Decimal math. CompletePayment only from the registered payee for the recorded tx.
* **Proof obligations.** Action steps (email, SMS, call, booking) are paid only with provider confirmation. Receipt criteria read values from provider readbacks, not agent output. A cited page must contain the claimed figures. One receipt can't prove two jobs. SMS counts only when delivered.
* **Exactly once, for real.** Atomic database claims for every side effect, SHA-256 Message-IDs stable across restarts, consent re-checked right before each effect.
* **Strict graphs.** Dangling dependencies and cycles are refused; dependents of a failed step are blocked.
* **Private sandbox.** Generated code runs with no network, in new user/pid/mount namespaces with home, repo, data and tmp hidden behind empty tmpfs (or Docker/sandbox-exec), bounded CPU/memory/output.

See [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md) for what is real vs provider test vs simulated, [docs/RUNBOOK.md](docs/RUNBOOK.md), [docs/TEST_LOG.md](docs/TEST_LOG.md), [docs/PROOF_LEDGER.md](docs/PROOF_LEDGER.md), [docs/BENCHMARK_MARKET.md](docs/BENCHMARK_MARKET.md).

## Honesty rules (enforced in code)

* Prose is never proof. No criteria, no verification. No verification, no payment.
* Unfetchable sources are `unconfirmed`. A local registry row is not Agentverse registration. Sandbox evidence is `simulated`.
* Simulated and Stripe test money are labeled everywhere and never counted as settled FET.
* Missing integrations report blocked instead of pretending.

Built for the SJSU Fetch-a-thon 2026.
