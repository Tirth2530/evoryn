# Hero mission: "get my car's brakes looked at this week"

The one outcome we demo end to end, chosen because every step has a real provider action and an end state someone other
than the agent can check.

**Buyer.** A busy person (student, shift worker) who knows the job needs doing, keeps putting it off, and would pay a few
dollars to never think about it again. Today's alternative is 30 to 60 minutes of searching, comparing quotes and phone
tag, or simply not doing it.

**Contract EVORYN writes.** Find a fair price for brake pads in the user's area, book a slot this week that fits their
calendar, and confirm it by email. Budget cap agreed up front; specialists are paid only for verified work.

**Measurable final state.**
1. A Cal.com booking exists with status `accepted`, on the configured event type, for the user's email, at the agreed
   instant. The Verifier reads it back from Cal.com itself.
2. A confirmation email with EVORYN's deterministic Message-ID is in the Sent folder (IMAP readback).
3. The price claim is backed by a page that states the figures together.
4. Money: the summary shows real FET paid separately from Stripe test charges and simulated credits.

**Real provider action, honestly labeled.** The booking is made on the team's own Cal.com demo account
(`CALCOM_BUSINESS_NAME`, e.g. "EVORYN Demo Garage (team test account)"). We do not have an API agreement with any real
garage, so EVORYN says so: if the user asked for "Joe's Garage", the reply reads *"Booked brakes at EVORYN Demo Garage
(team test account) ... Note: this is not Joe's Garage; Joe's Garage was not contacted."* Swapping in a real shop is a
config change (their Cal.com event type id), not a code change.

**Failure handling shown in the demo.** If the booking response is lost, a restart reconciles by the `evoryn_idem`
metadata instead of double booking (test_v4 #6). If the booking lands on the wrong event, attendee or time, the Verifier
fails it and nobody is paid (test_v4 #5).

**Status.** Runs end to end against faked providers in `demos/missions.py` (Mission A). Not yet run against live
Cal.com, Gmail or Dorado: that needs the keys and domain allowlist listed in RUNBOOK.md.
