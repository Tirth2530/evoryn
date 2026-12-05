# Test log

Commit base: 44611f3 · 2026-12-05T10:20Z · isolation backend: unshare

Providers in missions are deterministic fakes; nothing here is a live provider result.

## tests/test_p0.py
```
P0.4 exactly once side effects
  ✓ 20 concurrent coroutines execute the effect once  (1 calls)
  ✓ 2 processes racing on one key execute the effect once  (1 executions)
  ✓ Message-IDs are stable across processes  ({'<evoryn-9ad639bc94cca570d556fc9d99a523b7@evoryn.agent>'})
  ✓ consent re-checked before each side effect
P0.5 dependency graph integrity
  ✓ dangling dependency rejected
  ✓ cycle rejected
  ✓ duplicate step ids rejected
  ✓ valid DAG accepted
  ✓ failed prerequisite blocks the dependent (no payment/email runs)  ({'step': 'pay', 'skill': 'x', 'status': 'blocked', 'price': 0, 'summary': 'Not started: prerequisite a did not reach a verified outcome'})
P0.1 capability bound authorization
  ✓ valid grant verifies
  ✓ forged signature rejected
  ✓ other job's id rejected
  ✓ wrong skill rejected
  ✓ unknown sender (not the hirer) rejected
  ✓ expired grant rejected
  ✓ missing grant rejected
  ✓ subcontractor cannot widen contact scope
  ✓ subcontractor cannot raise the spending cap
  ✓ replayed grant (used task id) rejected
  ✓ another user can't reach the owner's inbox/SMTP
P0.2 payment reconciliation
  ✓ decimal money: 0.1 + 0.2 == 0.3
  ✓ atto units are integers
  ✓ same hold reused with a different amount is rejected
  ✓ broadcast then lost readback -> settlement_unknown (no fallback, no retry)  (settlement_unknown)
  ✓ reconciliation confirms it from the saved tx
  ✓ known no transfer -> failed_no_transfer (safe to try another rail)
  ✓ CompletePayment from a different agent is ignored
  ✓ CompletePayment with a different tx is ignored
  ✓ CompletePayment from the payee with the recorded tx is accepted
  ✓ seller ack alone never settles
P0.3 evidence to outcome proofs
  ✓ action step without provider confirmation is not paid
  ✓ action step with confirmation is paid
  ✓ self reported 'accepted' doesn't beat the provider receipt
  ✓ receipt criterion reads the provider's observed value
  ✓ unconfirmed receipts don't count
  ✓ live page that doesn't support the claim -> unconfirmed  (page loads but doesn't mention 480, 650)
  ✓ page containing the claimed figure -> confirmed
  ✓ the same provider receipt can't prove two jobs  (receipt already used as proof for j_one)
  ✓ SMS queued is not delivered
P0.6 generated code isolation
  ✓ cannot read <repo>/.env.p0test  (DENIED FileNotFoundError)
  ✓ cannot read <data>/evoryn.db  (DENIED FileNotFoundError)
  ✓ cannot read /root/.bashrc  (DENIED FileNotFoundError)
  ✓ cannot write into the project
  ✓ output flood is bounded
  ✓ unknown forced backend refused

45 P0 regression checks passed
```

## tests/test_v2.py
```
R1-R3 durable runtime
  ✓ R3 independent steps start together
  ✓ crash leaves durable state (a done, b interrupted)  ({'a': 'verified', 'b': 'running', 'c': 'pending'})
  ✓ R1 resume finishes the remaining steps
  ✓ R1 committed side effects are never repeated  (['a', 'b', 'c'])
  ✓ R1 'a' was not re-executed on resume
  ✓ ambiguous side effect is not repeated (needs reconciliation)
  ✓ R2 concurrent reservations never exceed the cap  (5 granted, committed 5.0)
  ✓ monthly limit enforced across jobs
  ✓ payment state machine is compare-and-set
V1-V2 fail closed verification and outcome judging
  ✓ V1 unfetchable citation is unconfirmed, not verified
  ✓ V1 local registry row is not Agentverse proof  (running locally; Agentverse registration not confirmed)
  ✓ V1 sandbox evidence is 'simulated', never confirmed
  ✓ simulated settlement is never confirmed
  ✓ SMTP acceptance without readback is unconfirmed
  ✓ unknown evidence kind fails
  ✓ V2 executed but criteria unmet -> outcome not verified
  ✓ number criteria parse money strings
  ✓ no criteria never counts as verified
E1-E2 / P2 market, reputation, payments
  ✓ E1 reliable agent beats a cheaper unreliable one  (0.806 vs 0.134)
  ✓ E1 equal reliability -> cheaper wins
  ✓ E2 reputation is Beta smoothed from judged outcomes
  ✓ P2 simulated, test and on chain totals are kept apart
  ✓ P2 released funds don't count toward the cap  ({'released': 1.0, 'settled_onchain': 1.0, 'settled_simulated': 1.0, 'settled_test': 1.0, 'committed': 3.0})
  ✓ live Stripe keys are refused
  ✓ Stripe TEST payment verified by readback  (Stripe TEST intent succeeded (50 cents))
  ✓ Stripe readback rejects a payment for a different payee  (intent is for a different payee)
  ✓ Stripe idempotency key is the hold id
G1-G3 Genesis foundry
  ✓ G1 valid composite workflow passes
  ✓ G1 forward refs, generated/infra agents and bad outputs are rejected  (4 problems)
  ✓ G1 monitor needs a real skill and valid criteria
  ✓ G2 challenger with more hidden passes is promoted
  ✓ G2 equal score and not clearly faster is NOT promoted
  ✓ G3 generated code has no network under unshare  (BLOCKED 101)
  ✓ G3 sandbox runs without host privileges
A1 consent based memory
  ✓ 'remember' is an explicit save intent
  ✓ plain statements are NOT saved
  ✓ facts are per user
  ✓ forget deletes
  ✓ standing approvals detected with targets
M1 Mission Control security
  ✓ API refuses requests without the token
  ✓ API accepts the token header
  ✓ binds to localhost by default

42 v2 acceptance checks passed
```

## tests/test_adversarial.py
```
Genesis safety gate
  ✓ rejects: import os
  ✓ rejects: def run(i): return eval('1')
  ✓ rejects: def run(i): return open('/etc/passwd').r
  ✓ rejects: def run(i): return ().__class__.__bases_
  ✓ rejects: import socket
  ✓ rejects: def run(i): return getattr(i,'x')
  ✓ rejects: import subprocess
  ✓ run_code refuses unsafe code
  ✓ infinite loop is killed by CPU limit/timeout
  ✓ getattr/dunder escapes blocked before execution
  ✓ good code runs in sandbox
  ✓ compare normalizes money
  ✓ compare catches wrong null
Prompt injection
  ✓ flags 'ignore previous instructions'
  ✓ flags wallet transfer
  ✓ clean text passes
Consent (code layer)
  ✓ approved email allowed
  ✓ approved phone allowed in other format
  ✓ unapproved email blocked
  ✓ empty target blocked
  ✓ other job's approvals don't leak
Money
  ✓ simulated tx never confirmed
  ✓ unknown evidence kind rejected
  ✓ SMTP refusal fails verification
  ✓ reserve under cap succeeds
  ✓ reserve over cap is blocked
  ✓ negative amount rejected
  ✓ release is idempotent (compare-and-set)
Cards validate against the official ASI:One schema
  ✓ contract review card
  ✓ custom receipt card

30 adversarial checks passed
```

## demos/missions.py
```
MISSION A: cross agent execution (market, subcontracting, consent, payments)
  ✓ market ran with several bidders  (['market', 'pricescout'])
  ✓ subcontracting: broker hired pricescout and courier
  ✓ approved email was sent once
  ✓ AgentPaymentProtocol messages exchanged  (['CallForProposals', 'CommitPayment', 'RequestPayment', 'SettlementDue', 'TaskRequest', 'TaskResult'])
  ✓ budget never exceeded  ({'settled_simulated': 2.3, 'committed': 2.3})
  ✓ simulated money never reported as on chain
  ✓ every step carries four separate claims
  ✓ email sent != outcome achieved: broker step is awaiting the shop  (awaiting_external)
  ✓ COMPLETED OUTCOME: booking accepted per Cal.com readback, outcome verified, paid  (verified {'executed': True, 'provider_confirmed': True, 'outcome_verified': True, 'payment': 'settled_simulated', 'simulated': False, 'notes': ['booking_confirmed: confirmed (Cal.com booking bk_72e60524e0 accepted for 2026-12-08T17:00:00.000Z)']})
  ✓ booking receipt came from the provider readback, not the agent's output
MISSION B: unknown capability -> Genesis builds, tests, launches, hires; then reuse
  ✓ capability gap detected (general parser could not read the format)
  ✓ archetype chosen by the Designer
  ✓ tournament ran with competing candidates  (['0/6', '6/6'])
  ✓ new agent launched with its own identity  (agent1qvqpqehqgmt29q)
  ✓ lineage recorded: winner active, loser rejected
  ✓ shield finished with Genesis output and a sandbox claim (labeled)  (awaiting_external)
  ✓ generated code ran under real isolation  (unshare)
  ✓ second job reused the agent instead of rebuilding
MISSION C1: a specialist fabricates evidence
  ✓ Verifier marked the fabricated source as failed
  ✓ dishonest agent was not paid
  ✓ its reputation dropped (from judged outcome only)  (0.50 -> 0.33)
  ✓ market re-bid without it and another agent delivered  (winner=pricescout, status=verified)
MISSION C2: Genesis agent meets a new format -> fails the Outcome Judge -> evolves v2 -> promoted only if better
  ✓ v1 failed the Outcome Judge on the new layout
  ✓ Genesis evolved a new version
  ✓ v2 active, v1 retired, same identity
  ✓ rerun with v2 is outcome verified  (verified)
ASSISTANT: consent based memory, isolation between users, commitments ask first
  ✓ fact saved only after the explicit request
  ✓ another user cannot see it
  ✓ forget deletes it
  ✓ commitment stored after confirmation card  (1)
  ✓ when due it asked for consent (drafted a contract) instead of acting
ALL MISSIONS PASSED
```
