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
| **15 specialists** | Sentinel, Breachwatch, Voyager, Chronos, Courier, Caller, Lexicon, Scholar, Shield, Market, Price Scout, Locus, Broker, Advocate, Ledgerly. Each has real tools, market tags, a price policy and evidence requirements checked on every task |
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

## Tests and demo missions

```bash
python tests/test_v2.py           # 42 acceptance checks: runtime, verification, market, payments, Genesis, memory, dashboard
python tests/test_adversarial.py  # 30 checks: sandbox escapes, injection, consent, budget, card schemas
python demos/missions.py          # Missions A, B, C + assistant, end to end with a simulated ASI:One user
```

Missions run the real agents, messages, market, Treasurer, Payment Protocol, Verifier, Outcome Judge, Genesis sandbox and durable runtime; only the LLM and outside providers are deterministic fakes.

* **A. Cross agent execution:** a market with several bidders, Broker subcontracting Price Scout and Courier, the approved email sent exactly once, RequestPayment/CommitPayment exchanged, the budget held, and the negotiation left *awaiting the shop* rather than "done".
* **B. Unknown capability:** the general parser can't read a new policy format, so Genesis picks the transform archetype, runs a tournament (candidate scores 0/6 vs 6/6 hidden), launches the winner under namespace isolation, and EVORYN hires it. The next job reuses it instead of rebuilding.
* **C. Adversarial:** a specialist fabricates its sources. The Verifier marks them failed, the agent isn't paid, its reputation drops, and the market re-bids without it. Then the Genesis agent meets a new layout and fails the Outcome Judge. Genesis evolves v2 against the failing case, and v2 is promoted only because it beats v1 on the expanded suite (same identity), so the rerun verifies.
* **Assistant:** consent based memory, isolation between users, and a commitment that asks for consent when it fires.

Acceptance criteria and the gap analysis that drove v2: [docs/ARCHITECTURE_V2.md](docs/ARCHITECTURE_V2.md). Agent addresses: `python agents_table.py`.

## Honesty rules (enforced in code)

* Prose is never proof. No criteria, no verification. No verification, no payment.
* Unfetchable sources are `unconfirmed`. A local registry row is not Agentverse registration. Sandbox evidence is `simulated`.
* Simulated and Stripe test money are labeled everywhere and never counted as settled FET.
* Missing integrations report blocked instead of pretending.

Built for the SJSU Fetch-a-thon 2026.
