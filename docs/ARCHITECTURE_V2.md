# EVORYN v2: gap analysis, design, acceptance criteria

## 1. Gap analysis of v1 (verified against the code, not the pitch)

| Area | v1 reality | Severity | Audit claim correct? |
|---|---|---|---|
| Task execution | Job graph runs inside the chat handler coroutine. A restart mid job loses all progress; no per step state. | P0 | yes |
| Idempotency | Settlement is idempotent per hold; steps are not (a retried step can repeat an external action). | P0 | partly |
| Budget | `reserve` reads spend then writes the hold in two statements. Concurrent hires can overshoot the cap. | P0 | yes |
| Dashboard | Bound to 0.0.0.0, no auth, shows job text and events. | P0 | yes |
| Verifier | Fails open: unfetchable citations pass, a local registry row counts as "registration", sandbox readback counts as verified. One boolean for everything. | P0 | yes |
| Status model | "verified" conflates executed / provider confirmed / outcome achieved / paid. | P0 | yes |
| Outcome | Success criteria are prose only; nothing checks them. | P0 | yes |
| Payments | Inter agent settlement uses a custom SettlementNotice, not AgentPaymentProtocol. Demo rows were simulated. | P0 | yes |
| Economy | Fixed prices, no competition, no reputation. | P1 | yes |
| Genesis | Only generates deterministic document parsers. Isolation is AST filter + rlimits in a normal subprocess (network reachable). | P1 | yes |
| Personal context | No memory, no commitments, no triggers, approvals are per job only. Session keyed by sender but store is not user scoped. | P1 | yes |
| Demos | One offline scenario. | P1 | yes |
| Mission Control | 2D, mostly declared structure, no replay, no DAG. | P2 | yes |
| Agentverse | Registration code path exists, never exercised live; the dashboard showed 0 registered. | Final | yes |

Kept from v1: agent identities (seed derivation unchanged), chat + work protocols, card builders, specialists, Treasurer/Verifier/Watchdog/Guardian/Genesis roles, SQLite ledger, dashboard API shape.

## 2. Design

### 2.1 Typed contracts (contracts.py, extended)
* `ClaimLevel`: per task four independent claims
  * `executed`: the agent performed the action (tool call returned)
  * `provider_confirmed`: an external system acknowledged it, checked by the Verifier via readback
  * `outcome_verified`: the step's acceptance criteria evaluated true by the Outcome Judge
  * `payment`: `none | reserved | settled_onchain | settled_simulated | released`
* `EvidenceCheck`: `confirmed | unconfirmed | failed | simulated` (replaces the boolean). Fail closed: only `confirmed` counts toward provider confirmation.
* `Criterion` (machine checkable): `{type: evidence|field|number|count|text, ...}` evaluated deterministically.
* `Proposal`, `CallForProposals` (economy), `Commitment`, `ConsentRecord`, `StandingApproval` (assistant), `AgentVersion` (Genesis lineage).

### 2.2 Durable runtime (runtime.py)
* `tasks` table: one row per plan step with status, attempts, idempotency key, inputs, result, claims.
* `JobRunner`: dependency graph scheduler with a concurrency limit, persists every transition, resumes `running`/`pending` jobs on boot, never re runs a step whose external action already committed (idempotency key checked before execution).
* Cancellation and consent revocation are checked between steps and before each external action.

### 2.3 Money
* `store.reserve_atomic`: `BEGIN IMMEDIATE` transaction computing committed spend and inserting the hold together. Cap invariant cannot be raced.
* Real AgentPaymentProtocol between agents: Treasurer is the **buyer** role, every specialist the **seller** role.
  `SettlementDue (work)` -> seller `RequestPayment` -> Treasurer pays (FET testnet) -> `CommitPayment(tx)` -> seller independently verifies the tx on chain -> `CompletePayment` (or `CancelPayment`). Treasurer records both its own chain readback and the seller's completion.
* Payment states never collapse: `settled_onchain` only after chain readback; `settled_simulated` is always labeled and excluded from "FET settled" totals.

### 2.4 Economy (market.py)
* Specialists declare capability tags and a pricing policy (base price, load factor, complexity factor).
* `CallForProposals` goes to every agent advertising the tag; each answers a `Proposal(price, eta, confidence)`.
* Selection score = reliability (Beta smoothed verified outcome rate) x suitability / normalized price, with latency penalty, max price and permission filters. Decision and all bids are logged.
* Reputation is updated only from Outcome Judge results, never from self reports.
* Nested subcontracting draws from the same job budget through the atomic reserve; depth is capped.

### 2.5 Verification and outcomes (verify.py, outcome.py)
* Verifier fails closed. Registration needs an Agentverse API confirmation flag, not a local row. Unreachable citations are `unconfirmed`. Sandbox evidence is `simulated`.
* Outcome Judge evaluates step and contract criteria against task data + checked evidence. Contract status = function of criteria, not of tool success.

### 2.6 Genesis v2 (genesis/)
Archetypes chosen by the Designer from the gap:
* `transform`: deterministic data extraction/reconciliation (code)
* `verifier`: deterministic acceptance check (code)
* `optimizer`: constrained allocation/planning (code)
* `composite`: a new reusable specialist composed from existing agents as a validated declarative workflow (no code)
* `monitor`: a condition over an existing agent's output evaluated on a schedule (no code beyond a safe expression)

Code archetypes: **tournament** of up to 3 candidates scored on the same hidden suite (correctness first, then latency). Best qualifying candidate becomes active; later versions are promoted only if strictly better. Lineage in `agent_versions`.

Isolation backends, strongest available: Docker (`--network none --read-only --memory`), Linux namespaces via `unshare` (no network, new user/pid ns), macOS `sandbox-exec` (deny network and writes). Plain rlimit subprocess counts as weak isolation, and launching a code agent on it is refused unless `EVORYN_ALLOW_WEAK_SANDBOX=1`.

### 2.7 Personal assistant (memory.py)
* Per user `profile` facts saved only on explicit consent ("remember..."), deletable ("forget..."), each with provenance.
* `commitments`: time triggers or monitor triggers; when due, EVORYN drafts a new contract and asks for consent. It never acts beyond a standing approval.
* `standing_approvals`: per user contacts and a monthly spend ceiling, set explicitly.
* Every table is keyed by user; a job can only read its own user's context.

### 2.8 Demonstrations (demos/missions.py)
* A. Cross agent execution: bidding, subcontracting, real tools (faked offline), payment protocol, receipt.
* B. Unknown capability: Genesis tournament builds a new specialist, launches it, EVORYN hires it, a second job reuses it.
* C. Adversarial: a specialist returns fabricated evidence; Verifier rejects; reputation drops; Watchdog fails over; Genesis evolves a verifier/transform v2 that beats v1; rerun passes.

### 2.9 Mission Control v2
Three.js scene driven only by backend events: workforce, economy, evolution views; edges only from observed messages; Genesis agents materialize when published; job DAG panel with per task claims; timeline replay scrubber. Localhost bound, token required.

## 3. Acceptance criteria (each has a test)

| # | Criterion | Test |
|---|---|---|
| R1 | Killing the runner mid job and restarting resumes pending steps and does not repeat a committed external action | test_runtime |
| R2 | 20 concurrent reservations against a cap never exceed it | test_runtime |
| R3 | DAG runs independent steps in parallel and respects dependencies | test_runtime |
| V1 | Unfetchable citation -> unconfirmed; local registry row -> not registration proof; sandbox -> simulated | test_verify |
| V2 | A step with executed=true but failing criteria ends `outcome_verified=false` and the job is not complete | test_verify |
| P1 | Inter agent settlement exchanges RequestPayment/CommitPayment/CompletePayment messages | e2e missions |
| P2 | Simulated settlements are never counted as settled FET anywhere (store, receipt, dashboard API) | test_economy |
| E1 | With 2+ bidders the selection follows score; a low reputation agent loses to a pricier reliable one | test_economy |
| E2 | Reputation changes only from Outcome Judge results | test_economy |
| G1 | Designer picks the archetype matching the gap; composite agents validate their workflow | test_genesis |
| G2 | Tournament picks the best of N on hidden tests; v2 replaces v1 only if strictly better | test_genesis |
| G3 | Generated code cannot open a network socket under the chosen backend | test_genesis |
| A1 | Facts are saved only after explicit consent and deleted on forget; another user cannot read them | test_memory |
| A2 | A due commitment produces a consent request, not an action | test_memory |
| D1-3 | Missions A, B, C pass end to end offline | demos/missions.py |
| M1 | Dashboard refuses requests without the token and binds to 127.0.0.1 by default | test_dashboard |


## 4. v3 hardening (independent audit response)

| Audit item | Fix | Regression tests |
|---|---|---|
| P0.1 unauthenticated work requests, shared credentials | `evoryn/grants.py` signed single use grants verified in every TaskRequest handler; replies accepted only from the expected sender; SettlementDue/CommitPayment only from the Treasurer; operator credentials only for `EVORYN_OWNER_ADDRESS` | test_p0 P0.1 (11) |
| P0.2 ambiguous payments | `evoryn/treasury.py` state machine with `settlement_unknown` and reconciliation, `KnownNoTransfer` as the only fallback trigger, `evoryn/money.py` Decimal/atto, hold term checks, CompletePayment sender+tx checks | test_p0 P0.2 (10) |
| P0.3 self reported outcomes | `requires_provider` + `payment_decision`, `receipt` criteria over provider readbacks, claim term support on citations, receipt reuse ban, SMS delivered only | test_p0 P0.3 (9) |
| P0.4 racy side effects, unstable IDs | atomic `effects` table claims, `email_message_id` (SHA-256), consent guard per effect | test_p0 P0.4 (4) |
| P0.5 graph semantics | `validate_plan`, dependents of unverified prerequisites blocked | test_p0 P0.5 (5) |
| P0.6 sandbox filesystem | mount namespace with tmpfs over home/repo/data/tmp, validated forced backend, bounded output, rlimits | test_p0 P0.6 (6) |
| P1.1 outcome beyond email | Booker (Cal.com) with provider readback receipt criterion; Mission A asserts the completed outcome | missions A |
| P1.2 unseen Genesis tasks | `benchmarks/genesis_eval.py`: 10 tasks, 3 archetypes, code oracles, plain LLM baseline | needs key |
| P1.3 market vs baselines | `benchmarks/market_benchmark.py` | docs/BENCHMARK_MARKET.md |
| P1.5 traceable 3D | job inspector message trace (sender, receiver, protocol, tx), payment states incl. uncertain | screenshot |

```mermaid
flowchart TB
  subgraph ASI[ASI:One]
    U[User]
  end
  U -- ACP chat + cards --> CORE[EVORYN core]
  CORE -- root grant on approval --> G{{grants: user, job, skill, hirer, targets, cap, exp}}
  CORE -- TaskRequest + child grant --> SP[Specialists]
  SP -- narrower grant --> SUB[Subcontractors]
  SP -- evidence --> VER[Verifier: provider readback, claim support, receipt binding]
  VER --> OJ[Outcome Judge: receipt / evidence / field criteria]
  OJ -- pay | hold | release --> TR[Treasurer]
  TR -- RequestPayment / CommitPayment / CompletePayment --> SP
  TR --> RAILS[(FET testnet | Stripe test | labeled sim)]
  TR -- uncertain --> REC[Reconciler]
  CORE --> RT[(Durable runtime: tasks, effects, payments, events)]
  CORE -- gap / failure --> GEN[Genesis: tournament, oracle or examiner tests, isolated sandbox]
  GEN --> NEW[New or evolved agent, same identity]
```


## v4 changes (independent audit of v3)

Each issue first reproduced as a failing check on v3 (`docs/V4_RED.txt`, 4/25), then fixed (`docs/V4_GREEN.txt`, 25/25).

1. **Exact transfers.** `chain.verify_transfer` decodes MsgSend from GetTx and requires one send of exactly `amount_atto`
   from the Treasurer to the seller, tx code 0 and the hold in the memo. Substring matching on raw logs is gone.
2. **Citations.** Answers become structured claims (one per sentence: its figures, or distinctive words). A page confirms
   only when every term of one claim co-occurs within a window. No claims attached means unconfirmed.
3. **email_found.** Re-read from the owner's mailbox by the Verifier; fabricated ids fail.
4. **Direct hire.** Non-owners are redirected to EVORYN with zero work done; the owner's direct hire runs through reserve,
   Verifier, Judge and settlement like any hire. Per sender hourly rate limit on new requests.
5. **Bookings.** Provider identity (event type), attendee and start instant are checked; the business name comes from
   config and a different requested business is called out explicitly.
6. **Lost responses.** Booker passes a reconcile function (`calcom.find_by_idem`) to `external_once`.
7. **Durable before wake.** `external_once` writes the effect row before signaling in process waiters. (Under asyncio this
   could not be reproduced, as there was no await between the two; fixed anyway and covered by the concurrency check.)
8. **Money.** `real_paid()` counts only `settled_onchain`; `summarize_money()` buckets everything else; a `target_outcome`
   claim separates "service done" from "your goal reached".
9. **Self attested evidence.** computation, test_report and document are recomputed, re-run or re-hashed by the Verifier.
10. **Production gate.** `config.production_problems()`; `run.py` refuses to publish while any exist. Dashboard masks emails
    and phone numbers in every response.


## v5 changes (independent audit of v4)

Red: `docs/V5_RED.txt` (final test file on unchanged v4: 6/38). Green: `docs/V5_GREEN.txt` (38/38).

- **P0-A economic work ids.** `economic_work_id(user, job, step, provider, quote, version)` is persisted in `work` before
  dispatch and maps to one hold. A restarted step reuses the hold; a settled award replays its recorded result; an unpaid
  (released) attempt may retry as a new award; a failover to another provider releases the old hold and is a new award.
  Crash windows tested: after reserve, seller work, verification, broadcast, readback, seller completion, and before the
  task row write. `treasury.sweep()` turns attempts interrupted mid flight into `settlement_unknown` and reconciles them
  from the saved tx (it was never called before v5).
- **P0-B acceptance modes.** simulation / test provider / real provider / computational. The Treasurer records the economy
  per hold (it can only get stricter) and `choose_rails` gives a demo hold nothing but a simulated credit.
- **P0-C invoices.** Per job invoice with a unique reference in the memo, exact atto amount, expiry; consumption keyed by
  (chain, tx hash, message index); unreadable chain keeps the invoice pending and is rechecked on the tick.
- **P0-D approved intents.** `evoryn/intents.py`. Booking terms shown on the card are frozen at approval; substitution of
  a named business needs its own yes; the Booker acts only inside the intent (window, calendar conflicts); the Verifier
  compares readback with the intent.
- **P0-E entailment and artifacts.** `evoryn/entail.py` (one sentence, units, subject, negation, comparison, year; model
  judge when configured). Documents count only as job bound artifacts with a full hash recorded at write time.
- **P0-F direct hire.** The owner's direct hire is staged (cap, contacts, possible actions) and runs only after a second
  "approve"; no grant is minted before. `EVORYN_DIRECT_NO_APPROVAL` exists for debugging and blocks publishing.
- **P1.** Paginated, bounded, ambiguity aware booking reconciliation; payment vocabulary (testnet tokens vs Stripe test vs
  simulated vs revenue); market benchmark with single orchestrator, LLM as agent, fixed team baselines and a misaction
  metric, with losses reported; `benchmarks/genesis_novel.py` for held out specs (needs a key, not run).
