# Missions: what is a smoke test and what is the flagship

## Mission 0: infrastructure smoke test (brakes)

"Get my brakes looked at this week." Useful for proving the plumbing: market, consent, a Cal.com booking with
readback, payment protocol, receipts. **It is not the hireability claim.** The only booking we can make is on the team's
own Cal.com demo account. If the user names a shop (in the demo: Valley Brake & Tire), EVORYN books nothing there and
says so; booking on the demo account happens only after a separate "book demo instead" approval (test_v5 P0-D,
Mission A). The Verifier checks the Cal.com readback against the frozen approved intent, not the agent's claim.

## Flagship proposal: "Get my security deposit back"

Chosen because every core action is one we can actually perform and verify today, and the stakes are real money.

**Buyer.** Renters who moved out and haven't received their deposit (students at SJSU are a dense example). Typical
amount $800 to $3,000. Today's alternatives: do nothing, or spend hours finding the statute, writing a letter, tracking
deadlines, preparing small claims. A free chatbot can draft a letter; it can't send it from your mailbox, watch for the
reply, hold the statutory deadline, and escalate with a dated record.

**Dependent, separately verifiable outcomes.**
1. The governing rule with a passage that states it (California Civil Code 1950.5, 21 days), verified by entailment.
2. A demand letter as a job bound artifact (hash recorded at write time).
3. The letter sent from the user's own mailbox to the landlord address the user approved (Sent folder readback by Message-ID).
4. A reply detected in the user's inbox (IMAP readback) or the deadline passing (calendar reminder ICS).
5. If no reply: a small claims packet (artifact) and a reminder. Final state "deposit returned" is confirmed by the user, and
   is reported as user confirmed, not provider confirmed.

**Buyer gate status (honest).**

| Gate | Status |
|---|---|
| Distinct buyer and reason to delegate authority | written above |
| Five interviews about a past incident (workaround, dollars and hours lost) | **not done**: needs Tirth (cannot be done by the agent) |
| One real provider confirmed primary outcome | **blocked on keys**: Gmail app password + allowlisted network for a real send to a consenting test landlord address |
| Measured value per job with a transparent fee | **not done**: needs real runs |
| Unseen adversarial goal from someone who didn't author the workflow | **not done**: needs a teammate or judge |

## Counter demo (already automated)

Unauthorized provider switch, tampered receipt, reused payment, simulated work offered for real money: each is refused
(test_v5 P0-B, P0-C, P0-D, P0-E, and Mission C).
