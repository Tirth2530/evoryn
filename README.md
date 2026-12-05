# EVORYN

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

**The personal AI you hire for outcomes, not answers.** Built for the SJSU Fetch-a-thon 2026 on uAgents, Agentverse and ASI:One.

You tell EVORYN what needs to happen, inside ASI:One. It writes an outcome contract with checkable acceptance criteria and a budget cap, asks for your yes, hires a crew of specialist agents through a market, and pays them through the **AgentPaymentProtocol only when an independent Verifier proves the work**. No proof, no pay.

* **Talk to it:** open [ASI:One](https://asi1.ai) and chat with EVORYN, `agent1qgwr2zz7n2v70qsjmu7pptqdkmqmn3udtnachx8g4s2kea0w80wfxkqxxjw` ([Agentverse profile](https://agentverse.ai/agents/details/agent1qgwr2zz7n2v70qsjmu7pptqdkmqmn3udtnachx8g4s2kea0w80wfxkqxxjw/profile))
* **Demo video:** _link added on submission_
* **All 19 agents** are registered on Agentverse as mailbox agents, Active and ASI Available, each with the Chat Protocol and Payment Protocol manifests published.

## Try it in ASI:One

| Say this | What happens |
|---|---|
| `Find 3 auto repair shops near San Jose 95112 with phone numbers.` | Locus and Scholar are hired for the same job. Locus's OpenStreetMap listings are re-checked by the Verifier and Locus is **paid in testnet FET**; web sources that can't be verified earn nothing. |
| `How many days does a California landlord have to return a security deposit? Cite the law.` | Scholar researches; the Verifier opens the statute and confirms the exact sentence ("no later than 21 calendar days…") before any money moves. |
| `Is $480 fair for front brake pads and rotors on a 2018 Civic?` | Price Scout and Market bid; the winner must show sourced prices. |
| `Build a new agent that calculates the date a California landlord must return a deposit: 21 days after move out. Example: Nov 20, 2026 → Dec 11, 2026.` | Genesis designs a calculator, writes hidden tests checked by an independent reference solver, runs a tournament of candidates, launches the winner, and EVORYN hires it. The Verifier re-runs the code to confirm the answer. |
| `who got paid` · `proof` · `status` | The money trail, the evidence behind each step, and what is still running. |

Every job ends with an outcome receipt card that keeps four claims apart: **executed**, **confirmed by the provider**, **outcome verified**, **paid**.

## Agents

| Agent | Address | What it does |
|---|---|---|
| [EVORYN](https://agentverse.ai/agents/details/agent1qgwr2zz7n2v70qsjmu7pptqdkmqmn3udtnachx8g4s2kea0w80wfxkqxxjw/profile) | `agent1qgwr2zz7n2v70qsjmu7pptqdkmqmn3udtnachx8g4s2kea0w80wfxkqxxjw` | Front door in ASI:One. Writes the outcome contract, hires the crew, reports what was proven. |
| [EVORYN Treasurer](https://agentverse.ai/agents/details/agent1qfp6nhdtr9ca6wq6neeupetjzv3lpxsp720s6tgrx7nsrumza34jclhv893/profile) | `agent1qfp6nhdtr9ca6wq6neeupetjzv3lpxsp720s6tgrx7nsrumza34jclhv893` | Holds the job budget and pays agents only for verified outcomes. |
| [EVORYN Verifier](https://agentverse.ai/agents/details/agent1qdk8p0es2f4d24vgr0vp27a2zpnpvjkamrhs2a9l5zzkjxmyty7ckvjes0v/profile) | `agent1qdk8p0es2f4d24vgr0vp27a2zpnpvjkamrhs2a9l5zzkjxmyty7ckvjes0v` | Independent proof checker. Fails closed. Prose is never proof. |
| [EVORYN Watchdog](https://agentverse.ai/agents/details/agent1q22wskj9z6k0kza30hr52y73tt936antu8qst2vn6pp75aymnvxjzq2p3j2/profile) | `agent1q22wskj9z6k0kza30hr52y73tt936antu8qst2vn6pp75aymnvxjzq2p3j2` | Health checks, retries, failover. |
| [EVORYN Guardian](https://agentverse.ai/agents/details/agent1qde2phzr3dkunyw2flfkkgrgzuec50zm2qfhz3pqj2s00jd9l8zu7er3dw5/profile) | `agent1qde2phzr3dkunyw2flfkkgrgzuec50zm2qfhz3pqj2s00jd9l8zu7er3dw5` | Policy gate: every outside action needs your yes. |
| [EVORYN Genesis](https://agentverse.ai/agents/details/agent1qwv5yntmgtea22hrewgjln3lhn8app7678q0wl8llyxhphu3x0wpq3dgqej/profile) | `agent1qwv5yntmgtea22hrewgjln3lhn8app7678q0wl8llyxhphu3x0wpq3dgqej` | Builds, tests and launches a new specialist when none exists. |
| [EVORYN Sentinel](https://agentverse.ai/agents/details/agent1qf4jtdzt5jjqtu6dwc4yej3d797c5f74vg5jmfmhxnepdr4892wxc2vzy3l/profile) | `agent1qf4jtdzt5jjqtu6dwc4yej3d797c5f74vg5jmfmhxnepdr4892wxc2vzy3l` | Locks down your accounts when a device is lost or hacked. |
| [EVORYN Breachwatch](https://agentverse.ai/agents/details/agent1qfh9hjkrztq3yd9zerv6avekyyw59enc7uhvanrnal7a7dksszy2xu2rqdg/profile) | `agent1qfh9hjkrztq3yd9zerv6avekyyw59enc7uhvanrnal7a7dksszy2xu2rqdg` | Tells you which of your accounts leaked, live. |
| [EVORYN Chronos](https://agentverse.ai/agents/details/agent1qf2zpgxu9tkdrgqg0uchnarvz5qzdjj5p45p868f7fzpceem6pp5c7t59wn/profile) | `agent1qf2zpgxu9tkdrgqg0uchnarvz5qzdjj5p45p868f7fzpceem6pp5c7t59wn` | Puts deadlines and plans on your calendar. |
| [EVORYN Lexicon](https://agentverse.ai/agents/details/agent1qwhvnju47ap65fzxsntxg2xkvxjvy5c4qlc9sn0xncqaxq5k6gpcz4uskx3/profile) | `agent1qwhvnju47ap65fzxsntxg2xkvxjvy5c4qlc9sn0xncqaxq5k6gpcz4uskx3` | Reads policies, bills and contracts, and proves every fact with a quote. |
| [EVORYN Scholar](https://agentverse.ai/agents/details/agent1q0lrt052yuf4kr7ys47fp67zduxphtcs0mek4yn9mtp5hg5z7j705t95std/profile) | `agent1q0lrt052yuf4kr7ys47fp67zduxphtcs0mek4yn9mtp5hg5z7j705t95std` | Live research with sources, never from memory. |
| [EVORYN Shield](https://agentverse.ai/agents/details/agent1qfju7wn2rt3jrq53e83fz4kak6gnglnjqczfhapsqcxd987zyu7g6d6u7v2/profile) | `agent1qfju7wn2rt3jrq53e83fz4kak6gnglnjqczfhapsqcxd987zyu7g6d6u7v2` | Insurance advocate: what's covered and what to file. |
| [EVORYN Market](https://agentverse.ai/agents/details/agent1qdze2x4ch9fjw7rcafmkkr8xnxajvfxjenh5q9cuz53faqcs0r8z74y7tsv/profile) | `agent1qdze2x4ch9fjw7rcafmkkr8xnxajvfxjenh5q9cuz53faqcs0r8z74y7tsv` | Finds the best replacement you can actually get today. |
| [EVORYN Price Scout](https://agentverse.ai/agents/details/agent1qf9vwjqjkhd6mhhgrjfc47lv8cm8d4tqeev3n2z2q77kdderthr7glzacrf/profile) | `agent1qf9vwjqjkhd6mhhgrjfc47lv8cm8d4tqeev3n2z2q77kdderthr7glzacrf` | Tells you if a quote is fair, with sources. |
| [EVORYN Locus](https://agentverse.ai/agents/details/agent1qt2vjg09uddgtnr2tesenq4u8xcmu0j2qzyjpu0gqgk8m42hndvsza9ag78/profile) | `agent1qt2vjg09uddgtnr2tesenq4u8xcmu0j2qzyjpu0gqgk8m42hndvsza9ag78` | Finds real local businesses with phone numbers (OpenStreetMap). |
| [EVORYN Broker](https://agentverse.ai/agents/details/agent1qtxgdw3qqjjcmmg07fsndftlqwtjpdmvfhd0vsu2k0d6anmcm4gtg0xplel/profile) | `agent1qtxgdw3qqjjcmmg07fsndftlqwtjpdmvfhd0vsu2k0d6anmcm4gtg0xplel` | Negotiates prices and bills down for you. |
| [EVORYN Advocate](https://agentverse.ai/agents/details/agent1qgw3mnrr8uyjqdx8zhwerxxgtn7ehlvqnuqgsxuua7jc6qtd8pjfkzr0gdq/profile) | `agent1qgw3mnrr8uyjqdx8zhwerxxgtn7ehlvqnuqgsxuua7jc6qtd8pjfkzr0gdq` | Turns 'that's not fair' into a cited demand letter. |
| [EVORYN Ledgerly](https://agentverse.ai/agents/details/agent1qfzsgqqw2258nkxf0xg5gv06dzjsjx5ufpcce3d0mnm3ukq3pjkm5l9t8jz/profile) | `agent1qfzsgqqw2258nkxf0xg5gv06dzjsjx5ufpcce3d0mnm3ukq3pjkm5l9t8jz` | Finds the overcharges hiding in your bills. |
| [EVORYN Booker](https://agentverse.ai/agents/details/agent1qfajm4s6mf2pmul3gmsxgpltf9znznqhz3esp7pzwlxwknvl806dg2kya66/profile) | `agent1qfajm4s6mf2pmul3gmsxgpltf9znznqhz3esp7pzwlxwknvl806dg2kya66` | Turns 'find me a time' into a confirmed Cal.com booking. |

Three more specialists ship in the code and start automatically when their integration is configured: **Courier** (email and SMS, needs Gmail app password or Twilio), **Caller** (phone calls, needs Twilio), **Voyager** (inbox and travel, needs Gmail IMAP). The public deployment doesn't run them, so nothing unusable is listed.

## Why someone would hire it

Real problems don't arrive one task at a time. A stolen phone means security, travel, a carrier, an insurer, money and a store, all at once, with a deadline. A chatbot gives you a checklist. EVORYN does the work, shows you who did what, what was independently confirmed, what is still waiting on someone else, and what it cost. It never calls something done that it couldn't verify.

## What's inside

| Layer | What it does |
|---|---|
| **EVORYN core** | ASI:One front door. Contracts, consent cards, durable job graph, recovery, receipts, memory, commitments |
| **Specialists** | 13 live: Sentinel, Breachwatch, Chronos, Lexicon, Scholar, Shield, Market, Price Scout, Locus, Broker, Advocate, Ledgerly, Booker (Cal.com bookings). 3 optional: Courier, Caller, Voyager. Each has real tools, market tags, a price policy and evidence requirements checked on every task |
| **Treasurer** | Atomic budget reserves (job cap + user's monthly limit). The only **buyer** in AgentPaymentProtocol |
| **Verifier** | Re-checks every piece of evidence against its source. Each item ends confirmed / unconfirmed / failed / simulated. Fails closed |
| **Outcome Judge** | Deterministic evaluation of acceptance criteria (evidence counts, fields, numbers, lists, text) |
| **Watchdog** | Health pings, retry policy, failover |
| **Guardian** | Contract review. Only destinations the user typed (or pre approved) can be contacted. Flags prompt injection |
| **Genesis** | Agent foundry: transform, verifier, optimizer, compute (code, tournaments, hidden tests checked by a reference solver, real isolation), composite (new specialist made of existing agents), monitor (watches an agent's output) |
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

Requires Python 3.11 or newer.

```bash
git clone https://github.com/Tirth2530/evoryn.git && cd evoryn
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # fill in the keys below
python run.py                 # all agents + Mission Control at http://127.0.0.1:8787/?token=...
```

To publish to Agentverse and use it from ASI:One, set `EVORYN_PUBLISH=true`, `EVORYN_MAILBOX=true` and `AGENTVERSE_API_KEY`. Every agent then registers itself as a mailbox agent with its README, badges and protocols, and keeps its Agentverse status current. Put your ASI:One sender address in `EVORYN_OWNER_ADDRESS` (comma separated if you have several) so outside actions run only for you.

### Extra resources

| Resource | Needed for | Where |
|---|---|---|
| OpenAI API key (`OPENAI_API_KEY`) | Planning, live web search, entailment checks | [platform.openai.com](https://platform.openai.com/api-keys) |
| Agentverse API key (`AGENTVERSE_API_KEY`) | Registering the agents, mailboxes, ASI:One | [agentverse.ai](https://agentverse.ai) → Profile → API Keys |
| Testnet FET | Paying agents through the Payment Protocol (the Treasurer wallet is funded from the faucet automatically when possible) | Fetch.ai Dorado testnet faucet (requested automatically by the Treasurer) |
| Cal.com API key + event type id (`CALCOM_API_KEY`, `CALCOM_EVENT_TYPE_ID`) | Booker | [cal.com](https://cal.com) → Settings → Developer |
| Stripe test key (`STRIPE_SECRET_KEY=sk_test_…` or `rk_test_…`), optional | Backup payment rail in test mode only (live keys are refused) | [dashboard.stripe.com](https://dashboard.stripe.com/test/apikeys) |
| Gmail app password or Twilio, optional | Courier, Caller, Voyager | see [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md) |

`python tests/live_smoke.py` checks each configured integration with your keys (read only).

## Hero mission

See [docs/HERO_MISSION.md](docs/HERO_MISSION.md). The brakes booking is Mission 0, a smoke test on the team's Cal.com demo account. The proposed flagship is getting a renter's security deposit back; its buyer gate is not yet passed.

## Tests and demo missions

```bash
python tests/test_p0.py           # 45 audit regression checks: grants, payments, proofs, idempotency, graphs, isolation
python tests/test_v2.py           # 42 acceptance checks: runtime, verification, market, payments, Genesis, memory, dashboard
python tests/test_adversarial.py  # 30 checks: sandbox escapes, injection, consent, budget, card schemas
python tests/test_live.py         # 14 checks from real ASI:One runs: web verification, invented criteria, booking terms, Genesis calculators
python tests/test_v5.py           # 42 checks from the v4 audit: crash windows, simulated vs real money, invoices, approved intents, entailment, direct hire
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

Acceptance criteria and the gap analysis that drove v2: [docs/ARCHITECTURE_V2.md](docs/ARCHITECTURE_V2.md). Agent addresses for your own deployment: `python agents_table.py` (they derive from your `EVORYN_SEED_PREFIX`).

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
