# Integration matrix: real, provider test, or simulated

Status as of the current commit. "Live verified" means exercised against the real provider by `tests/live_smoke.py` or a live run; nothing below has been live verified yet (keys pending).

| Capability | Agent(s) | Provider | Mode | Readback used by the Verifier | Live verified |
|---|---|---|---|---|---|
| Reasoning, planning, extraction | EVORYN, specialists, Genesis | OpenAI (or ASI:One API) | **Real** | n/a (LLM output is never evidence) | no |
| Live web research with sources | Scholar, Price Scout, Market | OpenAI web search | **Real** | page fetched; every term of one structured claim (one sentence of the answer) must appear together within ~400 chars; no claim attached = unconfirmed | no |
| Email send | Courier, Chronos, Advocate | Gmail SMTP (operator account only) | **Real** | Sent folder lookup by deterministic Message-ID (IMAP) | no |
| Inbox search | Voyager | Gmail IMAP (operator account only) | **Real** | Verifier re-reads the Message-ID from the owner's INBOX itself (`email_tools.find_message`); no mailbox = unconfirmed, not found = failed | no |
| SMS | Courier | Twilio | **Real** (trial: verified numbers only) | Twilio status; only `delivered` confirms | no |
| Phone calls | Caller, Broker | Twilio Voice + Whisper | **Real** (trial: verified numbers only) | Twilio call status `completed` | no |
| Bookings | Booker | Cal.com API v2 | **Real**, team demo account named by `CALCOM_BUSINESS_NAME`; never presented as the business the user asked for | `GET /v2/bookings/{uid}`: status `accepted` AND event type = `CALCOM_EVENT_TYPE_ID` AND attendee AND start instant; lost responses reconciled by `evoryn_idem` metadata | no |
| Local businesses | Locus | OpenStreetMap Nominatim + Overpass | **Real** | map object fetched | no |
| Breach lookup | Breachwatch, Sentinel | XposedOrNot, HIBP Pwned Passwords | **Real** | breach API re-queried, count must match | no |
| Agent payments | Treasurer (buyer), all sellers | Fetch.ai Dorado testnet | **Provider test** (testnet tokens move between agent wallets) | decoded MsgSend: exactly one send of the exact atto amount, from the Treasurer, to the seller, memo bound to the hold; done by the Treasurer and again by the seller | no |
| Agent payments (fallback) | Treasurer | Stripe | **Provider test**: `sk_test_` charge on one account, **not a payout to the agent** | PaymentIntent readback (status, amount, hold, payee metadata) | mocked API only |
| Agent payments (last resort) | Treasurer | none | **Simulated**, labeled everywhere, never counted as paid | none | n/a |
| User fee | EVORYN | AgentPaymentProtocol, FET | **Real protocol**, off by default | chain readback | no |
| Device sessions | Sentinel | EVORYN device authority | **Simulated** (sandbox state machine) | sandbox readback, evidence `simulated` | n/a |
| Insurance claim filing | Shield | EVORYN insurer portal | **Simulated** | sandbox readback, evidence `simulated` | n/a |
| Carrier line suspension | n/a | EVORYN carrier sandbox | **Simulated** | sandbox readback | n/a |
| Checkout | Market | EVORYN store sandbox | **Simulated** | sandbox readback | n/a |
| Calendar | Chronos | ICS file + emailed invite | **Real file + real email**, not a Google Calendar event | ICS validity, invite email readback | no |
| Discovery | all agents | Agentverse | **Real**, publishing off (`EVORYN_PUBLISH=false`) | Agentverse API success response only | no |

## Money reporting

Every summary splits money into separate buckets (`core.summarize_money`): **real FET paid** (only `settled_onchain`), Stripe test charges, simulated credits, pending or uncertain, and released unpaid. `TaskResult.price_fet` is the real paid amount only, so an all simulated mission reports 0 real FET paid.

## Evidence that is never confirmed on the agent's word

| Evidence kind | What the Verifier does |
|---|---|
| computation | recomputes from the attached spec (`sum`, `pct`, `genesis_run` re-executes the stored version on the stored input blob); no spec = unconfirmed |
| test_report | re-runs the hidden suite itself (or re-validates a composite/monitor design); the agent's "passed" is ignored |
| document | re-hashes the file, or the content blob stored under its sha256; bare hash with nothing stored = unconfirmed |
