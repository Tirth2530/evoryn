# EVORYN

![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)
![tag:hackathon](https://img.shields.io/badge/hackathon-5F43F1)

**The personal AI you hire for outcomes, not answers.**

You tell EVORYN what needs to happen, inside ASI:One. It writes an outcome contract with a budget cap, asks for your yes, then hires a crew of specialist agents, pays them only after an independent Verifier checks their proof, builds a brand new agent when nobody can do a step, and hands back a receipt that separates **verified**, **waiting on others** and **blocked**.

> "My phone was stolen and I fly tomorrow. Lock down my accounts, find my flight, tell my carrier, file the insurance claim, and find me a replacement under $500 in San Jose."

One message. 21 agents on Agentverse. Real calls, real emails, real on chain payments, a new agent born mid job, and nothing claimed that wasn't proven.

---

## Why someone would hire it

Real life problems don't come one task at a time. A stolen phone means security, travel, a carrier, an insurer, money and a store, all at once, with a deadline. Today you do that coordination yourself across six apps and three phone queues. A chatbot gives you a checklist. EVORYN does the work, and shows you exactly what got done, who did it, what it cost and what is still waiting.

* **Outcome contract instead of a prompt:** what "done" means, the budget cap, every outside action listed for your approval, and what is *not* promised.
* **A real labor market:** specialists are independent agents with their own addresses and prices. They hire each other (Shield hires Lexicon, Broker hires Price Scout and Caller).
* **Paid only for verified work:** the Treasurer reserves funds under a hard cap and settles on the Fetch.ai testnet after the Verifier passes the evidence. Simulated money is never shown as verified.
* **Genesis:** when no agent can do a step, EVORYN designs a new one, tests it against hidden cases it never saw, launches it with its own identity and registers it on Agentverse. Next time, it reuses it.
* **Honest by construction:** permissions are enforced in code, not prompts. Unapproved destinations are blocked. Documents are data, so injected instructions are flagged and ignored.

## How it works

```mermaid
flowchart LR
  U[You in ASI:One] -->|Chat Protocol + cards| E[EVORYN]
  E -->|contract review| G[Guardian]
  E -->|reserve / settle| T[Treasurer]
  E -->|hire| S[15 specialists]
  S -->|subcontract| S
  S -->|proof| V[Verifier]
  V -->|pass| T
  T -->|FET testnet tx| S
  E -->|capability gap| N[Genesis]
  N -->|test, launch, register| X[New agent]
  E -->|hire| X
  W[Watchdog] -.->|health, retry, failover| S
  E -->|receipt + proof cards| U
```

Inside ASI:One the user sees: a **form card** for missing details, a **review card** for the outcome contract, live progress messages, a **custom receipt card** (verified / waiting / blocked / money) and a **carousel** of the crew with a "Show proof" button per agent. Optional: set `EVORYN_USER_FEE_FET` and EVORYN requests payment through the official **AgentPaymentProtocol** before starting.

## The workforce

| Agent | Job | Real | Sandbox (labeled) |
|---|---|---|---|
| **EVORYN** | Front door, contracts, orchestration, receipts | | |
| Sentinel | Lock down accounts after device loss | breach lookup | device session authority |
| Breachwatch | Which accounts leaked | XposedOrNot, Pwned Passwords (k-anonymity) | |
| Voyager | Keep the trip alive | inbox search (IMAP), airline policy research | |
| Chronos | Calendar events and reminders | ICS invites by email | |
| Courier | Approved emails and texts | SMTP + Sent folder readback, Twilio SMS | |
| Caller | Phone calls you hate making | Twilio Voice, recording, Whisper transcript | |
| Lexicon | Read documents with proof | quote checked extraction, injection screening | |
| Scholar | Live research with sources | OpenAI web search with citations | |
| Shield | Insurance advocate | policy reading, claim email | insurer portal |
| Market | Best replacement available today | live offers with sources | checkout |
| Price Scout | Is this quote fair | live price bands, math in code | |
| Locus | Real local businesses | OpenStreetMap (Nominatim + Overpass) | |
| Broker | Negotiate prices and bills | via Caller / Courier | |
| Advocate | Cited demand letters | law research + approved sending | |
| Ledgerly | Overcharges in bills | totals recomputed in code | |
| Treasurer | Budget, escrow, settlement | FET testnet transfers verified on chain | simulated ledger fallback |
| Verifier | Independent proof checks | provider readback (IMAP, Twilio, chain, HTTP) | |
| Watchdog | Health, retries, failover | | |
| Guardian | Policy gate on every contract | | |
| Genesis | Builds new agents | sandboxed codegen, hidden tests, Agentverse registration | |

Agent addresses depend on your `EVORYN_SEED_PREFIX`. Generate the table with `python agents_table.py` and paste it into [AGENTS.md](AGENTS.md).

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # add AGENTVERSE_API_KEY, OPENAI_API_KEY, Twilio, Gmail app password
python tests/live_smoke.py   # checks every real integration with your keys
python run.py                # starts all agents, registers them on Agentverse, Mission Control on :8787
```

Every agent registers itself on Agentverse as a mailbox agent with its README and the Chat Protocol, so each one is discoverable and directly hireable in ASI:One. Find **EVORYN** in ASI:One and start talking.

**Payments:** the Treasurer asks the Dorado faucet for testnet FET at startup. With a funded wallet every settlement is a real transfer that the Verifier reads back from the chain (explorer links in the receipt and dashboard). Without funds it falls back to a simulated ledger that is always labeled and never counted as verified.

**Mission Control** (`http://localhost:8787`) is an optional, read only live view: the agent constellation with animated hires and payments, the event ledger, jobs and the money trail. The product itself lives entirely in ASI:One.

## Tests

```bash
python tests/test_adversarial.py   # 30 checks: sandbox escapes, injection, consent, budget cap, double pay, card schemas
python tests/e2e_offline.py        # whole company + simulated ASI:One user, providers faked, Genesis included
```

The offline end to end run plays a stolen phone job through form card, contract card, approval, five parallel hires, a capability gap, Genesis building and launching a parser that passes 6/6 hidden tests, an unapproved email being blocked, budget enforcement, settlement and the receipt cards.

## Safety model

* **Consent in code:** Courier, Caller and Chronos only contact destinations stored as approved for that job. Guardian only allows destinations the user typed themselves; anything the planner or a document invented is dropped and shown to the user. Saying "stop" revokes consent mid job.
* **Money:** hard per job cap enforced by the Treasurer (`settled + reserved + new <= cap`), idempotent settlement, negative amounts rejected, chain readback before anything is called verified.
* **Genesis:** generated code is deterministic Python with a small import allowlist; AST gate bans eval/exec/open/getattr/dunders/network; tests run in a resource limited subprocess with an empty environment; the builder never sees the hidden tests; agents that miss 80% of hidden cases are not launched; recursion depth is capped.
* **Truthful states:** `verified`, `awaiting_external`, `blocked`, `rejected`. An insurance claim is "submitted", never "approved". Missing integrations report blocked instead of pretending.

## Project layout

```
evoryn/
  agents/core.py         EVORYN orchestrator (contracts, cards, execution graph, receipts, payment protocol)
  agents/specialists.py  the 15 specialists
  agents/infra.py        Treasurer, Verifier, Watchdog, Guardian, Genesis
  genesis/               forge (design, examine, build), sandbox runner, host for new agents
  tools/                 email, Twilio, OSM + breach APIs, documents, chain settlement, sandbox providers
  base.py                EvoAgent: identity, chat + work protocols, Agentverse registration, paid hire()
  cards.py               ASI:One interactive cards (official uagents_core card schemas)
  store.py               SQLite: jobs, append only events, payments, registry
  dashboard/             Mission Control
run.py                   start everything
```

Built for the SJSU Fetch-a-thon 2026.
