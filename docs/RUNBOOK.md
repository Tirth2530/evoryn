# EVORYN runbook

## 0. Prerequisites
* Python 3.11+. Linux (namespaces) or macOS (`sandbox-exec`) or Docker for Genesis isolation. Without one of these, Genesis refuses to run generated code.
* Accounts: OpenAI, Agentverse (redeem **SJSUFETCHATHONAV** for Premium: more agents), Twilio (verify the demo phones), Gmail with an App Password, Cal.com (one event type for the demo business + API key), optional Stripe test key.

## 1. Configure (never paste keys into chat)
```bash
cp .env.example .env
# fill: EVORYN_SEED_PREFIX (long random), OPENAI_API_KEY, SMTP_USER/SMTP_PASSWORD, TWILIO_*, CALCOM_API_KEY/CALCOM_EVENT_TYPE_ID,
#       optional STRIPE_SECRET_KEY=sk_test_..., AGENTVERSE_API_KEY. Leave EVORYN_PUBLISH=false for now.
```

## 2. Local gates (all must pass)
```bash
python tests/test_p0.py           # 45 P0 regression checks (authorization, payments, proofs, idempotency, graphs, isolation)
python tests/test_v2.py           # 42 acceptance checks
python tests/test_adversarial.py  # 30 adversarial checks
python demos/missions.py          # Missions A, B, C + assistant (fake providers)
python benchmarks/market_benchmark.py
```

## 3. Provider sandbox gates (with keys)
```bash
python tests/live_smoke.py           # read only: LLM, search, OSM, breach APIs, treasury balance, IMAP
python tests/live_smoke.py --send    # one email + one SMS to EVORYN_USER_EMAIL / EVORYN_USER_PHONE, with readback
python benchmarks/genesis_eval.py    # 10 cold start tasks with code oracles (real model calls)
```
Fund the treasury: `python run.py` prints the Treasurer wallet and asks the Dorado faucet; check the balance pill in Mission Control.

## 4. Run
```bash
python run.py
```
Prints every agent address and the Mission Control URL with its token (`http://127.0.0.1:8787/?token=...`). Set `EVORYN_OWNER_ADDRESS` to your own ASI:One agent address so the connected email/phone accounts work for you (and only you).

## 5. Publish (last)
Set `EVORYN_PUBLISH=true`, restart, confirm in Mission Control that agents show "Agentverse confirmed", then find EVORYN in ASI:One. Generate `AGENTS.md` with `python agents_table.py`.

## 6. Operations
* **Stop a job:** say "stop" in ASI:One. Consent is revoked; side effects already in flight are re-checked against consent before they start.
* **Uncertain payments:** shown as "uncertain: reconciling" (`settlement_unknown`). Stripe holds are replayed with the same idempotency key; FET holds are re-read from the chain. Anything without a provider reference goes to `manual_reconciliation`.
* **Restart:** jobs marked running resume automatically; finished steps are not re-run; side effects with recorded intent are reconciled, never repeated.
* **Rotate the grant key:** delete `data/grant_key` (in-flight grants become invalid; jobs must be re-approved).
