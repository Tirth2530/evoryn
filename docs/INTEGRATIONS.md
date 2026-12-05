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
| Bookings | Booker | Cal.com API v2 | **Real API, test provider**: the team demo account named by `CALCOM_BUSINESS_NAME`. If the user named another business, nothing is booked unless they separately approve the substitution | `GET /v2/bookings/{uid}` compared with the **frozen, user approved booking intent** (provider event, attendee, approved window, calendar conflicts) and with the agent's claim; lost responses reconciled by paginated `evoryn_idem` search that refuses to guess on several matches | no |
| Local businesses | Locus | OpenStreetMap Nominatim + Overpass | **Real** | map object fetched | no |
| Breach lookup | Breachwatch, Sentinel | XposedOrNot, HIBP Pwned Passwords | **Real** | breach API re-queried, count must match | no |
| Agent payments | Treasurer (buyer), all sellers | Fetch.ai Dorado testnet | **Provider test** (testnet tokens move between agent wallets) | decoded MsgSend: exactly one send of the exact atto amount, from the Treasurer, to the seller, memo bound to the hold; done by the Treasurer and again by the seller | no |
| Agent payments (fallback) | Treasurer | Stripe | **Provider test**: `sk_test_` charge on one account, **not a payout to the agent** | PaymentIntent readback (status, amount, hold, payee metadata) | mocked API only |
| Agent payments (last resort) | Treasurer | none | **Simulated**, labeled everywhere, never counted as paid | none | n/a |
| User fee | EVORYN | AgentPaymentProtocol, FET | **Real protocol**, off by default | one invoice per job (user, job, exact atto amount, wallet, unique reference in memo, expiry); `(chain, tx, message index)` consumed once; unreadable chain = pending, never cancel/recharge. **Unverified risk:** whether the ASI:One wallet puts the reference in the memo | no |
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

## Acceptance modes and which money may move (v5)

| Acceptance mode | When | Settlement |
|---|---|---|
| simulation_verified | any outcome evidence is simulated (sandbox insurer, carrier, device) | demo economy only: simulated credit, enforced by the Treasurer per hold |
| test_provider_verified | confirmed by a provider account we own (team Cal.com) | token rails (Dorado testnet FET, Stripe test) |
| real_provider_verified | confirmed by a third party provider readback | token rails |
| computational_verified | no provider: deterministic artifacts the Verifier recomputed | token rails, only if the service contract is computational |

Money vocabulary in every receipt: testnet FET transferred (test tokens, not revenue), Stripe test charges (no payout), simulated credits (no money moved), customer revenue (always 0 so far).

## Web claims

Answers become structured claims (text, figures with units, years, subject, negation, comparison). A page supports a claim only if one sentence states it under those rules; with a model key the passage must also be judged entailed (`EVORYN_ENTAILMENT=model`). Without a key the rules alone decide and the evidence says `method: rules`.
