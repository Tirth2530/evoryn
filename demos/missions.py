"""Three demonstration missions, run end to end offline with a simulated ASI:One user.

  A. Cross agent execution: market bidding, subcontracting, consent, Payment Protocol settlement, four claims.
  B. Unknown capability: Genesis designs a transform agent, runs a tournament on hidden tests, launches it, EVORYN
     hires it; a second job reuses it instead of building again.
  C. Adversarial: (1) a specialist fabricates evidence, the Verifier catches it, reputation drops, the market
     re-bids without it; (2) the Genesis agent from B meets a new document format, fails the Outcome Judge,
     Genesis evolves v2 against the failing case, v2 is promoted only because it scores better, the job reruns.
  Plus: consent based memory and a commitment that asks before acting.

    python demos/missions.py
"""
from __future__ import annotations

import asyncio
import os

from harness import (CORE, LOG, PLANS, SENT, USER2, acme, check, events, last_job, say, start, user)  # noqa: F401

from evoryn import store


def types(job_id):
    return [e["type"] for e in events(job_id)]


def plan(outcome, steps, missing=None, budget=6):
    return {"type": "task", "outcome": outcome, "success_criteria": [{"description": outcome}], "scope": [], "exclusions": ["outcomes controlled by third parties"],
            "budget_fet": budget, "missing_info": missing or [], "approvals_required": [], "plan": steps}


async def mission_a():
    print("\nMISSION A: cross agent execution (market, subcontracting, consent, payments)")
    PLANS.append(plan("Know if the $780 brake quote is fair and push the shop to a fair price", [
        {"step_id": "s1", "capability": "pricing", "goal": "Fair price for front brake pads and rotors in San Jose",
         "inputs": {"service": "front brake pads and rotors", "location": "San Jose", "quoted_usd": 780},
         "criteria": [{"type": "number", "path": "band.typical_usd", "op": "<", "value": 780, "description": "market typical below the quote"}]},
        {"step_id": "s2", "skill": "locus", "goal": "Brake shops near SJSU", "inputs": {"category": "mechanic", "location": "San Jose"},
         "criteria": [{"type": "count", "path": "places", "op": ">=", "value": 2}]},
        {"step_id": "s4", "skill": "booker", "goal": "Book the earliest brake service slot at the fair price shop", "depends_on": ["s1", "s2"],
         "inputs": {"business": "Valley Brake & Tire", "service": "front brake pads and rotors", "name": "Tirth", "email": "tirth@example.com"},
         "external_action": "book an appointment with Valley Brake & Tire"},
        {"step_id": "s3", "skill": "broker", "goal": "Ask the shop to match a fair price", "depends_on": ["s1", "s2"],
         "inputs": {"counterparty": "Midas", "counterparty_email": "service@midas-sj.example", "item": "front brake pads and rotors",
                    "current_usd": 780, "location": "San Jose"}, "external_action": "email service@midas-sj.example"},
    ]))
    from harness import SUBSTITUTE

    SUBSTITUTE["on"] = True  # the user explicitly accepts the team demo account in place of Valley Brake & Tire
    await say("Midas quoted me $780 for front brakes in San Jose. Is that fair? Email them at service@midas-sj.example and push for a fair price, "
              "and book me the earliest slot at a fairly priced shop. I'm Tirth, tirth@example.com")
    j = last_job()
    t = types(j["job_id"])
    msgs = [m["kind"] for m in store.messages_since(0) if m["job_id"] == j["job_id"]]
    bids = [e for e in events(j["job_id"]) if e["type"] == "MARKET_BIDS"]
    check("market ran with several bidders", bool(bids) and len(bids[0]["detail"]["bids"]) >= 2, f"{[b['skill'] for b in bids[0]['detail']['bids']]}" if bids else "")
    check("subcontracting: broker hired pricescout and courier", sum(1 for e in events(j["job_id"]) if e["type"] == "TASK_OFFER" and e["agent"] == "broker") >= 2)
    check("approved email was sent once", sum(1 for s in SENT if s["to"] == "service@midas-sj.example") == 1)
    check("AgentPaymentProtocol messages exchanged", {"RequestPayment", "CommitPayment"} <= set(msgs), f"{sorted(set(msgs))}")
    sp = store.job_spend(j["job_id"])
    check("budget never exceeded", sp.get("committed", 0) <= store.kv_get(f"budget:{j['job_id']}") + 1e-9, str(sp))
    check("simulated money never reported as on chain", sp.get("settled_onchain", 0) == 0 and sp.get("settled_simulated", 0) > 0)
    rows = store.tasks(j["job_id"])
    check("every step carries four separate claims", all({"executed", "provider_confirmed", "outcome_verified", "payment"} <= set(r["claims"]) for r in rows if r["claims"]))
    broker = next(r for r in rows if r["step_id"] == "s3")
    check("email sent != outcome achieved: broker step is awaiting the shop", broker["status"] == "awaiting_external", broker["status"])
    book = next(r for r in rows if r["step_id"] == "s4")
    bc = book["claims"]
    check("COMPLETED OUTCOME: booking accepted per Cal.com readback, outcome verified, paid",
          book["status"] == "verified" and bc.get("provider_confirmed") and bc.get("outcome_verified") and str(bc.get("payment")).startswith("settled"),
          f"{book['status']} {bc}")
    SUBSTITUTE["on"] = False
    check("substitution to the demo account was approved separately, before any booking",
          "SUBSTITUTION_APPROVED" in t and t.index("SUBSTITUTION_APPROVED") < t.index("CONTRACT_APPROVED"))
    check("booking receipt came from the provider readback, not the agent's output",
          any(e["type"] == "EVIDENCE_CHECKED" and any("Cal.com booking" in n for n in e["detail"]["notes"]) for e in events(j["job_id"])))
    print("   job:", j["job_id"], j["status"], "| spend:", {k: v for k, v in sp.items() if v})


async def mission_b():
    print("\nMISSION B: unknown capability -> Genesis builds, tests, launches, hires; then reuse")
    doc = acme(77812)
    PLANS.append(plan("Know exactly what my phone insurance covers for theft and file the claim", [
        {"step_id": "s1", "skill": "shield", "goal": "Read coverage and file the theft claim", "inputs": {"text": "{{USER_DOC}}", "incident": "phone stolen"}},
    ]))
    await say("My phone was stolen. Here's my policy, what's covered and file it:\n\n" + doc)
    j = last_job()
    t = types(j["job_id"])
    gen = [a for a in store.agents() if a["generated"]]
    check("capability gap detected (general parser could not read the format)", "AGENT_BUILD_REQUESTED" in t)
    check("archetype chosen by the Designer", "ARCHETYPE_SELECTED" in t)
    entries = [e for e in events(j["job_id"]) if e["type"] == "TOURNAMENT_ENTRY"]
    check("tournament ran with competing candidates", len(entries) >= 2, f"{[e['detail']['hidden'] for e in entries]}")
    check("new agent launched with its own identity", len(gen) == 1 and gen[0]["address"].startswith("agent1"), gen[0]["address"][:20] if gen else "")
    vs = store.versions(gen[0]["skill"])
    check("lineage recorded: winner active, loser rejected", any(v["status"] == "active" for v in vs) and any(v["status"] == "rejected" for v in vs))
    rows = store.tasks(j["job_id"])
    check("shield finished with Genesis output and a sandbox claim (labeled)", rows[0]["status"] in {"awaiting_external", "verified"}, rows[0]["status"])
    from evoryn.genesis.sandbox_run import backend
    check("generated code ran under real isolation", backend() != "weak", backend())
    # reuse
    PLANS.append(plan("Read another ACME schedule", [
        {"step_id": "s1", "skill": "genesis:Extract theft_covered, deductible, claim_deadline from ACME schedule of benefits documents in this exact format",
         "goal": "Extract coverage", "inputs": {"text": "{{USER_DOC}}", "fields": ["theft_covered", "deductible", "claim_deadline"]}},
    ]))
    await say("Same insurer, my partner's policy:\n\n" + acme(55501, "NO", "$99.00", "30 DAYS"))
    j2 = last_job()
    check("second job reused the agent instead of rebuilding", "AGENT_REUSED" in types(j2["job_id"]) and len([a for a in store.agents() if a["generated"]]) == 1)
    return gen[0]["skill"]


async def mission_c(gen_skill: str):
    print("\nMISSION C1: a specialist fabricates evidence")
    store.kv_set("chaos:market", "fabricate")
    rep_before = store.reputation("market")["score"]
    PLANS.append(plan("Know the fair price for front brake pads and rotors in San Jose", [
        {"step_id": "s1", "skill": "market", "goal": "Fair price for front brake pads and rotors in San Jose",
         "inputs": {"service": "front brake pads and rotors", "item": "front brake pads and rotors", "location": "San Jose"}},
    ]))
    await say("What's a fair price for front brake pads and rotors in San Jose? Show sources.")
    j = last_job()
    t = types(j["job_id"])
    row = store.tasks(j["job_id"])[0]
    counts = [e["detail"].get("counts") for e in events(j["job_id"]) if e["type"] == "EVIDENCE_CHECKED"]
    check("Verifier marked the fabricated source as failed", any((c or {}).get("failed") for c in counts), str(counts))
    check("dishonest agent was not paid", any(p["payee"] == "market" and p["state"] == "released" for p in store.payments(j["job_id"])))
    check("its reputation dropped (from judged outcome only)", store.reputation("market")["score"] < rep_before, f"{rep_before:.2f} -> {store.reputation('market')['score']:.2f}")
    rec = [e for e in events(j["job_id"]) if e["type"] == "RECOVERY"]
    check("market re-bid without it and a capable agent delivered", bool(rec) and rec[0]["detail"]["excluded"] == "market"
          and rec[0]["detail"].get("winner") == "pricescout" and row["status"] == "verified",
          f"winner={rec[0]['detail'].get('winner') if rec else None}, status={row['status']}")
    store.kv_set("chaos:market", None)

    print("\nMISSION C2: Genesis agent meets a new format -> fails the Outcome Judge -> evolves v2 -> promoted only if better")
    variant = acme(66001, "YES", "USD 149.00", "45 DAYS", variant=True)
    PLANS.append(plan("Read my renewed ACME policy", [
        {"step_id": "s1", "skill": gen_skill, "goal": "Extract coverage from the renewed policy", "inputs": {"text": "{{USER_DOC}}"}},
    ]))
    await say("ACME sent my renewal in a new layout, read it:\n\n" + variant)
    j = last_job()
    t = types(j["job_id"])
    vs = store.versions(gen_skill)
    check("v1 failed the Outcome Judge on the new layout", any(e["type"] == "HIRE_CLOSED" and e["detail"]["status"] == "unverified" for e in events(j["job_id"])))
    check("Genesis evolved a new version", "AGENT_EVOLVED" in t)
    check("v2 active, v1 retired, same identity", any(v["version"] == 2 and v["status"] == "active" for v in vs) and any(v["version"] == 1 and v["status"] == "retired" for v in vs))
    row = store.tasks(j["job_id"])[0]
    check("rerun with v2 is outcome verified", row["status"] == "verified", row["status"])


async def mission_memory():
    print("\nASSISTANT: consent based memory, isolation between users, commitments ask first")
    await say("Remember that my car is a 2015 Honda Civic", wait_receipt=False)
    await asyncio.sleep(1.5)
    check("fact saved only after the explicit request", any("Honda Civic" in f["fact"] for f in store.facts(user.address)))
    check("another user cannot see it", store.facts(USER2.address) == [])
    await say("forget honda", wait_receipt=False)
    await asyncio.sleep(1.5)
    check("forget deletes it", store.facts(user.address) == [])
    await say("remind me in 1 minutes to compare my insurance renewal with my current policy", wait_receipt=False)
    await asyncio.sleep(2)
    cs = store.commitments(user.address)
    check("commitment stored after confirmation card", len(cs) == 1, str(len(cs)))
    c = cs[0]
    c["next_at"] = 0  # make it due now
    store.save_commitment(c)
    PLANS.append(plan("Compare renewal with current policy", [
        {"step_id": "s1", "skill": "scholar", "goal": "How to compare insurance renewals", "inputs": {"query": "compare insurance renewal"}}]))
    n_before = len([l for l in LOG if "Commitment due" in l])
    await asyncio.sleep(6)
    check("when due it asked for consent (drafted a contract) instead of acting",
          len([l for l in LOG if "Commitment due" in l]) > n_before and any("Outcome contract" in l for l in LOG[-8:]))


async def direct_hire():
    print("\nDIRECT HIRE: strangers are redirected; the operator's direct hire runs the full pipeline")
    from datetime import datetime, timezone
    from uuid import uuid4

    from harness import USER2, user
    from uagents_core.contrib.protocols.chat import ChatMessage, TextContent

    from evoryn.base import REGISTRY

    scholar = REGISTRY["scholar"].address
    before = len([j for j in store.list_jobs(500) if j["job_id"].startswith("direct")])
    await USER2._build_context().send(scholar, ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=[TextContent(text="research deposits for free")]))
    await asyncio.sleep(2)
    check("stranger's direct hire did no work", len([j for j in store.list_jobs(500) if j["job_id"].startswith("direct")]) == before)
    await user._build_context().send(scholar, ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=[TextContent(text="California deposit deadline")]))
    await asyncio.sleep(2)
    check("operator's direct hire is only staged until approved", len([j for j in store.list_jobs(500) if j["job_id"].startswith("direct")]) == before)
    await user._build_context().send(scholar, ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=[TextContent(text="approve")]))
    await asyncio.sleep(8)
    dj = [j for j in store.list_jobs(500) if j["job_id"].startswith("direct")]
    check("operator's direct hire ran", len(dj) == before + 1)
    t = types(dj[0]["job_id"])
    check("...through reserve, Verifier and settlement like any hire", {"FUNDS_RESERVED", "EVIDENCE_CHECKED", "HIRE_CLOSED"} <= set(t), str(sorted(set(t))))


async def main():
    task = await start()
    try:
        await mission_a()
        gen = await mission_b()
        await mission_c(gen)
        await mission_memory()
        await direct_hire()
        print("\nALL MISSIONS PASSED")
    except Exception as e:
        print("\nMISSION FAILURE:", e)
        print("\n--- conversation tail ---")
        for l in LOG[-40:]:
            print(l)
        os._exit(1)
    if os.getenv("SHOW_LOG"):
        for l in LOG:
            print(l)
    task.cancel()
    os._exit(0)


if __name__ == "__main__":
    asyncio.run(main())
