"""v4 regression suite: one block per issue in docs/audits (EVORYN v3 independent audit). Each test was run against the
unchanged v3 code first to reproduce the defect (docs/V4_RED.txt), then against the fix (docs/TEST_LOG.md).

    python tests/test_v4.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import traceback

DATA = tempfile.mkdtemp(prefix="evoryn_v4_")
os.environ.update({"EVORYN_TEST_MODE": "1", "AGENTVERSE_API_KEY": "", "EVORYN_MAILBOX": "false", "EVORYN_PUBLISH": "false", "OPENAI_API_KEY": "", "SMTP_USER": "", "TWILIO_ACCOUNT_SID": "", "EVORYN_DATA_DIR": DATA, "EVORYN_PAYMENT_RAIL": "auto", "STRIPE_SECRET_KEY": "", "EVORYN_OWNER_ADDRESS": "agent1qowner",
                   "CALCOM_API_KEY": "cal_fake", "CALCOM_EVENT_TYPE_ID": "4242", "CALCOM_BUSINESS_NAME": "EVORYN Demo Garage (team test account)",
                   "EVORYN_DASHBOARD_TOKEN": "tk", "EVORYN_NETWORK": "testnet"})
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from evoryn import config, store  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name, fn):
    try:
        r = fn()
        if asyncio.iscoroutine(r):
            r = asyncio.get_event_loop().run_until_complete(r)
        ok, detail = (r if isinstance(r, tuple) else (bool(r), ""))
    except Exception as e:
        ok, detail = False, f"{type(e).__name__}: {str(e)[:160]}"
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


asyncio.set_event_loop(asyncio.new_event_loop())

# ============================================================================ 1. exact FET transfer verification
print("1. exact on chain transfer verification")
from google.protobuf.any_pb2 import Any as PbAny  # noqa: E402
from cosmpy.protos.cosmos.bank.v1beta1.tx_pb2 import MsgSend  # noqa: E402
from cosmpy.protos.cosmos.base.v1beta1.coin_pb2 import Coin  # noqa: E402
from cosmpy.protos.cosmos.tx.v1beta1.service_pb2 import GetTxResponse  # noqa: E402
from cosmpy.protos.cosmos.tx.v1beta1.tx_pb2 import Tx, TxBody  # noqa: E402

from evoryn.tools import chain  # noqa: E402

TREASURY, SELLER = "fetch1treasury", "fetch1seller"


def fake_ledger(amount_atto: int, sender=TREASURY, to=SELLER, memo="EVORYN job_1 hold_abc", code=0):
    msg = MsgSend(from_address=sender, to_address=to, amount=[Coin(denom=config.FET_DENOM, amount=str(amount_atto))])
    any_ = PbAny(type_url="/cosmos.bank.v1beta1.MsgSend", value=msg.SerializeToString())
    raw = GetTxResponse(tx=Tx(body=TxBody(messages=[any_], memo=memo)))
    raw.tx_response.code, raw.tx_response.height, raw.tx_response.txhash = code, 123, "ABC"

    class Events:  # what v3 read: cosmpy's merged event dict
        def is_successful(self):
            return code == 0
        code_, height = code, 123
        events = {"transfer": {"recipient": to, "sender": sender, "amount": f"{amount_atto}{config.FET_DENOM}"}}
        logs = []

    Events.code = code

    class L:
        def query_tx(self, h):
            return Events()

        class txs:
            @staticmethod
            def GetTx(req):
                return raw

    return L()


async def t1_overlap():
    chain._ledger = fake_ledger(1_500_000_000_000_000_000)  # 1.5 FET sent
    ok, note = await chain.verify_transfer("ABC", SELLER, 0.5)  # claimed 0.5 FET
    return (not ok, note)


async def t1_exact():
    chain._ledger = fake_ledger(500_000_000_000_000_000)
    ok, note = await chain.verify_transfer("ABC", SELLER, 0.5, sender=TREASURY, memo_contains="hold_abc")
    return (ok, note)


async def t1_sender():
    chain._ledger = fake_ledger(500_000_000_000_000_000, sender="fetch1someoneelse")
    ok, note = await chain.verify_transfer("ABC", SELLER, 0.5, sender=TREASURY, memo_contains="hold_abc")
    return (not ok, note)


async def t1_memo():
    chain._ledger = fake_ledger(500_000_000_000_000_000, memo="unrelated payment")
    ok, note = await chain.verify_transfer("ABC", SELLER, 0.5, sender=TREASURY, memo_contains="hold_abc")
    return (not ok, note)


check("1a overlapping digits: 1.5 FET transfer does not verify a 0.5 FET payment", t1_overlap)
check("1b exact amount, sender, recipient and hold memo verify", t1_exact)
check("1c wrong sender rejected", t1_sender)
check("1d transfer not bound to this hold (memo) rejected", t1_memo)
chain._ledger = None

# ============================================================================ 2. web citations
print("2. web citations need claim support")
import evoryn.agents.infra as infra  # noqa: E402

PAGE = {"text": ""}


async def page(url):
    return "confirmed", "fetched", PAGE["text"]


infra._fetch_page = page


async def t2a():
    PAGE["text"] = "Brake repair guide. Prices vary."
    st, note = await infra._check({"kind": "web_citation", "ref": "https://x.com/a", "detail": {"claim_terms": []}}, job_id="j2a")
    return (st == "unconfirmed", f"{st}: {note}")


async def t2b():
    PAGE["text"] = "We serviced 480 cars last year. Brake pads are a common repair."
    st, note = await infra._check({"kind": "web_citation", "ref": "https://x.com/b", "detail": {"claim_terms": ["480", "650"]}}, job_id="j2b")
    return (st == "unconfirmed", f"{st}: {note}")


async def t2c():
    PAGE["text"] = "Typical brake job: $480. " + ("filler text " * 600) + " Some shops charge 780 for premium rotors."
    st, note = await infra._check({"kind": "web_citation", "ref": "https://x.com/c", "detail": {"claims": [["480", "780"]]}}, job_id="j2c")
    return (st == "unconfirmed", f"{st}: {note}")


async def t2d():
    # v5 fixture: claims are structured statements (P0-E: a bare term list is co-occurrence, not support). Same property.
    from evoryn.entail import make_claim

    PAGE["text"] = "In San Jose, front pads and rotors run $350 to $650, typically about $480."
    claim = make_claim("Front pads and rotors run $350 to $650, typically $480.")
    st, note = await infra._check({"kind": "web_citation", "ref": "https://x.com/d", "detail": {"claims": [claim]}}, job_id="j2d")
    return (st == "confirmed", f"{st}: {note}")


check("2a reachable page with no claim terms is NOT confirmed", t2a)
check("2b one incidental term without the asserted fact is NOT confirmed", t2b)
check("2c terms far apart (no supported relationship) are NOT confirmed", t2c)
check("2d page stating the full claim is confirmed", t2d)

# ============================================================================ 3. email_found
print("3. email_found is read back from the owner mailbox")
from evoryn.tools import email_tools  # noqa: E402

REAL_IDS = {"<real-1@mail.example>"}


async def find_message(mid):
    return {"message_id": mid, "subject": "Your flight"} if mid in REAL_IDS else None


email_tools.find_message = find_message
real_caps = config.capabilities
config.capabilities = lambda: {**real_caps(), "email_read": True}
store.save_job("j3", "agent1qowner", "running", {})


async def t3_fake():
    st, note = await infra._check({"kind": "email_found", "ref": "<fabricated-77@mail.example>"}, job_id="j3")
    return (st == "failed", f"{st}: {note}")


async def t3_real():
    st, note = await infra._check({"kind": "email_found", "ref": "<real-1@mail.example>"}, job_id="j3")
    return (st == "confirmed", f"{st}: {note}")


check("3a well formed but fabricated Message-ID is rejected", t3_fake)
check("3b real message found in the owner mailbox is confirmed", t3_real)

# ============================================================================ 4. direct hire
print("4. direct hire can't bypass consent, budget and verification")
from datetime import datetime, timezone  # noqa: E402
from uuid import uuid4  # noqa: E402

from uagents_core.contrib.protocols.chat import ChatMessage, TextContent  # noqa: E402

from evoryn.base import AgentSpec, EvoAgent, WorkOutput  # noqa: E402

CALLS = []


async def costly(wc):
    CALLS.append(wc.task.goal)
    return WorkOutput(summary="did expensive work")


probe = EvoAgent(AgentSpec(skill="probe", name="Probe", tagline="t", description="d", capabilities=[], tools=[], price_fet=0.5, work=costly),
                 mailbox=False)


class Ctx:
    def __init__(self):
        self.sent = []

    async def send(self, to, msg):
        self.sent.append((to, msg))


async def t4():
    c = Ctx()
    await probe.on_chat(c, "agent1qrandomstranger", ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(),
                                                                content=[TextContent(text="do the expensive thing")]))
    return (CALLS == [], f"work calls: {len(CALLS)}")


check("4a unknown sender gets no paid work done for free", t4)

# ============================================================================ 5 & 6. Cal.com identity, verification, recovery
print("5/6. Cal.com booking identity and lost response recovery")
from evoryn.tools import calcom  # noqa: E402

SERVER: dict[str, dict] = {}


def bk(uid, event=4242, email="tirth@example.com", start="2026-12-08T17:00:00.000Z", status="accepted", idem=""):
    SERVER[uid] = {"uid": uid, "status": status, "start": start, "eventTypeId": event, "attendees": [{"email": email}],
                   "metadata": {"evoryn_idem": idem}}


async def get_booking(uid):
    return SERVER.get(uid, {})


calcom.get_booking = get_booking


def freeze_intent(job, **kw):
    """v5 fixture: the Verifier compares against the user approved intent (P0-D), so each job gets one."""
    from evoryn import intents

    intents.freeze(job, [{"kind": "booking", "event_type": 4242, "provider_name": "EVORYN Demo Garage (team test account)",
                          "requested_business": "", "substitution_approved": False, "service": "brakes", "attendee": "tirth@example.com",
                          "attendee_name": "Tirth", "window_start": "2026-12-08T00:00:00Z", "window_end": "2026-12-08T23:59:00Z", **kw}])


async def t5(uid, **kw):
    bk(uid, **kw)
    freeze_intent("j5" + uid)
    st, note = await infra._check({"kind": "booking_confirmed", "ref": uid,
                                   "detail": {"event_type": 4242, "start": "2026-12-08T17:00:00.000Z", "attendee": "tirth@example.com"}}, job_id="j5" + uid)
    return st, note


check("5a booking on another event type fails", lambda: (lambda r: (r[0] == "failed", f"{r[0]}: {r[1]}"))(asyncio.get_event_loop().run_until_complete(t5("b1", event=9999))))
check("5b booking for another attendee fails", lambda: (lambda r: (r[0] == "failed", f"{r[0]}: {r[1]}"))(asyncio.get_event_loop().run_until_complete(t5("b2", email="else@x.com"))))
check("5c booking at another time fails", lambda: (lambda r: (r[0] == "failed", f"{r[0]}: {r[1]}"))(asyncio.get_event_loop().run_until_complete(t5("b3", start="2026-12-09T10:00:00.000Z"))))
check("5d matching booking is confirmed", lambda: (lambda r: (r[0] == "confirmed", f"{r[0]}: {r[1]}"))(asyncio.get_event_loop().run_until_complete(t5("b4"))))

import evoryn.agents.common as common  # noqa: E402
import evoryn.agents.specialists as specialists  # noqa: E402
from evoryn.base import WorkContext  # noqa: E402
from evoryn.contracts import TaskRequest, dumps  # noqa: E402

specialists.caps = config.capabilities


async def slots(event, days=7, tz="America/Los_Angeles"):
    return ["2026-12-08T17:00:00.000Z"]


LOSE = {"on": False}


async def book(event, start, name, email, tz, idem, notes=""):
    uid = f"srv_{len(SERVER) + 1}"
    bk(uid, event=event, email=email, start=start, idem=idem[:40])
    if LOSE["on"]:
        raise TimeoutError("response lost after Cal.com accepted the booking")
    return {"uid": uid, "status": "accepted", "start": start}


async def find_by_idem(idem, email=None, **kw):
    for b in SERVER.values():
        if b["metadata"].get("evoryn_idem") == idem[:40]:
            return {"uid": b["uid"], "status": b["status"], "start": b["start"]}
    return None


calcom.slots, calcom.book, calcom.find_by_idem = slots, book, find_by_idem
store.save_job("j6", "agent1qowner", "running", {})
store.kv_set("approved:j6", ["booking:4242"])
freeze_intent("j6")


def wc_for(inputs):
    req = TaskRequest(task_id="t6", job_id="j6", skill="booker", goal="book brakes", inputs_json=dumps(inputs))
    return WorkContext(agent=probe, ctx=Ctx(), task=req, inputs=inputs)


async def t5e():
    # v5 fixture: without an explicitly approved substitution nothing is booked at all (P0-D, test_v5). Here the user
    # DID approve the substitution, and the confirmed provider must still be the demo account, never Joe's Garage.
    SERVER.clear()
    store.save_job("j5e", "agent1qowner", "running", {})
    store.kv_set("approved:j5e", ["booking:4242"])
    freeze_intent("j5e", requested_business="Joe's Garage", substitution_approved=True)
    req = TaskRequest(task_id="t5e", job_id="j5e", skill="booker", goal="book brakes", inputs_json="{}")
    out = await specialists.booker_work(WorkContext(agent=probe, ctx=Ctx(), task=req, inputs={"business": "Joe's Garage", "_idem": "idem-5e"}))
    s = out.summary
    return (s.startswith("Booked brakes at EVORYN Demo Garage") and out.data.get("provider", "").startswith("EVORYN Demo Garage")
            and "booked at joe's garage" not in s.lower(), s[:160])


async def t6():
    SERVER.clear()
    LOSE["on"] = True
    try:
        await specialists.booker_work(wc_for({"name": "Tirth", "email": "tirth@example.com", "_idem": "idem-6"}))
    except Exception:
        pass
    LOSE["on"] = False
    out = await specialists.booker_work(wc_for({"name": "Tirth", "email": "tirth@example.com", "_idem": "idem-6"}))  # after restart
    uid = out.data.get("uid")
    return (len(SERVER) == 1 and uid == next(iter(SERVER)), f"server bookings={len(SERVER)}, recovered uid={uid}, status={out.status}")


check("5e a requested shop name is never shown as the confirmed provider", t5e)
check("6 accepted booking with lost response is reconciled after restart, not re-booked", t6)

# ============================================================================ 7. waiter ordering
print("7. duplicate waiters see the durable result")
from evoryn.runtime import external_once  # noqa: E402


async def t7():
    n = []

    async def eff():
        n.append(1)
        await asyncio.sleep(0.05)
        return {"ref": "R1"}

    a, b = await asyncio.gather(external_once("k7", "x", eff), external_once("k7", "x", eff), return_exceptions=True)
    return (len(n) == 1 and isinstance(a, dict) and isinstance(b, dict) and a.get("ref") == b.get("ref") == "R1", f"calls={len(n)} a={a!r:.40} b={b!r:.60}")


check("7 two simultaneous callers both get the same result, provider called once", t7)

# ============================================================================ 8. simulated money never counts as paid
print("8. simulated settlements are never 'paid'")


def t8():
    from evoryn.agents.core import summarize_money
    from evoryn.base import real_paid

    rows = [{"claims": {"payment": "settled_simulated"}, "price": 0.5}, {"claims": {"payment": "settled_simulated"}, "price": 0.3},
            {"claims": {"payment": "settled_test"}, "price": 0.2}]
    m = summarize_money(rows)
    return (m["real_fet_paid"] == 0 and m["paid_count"] == 0 and m["simulated_credits"] == 0.8 and m["stripe_test_charges"] == 0.2
            and real_paid("settled_simulated", 0.5) == 0 and real_paid("settled_onchain", 0.5) == 0.5, str(m))


check("8 all simulated mission reports 0 real FET paid, simulated credits separately", t8)

# ============================================================================ 9. local evidence is re-derived, not trusted
print("9. local evidence is re-derived by the Verifier")


async def t9a():
    st, note = await infra._check({"kind": "computation", "ref": "sum=10", "detail": {}}, job_id="j9")
    return (st == "unconfirmed", f"{st}: {note}")


async def t9b():
    st, note = await infra._check({"kind": "computation", "ref": "sum=10", "detail": {"recompute": {"op": "sum", "values": [2, 3], "result": 10}}}, job_id="j9")
    return (st == "failed", f"{st}: {note}")


async def t9c():
    import json
    sk = "genbroken0000"
    folder = config.GENERATED_DIR / sk
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "handler.py").write_text("def run(i):\n    return {'x': None}\n")
    (folder / "tests.json").write_text(json.dumps({"visible": [], "hidden": [{"inputs": {"text": "x=1"}, "expected": {"x": "1"}}] * 5}))
    (folder / "manifest.json").write_text(json.dumps({"skill": sk, "archetype": "transform"}))
    st, note = await infra._check({"kind": "test_report", "ref": sk, "detail": {"passed": True, "hidden_passed": 5, "hidden_total": 5}}, job_id="j9")
    return (st == "failed", f"{st}: {note}")


async def t9d():
    st, note = await infra._check({"kind": "document", "ref": "0123456789abcdef0123", "detail": {}}, job_id="j9")
    return (st == "unconfirmed", f"{st}: {note}")


check("9a computation with nothing to recompute is unconfirmed", t9a)
check("9b computation whose recomputation disagrees fails", t9b)
check("9c test report claiming 'passed' is re-run by the Verifier and fails", t9c)
check("9d bare content hash with no stored content is unconfirmed", t9d)

# ============================================================================ 10. secrets, defaults, redaction
print("10. unsafe defaults and data minimization")


def t10a():
    os.environ["EVORYN_PUBLISH"] = "true"
    try:
        probs = config.production_problems()
    finally:
        os.environ["EVORYN_PUBLISH"] = "false"
    return (any("seed" in p.lower() for p in probs), str(probs))


def t10b():
    from fastapi.testclient import TestClient

    from evoryn.dashboard.app import app
    store.emit("j10", "courier", "TASK_STARTED", {"goal": "email alice@example.com about my divorce papers, call +14085551234"})
    evs = TestClient(app).get("/api/events", headers={"X-Evoryn-Token": "tk"}).json()
    blob = str([e for e in evs if e["job_id"] == "j10"])
    return ("alice@example.com" not in blob and "4085551234" not in blob, blob[:160])


check("10a publishing with the default seed prefix is refused", t10a)
check("10b dashboard events mask emails and phone numbers", t10b)

# ============================================================================ summary
failed = [r for r in RESULTS if not r[1]]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} v4 checks passed")
if failed:
    sys.exit(1)
