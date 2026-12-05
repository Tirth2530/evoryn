# Integration matrix: real, provider test, or simulated

Status as of the current commit. "Live verified" means exercised against the real provider by `tests/live_smoke.py` or a live run; nothing below has been live verified yet (keys pending).

| Capability | Agent(s) | Provider | Mode | Readback used by the Verifier | Live verified |
|---|---|---|---|---|---|
| Reasoning, planning, extraction | EVORYN, specialists, Genesis | OpenAI (or ASI:One API) | **Real** | n/a (LLM output is never evidence) | no |
| Live web research with sources | Scholar, Price Scout, Market | OpenAI web search | **Real** | page fetched and must contain the claimed figures | no |
| Email send | Courier, Chronos, Advocate | Gmail SMTP (operator account only) | **Real** | Sent folder lookup by deterministic Message-ID (IMAP) | no |
| Inbox search | Voyager | Gmail IMAP (operator account only) | **Real** | message located by id | no |
| SMS | Courier | Twilio | **Real** (trial: verified numbers only) | Twilio status; only `delivered` confirms | no |
| Phone calls | Caller, Broker | Twilio Voice + Whisper | **Real** (trial: verified numbers only) | Twilio call status `completed` | no |
| Bookings | Booker | Cal.com API v2 | **Real**, demo business account | `GET /v2/bookings/{uid}` status `accepted` | no |
| Local businesses | Locus | OpenStreetMap Nominatim + Overpass | **Real** | map object fetched | no |
| Breach lookup | Breachwatch, Sentinel | XposedOrNot, HIBP Pwned Passwords | **Real** | breach API re-queried, count must match | no |
| Agent payments | Treasurer (buyer), all sellers | Fetch.ai Dorado testnet | **Provider test** (testnet tokens move between agent wallets) | chain tx readback by Treasurer and independently by the seller | no |
| Agent payments (fallback) | Treasurer | Stripe | **Provider test**: `sk_test_` charge on one account, **not a payout to the agent** | PaymentIntent readback (status, amount, hold, payee metadata) | mocked API only |
| Agent payments (last resort) | Treasurer | none | **Simulated**, labeled everywhere, never counted as paid | none | n/a |
| User fee | EVORYN | AgentPaymentProtocol, FET | **Real protocol**, off by default | chain readback | no |
| Device sessions | Sentinel | EVORYN device authority | **Simulated** (sandbox state machine) | sandbox readback, evidence `simulated` | n/a |
| Insurance claim filing | Shield | EVORYN insurer portal | **Simulated** | sandbox readback, evidence `simulated` | n/a |
| Carrier line suspension | n/a | EVORYN carrier sandbox | **Simulated** | sandbox readback | n/a |
| Checkout | Market | EVORYN store sandbox | **Simulated** | sandbox readback | n/a |
| Calendar | Chronos | ICS file + emailed invite | **Real file + real email**, not a Google Calendar event | ICS validity, invite email readback | no |
| Discovery | all agents | Agentverse | **Real**, publishing off (`EVORYN_PUBLISH=false`) | Agentverse API success response only | no |
