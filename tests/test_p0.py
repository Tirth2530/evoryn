"""P0 regression suite from the v2 audit. Written before the fixes; every check maps to an audit attack test.

    python tests/test_p0.py
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import textwrap
import time

DATA = tempfile.mkdtemp(prefix="evoryn_p0_")
os.environ.update({"EVORYN_TEST_MODE": "1", "AGENTVERSE_API_KEY": "", "EVORYN_MAILBOX": "false", "EVORYN_PUBLISH": "false", "OPENAI_API_KEY": "", "SMTP_USER": "", "TWILIO_ACCOUNT_SID": "", "EVORYN_DATA_DIR": DATA, "EVORYN_PAYMENT_RAIL": "auto", "STRIPE_SECRET_KEY": "", "EVORYN_OWNER_ADDRESS": "agent1qowner"})
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from evoryn import store  # noqa: E402

N = 0


def ok(name, cond, detail=""):
    global N
    assert cond, f"{name} {detail}"
    N += 1
    print(f"  ✓ {name}" + (f"  ({detail})" if detail else ""))


# ============================================================================ P0.4 side effects


async def p04():
    print("P0.4 exactly once side effects")
    from evoryn.runtime import ConsentRevoked, email_message_id, external_once

    calls = []

    async def effect():
        calls.append(1)
        await asyncio.sleep(0.05)
        return {"ref": "x"}

    await asyncio.gather(*[external_once("k20", "email:a", effect) for _ in range(20)], return_exceptions=True)
    ok("20 concurrent coroutines execute the effect once", len(calls) == 1, f"{len(calls)} calls")

    script = textwrap.dedent(f"""
        import asyncio, os, sys
        os.environ["EVORYN_DATA_DIR"] = {DATA!r}
        sys.path.insert(0, {ROOT!r})
        from evoryn.runtime import external_once
        async def eff():
            open({DATA!r} + "/effects.log", "a").write("x\\n")
            await asyncio.sleep(0.2)
            return {{"ok": 1}}
        async def main():
            try:
                await external_once("kproc", "sms:+1", eff)
            except Exception:
                pass
        asyncio.run(main())
    """)
    ps = [subprocess.Popen([sys.executable, "-c", script]) for _ in range(2)]
    [p.wait() for p in ps]
    n = len(open(DATA + "/effects.log").read().splitlines()) if os.path.exists(DATA + "/effects.log") else 0
    ok("2 processes racing on one key execute the effect once", n == 1, f"{n} executions")

    ids = set()
    for seed in ("1", "2", "999"):
        out = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0,{ROOT!r}); from evoryn.runtime import email_message_id; print(email_message_id('idem1','shop@x.com'))"],
                             capture_output=True, text=True, env={**os.environ, "PYTHONHASHSEED": seed}).stdout.strip()
        ids.add(out)
    ok("Message-IDs are stable across processes", len(ids) == 1 and email_message_id("idem1", "shop@x.com") in ids, str(ids))

    async def never():
        raise AssertionError("must not run")

    try:
        await external_once("kc", "email:b", never, guard=lambda: False)
        ok("consent re-checked before each side effect", False)
    except ConsentRevoked:
        ok("consent re-checked before each side effect", True)


# ============================================================================ P0.5 graphs


async def p05():
    print("P0.5 dependency graph integrity")
    from evoryn.runtime import JobRunner, PlanInvalid, validate_plan

    def bad(plan):
        try:
            validate_plan(plan)
            return False
        except PlanInvalid:
            return True

    ok("dangling dependency rejected", bad([{"step_id": "a", "depends_on": ["zz"]}]))
    ok("cycle rejected", bad([{"step_id": "a", "depends_on": ["b"]}, {"step_id": "b", "depends_on": ["a"]}]))
    ok("duplicate step ids rejected", bad([{"step_id": "a"}, {"step_id": "a"}]))
    ok("valid DAG accepted", not bad([{"step_id": "a"}, {"step_id": "b", "depends_on": ["a"]}]))
    store.save_job("jg", "u", "running", {})
    ran = []

    async def fn(step, ctx_rows):
        ran.append(step["step_id"])
        return {"step": step["step_id"], "status": "failed" if step["step_id"] == "a" else "verified", "summary": ""}

    r = JobRunner("jg", "u")
    r.ensure_tasks([{"step_id": "a", "skill": "x", "goal": "", "inputs": {}}, {"step_id": "pay", "skill": "x", "goal": "", "inputs": {}, "depends_on": ["a"]}])
    done = await r.run(fn)
    ok("failed prerequisite blocks the dependent (no payment/email runs)", ran == ["a"] and done["pay"]["status"] == "blocked", str(done["pay"]))


# ============================================================================ P0.1 authorization


def p01():
    print("P0.1 capability bound authorization")
    from evoryn import grants

    g = grants.mint(user="agent1quser", job_id="j1", skill="courier", hirer="agent1qcore", targets=["a@x.com"], max_price=0.5, ttl=60)
    ok("valid grant verifies", grants.verify(g, job_id="j1", skill="courier", sender="agent1qcore")[0])
    ok("forged signature rejected", not grants.verify(g[:-4] + "AAAA", job_id="j1", skill="courier", sender="agent1qcore")[0])
    ok("other job's id rejected", not grants.verify(g, job_id="j2", skill="courier", sender="agent1qcore")[0])
    ok("wrong skill rejected", not grants.verify(g, job_id="j1", skill="caller", sender="agent1qcore")[0])
    ok("unknown sender (not the hirer) rejected", not grants.verify(g, job_id="j1", skill="courier", sender="agent1qattacker")[0])
    old = grants.mint(user="u", job_id="j1", skill="courier", hirer="agent1qcore", targets=[], max_price=1, ttl=-1)
    ok("expired grant rejected", not grants.verify(old, job_id="j1", skill="courier", sender="agent1qcore")[0])
    ok("missing grant rejected", not grants.verify("", job_id="j1", skill="courier", sender="agent1qcore")[0])
    parent = grants.decode(g)
    try:
        grants.child(parent, skill="scholar", hirer="agent1qcourier", targets=["a@x.com", "evil@x.com"], max_price=0.4)
        ok("subcontractor cannot widen contact scope", False)
    except grants.GrantError:
        ok("subcontractor cannot widen contact scope", True)
    try:
        grants.child(parent, skill="scholar", hirer="agent1qcourier", targets=[], max_price=9)
        ok("subcontractor cannot raise the spending cap", False)
    except grants.GrantError:
        ok("subcontractor cannot raise the spending cap", True)
    ok("replayed grant (used task id) rejected", grants.consume(g, "task_1") and not grants.consume(g, "task_1"))
    from evoryn.agents.common import owner_ok

    store.save_job("jo", "agent1qstranger", "running", {})
    store.save_job("jw", "agent1qowner", "running", {})
    ok("another user can't reach the owner's inbox/SMTP", not owner_ok("jo") and owner_ok("jw"))


# ============================================================================ P0.2 money


async def p02():
    print("P0.2 payment reconciliation")
    from evoryn import money, treasury

    ok("decimal money: 0.1 + 0.2 == 0.3", money.eq(money.add(0.1, 0.2), 0.3))
    ok("atto units are integers", money.to_atto(1.5) == 1_500_000_000_000_000_000)
    store.save_job("jm", "u", "running", {})
    store.reserve_atomic("jm", "hold_a", "core", "seller", 1.0, 10)
    ok("same hold reused with a different amount is rejected", store.reserve_atomic("jm", "hold_a", "core", "seller", 2.0, 10)[0] is False)
    store.register_agent("seller", "Seller", "agent1qseller", {"price_fet": 1.0, "wallet": "fetch1seller"})

    async def lost_after_broadcast(**kw):
        kw["on_submitted"]("TXHASH1")
        raise TimeoutError("readback timed out")

    store.transition_payment("hold_a", ("reserved",), "payment_pending")
    r = await treasury.execute("hold_a", "fet_testnet", lost_after_broadcast)
    rec = store.payment_for_task("hold_a")
    ok("broadcast then lost readback -> settlement_unknown (no fallback, no retry)", rec.state == "settlement_unknown" and rec.tx_ref == "TXHASH1", rec.state)

    async def readback_ok(tx, *a, **k):
        return True, "on chain"

    await treasury.reconcile("hold_a", verify_fet=readback_ok)
    ok("reconciliation confirms it from the saved tx", store.payment_for_task("hold_a").state == "provider_confirmed")

    store.reserve_atomic("jm", "hold_b", "core", "seller", 1.0, 10)
    store.transition_payment("hold_b", ("reserved",), "payment_pending")

    async def broke_before_send(**kw):
        raise treasury.KnownNoTransfer("insufficient funds")

    await treasury.execute("hold_b", "fet_testnet", broke_before_send)
    ok("known no transfer -> failed_no_transfer (safe to try another rail)", store.payment_for_task("hold_b").state == "failed_no_transfer")
    ok("CompletePayment from a different agent is ignored", not treasury.complete_allowed("hold_a", "agent1qattacker", "TXHASH1"))
    ok("CompletePayment with a different tx is ignored", not treasury.complete_allowed("hold_a", "agent1qseller", "OTHER"))
    ok("CompletePayment from the payee with the recorded tx is accepted", treasury.complete_allowed("hold_a", "agent1qseller", "TXHASH1"))
    ok("seller ack alone never settles", treasury.final_state("fet_testnet", provider_confirmed=False) != "settled_onchain")


# ============================================================================ P0.3 proofs


async def p03():
    print("P0.3 evidence to outcome proofs")
    import evoryn.agents.infra as infra
    from evoryn.base import payment_decision
    from evoryn.contracts import Criterion
    from evoryn.outcome import judge

    ok("action step without provider confirmation is not paid",
       payment_decision(executed=True, outcome_ok=True, provider_confirmed=False, requires_provider=True, failed=False) == "hold")
    ok("action step with confirmation is paid",
       payment_decision(executed=True, outcome_ok=True, provider_confirmed=True, requires_provider=True, failed=False) == "pay")
    c = [Criterion(type="receipt", kind="booking_confirmed", path="status", value="accepted")]
    j = judge(c, {"status": "accepted"}, [{"kind": "booking_confirmed", "check": "confirmed", "detail": {"observed": {"status": "pending"}}}], "delivered")
    ok("self reported 'accepted' doesn't beat the provider receipt", not j["passed"])
    j = judge(c, {}, [{"kind": "booking_confirmed", "check": "confirmed", "detail": {"observed": {"status": "accepted"}}}], "delivered")
    ok("receipt criterion reads the provider's observed value", j["passed"])
    j = judge(c, {}, [{"kind": "booking_confirmed", "check": "unconfirmed", "detail": {"observed": {"status": "accepted"}}}], "delivered")
    ok("unconfirmed receipts don't count", not j["passed"])

    async def page(url):
        return "confirmed", "fetched", "Brake jobs usually cost between 200 and 300 dollars."

    infra._fetch_page = page
    st, note = await infra._check({"kind": "web_citation", "ref": "https://ex.com/a", "detail": {"claim_terms": ["480", "650"]}}, job_id="jx")
    ok("live page that doesn't support the claim -> unconfirmed", st == "unconfirmed", note)
    # v5 fixture: claims are structured statements (P0-E); a bare term list no longer counts. Same property as before.
    from evoryn.entail import make_claim

    st, _ = await infra._check({"kind": "web_citation", "ref": "https://ex.com/b",
                                "detail": {"claims": [make_claim("Brake jobs usually cost up to 300 dollars.")]}}, job_id="jx")
    ok("page containing the claimed figure -> confirmed", st == "confirmed")
    st, _ = await infra._check({"kind": "computation", "ref": "sum=10"}, job_id="j_first")
    # fixture: email_found now needs the owner's mailbox to read the message back (v4 #3); v3's version of this
    # check only passed because any Message-ID was accepted. The assertion below is unchanged.
    from evoryn import config as _cfg
    from evoryn.tools import email_tools as _et

    async def _found(mid):
        return {"message_id": mid, "subject": "receipt"} if mid == "<msg-77>" else None

    _et.find_message, _caps = _found, _cfg.capabilities
    _cfg.capabilities = lambda: {**_caps(), "email_read": True}
    for j in ("j_one", "j_two"):
        store.save_job(j, "agent1qowner", "running", {})
    st2, note = await infra._check({"kind": "email_found", "ref": "<msg-77>"}, job_id="j_one")
    st3, note3 = await infra._check({"kind": "email_found", "ref": "<msg-77>"}, job_id="j_two")
    _cfg.capabilities = _caps
    ok("the same provider receipt can't prove two jobs", st2 == "confirmed" and st3 == "failed", note3)
    ok("SMS queued is not delivered", infra.sms_state("queued") == "unconfirmed" and infra.sms_state("delivered") == "confirmed")


# ============================================================================ P0.6 isolation


def p06():
    print("P0.6 generated code isolation")
    from evoryn.genesis import sandbox_run as sb

    b = sb.backend()
    if b == "weak":
        print("  - skipped: no isolation backend here")
        return
    secret = os.path.join(ROOT, ".env.p0test")
    open(secret, "w").write("SECRET=hunter2")
    data_secret = os.path.join(DATA, "evoryn.db")
    try:
        for path in (secret, data_secret, os.path.expanduser("~/.bashrc")):
            p = sb.run_raw(f"try:\n    print(open({path!r}).read()[:20])\nexcept Exception as e:\n    print('DENIED', type(e).__name__)")
            ok(f"cannot read {path.replace(ROOT, '<repo>').replace(DATA, '<data>')}", "DENIED" in p.stdout and "hunter2" not in p.stdout, p.stdout.strip()[:60])
        p = sb.run_raw(f"open({os.path.join(ROOT, 'pwned.txt')!r}, 'w').write('x'); print('WROTE')")
        ok("cannot write into the project", not os.path.exists(os.path.join(ROOT, "pwned.txt")))
        p = sb.run_raw("print('A' * 5_000_000)")
        ok("output flood is bounded", len(p.stdout) <= sb.MAX_OUTPUT + 100)
    finally:
        os.remove(secret)
        if os.path.exists(os.path.join(ROOT, "pwned.txt")):
            os.remove(os.path.join(ROOT, "pwned.txt"))
    os.environ["EVORYN_SANDBOX"] = "totally-secure"
    sb._BACKEND = None
    try:
        sb.backend()
        ok("unknown forced backend refused", False)
    except sb.WeakIsolation:
        ok("unknown forced backend refused", True)
    finally:
        os.environ["EVORYN_SANDBOX"] = ""
        sb._BACKEND = None


async def main():
    await p04()
    await p05()
    p01()
    await p02()
    await p03()
    p06()
    print(f"\n{N} P0 regression checks passed")


asyncio.run(main())
