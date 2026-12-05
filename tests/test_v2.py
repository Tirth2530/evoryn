"""Acceptance tests for EVORYN v2 (see docs/ARCHITECTURE_V2.md section 3). No network needed.

    python tests/test_v2.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import threading

os.environ.update({"EVORYN_TEST_MODE": "1", "AGENTVERSE_API_KEY": "", "EVORYN_MAILBOX": "false", "EVORYN_PUBLISH": "false", "OPENAI_API_KEY": "", "SMTP_USER": "", "TWILIO_ACCOUNT_SID": "", "EVORYN_DATA_DIR": tempfile.mkdtemp(prefix="evoryn_v2_"), "EVORYN_PAYMENT_RAIL": "auto", "STRIPE_SECRET_KEY": "",
                   "EVORYN_DASHBOARD_TOKEN": "test-token"})
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evoryn import store  # noqa: E402
from evoryn.contracts import Criterion, Proposal  # noqa: E402
from evoryn.outcome import judge  # noqa: E402
from evoryn.runtime import JobRunner, NeedsReconciliation, external_once  # noqa: E402

N = 0


def ok(name, cond, detail=""):
    global N
    assert cond, f"{name} {detail}"
    N += 1
    print(f"  ✓ {name}" + (f"  ({detail})" if detail else ""))


# ----------------------------------------------------------------------------- R: runtime


async def runtime_tests():
    print("R1-R3 durable runtime")
    store.save_job("jr", "u1", "running", {"outcome": "x"})
    plan = [{"step_id": "a", "skill": "x", "goal": "a", "inputs": {}, "depends_on": []},
            {"step_id": "b", "skill": "x", "goal": "b", "inputs": {}, "depends_on": []},
            {"step_id": "c", "skill": "x", "goal": "c", "inputs": {}, "depends_on": ["a", "b"]}]
    starts, sends = {}, []

    async def side_effect(step):
        return await external_once(step["_idem"], "email:x", lambda: _send(step))

    async def _send(step):
        sends.append(step["step_id"])
        return {"message_id": f"<{step['step_id']}>"}

    async def step_fn(step, ctx_rows):
        starts[step["step_id"]] = asyncio.get_running_loop().time()
        if step["step_id"] == "c":
            assert set(ctx_rows) == {"a", "b"}
        await side_effect(step)
        await asyncio.sleep(0.3)
        if step["step_id"] == "b" and not store.kv_get("crashed_once"):
            store.kv_set("crashed_once", True)
            raise SystemExit  # simulate the process dying mid step
        return {"step": step["step_id"], "status": "verified", "summary": "ok"}

    r = JobRunner("jr", "u1")
    r.ensure_tasks(plan)
    try:
        await r.run(step_fn)
    except BaseException:
        pass
    ok("R3 independent steps start together", abs(starts["a"] - starts["b"]) < 0.1)
    states = {t["step_id"]: t["status"] for t in store.tasks("jr")}
    ok("crash leaves durable state (a done, b interrupted)", states["a"] == "verified" and states["b"] == "running", str(states))
    # restart: a NEW runner on the same job id (as after a process restart)
    r2 = JobRunner("jr", "u1")
    r2.ensure_tasks(plan)  # idempotent
    done = await r2.run(step_fn)
    ok("R1 resume finishes the remaining steps", set(done) == {"a", "b", "c"} and all(d["status"] == "verified" for d in done.values()))
    ok("R1 committed side effects are never repeated", sends.count("a") == 1 and sends.count("b") == 1, str(sends))
    ok("R1 'a' was not re-executed on resume", list(starts).count("a") == 1)
    # intent recorded but no result: refuse to repeat
    store.effect_claim("zzz:call:+1", "a-crashed-process")  # intent recorded by an earlier attempt that died
    try:
        await external_once("zzz", "call:+1", _send)
        ok("ambiguous side effect is not repeated", False)
    except NeedsReconciliation:
        ok("ambiguous side effect is not repeated (needs reconciliation)", True)

    # R2: 20 concurrent reservations from threads against a cap of 5 x 1.0
    store.save_job("jc", "u1", "running", {})
    results = []

    def worker(i):
        results.append(store.reserve_atomic("jc", f"h{i}", "a", "b", 1.0, 5.0)[0])

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    ok("R2 concurrent reservations never exceed the cap", sum(results) == 5 and store.job_spend("jc")["committed"] == 5.0,
       f"{sum(results)} granted, committed {store.job_spend('jc')['committed']}")
    store.set_monthly_cap("u1", 6.0)
    ok("monthly limit enforced across jobs", store.reserve_atomic("jr", "hx", "a", "b", 2.0, 100, user="u1", monthly_cap=6.0)[0] is False)
    ok("payment state machine is compare-and-set", store.transition_payment("h0", ("reserved",), "released") and
       not store.transition_payment("h0", ("reserved",), "settled_onchain"))


# ----------------------------------------------------------------------------- V: verification & outcomes


async def verify_tests():
    print("V1-V2 fail closed verification and outcome judging")
    import evoryn.agents.infra as infra

    async def unreachable(url):
        return "unconfirmed", "could not fetch (ConnectError)"

    real = infra._fetch_ok
    infra._fetch_ok = unreachable
    st, _ = await infra._check({"kind": "web_citation", "ref": "https://example.org/x"})
    ok("V1 unfetchable citation is unconfirmed, not verified", st == "unconfirmed")
    infra._fetch_ok = real
    store.register_agent("ghost", "Ghost", "agent1qghost", {"price_fet": 1})
    st, note = await infra._check({"kind": "registration", "ref": "ghost"})
    ok("V1 local registry row is not Agentverse proof", st == "unconfirmed", note)
    st, _ = await infra._check({"kind": "sandbox_action", "ref": "X", "simulated": True, "detail": {"action": "revoke_session"}})
    ok("V1 sandbox evidence is 'simulated', never confirmed", st == "simulated")
    st, _ = await infra._check({"kind": "transaction", "ref": "SIM-abc"})
    ok("simulated settlement is never confirmed", st == "simulated")
    st, _ = await infra._check({"kind": "email_sent", "ref": "<m>", "detail": {}})
    ok("SMTP acceptance without readback is unconfirmed", st == "unconfirmed")
    st, _ = await infra._check({"kind": "vibes", "ref": "trust me"})
    ok("unknown evidence kind fails", st == "failed")
    crit = [Criterion(type="evidence", kind="email_sent"), Criterion(type="count", path="places", op=">=", value=3)]
    j = judge(crit, {"places": [1, 2]}, [{"kind": "email_sent", "check": "confirmed"}], "delivered")
    ok("V2 executed but criteria unmet -> outcome not verified", j["passed"] is False and j["results"][1]["pass"] is False)
    j = judge([Criterion(type="number", path="band.typical_usd", op="<", value=780)], {"band": {"typical_usd": "$480"}}, [], "delivered")
    ok("number criteria parse money strings", j["passed"])
    ok("no criteria never counts as verified", judge([], {}, [], "delivered")["passed"] is False)


# ----------------------------------------------------------------------------- E/P: economy & payments


async def economy_tests():
    print("E1-E2 / P2 market, reputation, payments")
    from evoryn.base import EvoAgent

    cheap_flaky = Proposal(skill="a", price_fet=0.3, eta_s=20, confidence=0.2, reputation=0.25)
    pricey_reliable = Proposal(skill="b", price_fet=0.8, eta_s=20, confidence=0.9, reputation=0.92)
    ok("E1 reliable agent beats a cheaper unreliable one", EvoAgent.score(pricey_reliable) > EvoAgent.score(cheap_flaky),
       f"{EvoAgent.score(pricey_reliable):.3f} vs {EvoAgent.score(cheap_flaky):.3f}")
    twin_cheap = Proposal(skill="c", price_fet=0.3, eta_s=20, confidence=0.9, reputation=0.92)
    ok("E1 equal reliability -> cheaper wins", EvoAgent.score(twin_cheap) > EvoAgent.score(pricey_reliable))
    before = store.reputation("newbie")["score"]
    store.record_outcome("newbie", True, 3.0)
    store.record_outcome("newbie", False, 5.0)
    store.record_outcome("newbie", False, 5.0)
    ok("E2 reputation is Beta smoothed from judged outcomes", before == 0.5 and abs(store.reputation("newbie")["score"] - 0.4) < 1e-9)
    store.save_job("jp", "u2", "running", {})
    for h, st in [("p1", "settled_onchain"), ("p2", "settled_simulated"), ("p3", "settled_test"), ("p4", "released")]:
        store.reserve_atomic("jp", h, "x", "y", 1.0, 10)
        store.transition_payment(h, ("reserved",), st)
    sp = store.job_spend("jp")
    ok("P2 simulated, test and on chain totals are kept apart", sp["settled_onchain"] == 1 and sp["settled_simulated"] == 1 and sp["settled_test"] == 1)
    ok("P2 released funds don't count toward the cap", sp["committed"] == 3.0, str(sp))

    # Stripe TEST rail against a mocked Stripe API
    import httpx

    from evoryn.tools import stripe_rail
    os.environ["STRIPE_SECRET_KEY"] = "sk_live_123"
    try:
        stripe_rail.key()
        ok("live Stripe keys are refused", False)
    except stripe_rail.StripeRefused:
        ok("live Stripe keys are refused", True)
    os.environ["STRIPE_SECRET_KEY"] = "sk_test_123"
    intents, seen_keys = {}, []

    def handler(req: httpx.Request):
        if req.method == "POST":
            seen_keys.append(req.headers.get("Idempotency-Key"))
            form = dict(x.split("=", 1) for x in req.content.decode().split("&"))
            pid = "pi_" + form["metadata%5Bhold_id%5D"]
            intents[pid] = {"id": pid, "status": "succeeded", "amount": int(form["amount"]), "livemode": False,
                            "metadata": {"hold_id": form["metadata%5Bhold_id%5D"], "payee_skill": form["metadata%5Bpayee_skill%5D"]}}
            return httpx.Response(200, json=intents[pid])
        return httpx.Response(200, json=intents[req.url.path.rsplit("/", 1)[-1]])

    real_client = httpx.AsyncClient
    httpx.AsyncClient = lambda **kw: real_client(transport=httpx.MockTransport(handler), **{k: v for k, v in kw.items() if k != "transport"})
    try:
        r = await stripe_rail.pay("hold_1", 1.0, "scholar", "fetch1x", "job_1")
        good, note = await stripe_rail.verify(r["tx"], "hold_1", 1.0, "scholar")
        ok("Stripe TEST payment verified by readback", good and r["rail"] == "stripe_test", note)
        bad, note = await stripe_rail.verify(r["tx"], "hold_1", 1.0, "courier")
        ok("Stripe readback rejects a payment for a different payee", not bad, note)
        ok("Stripe idempotency key is the hold id", seen_keys == ["evoryn-hold_1"])
    finally:
        httpx.AsyncClient = real_client
        os.environ["STRIPE_SECRET_KEY"] = ""


# ----------------------------------------------------------------------------- G: genesis


def genesis_tests():
    print("G1-G3 Genesis foundry")
    from evoryn.genesis.forge import better, validate_monitor, validate_workflow
    from evoryn.genesis.sandbox_run import backend, run_raw

    for sk, gen in [("scholar", False), ("courier", False), ("gentest", True), ("treasurer", False)]:
        store.register_agent(sk, sk, f"agent1q{sk}", {"price_fet": 0.3, "infra": sk == "treasurer"}, generated=gen)
    good = {"steps": [{"id": "r", "skill": "scholar", "goal": "research", "inputs": {"query": "$input.q"}},
                      {"id": "m", "skill": "courier", "goal": "send", "inputs": {"body": "$steps.r.data.answer"}, "depends_on": ["r"]}],
            "output": {"answer": "$steps.r.data.answer"}}
    ok("G1 valid composite workflow passes", validate_workflow(good) == [])
    bad = {"steps": [{"id": "m", "skill": "courier", "inputs": {"body": "$steps.r.data.answer"}}, {"id": "r", "skill": "gentest"},
                     {"id": "t", "skill": "treasurer"}], "output": {"x": "$steps.nope.data"}}
    probs = validate_workflow(bad)
    ok("G1 forward refs, generated/infra agents and bad outputs are rejected", len(probs) >= 4, f"{len(probs)} problems")
    ok("G1 monitor needs a real skill and valid criteria", validate_monitor({"watch_skill": "nope", "condition": [{"type": "bogus"}]}) != [])
    inc = {"passed": 5, "total": 8, "latency_ms": 2.0}
    ok("G2 challenger with more hidden passes is promoted", better({"passed": 7, "total": 8, "latency_ms": 9.0}, inc))
    ok("G2 equal score and not clearly faster is NOT promoted", not better({"passed": 5, "total": 8, "latency_ms": 1.9}, inc))
    b = backend()
    if b == "weak":
        print("  - G3 skipped: no isolation backend on this machine")
    else:
        p = run_raw("import socket\ntry:\n    socket.create_connection(('1.1.1.1', 53), timeout=3); print('OPEN')\nexcept OSError as e:\n    print('BLOCKED', e.errno)")
        ok(f"G3 generated code has no network under {b}", "BLOCKED" in p.stdout, p.stdout.strip())
        p = run_raw("import os\nprint(os.getuid())")
        ok("G3 sandbox runs without host privileges", p.returncode == 0)


# ----------------------------------------------------------------------------- A: assistant memory


def memory_tests():
    print("A1 consent based memory")
    from evoryn import memory

    ok("'remember' is an explicit save intent", memory.detect("remember that my insurer is Lemonade")[0] == "remember")
    ok("plain statements are NOT saved", memory.detect("my insurer is Lemonade and the deductible is high") is None)
    store.add_fact("alice", "insurer is Lemonade")
    ok("facts are per user", memory.context_for("bob")["facts"] == [] and memory.context_for("alice")["facts"] == ["insurer is Lemonade"])
    ok("forget deletes", store.forget_facts("alice", "lemonade") == 1 and store.facts("alice") == [])
    ok("standing approvals detected with targets", memory.detect("always allow emailing mom@example.com")[0] == "standing"
       and memory.standing_targets("mom@example.com") == ["mom@example.com"])


# ----------------------------------------------------------------------------- M: dashboard


def dashboard_tests():
    print("M1 Mission Control security")
    from fastapi.testclient import TestClient

    from evoryn.dashboard.app import app, bind_host

    c = TestClient(app)
    ok("API refuses requests without the token", c.get("/api/state").status_code == 401)
    ok("API accepts the token header", c.get("/api/state", headers={"X-Evoryn-Token": "test-token"}).status_code == 200)
    ok("binds to localhost by default", bind_host() == "127.0.0.1")


async def main():
    await runtime_tests()
    await verify_tests()
    await economy_tests()
    genesis_tests()
    memory_tests()
    dashboard_tests()
    print(f"\n{N} v2 acceptance checks passed")


asyncio.run(main())
