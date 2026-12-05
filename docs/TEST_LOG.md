# Test log

Commit base: d6d550a + v4 changes · 2026-12-05T10:34Z · isolation backend: unshare

Providers in tests and missions are deterministic fakes; nothing here is a live provider result.

## tests/test_v4.py
```
1. exact on chain transfer verification
  PASS  1a overlapping digits: 1.5 FET transfer does not verify a 0.5 FET payment  [no send of exactly 500000000000000000atestfet to fetch1seller (saw fetch1treasu->fetch1seller [('atestfet', 1500000000000000000)])]
  PASS  1b exact amount, sender, recipient and hold memo verify  [exact transfer on chain at height 123]
  PASS  1c wrong sender rejected  [no send of exactly 500000000000000000atestfet to fetch1seller from fetch1treasury (saw fetch1someon->fetch1seller [('atestfet', 500000000000000000)])]
  PASS  1d transfer not bound to this hold (memo) rejected  [transfer is not bound to this payment (memo mismatch)]
2. web citations need claim support
  PASS  2a reachable page with no claim terms is NOT confirmed  [unconfirmed: no claim attached: a page that loads is not support for anything]
  PASS  2b one incidental term without the asserted fact is NOT confirmed  [unconfirmed: page loads but does not state any attached claim together (['480', '650'])]
  PASS  2c terms far apart (no supported relationship) are NOT confirmed  [unconfirmed: page loads but does not state any attached claim together (['480', '780'])]
  PASS  2d page stating the full claim is confirmed  [confirmed: page states the claim (350, 650, 480 together)]
3. email_found is read back from the owner mailbox
  PASS  3a well formed but fabricated Message-ID is rejected  [failed: no such message in the owner's mailbox]
  PASS  3b real message found in the owner mailbox is confirmed  [confirmed: message read back from the owner's mailbox (Your flight)]
4. direct hire can't bypass consent, budget and verification
WARNING:  [network]: Ledger unavailable. Contract interactions temporarily disabled (will retry later)
WARNING:  [network]: Ledger unavailable. Contract interactions temporarily disabled (will retry later)
  PASS  4a unknown sender gets no paid work done for free  [work calls: 0]
5/6. Cal.com booking identity and lost response recovery
  PASS  5a booking on another event type fails  [failed: event type 9999 is not the configured provider event 4242]
WARNING:  [Probe]: Unable to publish manifest: Cannot connect to host agentverse.ai:443 ssl:default [Name or service not known]
WARNING:  [Probe]: Unable to publish manifest: Cannot connect to host agentverse.ai:443 ssl:default [Name or service not known]
WARNING:  [Probe]: Unable to publish manifest: Cannot connect to host agentverse.ai:443 ssl:default [Name or service not known]
  PASS  5b booking for another attendee fails  [failed: attendee does not match the person it was booked for]
  PASS  5c booking at another time fails  [failed: start 2026-12-09T10:00:00.000Z differs from the agreed slot 2026-12-08T17:00:00.000Z]
  PASS  5d matching booking is confirmed  [confirmed: Cal.com booking b4 accepted for 2026-12-08T17:00:00.000Z on the configured event]
  PASS  5e a requested shop name is never shown as the confirmed provider  [Booked brakes at EVORYN Demo Garage (team test account) for 2026-12-08T17:00:00.000Z (Cal.com srv_1, status accepted). Note: this is not Joe's Garage; Joe's Gar]
  PASS  6 accepted booking with lost response is reconciled after restart, not re-booked  [server bookings=1, recovered uid=srv_1, status=delivered]
7. duplicate waiters see the durable result
  PASS  7 two simultaneous callers both get the same result, provider called once  [calls=1 a={'ref': 'R1'} b={'ref': 'R1', '_replayed': True}]
8. simulated settlements are never 'paid'
  PASS  8 all simulated mission reports 0 real FET paid, simulated credits separately  [{'real_fet_paid': 0.0, 'paid_count': 0, 'stripe_test_charges': 0.2, 'simulated_credits': 0.8, 'pending_or_uncertain': 0.0, 'released_unpaid': 0.0}]
9. local evidence is re-derived by the Verifier
  PASS  9a computation with nothing to recompute is unconfirmed  [unconfirmed: nothing to recompute (computation recorded without inputs)]
  PASS  9b computation whose recomputation disagrees fails  [failed: recomputed sum 5.000000 != claimed 10]
  PASS  9c test report claiming 'passed' is re-run by the Verifier and fails  [failed: Verifier re-ran the hidden suite: 0/5]
  PASS  9d bare content hash with no stored content is unconfirmed  [unconfirmed: content hash with no stored content to re-hash]
10. unsafe defaults and data minimization
  PASS  10a publishing with the default seed prefix is refused  [['EVORYN_SEED_PREFIX is the default or too short: agent keys would be guessable', 'EVORYN_PUBLISH is on but AGENTVERSE_API_KEY is missing']]
  PASS  10b dashboard events mask emails and phone numbers  [[{'id': 2, 'event_id': 'evt_a68062be9a', 'job_id': 'j10', 'task_id': '', 'agent': 'courier', 'type': 'TASK_STARTED', 'detail': {'goal': 'email a***@example.com ]
25/25 v4 checks passed
```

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
  ✓ live page that doesn't support the claim -> unconfirmed  (page loads but does not state any attached claim together (['480', '650']))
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
  ✓ COMPLETED OUTCOME: booking accepted per Cal.com readback, outcome verified, paid  (verified {'executed': True, 'provider_confirmed': True, 'outcome_verified': True, 'payment': 'settled_simulated', 'simulated': False, 'target_outcome': True, 'notes': ['booking_confirmed: confirmed (Cal.com booking bk_e77e838742 accepted for 2026-12-08T17:00:00.000Z on the configured event)']})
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
  ✓ fact saved only after the explicit request
  ✓ another user cannot see it
  ✓ forget deletes it
  ✓ commitment stored after confirmation card  (1)
  ✓ when due it asked for consent (drafted a contract) instead of acting
DIRECT HIRE: strangers are redirected; the operator's direct hire runs the full pipeline
  ✓ stranger's direct hire did no work
  ✓ operator's direct hire ran
  ✓ ...through reserve, Verifier and settlement like any hire  (['DELIVERABLE_SUBMITTED', 'EVIDENCE_CHECKED', 'FUNDS_RESERVED', 'HIRE_CLOSED', 'PAYMENT_RECEIVED_SIMULATED', 'PAYMENT_SETTLED', 'TASK_OFFER', 'TASK_STARTED'])
ALL MISSIONS PASSED
```

## docs/V4_RED.txt (same v4 checks run on v3, before fixes)
```
4/25 v4 checks passed
```
