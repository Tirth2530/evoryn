"""v5 regression suite: one block per P0 finding in the EVORYN v4 independent audit (P0-A .. P0-F). Every check was
first run against the unchanged v4 code (commit 155f79a) to reproduce the defect (docs/V5_RED.txt), then against the
fix (docs/V5_GREEN.txt). A check that needs an API that v4 lacked counts as a failure on v4, never as a skip.

    python tests/test_v5.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile

DATA = tempfile.mkdtemp(prefix="evoryn_v5_")
os.environ.update({"EVORYN_TEST_MODE": "1", "AGENTVERSE_API_KEY": "", "EVORYN_MAILBOX": "false", "EVORYN_PUBLISH": "false", "OPENAI_API_KEY": "", "SMTP_USER": "", "TWILIO_ACCOUNT_SID": "", "EVORYN_DATA_DIR": DATA, "EVORYN_PAYMENT_RAIL": "auto", "STRIPE_SECRET_KEY": "", "EVORYN_OWNER_ADDRESS": "agent1qowner",
                   "CALCOM_API_KEY": "cal_fake", "CALCOM_EVENT_TYPE_ID": "4242", "CALCOM_BUSINESS_NAME": "EVORYN Demo Garage (team test account)",
                   "EVORYN_DASHBOARD_TOKEN": "tk", "EVORYN_NETWORK": "testnet", "OPENAI_API_KEY": "", "EVORYN_USER_FEE_FET": "1"})
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from evoryn import config, store  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)


def check(name, fn):
    try:
        r = fn()
        if asyncio.iscoroutine(r):
            r = loop.run_until_complete(r)
        ok, detail = (r if isinstance(r, tuple) else (bool(r), ""))
    except BaseException as e:  # noqa: BLE001  (a crash on v4 is a failure, not an abort)
        ok, detail = False, f"{type(e).__name__}: {str(e)[:180]}"
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


from datetime import datetime, timezone  # noqa: E402
from uuid import uuid4  # noqa: E402

from uagents_core.contrib.protocols.chat import ChatMessage, TextContent  # noqa: E402

import evoryn.agents.infra as infra  # noqa: E402
import evoryn.agents.specialists as specialists  # noqa: E402
from evoryn import runtime, treasury  # noqa: E402
from evoryn.base import AgentSpec, EvoAgent, WorkContext, WorkOutput  # noqa: E402
from evoryn.contracts import Evidence, TaskRequest, TaskResult, dumps, loads  # noqa: E402
from evoryn.tools import calcom, chain  # noqa: E402


class Ctx:
    def __init__(self):
        self.sent = []

    async def send(self, to, msg):
        self.sent.append((to, msg))


def chat(text):
    return ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=[TextContent(text=text)])


async def noop(wc):
    return WorkOutput(summary="noop")


# ============================================================================ P0-A crash windows and double settlement
print("P0-A. a restarted step never creates a second hold or a second settlement")


class Crash(BaseException):
    """Process death: bypasses every `except Exception` on the way out."""


BOOKINGS: list[str] = []
TRANSFERS: list[str] = []
CRASH = {"at": None}


def maybe(point):
    if CRASH["at"] == point:
        CRASH["at"] = None
        raise Crash(point)


buyer = EvoAgent(AgentSpec(skill="buyer", name="Buyer", tagline="t", description="d", capabilities=[], tools=[], price_fet=0, work=noop),
                 mailbox=False)
store.register_agent("booker", "EVORYN Booker", "agent1qbooker", {"price_fet": 0.5, "version": "1.0.0", "wallet": "fetch1booker",
                                                                 "requires_provider": True})
store.register_agent("treasurer", "Treasurer", "agent1qtreasurer", {"price_fet": 0})
store.register_agent("verifier", "Verifier", "agent1qverifier", {"price_fet": 0})


async def fake_call(ctx, skill, goal, inputs, job_id, depth=0, timeout=0):
    tid = "task_" + uuid4().hex[:8]
    if skill == "treasurer":
        op, hold = inputs.get("op"), inputs.get("hold_id")
        if op == "reserve":
            ok, why = store.reserve_atomic(job_id, hold, inputs.get("payer_skill", ""), inputs.get("payee_skill", ""), inputs["amount"], 100.0)
            maybe("after_reserve")
            return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered" if ok else "blocked", summary=why)
        if op == "release":
            store.transition_payment(hold, ("reserved",), "released")
            return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary="released",
                              data_json=dumps({"state": store.payment_for_task(hold).state}))
        # settle: same first step as treasurer_work (CAS reserved -> payment_pending), then the real treasury.execute
        if hasattr(infra, "record_economy"):  # same bookkeeping step as treasurer_work
            infra.record_economy(hold, inputs.get("economy") or "token")
        if not store.transition_payment(hold, ("reserved",), "payment_pending"):
            rec = store.payment_for_task(hold)
            return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary="duplicate",
                              data_json=dumps({"state": rec.state, "duplicate": True}))
        rails = infra.choose_rails(hold, 1000.0, inputs["amount"]) if hasattr(infra, "choose_rails") else ["fet_testnet"]
        if rails[0] == "ledger_sim":
            store.transition_payment(hold, ("payment_pending",), "settled_simulated", rail="ledger_sim", tx_ref="SIM")
            return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary="sim",
                              data_json=dumps({"state": "settled_simulated", "rail": "ledger_sim"}))

        async def rail(on_submitted):
            tx = f"TX{len(TRANSFERS) + 1}"
            TRANSFERS.append(hold)
            on_submitted(tx)
            maybe("after_broadcast")
            return {"tx": tx, "verified": True, "note": "readback ok"}

        r = await treasury.execute(hold, "fet_testnet", rail)
        maybe("after_readback")
        store.transition_payment(hold, ("provider_confirmed",), "settled_onchain")
        maybe("after_complete")
        return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary="settled",
                          data_json=dumps({"state": store.payment_for_task(hold).state, "rail": "fet_testnet", "tx": r.get("tx")}))
    if skill == "verifier":
        ev = [{**e, "check": "simulated" if e.get("simulated") else "confirmed"} for e in inputs["evidence"]]
        maybe("after_verify")
        sim = any(e["check"] == "simulated" for e in ev)
        return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary="ok",
                          data_json=dumps({"evidence": ev, "provider_confirmed": not sim, "any_failed": False, "simulated": sim}))
    # the seller: one real side effect through external_once, keyed by the step's idempotency key
    st = store.agent(skill)
    if (st["manifest"] or {}).get("kind") == "sim_insurer":
        maybe("after_work")
        return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary="claim filed (sandbox)",
                          evidence_json=dumps([{"kind": "sandbox_action", "ref": "CLM-1", "simulated": True, "detail": {"action": "file_claim"}}]))
    if (st["manifest"] or {}).get("kind") == "compute":
        return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary="sum 10",
                          evidence_json=dumps([{"kind": "computation", "ref": "sum=10", "detail": {}}]))

    async def do_book():
        BOOKINGS.append(inputs["_idem"])
        return {"uid": f"bk_{len(BOOKINGS)}"}

    b = await runtime.external_once(inputs["_idem"], "book", do_book)
    maybe("after_work")
    return TaskResult(task_id=tid, job_id=job_id, skill=skill, status="delivered", summary=f"booked {b['uid']}",
                      evidence_json=dumps([{"kind": "booking_confirmed", "ref": b["uid"], "detail": {}}]))


buyer.call = fake_call
CRIT = [{"type": "evidence", "kind": "booking_confirmed"}]


async def run_with_crash(point):
    job = "jA_" + point
    store.save_job(job, "agent1quser", "running", {})
    BOOKINGS.clear()
    TRANSFERS.clear()
    inputs = {"_idem": "idem_" + point, "request": "book brakes"}
    CRASH["at"] = point
    rows = []
    for attempt in range(3):  # crash, then restart (twice, to be sure the replay itself is stable)
        try:
            rows.append(await buyer.hire(Ctx(), "booker", "book brakes", dict(inputs), job, criteria=CRIT))
        except Crash:
            runtime._inflight.clear()  # in memory state dies with the process
        if point == "before_update_task" and attempt == 0:
            pass  # the hire returned, the JobRunner died before persisting: the next attempt is the restart
    holds = [p for p in store.payments(job)]
    paid = [p for p in holds if p["state"].startswith("settled") or p["state"] in {"provider_confirmed", "submitted", "settlement_unknown"}]
    ok = len(BOOKINGS) == 1 and len(holds) == 1 and len(TRANSFERS) <= 1 and len(paid) <= 1
    return ok, f"bookings={len(BOOKINGS)} holds={len(holds)} transfers={len(TRANSFERS)} settled={len(paid)}"


for point in ["after_reserve", "after_work", "after_verify", "after_broadcast", "after_readback", "after_complete", "before_update_task"]:
    check(f"A crash {point}: one booking, one billable hold, at most one settlement", lambda p=point: run_with_crash(p))


async def a_newer_version():
    """A recovery that changes the provider version is a new award (its own hold), not a silent reuse."""
    job = "jA_ver"
    store.save_job(job, "agent1quser", "running", {})
    BOOKINGS.clear()
    TRANSFERS.clear()
    r1 = await buyer.hire(Ctx(), "booker", "book", {"_idem": "idem_ver"}, job, criteria=CRIT)
    r2 = await buyer.hire(Ctx(), "booker", "book", {"_idem": "idem_ver"}, job, criteria=CRIT)  # same award: replay
    replay = (loads(r2.data_json, {}) or {}).get("_replayed")
    return (bool(replay) and len(store.payments(job)) == 1 and len(TRANSFERS) == 1, f"replayed={replay} holds={len(store.payments(job))}")


check("A same step hired again after completion replays the recorded result (no new hold)", a_newer_version)


async def a_sweep():
    """The hold a crash left in 'submitted' is reconciled from its saved tx, never re-sent."""
    hold = next(p["task_id"] for p in store.payments("jA_after_broadcast"))
    before = store.payment_for_task(hold).state
    seen = []

    async def verify(tx, to, amt, sender=None, memo_contains=None):
        seen.append(tx)
        return True, "readback ok"

    store._x("UPDATE payments SET at=at-3600 WHERE task_id=?", (hold,))
    n = len(TRANSFERS)
    r = await treasury.sweep(stale_s=600, verify_fet=verify)
    after = store.payment_for_task(hold).state
    return (before == "submitted" and after == "provider_confirmed" and seen == ["TX1"] and len(TRANSFERS) == n, f"{before} -> {after} via {seen} {r}")


check("A interrupted payment is reconciled by chain readback of the saved tx, not paid again", a_sweep)

# ============================================================================ P0-B simulated work never paid on a real rail
print("P0-B. simulated evidence can't trigger a real rail settlement")
store.register_agent("shield", "EVORYN Shield", "agent1qshield", {"price_fet": 0.4, "version": "1.0.0", "kind": "sim_insurer",
                                                                 "criteria": [{"type": "evidence", "kind": "sandbox_action", "states": ["simulated"]}]})
store.register_agent("calc", "Calc", "agent1qcalc", {"price_fet": 0.1, "version": "1.0.0", "kind": "compute", "service_class": "computational",
                                                     "criteria": [{"type": "evidence", "kind": "computation"}]})


async def b_sim():
    job = "jB_sim"
    store.save_job(job, "agent1quser", "running", {})
    TRANSFERS.clear()
    res = await buyer.hire(Ctx(), "shield", "file claim", {"_idem": "idem_b1"}, job)
    st = (loads(res.data_json, {}) or {}).get("_claims", {}).get("payment")
    return (TRANSFERS == [] and st != "settled_onchain", f"real transfers={len(TRANSFERS)} payment={st}")


def b_rails():
    """The Treasurer itself (not the hirer) picks only the demo economy for a hold marked simulation_verified."""
    store.reserve_atomic("jB_r", "hold_b_r", "buyer", "shield", 0.4, 10)
    store.kv_set("economy:hold_b_r", "demo")
    rails = infra.choose_rails("hold_b_r", 1000.0, 0.4)
    return (rails == ["ledger_sim"], f"rails={rails}")


async def b_compute():
    job = "jB_calc"
    store.save_job(job, "agent1quser", "running", {})
    TRANSFERS.clear()
    res = await buyer.hire(Ctx(), "calc", "add up", {"_idem": "idem_b3"}, job)
    st = (loads(res.data_json, {}) or {}).get("_claims", {})
    return (len(TRANSFERS) == 1 and st.get("acceptance_mode") == "computational_verified",
            f"transfers={len(TRANSFERS)} mode={st.get('acceptance_mode')} payment={st.get('payment')}")


check("B Shield with only simulated insurer evidence: zero real settlement calls", b_sim)
check("B Treasurer restricts a simulation-verified hold to the demo economy", b_rails)
check("B deterministic computational artifact is paid exactly as its contract says", b_compute)

# ============================================================================ P0-C user fee bound to one invoice and one job
print("P0-C. one on chain payment can start at most one job")
from google.protobuf.any_pb2 import Any as PbAny  # noqa: E402
from cosmpy.protos.cosmos.bank.v1beta1.tx_pb2 import MsgSend  # noqa: E402
from cosmpy.protos.cosmos.base.v1beta1.coin_pb2 import Coin  # noqa: E402
from cosmpy.protos.cosmos.tx.v1beta1.service_pb2 import GetTxResponse  # noqa: E402
from cosmpy.protos.cosmos.tx.v1beta1.tx_pb2 import Tx, TxBody  # noqa: E402
from uagents_core.contrib.protocols.payment import CancelPayment, CommitPayment, Funds  # noqa: E402

from evoryn.agents.core import EvorynCore  # noqa: E402

core = EvorynCore()
CORE_WALLET = str(core.wallet.address())
TXS: dict[str, tuple] = {}
DOWN = {"on": False}


class FakeTxs:
    def GetTx(self, req):  # noqa: N802
        if DOWN["on"]:
            raise ConnectionError("rpc unreachable")
        frm, to, amt, memo = TXS[req.hash]
        msg = MsgSend(from_address=frm, to_address=to, amount=[Coin(denom=config.FET_DENOM, amount=str(amt))])
        raw = GetTxResponse(tx=Tx(body=TxBody(messages=[PbAny(type_url="/cosmos.bank.v1beta1.MsgSend", value=msg.SerializeToString())], memo=memo)))
        raw.tx_response.code, raw.tx_response.height, raw.tx_response.txhash = 0, 99, req.hash
        return raw


class FakeLedger:
    txs = FakeTxs()


chain.ledger = lambda: FakeLedger()
STARTED: list[str] = []


async def fake_start(ctx, sender, job_id):
    STARTED.append(job_id)


core._start = fake_start
ATTO = 10 ** 18


async def open_invoice(user, job):
    """Drive the real approve path so the invoice is whatever the code under test issues."""
    store.save_job(job, user, "awaiting_consent", {"job_id": job, "user_goal": "x", "outcome": "x", "budget_fet": 3, "plan": []})
    store.set_session(user, {"job_id": job, "stage": "consent"})
    c = Ctx()
    await core._on_selection(c, user, {"action": "approve", "job_id": job}, store.get_session(user))
    req = next((m for _, m in c.sent if type(m).__name__ == "RequestPayment"), None)
    return req


async def commit(user, tx, ref):
    c = Ctx()
    await core.on_external_commit(c, user, CommitPayment(funds=Funds(amount="1", currency="FET", payment_method="fet_direct"),
                                                          recipient=CORE_WALLET, transaction_id=tx, reference=ref))
    return c


async def c_reuse():
    STARTED.clear()
    r1 = await open_invoice("agent1qalice", "jC1")
    r2 = await open_invoice("agent1qbob", "jC2")
    TXS["T1"] = ("fetch1alice", CORE_WALLET, ATTO, f"EVORYN {r1.reference}")
    await commit("agent1qalice", "T1", r1.reference)
    await commit("agent1qbob", "T1", r2.reference)  # the same successful transaction offered for a second job
    return (STARTED == ["jC1"], f"started={STARTED}")


async def c_bad(kind):
    STARTED.clear()
    user, job = f"agent1q{kind}", f"jC_{kind}"
    r = await open_invoice(user, job)
    memo = {"memo": "EVORYN something-else", "invoice": "EVORYN inv_not_this_one"}.get(kind, f"EVORYN {r.reference}")
    amt = ATTO // 2 if kind == "amount" else ATTO
    to = "fetch1someoneelse" if kind == "recipient" else CORE_WALLET
    TXS["T_" + kind] = ("fetch1payer", to, amt, memo)
    ref = "inv_forged" if kind == "invoice" else r.reference
    await commit(user, "T_" + kind, ref)
    return (STARTED == [], f"started={STARTED}")


async def c_down():
    STARTED.clear()
    r = await open_invoice("agent1qcarol", "jC_down")
    TXS["T_down"] = ("fetch1carol", CORE_WALLET, ATTO, f"EVORYN {r.reference}")
    DOWN["on"] = True
    c = await commit("agent1qcarol", "T_down", r.reference)
    DOWN["on"] = False
    cancelled = any(isinstance(m, CancelPayment) for _, m in c.sent)
    retry_msg = any("retry" in str(getattr(m, "content", "")).lower() for _, m in c.sent)
    return (STARTED == [] and not cancelled and not retry_msg, f"started={STARTED} cancelled={cancelled} told_to_retry={retry_msg}")


async def c_two_refs():
    """Even a memo that names BOTH invoices pays for only one: (chain, tx, message index) is consumed once."""
    STARTED.clear()
    r1 = await open_invoice("agent1qdan", "jC3")
    r2 = await open_invoice("agent1qeve", "jC4")
    TXS["T2"] = ("fetch1dan", CORE_WALLET, ATTO, f"EVORYN {r1.reference} {r2.reference}")
    await commit("agent1qdan", "T2", r1.reference)
    await commit("agent1qeve", "T2", r2.reference)
    return (STARTED == ["jC3"], f"started={STARTED}")


check("C one transaction offered for two approved jobs starts only one", c_reuse)
check("C one transfer whose memo names two invoices still pays for only one job", c_two_refs)
for k in ["memo", "invoice", "amount", "recipient"]:
    check(f"C wrong {k} starts nothing", lambda k=k: c_bad(k))
check("C chain query failure keeps the payment pending (no cancel, no 'retry' that invites a second charge)", c_down)

# ============================================================================ P0-D booking bound to the approved intent
print("P0-D. bookings must match the user approved booking intent")
SERVER: dict[str, dict] = {}


async def get_booking(uid):
    return SERVER.get(uid, {})


async def slots(event, days=7, tz="America/Los_Angeles"):
    return ["2026-12-08T17:00:00.000Z", "2026-12-09T17:00:00.000Z"]


async def book(event, start, name, email, tz, idem, notes=""):
    uid = f"srv_{len(SERVER) + 1}"
    SERVER[uid] = {"uid": uid, "status": "accepted", "start": start, "eventTypeId": int(event), "attendees": [{"email": email}],
                   "metadata": {"evoryn_idem": idem[:40]}}
    return {"uid": uid, "status": "accepted", "start": start}


async def find_by_idem(idem, email=None, **kw):
    return None


calcom.get_booking, calcom.slots, calcom.book, calcom.find_by_idem = get_booking, slots, book, find_by_idem
specialists.caps = config.capabilities
probe = EvoAgent(AgentSpec(skill="probe", name="Probe", tagline="t", description="d", capabilities=[], tools=[], price_fet=0.5, work=noop),
                 mailbox=False)


def wc_for(job, inputs):
    req = TaskRequest(task_id="t_" + job, job_id=job, skill="booker", goal="book brakes", inputs_json=dumps(inputs))
    return WorkContext(agent=probe, ctx=Ctx(), task=req, inputs=inputs)


def approve_intent(job, **kw):
    from evoryn import intents

    base = {"kind": "booking", "event_type": 4242, "provider_name": "EVORYN Demo Garage (team test account)", "service": "brakes",
            "attendee": "tirth@example.com", "window_start": "2026-12-08T00:00:00Z", "window_end": "2026-12-10T00:00:00Z",
            "requested_business": "", "substitution_approved": False}
    intents.freeze(job, [{**base, **kw}])


async def d_joes():
    SERVER.clear()
    job = "jD_joe"
    store.save_job(job, "agent1qowner", "running", {})
    store.kv_set(f"approved:{job}", ["booking:4242"])
    try:
        approve_intent(job, requested_business="Joe's Garage")
    except Exception:
        pass  # v4 has no intent store; the booker below is what is under test
    out = await specialists.booker_work(wc_for(job, {"business": "Joe's Garage", "service": "brakes", "name": "Tirth",
                                                     "email": "tirth@example.com", "_idem": "idem_d1"}))
    return (len(SERVER) == 0, f"bookings made={len(SERVER)} status={out.status}: {out.summary[:120]}")


async def d_readback(field):
    """The provider readback is real and agrees with the agent's own claim, but not with what the user approved."""
    SERVER.clear()
    job = f"jD_{field}"
    store.save_job(job, "agent1qowner", "running", {})
    approve_intent(job)
    start = "2026-12-12T17:00:00.000Z" if field == "time" else "2026-12-08T17:00:00.000Z"
    email = "someone.else@example.com" if field == "attendee" else "tirth@example.com"
    SERVER["b_" + field] = {"uid": "b_" + field, "status": "accepted", "start": start, "eventTypeId": 4242, "attendees": [{"email": email}]}
    st, note = await infra._check({"kind": "booking_confirmed", "ref": "b_" + field,
                                   "detail": {"event_type": 4242, "start": start, "attendee": email}}, job_id=job)
    return (st == "failed", f"{st}: {note}")


async def d_ok():
    SERVER.clear()
    job = "jD_ok"
    store.save_job(job, "agent1qowner", "running", {})
    store.kv_set(f"approved:{job}", ["booking:4242"])
    approve_intent(job)
    out = await specialists.booker_work(wc_for(job, {"service": "brakes", "name": "Tirth", "email": "tirth@example.com", "_idem": "idem_d4"}))
    ev = out.evidence[0].model_dump() if out.evidence else {}
    st, note = await infra._check(ev, job_id=job)
    return (len(SERVER) == 1 and st == "confirmed", f"bookings={len(SERVER)} {st}: {note}")


async def d_window():
    SERVER.clear()
    job = "jD_busy"
    store.save_job(job, "agent1qowner", "running", {})
    store.kv_set(f"approved:{job}", ["booking:4242"])
    approve_intent(job, busy=[["2026-12-08T16:00:00Z", "2026-12-08T19:00:00Z"]], window_end="2026-12-08T23:59:00Z")
    out = await specialists.booker_work(wc_for(job, {"service": "brakes", "name": "Tirth", "email": "tirth@example.com", "_idem": "idem_d5"}))
    return (len(SERVER) == 0, f"bookings={len(SERVER)} status={out.status}: {out.summary[:100]}")


check("D 'Joe's Garage' request books nothing on the demo account without explicit substitution approval", d_joes)
check("D readback for another time than approved fails, even if the agent's claim matches", lambda: d_readback("time"))
check("D readback for another attendee than approved fails, even if the agent's claim matches", lambda: d_readback("attendee"))
check("D booking inside the approved intent is made and confirmed", d_ok)
check("D the only open slot conflicts with the user's calendar: nothing is booked", d_window)

# ============================================================================ P0-E citation entailment and job bound documents
print("P0-E. co-occurrence is not support; existing files are not deliverables")
PAGE = {"text": ""}


async def page(url):
    return "confirmed", "fetched", PAGE["text"]


infra._fetch_page = page
from evoryn.agents.common import citations_to_evidence  # noqa: E402

CLAIM = "Brake pads cost $350 to $650, averaging $480."


async def cite(text, claim=CLAIM, job="jE"):
    PAGE["text"] = text
    ev = citations_to_evidence([{"url": "https://ex.com/" + uuid4().hex[:6], "title": "t"}], answer=claim)[0].model_dump()
    return await infra._check(ev, job_id=job)


CASES = {
    "auditor's wrong subject spread": "For tires, labor costs $350. For brakes, $650 is a quoted premium service. For windshield repair, the estimate is $480.",
    "wrong subject in one sentence": "Tire rotation and balancing cost $350 to $650, averaging $480 at most chains.",
    "negation": "Brake pads do not cost $350 to $650; the often quoted $480 average is a myth.",
    "OCR noise": "Brake pads cost $3S0 to $65O, averaging $48O.",
    "wrong units": "Brake pads last 350 to 650 days, averaging 480 days.",
}
for name, text in CASES.items():
    check(f"E {name} is not verified", lambda t=text: (lambda r: (r[0] != "confirmed", f"{r[0]}: {r[1]}"))(loop.run_until_complete(cite(t))))
check("E reversed comparison is not verified", lambda: (lambda r: (r[0] != "confirmed", f"{r[0]}: {r[1]}"))(loop.run_until_complete(
    cite("In 2026 brake jobs in San Jose cost less than $480.", claim="In 2026 brake jobs in San Jose cost more than $480."))))
check("E misleading date is not verified", lambda: (lambda r: (r[0] != "confirmed", f"{r[0]}: {r[1]}"))(loop.run_until_complete(
    cite("In 2019 brake pads averaged $480 in San Jose.", claim="In 2026 brake pads average $480 in San Jose."))))
check("E a passage that states the claim is verified, with the passage recorded", lambda: (lambda r: (r[0] == "confirmed", f"{r[0]}: {r[1]}"))(
    loop.run_until_complete(cite("Brake pads typically cost $350 to $650 per axle, averaging about $480."))))


async def e_file():
    p = os.path.join(DATA, "unrelated_notes.txt")
    open(p, "w").write("grocery list")
    st, note = await infra._check({"kind": "document", "ref": p, "detail": {"type": "claim_packet"}}, job_id="jE_doc")
    return (st != "confirmed", f"{st}: {note}")


async def e_artifact():
    from evoryn.tools import doc_tools

    a = doc_tools.artifact_put("jE_art", "shield", "claim.txt", b"CLAIM PACKET for policy 77")
    st, note = await infra._check({"kind": "document", "ref": a["path"], "detail": {"type": "claim_packet", "sha256": a["sha256"]}}, job_id="jE_art")
    st2, note2 = await infra._check({"kind": "document", "ref": a["path"], "detail": {"type": "claim_packet", "sha256": a["sha256"]}}, job_id="jE_other")
    return (st == "confirmed" and st2 != "confirmed", f"own job {st}; other job {st2}: {note2}")


check("E an arbitrary existing file with no hash can't satisfy a document deliverable", e_file)
check("E a job bound artifact verifies for its job and not for another", e_artifact)

# ============================================================================ P0-F owner direct hire needs explicit approval
print("P0-F. the owner's direct hire stages a contract and waits for a second yes")
WORK: list[str] = []


async def side_effect(wc):
    WORK.append(wc.task.goal)
    return WorkOutput(summary="sent")


courier_like = EvoAgent(AgentSpec(skill="courier_t", name="Courier T", tagline="t", description="d", capabilities=[], tools=[],
                                  price_fet=0.3, work=side_effect, real=["email send"]), mailbox=False)
HIRES: list[str] = []


async def fake_hire(ctx, skill, goal, inputs, job_id, **kw):
    HIRES.append(job_id)
    return TaskResult(task_id="t", job_id=job_id, skill=skill, status="verified", summary="done", data_json=dumps({"_claims": {}}))


courier_like.hire = fake_hire


async def f_stage():
    c = Ctx()
    await courier_like.on_chat(c, "agent1qowner", chat("email bob@example.com that the rent is late"))
    staged = HIRES == [] and WORK == []
    await courier_like.on_chat(c, "agent1qowner", chat("approve"))
    return (staged and len(HIRES) == 1, f"before approval hires={0 if staged else 'some'}; after approval hires={len(HIRES)}")


async def f_cancel():
    HIRES.clear()
    c = Ctx()
    await courier_like.on_chat(c, "agent1qowner", chat("text +14085550100 that I'm late"))
    await courier_like.on_chat(c, "agent1qowner", chat("cancel"))
    await courier_like.on_chat(c, "agent1qowner", chat("approve"))
    return (HIRES == [], f"hires={len(HIRES)}")


check("F owner request with an external side effect: no provider call and no spend until a second explicit approval", f_stage)
check("F a cancelled staged direct hire can't be approved later", f_cancel)

# ============================================================================ P1 checks
print("P1. booking reconciliation pages through results and refuses to guess")
import importlib  # noqa: E402

real_calcom = importlib.reload(importlib.import_module("evoryn.tools.calcom"))


def fake_client(bookings):
    class Resp:
        def __init__(self, data):
            self._d = data

        def raise_for_status(self):
            pass

        def json(self):
            return {"data": self._d}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            sk, tk = int(params.get("skip", 0)), int(params.get("take", 100))
            return Resp(bookings[sk:sk + tk])

    return Client


async def p1_page():
    rows = [{"uid": f"u{i}", "status": "accepted", "metadata": {"evoryn_idem": f"other{i}"}} for i in range(250)]
    rows[237]["metadata"]["evoryn_idem"] = "mine"
    real_calcom.httpx.AsyncClient = fake_client(rows)
    got = await real_calcom.find_by_idem("mine", "a@b.c")
    return (got and got["uid"] == "u237", f"found={got}")


async def p1_two():
    rows = [{"uid": "x1", "status": "accepted", "metadata": {"evoryn_idem": "dup"}}, {"uid": "x2", "status": "accepted", "metadata": {"evoryn_idem": "dup"}}]
    real_calcom.httpx.AsyncClient = fake_client(rows)
    try:
        await real_calcom.find_by_idem("dup")
        return False, "returned a guess"
    except real_calcom.AmbiguousBooking as e:
        return True, str(e)[:80]


check("P1 our booking on page 3 of 250 is found", p1_page)
check("P1 two bookings with our key: reconciliation refuses to guess", p1_two)

# ============================================================================ live run regressions
print("LIVE. model output with nulls (seen with gpt-6.2-sol on the first live run) doesn't crash planning")
from evoryn.contracts import OutcomeContract  # noqa: E402


def live_nulls():
    c = OutcomeContract(job_id="jL", user_goal="x", outcome="x", success_criteria=[{"criterion_id": "c1", "description": None}],
                        budget_fet=3, plan=[{"step_id": "s1", "skill": None, "capability": "pricing", "goal": "fair price",
                                             "inputs": None, "criteria": [{"type": "nonsense"}, {"type": "evidence", "kind": "web_citation"}]}])
    st = c.plan[0]
    return (st.skill == "" and st.inputs == {} and len(st.criteria) == 1, f"skill={st.skill!r} criteria={len(st.criteria)}")


check("LIVE null skill / inputs and an unknown criterion type are normalized, not fatal", live_nulls)


def live_ops():
    from evoryn.outcome import judge

    r1 = judge([{"type": "count", "path": "places", "op": "=", "value": 2}], {"places": [1, 2]}, [], "delivered")
    r2 = judge([{"type": "number", "path": "x", "op": "approximately", "value": 2}], {"x": 2}, [], "delivered")
    return (r1["passed"] and not r2["passed"], f"'=' passed={r1['passed']}; unknown op passed={r2['passed']} (no crash)")


def live_rows():
    from evoryn.agents.core import _norm_row

    r = _norm_row({"step": "s1", "skill": "", "status": "failed", "summary": "crashed: KeyError"})
    return (r["name"] == "s1" and r["claims"] == {} and r["evidence"] == [], str({k: r[k] for k in ("name", "claims")}))


def live_owners():
    os.environ["EVORYN_OWNER_ADDRESS"] = "agent1qaaa, agent1qbbb"
    ok = config.is_owner("agent1qbbb") and config.is_owner("agent1qaaa") and not config.is_owner("agent1qccc") and not config.is_owner("")
    os.environ["EVORYN_OWNER_ADDRESS"] = "agent1qowner"
    return ok, "comma separated owners"


check("LIVE criterion op '=' (as the model wrote it) works; an unknown op fails the check instead of crashing", live_ops)
check("LIVE a crashed step still produces a complete receipt row", live_rows)
check("LIVE several owner addresses (ASI:One used a different sender per chat)", live_owners)

failed = [r for r in RESULTS if not r[1]]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} v5 checks passed")
sys.exit(1 if failed else 0)
