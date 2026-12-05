"""Live findings suite: one check per problem seen in real ASI:One runs on Dec 5, 2026, each reproduced from the
actual failing input before it was fixed.

    python tests/test_live.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile

DATA = tempfile.mkdtemp(prefix="evoryn_live_")
os.environ.update({"EVORYN_TEST_MODE": "1", "AGENTVERSE_API_KEY": "", "EVORYN_MAILBOX": "false", "EVORYN_PUBLISH": "false",
                   "OPENAI_API_KEY": "", "SMTP_USER": "", "TWILIO_ACCOUNT_SID": "", "EVORYN_DATA_DIR": DATA, "STRIPE_SECRET_KEY": "",
                   "EVORYN_OWNER_ADDRESS": "agent1qowner", "CALCOM_API_KEY": "cal_fake", "CALCOM_EVENT_TYPE_ID": "4242",
                   "CALCOM_BUSINESS_NAME": "EVORYN Demo Garage (team test account)", "EVORYN_ENTAILMENT": "rules"})
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from evoryn import entail, intents, llm, sanitize, store  # noqa: E402
from evoryn.agents.common import claims_from  # noqa: E402
from evoryn.base import split_step_criteria  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)


def check(name, fn):
    try:
        r = fn()
        if asyncio.iscoroutine(r):
            r = loop.run_until_complete(r)
        ok, detail = (r if isinstance(r, tuple) else (bool(r), ""))
    except BaseException as e:  # noqa: BLE001
        ok, detail = False, f"{type(e).__name__}: {str(e)[:200]}"
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


STATUTE = ("(h) (1)No later than 21 calendar days after the tenant has vacated the premises, but not earlier than the time "
           "that either the landlord or the tenant provides a notice to terminate the tenancy, the landlord shall furnish the "
           "tenant a copy of an itemized statement and shall return any remaining portion of the security to the tenant.")
SCHOLAR = ("A California residential landlord has **21 calendar days after the tenant moves out** to return the security deposit. "
           "If the landlord makes deductions, they must provide an itemized statement and return any remaining balance by the "
           "same deadline. [California Civil Code § 1950.5(h)(1)](https://california.public.law/codes/civil_code_section_1950.5).")


# ---------------------------------------------------------------- verification on the real web
def t_inline_links():
    r = llm.clean_search({"answer": SCHOLAR, "citations": []})
    return len(r["citations"]) == 1 and r["citations"][0]["url"].startswith("https://california.public.law"), str(r["citations"])


def t_attributed_claims():
    cl = claims_from(SCHOLAR, url="https://california.public.law/codes/civil_code_section_1950.5")
    return any("21 calendar days" in c["text"] for c in cl), [c["text"][:60] for c in cl]


def t_other_source_not_mixed():
    a = ("| Low | **$2,250** ([apartments.com](https://www.apartments.com/x)) |\n"
         "| Typical | **$2,850** ([zumper.com](https://www.zumper.com/y)) |")
    cl = claims_from(a, url="https://www.zumper.com/y")
    return all("2,250" not in c["text"] for c in cl), [c["text"] for c in cl]


def t_deadline_idiom():
    c = entail.make_claim("A California residential landlord has 21 calendar days after the tenant moves out to return the security deposit.")
    ok, why = entail.rule_check(STATUTE, c, True)
    return ok, why


def t_negation_still_caught():
    c = entail.make_claim("The landlord must return the security deposit within 21 calendar days.")
    ok, why = entail.rule_check("The landlord is not required to return the security deposit within 21 calendar days.", c, True)
    return not ok, why


def t_bot_wall_detected():
    from evoryn import fetch

    return fetch.blocked_text("Title: Just a moment...\nWarning: This page maybe requiring CAPTCHA") and \
        not fetch.blocked_text("California Civil Code section 1950.5")


# ---------------------------------------------------------------- money follows proof, not planner guesses
def t_invented_criteria_skipped():
    crit = [{"type": "number", "path": "deadline_calendar_days", "op": "==", "value": 21},
            {"type": "count", "path": "citations", "op": ">=", "value": 1}]
    keep, skipped = split_step_criteria("scholar_live_test", {"answer": "x", "citations": []}, crit)
    return [c["path"] for c in keep] == ["citations"] and [c["path"] for c in skipped] == ["deadline_calendar_days"], (keep, skipped)


def t_omitted_known_field_still_fails():
    store.note_output_keys("locus_live_test", ["places", "query"])
    keep, skipped = split_step_criteria("locus_live_test", {"query": "x"}, [{"type": "count", "path": "places", "op": ">=", "value": 3}])
    return len(keep) == 1 and not skipped, (keep, skipped)


# ---------------------------------------------------------------- planner and contract card
def t_no_timezone_question():
    r = sanitize.planner_output({"type": "task", "outcome": "book", "plan": [{"step_id": "s1", "skill": "booker", "goal": "book"}],
                                 "missing_info": [{"name": "utc_offset", "label": "Your local UTC offset", "kind": "text"},
                                                  {"name": "shop_booking_url", "label": "Online booking link", "kind": "text"}]},
                                "book", {"booker"}, set())
    return r["missing_info"] == [], r["missing_info"]


def t_public_reads_need_no_ok():
    r = sanitize.planner_output({"type": "task", "outcome": "law", "approvals_required": ["Read https://leginfo.ca.gov/x"],
                                 "plan": [{"step_id": "s1", "skill": "scholar", "goal": "research",
                                           "external_action": "Query the connected web_search integration near San Jose , 95112."}]},
                                "law", {"scholar"}, set())
    return r["plan"][0]["external_action"] is None and r["approvals_required"] == [], (r["plan"][0]["external_action"], r["approvals_required"])


def t_booking_fields_any_names():
    d = intents.draft_booking({"business": "", "booking_email": "Tirth25Thakkar@gmail.com", "booking_name": "Tirth Thakkar",
                               "after": "2026-12-07T10:00:00-08:00", "before": "2026-12-07T16:00:00-08:00"}, {})
    return (d["attendee"] == "tirth25thakkar@gmail.com" and d["attendee_name"] == "Tirth Thakkar"
            and intents.describe_window(d).startswith("Mon Dec 7, 10:00 AM to 4:00 PM")), (d["attendee"], intents.describe_window(d))


def t_guardian_ignores_dates_and_zips():
    from evoryn.agents import infra
    from evoryn.base import WorkContext  # noqa: F401

    class WC:
        inputs = {"contract": {"plan": [{"step_id": "s1", "skill": "booker", "inputs": {"after": "2026-12-06 12:00", "zip": "95112 2018",
                                                                                        "phone": "+1 408 885 1898"}}]},
                  "user_text": "near 95112, call +1 408 885 1898"}

        def emit(self, *a, **k):
            pass
    out = loop.run_until_complete(infra.guardian_work(WC()))
    issues = out.data["issues"]
    return not any("2026" in i or "95112" in i for i in issues) and "+14088851898" in out.data["targets"], (issues, out.data["targets"])


# ---------------------------------------------------------------- Genesis can build calculators
REF = '''
import datetime
def run(inputs):
    try:
        d = datetime.date.fromisoformat(inputs["move_out_date"])
    except Exception:
        return {"deadline": None}
    return {"deadline": (d + datetime.timedelta(days=21)).isoformat()}
'''


def t_compute_tests_checked_by_reference():
    from evoryn.genesis import forge

    async def fake(system, prompt, max_tokens=0, **k):
        return {"input_keys": ["move_out_date"], "reference": REF, "tests": [
            {"inputs": {"move_out_date": "2026-11-20"}, "expected": {"deadline": "2026-12-11"}},
            {"inputs": {"move_out_date": "2026-12-20"}, "expected": {"deadline": "2027-01-10"}},
            {"inputs": {"move_out_date": "2028-02-10"}, "expected": {"deadline": "2028-03-02"}},
            {"inputs": {"move_out_date": "2026-01-31"}, "expected": {"deadline": "2026-02-22"}},   # wrong by hand: must be dropped
            {"inputs": {"move_out_date": "garbage"}, "expected": {"deadline": None}},
            {"inputs": {"date": "2026-01-01"}, "expected": {"deadline": "2026-01-22"}}]}          # different keys: dropped
    real = forge.llm.json_call
    forge.llm.json_call = fake
    try:
        tests = loop.run_until_complete(forge.examine("compute", "deposit deadline", "", ["deadline"]))
    finally:
        forge.llm.json_call = real
    dates = [t["inputs"]["move_out_date"] for t in tests]
    return dates == ["2026-11-20", "2026-12-20", "2028-02-10", "garbage"], dates


def t_compute_agent_end_to_end():
    from evoryn.genesis import forge, host
    from evoryn.base import WorkContext

    tests = [{"inputs": {"move_out_date": d}, "expected": {"deadline": e}} for d, e in
             [("2026-11-20", "2026-12-11"), ("2026-12-20", "2027-01-10"), ("2028-02-10", "2028-03-02"), ("2026-02-07", "2026-02-28"),
              ("2027-12-31", "2028-01-21"), ("2026-06-30", "2026-07-21"), ("bad", None), ("2024-02-08", "2024-02-29")]]
    calls = {"json": 0}

    async def fake_json(system, prompt, max_tokens=0, **k):
        calls["json"] += 1
        if "Designer" in system:
            return {"archetype": "compute", "name": "Deposit Deadline", "tagline": "21 day deposit deadline", "output_fields": ["deadline"]}
        if "Examiner" in system:
            return {"input_keys": ["move_out_date"], "reference": REF, "tests": tests}
        if "Fill the input keys" in system:
            return {"move_out_date": "2026-11-20"}
        return {}

    async def fake_text(system, prompt, **k):
        return REF

    rj, rt, ra = forge.llm.json_call, forge.llm.text_call, forge.llm.available
    forge.llm.available = lambda: True
    forge.llm.json_call = fake_json
    forge.llm.text_call = fake_text
    try:
        from evoryn.contracts import TaskRequest

        def wc(goal, inputs):
            t = TaskRequest(task_id="t_" + goal[:6].replace(" ", "_"), job_id="job_live", skill="genesis", goal=goal, inputs_json=json.dumps(inputs),
                            max_price_fet=1.0, hirer="agent1qowner")
            w = WorkContext(agent=None, ctx=None, task=t, inputs=inputs)
            w.emit = lambda *a, **k: None
            return w
        os.environ.setdefault("EVORYN_ALLOW_WEAK_SANDBOX", "1")
        out = loop.run_until_complete(forge.forge_agent(wc("Build an agent: deposit deadline", {"capability": "deposit deadline", "fields": ["deadline"]})))
        if out.status not in (None, "", "delivered") and out.status != "delivered":
            return False, f"forge: {out.status} {out.summary}"
        m = out.data["manifest"]
        work = host._code_work(m)
        res = loop.run_until_complete(work(wc("When must the deposit come back if I moved out Nov 20 2026?", {"text": "moved out November 20, 2026"})))
        ev = res.evidence[0].model_dump() if hasattr(res.evidence[0], "model_dump") else res.evidence[0]
        from evoryn.agents.infra import _recompute
        st, note = loop.run_until_complete(_recompute(ev["detail"]["recompute"]))
        return (m["archetype"] == "compute" and m.get("input_example") == {"move_out_date": "2026-11-20"}
                and res.data["result"] == {"deadline": "2026-12-11"} and st == "confirmed"), (m["archetype"], res.summary, st, note)
    finally:
        forge.llm.json_call, forge.llm.text_call, forge.llm.available = rj, rt, ra


for name, fn in [
    ("inline answer links count as sources", t_inline_links),
    ("the sentence a citation closes is the claim checked", t_attributed_claims),
    ("a source is never judged on another source's sentence", t_other_source_not_mixed),
    ("'no later than 21 days' is not a negation", t_deadline_idiom),
    ("real negation is still caught", t_negation_still_caught),
    ("bot check pages are detected as blocked", t_bot_wall_detected),
    ("planner checks on fields an agent never returns are skipped", t_invented_criteria_skipped),
    ("an agent leaving out a field it normally returns still fails", t_omitted_known_field_still_fails),
    ("no time zone or booking link questions", t_no_timezone_question),
    ("reading public pages needs no approval", t_public_reads_need_no_ok),
    ("booking terms find name and email under any key", t_booking_fields_any_names),
    ("Guardian doesn't read dates and ZIPs as phone numbers", t_guardian_ignores_dates_and_zips),
    ("calculator tests are kept only when a reference solver agrees", t_compute_tests_checked_by_reference),
    ("Genesis builds, runs and the Verifier re-runs a calculator agent", t_compute_agent_end_to_end),
]:
    check(name, fn)

ok = sum(1 for _, p, _ in RESULTS if p)
print(f"\n{ok}/{len(RESULTS)} live findings checks passed")
sys.exit(0 if ok == len(RESULTS) else 1)
