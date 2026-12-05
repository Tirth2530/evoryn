# Test log

v5 working tree on top of 155f79a · 2026-12-05T10:58Z · isolation backend: unshare

Every provider in tests and missions is a deterministic fake. Nothing here is a live provider result.

## tests/test_v5.py
```
P0-A. a restarted step never creates a second hold or a second settlement
  PASS  A crash after_reserve: one booking, one billable hold, at most one settlement  [bookings=1 holds=1 transfers=1 settled=1]
  PASS  A crash after_work: one booking, one billable hold, at most one settlement  [bookings=1 holds=1 transfers=1 settled=1]
  PASS  A crash after_verify: one booking, one billable hold, at most one settlement  [bookings=1 holds=1 transfers=1 settled=1]
  PASS  A crash after_broadcast: one booking, one billable hold, at most one settlement  [bookings=1 holds=1 transfers=1 settled=1]
  PASS  A crash after_readback: one booking, one billable hold, at most one settlement  [bookings=1 holds=1 transfers=1 settled=1]
  PASS  A crash after_complete: one booking, one billable hold, at most one settlement  [bookings=1 holds=1 transfers=1 settled=1]
  PASS  A crash before_update_task: one booking, one billable hold, at most one settlement  [bookings=1 holds=1 transfers=1 settled=1]
  PASS  A same step hired again after completion replays the recorded result (no new hold)  [replayed=True holds=1]
  PASS  A interrupted payment is reconciled by chain readback of the saved tx, not paid again  [submitted -> provider_confirmed via ['TX1'] {'stale': 1, 'reconciled': 1, 'still_unknown': 0, 'manual': 0}]
P0-B. simulated evidence can't trigger a real rail settlement
  PASS  B Shield with only simulated insurer evidence: zero real settlement calls  [real transfers=0 payment=settled_simulated]
  PASS  B Treasurer restricts a simulation-verified hold to the demo economy  [rails=['ledger_sim']]
  PASS  B deterministic computational artifact is paid exactly as its contract says  [transfers=1 mode=computational_verified payment=settled_onchain]
P0-C. one on chain payment can start at most one job
  PASS  C one transaction offered for two approved jobs starts only one  [started=['jC1']]
  PASS  C one transfer whose memo names two invoices still pays for only one job  [started=['jC3']]
  PASS  C wrong memo starts nothing  [started=[]]
  PASS  C wrong invoice starts nothing  [started=[]]
  PASS  C wrong amount starts nothing  [started=[]]
  PASS  C wrong recipient starts nothing  [started=[]]
  PASS  C chain query failure keeps the payment pending (no cancel, no 'retry' that invites a second charge)  [started=[] cancelled=False told_to_retry=False]
P0-D. bookings must match the user approved booking intent
  PASS  D 'Joe's Garage' request books nothing on the demo account without explicit substitution approval  [bookings made=0 status=blocked: requires_provider_connection: Joe's Garage isn't connected to any booking system I can use. I did not book anything. I c]
  PASS  D readback for another time than approved fails, even if the agent's claim matches  [failed: 2026-12-12T17:00:00.000Z is outside the approved window 2026-12-08T00:00:00Z .. 2026-12-10T00:00:00Z]
  PASS  D readback for another attendee than approved fails, even if the agent's claim matches  [failed: attendee is not the person the user approved]
  PASS  D booking inside the approved intent is made and confirmed  [bookings=1 confirmed: Cal.com booking srv_1 accepted for 2026-12-08T17:00:00.000Z, matching the approved intent]
  PASS  D the only open slot conflicts with the user's calendar: nothing is booked  [bookings=0 status=awaiting_external: No open slot fits the approved window and your calendar. Nothing was booked; I'll keep watching.]
P0-E. co-occurrence is not support; existing files are not deliverables
  PASS  E auditor's wrong subject spread is not verified  [unconfirmed: no source sentence states an attached claim (no sentence contains the claim)]
  PASS  E wrong subject in one sentence is not verified  [unconfirmed: no source sentence states an attached claim (passage is about something else (subject ['brake', 'pads'] matched []))]
  PASS  E negation is not verified  [unconfirmed: no source sentence states an attached claim (passage negates the statement)]
  PASS  E OCR noise is not verified  [unconfirmed: no source sentence states an attached claim (no sentence contains the claim)]
  PASS  E wrong units is not verified  [unconfirmed: no source sentence states an attached claim (figure 350 usd not stated with that unit)]
  PASS  E reversed comparison is not verified  [unconfirmed: no source sentence states an attached claim (passage states the opposite comparison)]
  PASS  E misleading date is not verified  [unconfirmed: no source sentence states an attached claim (year 2026 not stated (passage says 2019))]
  PASS  E a passage that states the claim is verified, with the passage recorded  [confirmed: rules: one sentence states it (no entailment model configured): "Brake pads typically cost $350 to $650 per axle, averaging about $480."]
  PASS  E an arbitrary existing file with no hash can't satisfy a document deliverable  [unconfirmed: document has no full content hash: existence of a file proves nothing]
  PASS  E a job bound artifact verifies for its job and not for another  [own job confirmed; other job failed: not an artifact of this job (no write record for this job and hash)]
P0-F. the owner's direct hire stages a contract and waits for a second yes
  PASS  F owner request with an external side effect: no provider call and no spend until a second explicit approval  [before approval hires=0; after approval hires=1]
  PASS  F a cancelled staged direct hire can't be approved later  [hires=0]
P1. booking reconciliation pages through results and refuses to guess
  PASS  P1 our booking on page 3 of 250 is found  [found={'uid': 'u237', 'status': 'accepted', 'start': None}]
  PASS  P1 two bookings with our key: reconciliation refuses to guess  [2 bookings carry this EVORYN key: ['x1', 'x2']]
38/38 v5 checks passed
```

## tests/test_v4.py
```
1. exact on chain transfer verification
  PASS  1a overlapping digits: 1.5 FET transfer does not verify a 0.5 FET payment  [no send of exactly 500000000000000000atestfet to fetch1seller (saw fetch1treasu->fetch1seller [('atestfet', 1500000000000000000)])]
  PASS  1b exact amount, sender, recipient and hold memo verify  [exact transfer on chain at height 123]
  PASS  1c wrong sender rejected  [no send of exactly 500000000000000000atestfet to fetch1seller from fetch1treasury (saw fetch1someon->fetch1seller [('atestfet', 500000000000000000)])]
  PASS  1d transfer not bound to this hold (memo) rejected  [transfer is not bound to this payment (memo mismatch)]
2. web citations need claim support
  PASS  2a reachable page with no claim terms is NOT confirmed  [unconfirmed: no claim attached: a page that loads is not support for anything]
  PASS  2b one incidental term without the asserted fact is NOT confirmed  [unconfirmed: claim is a bare list of terms with no statement or subject: co-occurrence is not support]
  PASS  2c terms far apart (no supported relationship) are NOT confirmed  [unconfirmed: claim is a bare list of terms with no statement or subject: co-occurrence is not support]
  PASS  2d page stating the full claim is confirmed  [confirmed: rules: one sentence states it (no entailment model configured): "In San Jose, front pads and rotors run $350 to $650, typically about $480."]
3. email_found is read back from the owner mailbox
  PASS  3a well formed but fabricated Message-ID is rejected  [failed: no such message in the owner's mailbox]
  PASS  3b real message found in the owner mailbox is confirmed  [confirmed: message read back from the owner's mailbox (Your flight)]
4. direct hire can't bypass consent, budget and verification
  PASS  4a unknown sender gets no paid work done for free  [work calls: 0]
5/6. Cal.com booking identity and lost response recovery
  PASS  5a booking on another event type fails  [failed: event type 9999 is not the approved provider event 4242; event type 9999 is not the configured provider event 4242]
  PASS  5b booking for another attendee fails  [failed: attendee is not the person the user approved; agent reported a different attendee than Cal.com shows]
  PASS  5c booking at another time fails  [failed: 2026-12-09T10:00:00.000Z is outside the approved window 2026-12-08T00:00:00Z .. 2026-12-08T23:59:00Z; start 2026-12-09T10:00:00.000Z differs from what the agent reported (2026-12-08T17:00:00.000Z)]
  PASS  5d matching booking is confirmed  [confirmed: Cal.com booking b4 accepted for 2026-12-08T17:00:00.000Z, matching the approved intent]
  PASS  5e a requested shop name is never shown as the confirmed provider  [Booked brakes at EVORYN Demo Garage (team test account) for 2026-12-08T17:00:00.000Z (Cal.com srv_1, status accepted). You approved booking here instead of Joe']
  PASS  6 accepted booking with lost response is reconciled after restart, not re-booked  [server bookings=1, recovered uid=srv_1, status=delivered]
7. duplicate waiters see the durable result
  PASS  7 two simultaneous callers both get the same result, provider called once  [calls=1 a={'ref': 'R1'} b={'ref': 'R1', '_replayed': True}]
8. simulated settlements are never 'paid'
  PASS  8 all simulated mission reports 0 real FET paid, simulated credits separately  [{'real_fet_paid': 0.0, 'paid_count': 0, 'stripe_test_charges': 0.2, 'simulated_credits': 0.8, 'pending_or_uncertain': 0.0, 'released_unpaid': 0.0, 'test_token_transferred': 0.0, 'mainnet_token_transferred': 0.0, 'customer_revenue_usd': 0.0}]
9. local evidence is re-derived by the Verifier
  PASS  9a computation with nothing to recompute is unconfirmed  [unconfirmed: nothing to recompute (computation recorded without inputs)]
  PASS  9b computation whose recomputation disagrees fails  [failed: recomputed sum 5.000000 != claimed 10]
  PASS  9c test report claiming 'passed' is re-run by the Verifier and fails  [failed: Verifier re-ran the hidden suite: 0/5]
  PASS  9d bare content hash with no stored content is unconfirmed  [unconfirmed: content hash with no stored content to re-hash]
10. unsafe defaults and data minimization
  PASS  10a publishing with the default seed prefix is refused  [['EVORYN_SEED_PREFIX is the default or too short: agent keys would be guessable', 'EVORYN_PUBLISH is on but AGENTVERSE_API_KEY is missing']]
  PASS  10b dashboard events mask emails and phone numbers  [[{'id': 2, 'event_id': 'evt_b3b6eca02e', 'job_id': 'j10', 'task_id': '', 'agent': 'courier', 'type': 'TASK_STARTED', 'detail': {'goal': 'email a***@example.com ]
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
  ✓ live page that doesn't support the claim -> unconfirmed  (claim is a bare list of terms with no statement or subject: co-occurrence is not support)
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
  ✓ COMPLETED OUTCOME: booking accepted per Cal.com readback, outcome verified, paid  (verified {'executed': True, 'provider_confirmed': True, 'outcome_verified': True, 'payment': 'settled_simulated', 'simulated': False, 'target_outcome': True, 'acceptance_mode': 'test_provider_verified', 'notes': ['booking_confirmed: confirmed (Cal.com booking bk_f034d8e1f9 accepted for 2026-12-08T17:00:00.000Z, matching the approved intent)']})
  ✓ substitution to the demo account was approved separately, before any booking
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
  ✓ operator's direct hire is only staged until approved
  ✓ operator's direct hire ran
  ✓ ...through reserve, Verifier and settlement like any hire  (['DELIVERABLE_SUBMITTED', 'EVIDENCE_CHECKED', 'FUNDS_RELEASED', 'FUNDS_RESERVED', 'HIRE_CLOSED', 'TASK_OFFER', 'TASK_STARTED'])
ALL MISSIONS PASSED
```

## Red runs
- docs/V5_RED.txt: v5 checks on v4, 6/38 v5 checks passed
- docs/V4_RED.txt: v4 checks on v3, 4/25 v4 checks passed
