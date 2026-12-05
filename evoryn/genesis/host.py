"""Hosts Genesis agents. Each keeps one identity across versions: the active handler is read at call time,
so an evolved version takes over without a new address."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import re

from .. import config, store
from ..base import REGISTRY, AgentSpec, EvoAgent, WorkContext, WorkOutput
from ..contracts import Evidence, TaskStatus, loads
from ..outcome import get_path, judge
from ..tools import doc_tools
from .sandbox_run import run_code

V = TaskStatus


def _resolve_ref(ref, inputs: dict, steps: dict):
    if not isinstance(ref, str) or not ref.startswith("$"):
        return ref
    if ref.startswith("$input."):
        return get_path(inputs, ref[len("$input."):])
    m = re.match(r"^\$steps\.([\w-]+)\.(.+)$", ref)
    if m and m.group(1) in steps:
        return get_path(steps[m.group(1)], m.group(2))
    return None


def _code_work(manifest: dict):
    folder = config.GENERATED_DIR / manifest["skill"]
    arch = manifest.get("archetype", "transform")

    async def work(wc: WorkContext) -> WorkOutput:
        code = (folder / "handler.py").read_text()  # always the ACTIVE version
        version = (store.active_version(manifest["skill"]) or {}).get("version", 1)
        if arch == "transform":
            doc = doc_tools.load_document(wc.inputs) if not wc.inputs.get("text") else {"pages": [wc.inputs["text"]]}
            text = "\n".join(doc["pages"]) or str(wc.inputs.get("request", ""))
            payload = {"text": text}
        else:
            text = ""
            payload = await _structured_inputs(manifest, wc)
        res = (await asyncio.to_thread(run_code, code, [payload]))[0]
        if not res.get("ok"):
            return WorkOutput(status=V.FAILED.value, summary=f"{manifest['name']} v{version} crashed: {res.get('error')}")
        out = res["result"]
        blob = doc_tools.blob_put(text if arch == "transform" else json.dumps(payload, sort_keys=True))
        ev = [Evidence(kind="computation", ref=f"{manifest['skill']}@v{version}",
                       detail={"code_sha256": manifest.get("code_sha256", ""),
                               "recompute": {"op": "genesis_run", "skill": manifest["skill"], "version": version, "input": blob,
                                             "output": {k: v for k, v in out.items() if v not in (None, "")} if arch == "transform" else out}})
              ] if arch == "transform" else [Evidence(kind="computation", ref=f"{manifest['skill']}@v{version}",
                                                      detail={"code_sha256": manifest.get("code_sha256", ""),
                                                              "recompute": {"op": "genesis_run", "skill": manifest["skill"], "version": version,
                                                                            "input": blob, "input_kind": "json", "output": out}})]
        if arch == "transform":
            found = {k: v for k, v in out.items() if v not in (None, "")}
            unsupported = [k for k, v in found.items() if str(v).lower() not in text.lower()]
            for k in unsupported:  # provenance in code: a value must literally appear in the document
                found.pop(k)
            flags = doc_tools.screen_injection(text)
            return WorkOutput(
                summary=f"{manifest['name']} v{version} extracted {len(found)}/{len(manifest['fields'])}: "
                        + ", ".join(f"{k} = {v}" for k, v in found.items()) + (" (ignored embedded instructions)" if flags else ""),
                data={"fields": {k: {"value": v} for k, v in found.items()}, "missing": [f for f in manifest["fields"] if f not in found],
                      "unsupported": unsupported, "version": version, "input_text": text[:4000]},
                evidence=ev)
        if arch == "compute" and out and all(v in (None, "") for v in out.values()):
            return WorkOutput(status=V.FAILED.value, summary=f"{manifest['name']} couldn't compute from those inputs: {json.dumps(payload)[:200]}",
                              data={"result": out, "inputs": payload, "version": version}, evidence=ev)
        shown = ", ".join(f"{k} = {v}" for k, v in out.items()) if isinstance(out, dict) else json.dumps(out)[:300]
        return WorkOutput(summary=f"{manifest['name']} v{version}: {shown}"[:400], data={"result": out, "inputs": payload, "version": version}, evidence=ev)

    return work


async def _structured_inputs(manifest: dict, wc: WorkContext) -> dict:
    """A code agent takes the exact input keys its tests used. When a caller (EVORYN, ASI:One, another agent) sends
    free text instead, map that text onto those keys; the code itself never sees the free text."""
    given = {k: v for k, v in wc.inputs.items() if not str(k).startswith("_")}
    example = manifest.get("input_example") or {}
    if not example or all(k in given for k in example):
        return {k: given[k] for k in example} if example else given
    from .. import llm

    text = " ".join(str(v) for k, v in given.items() if isinstance(v, (str, int, float)) and k not in example) + " " + str(wc.task.goal or "")
    try:
        got = await llm.json_call("Fill the input keys for a calculator from the request. Use the same types and formats as the "
                                  "example (dates 'YYYY-MM-DD'). Use null for anything the request doesn't give. Return JSON with exactly those keys.",
                                  f"Keys and example values: {json.dumps(example)}\nRequest: {text[:2000]}", max_tokens=400)
    except Exception:
        got = {}
    got = got if isinstance(got, dict) else {}
    return {k: given.get(k, got.get(k)) for k in example}


def _composite_work(manifest: dict):
    wf = manifest["workflow"]

    async def work(wc: WorkContext) -> WorkOutput:
        steps_out: dict[str, dict] = {}
        ok_all, notes = True, []
        for st in wf["steps"]:
            inputs = {k: _resolve_ref(v, wc.inputs, steps_out) for k, v in (st.get("inputs") or {}).items()}
            res = await wc.hire(st["skill"], st.get("goal", manifest["capability"]), {**inputs, "request": wc.inputs.get("request", "")})
            d = loads(res.data_json, {}) or {}
            steps_out[st["id"]] = {"data": d, "summary": res.summary, "status": res.status}
            ok = res.status in {V.VERIFIED.value, V.AWAITING_EXTERNAL.value}
            ok_all &= ok
            notes.append(f"{st['skill']}: {res.status}")
        output = {k: _resolve_ref(v, wc.inputs, steps_out) for k, v in (wf.get("output") or {}).items()}
        return WorkOutput(status=V.DELIVERED.value, summary=f"{manifest['name']} ran {len(wf['steps'])} sub agents ({'; '.join(notes)}).",
                          data={"output": output, "steps_ok": ok_all, "steps": {k: {"status": v["status"], "summary": v["summary"][:200]} for k, v in steps_out.items()}},
                          evidence=[Evidence(kind="computation", ref=f"{manifest['skill']}:workflow", detail={"steps": notes})])

    return work


def _monitor_work(manifest: dict):
    mon = manifest["monitor"]

    async def work(wc: WorkContext) -> WorkOutput:
        inputs = {**(mon.get("watch_inputs") or {}), **{k: v for k, v in wc.inputs.items() if not k.startswith("_")}}
        res = await wc.hire(mon["watch_skill"], f"observe for {manifest['capability']}", inputs)
        d = loads(res.data_json, {}) or {}
        verdict = judge(mon["condition"], d, loads(res.evidence_json, []) or [], res.status)
        if wc.inputs.get("register_for_user"):
            from ..contracts import Commitment

            c = Commitment(user=wc.inputs["register_for_user"], kind="monitor", goal=wc.inputs.get("on_fire_goal") or manifest["capability"],
                           next_at=None, interval_s=float(mon.get("interval_s") or 3600), monitor_skill=mon["watch_skill"],
                           monitor_inputs=inputs, condition=mon["condition"])
            c.next_at = time.time() + c.interval_s
            store.save_commitment(c.model_dump())
        return WorkOutput(summary=f"{manifest['name']}: condition {'MET' if verdict['passed'] else 'not met'} "
                                  f"({'; '.join(r['detail'] for r in verdict['results'])[:200]})",
                          data={"condition_met": verdict["passed"], "observed": {k: v for k, v in d.items() if not k.startswith("_")}, "checks": verdict["results"]},
                          evidence=[Evidence(kind="computation", ref=f"{manifest['skill']}:check", detail={"met": verdict["passed"]})])

    return work


CRITERIA = {
    "transform": lambda m: [{"type": "count", "path": "fields", "op": ">=", "value": max(1, (len(m["fields"]) + 1) // 2),
                             "description": "at least half the fields, each found verbatim in the input"},
                            {"type": "count", "path": "unsupported", "op": "==", "value": 0, "description": "no unsupported values"}],
    "verifier": lambda m: [{"type": "field", "path": "result.reason", "description": "verdict with a reason"}],
    "optimizer": lambda m: [{"type": "field", "path": "result", "description": "solution returned"}],
    "compute": lambda m: [{"type": "field", "path": "result", "description": "calculation returned"},
                          {"type": "evidence", "kind": "computation", "states": ["confirmed"], "min": 1,
                           "description": "the Verifier re-ran the code on the same inputs and got the same answer"}],
    "composite": lambda m: [{"type": "field", "path": "steps_ok", "description": "every sub agent's outcome verified"}],
    "monitor": lambda m: [{"type": "field", "path": "observed", "description": "observation recorded"}],
}


def make_spec(manifest: dict) -> AgentSpec:
    arch = manifest.get("archetype", "transform")
    work = {"composite": _composite_work, "monitor": _monitor_work}.get(arch, _code_work)(manifest)
    tools = {"composite": [f"Composes: {', '.join(s['skill'] for s in manifest.get('workflow', {}).get('steps', []))}"],
             "monitor": [f"Watches: {manifest.get('monitor', {}).get('watch_skill')}"]}.get(arch, [f"Generated code, isolated with {manifest.get('isolation', '?')}"])
    return AgentSpec(
        skill=manifest["skill"], name=manifest["name"], tagline=manifest["tagline"],
        description=f"Built by EVORYN Genesis ({arch}) for: {manifest['capability']}. {manifest.get('rationale', '')} "
                    + (f"Won a tournament with {manifest.get('hidden')} hidden tests." if manifest.get("hidden") else ""),
        capabilities=[manifest["capability"]], tools=tools, price_fet=float(manifest.get("price_fet", 0.5)), work=work,
        generated=True, version=str(manifest.get("version", 1)), archetype=arch,
        capability_tags=manifest.get("tags") or (["extraction", "documents"] if arch == "transform" else ["calculation"] if arch == "compute" else [arch]),
        criteria=CRITERIA[arch](manifest), real=[] if arch in {"composite", "monitor"} else ["Deterministic isolated execution with provenance checks"],
        subcontracts=[s["skill"] for s in manifest.get("workflow", {}).get("steps", [])] + ([manifest["monitor"]["watch_skill"]] if arch == "monitor" else []),
        starter_prompts=[f"{manifest['capability']}"])


async def launch(manifest: dict) -> EvoAgent:
    """Create and start a new agent inside the running event loop (same dispatcher as the Bureau)."""
    if manifest["skill"] in REGISTRY:
        return REGISTRY[manifest["skill"]]
    n = len([a for a in store.agents() if a["generated"]])
    evo = EvoAgent(make_spec(manifest), port=None if config.USE_MAILBOX else config.BASE_PORT + 50 + n)
    # Start the agent's pieces ourselves. uagents' Agent.run_async() is meant to own the whole process: when it
    # returns (immediately, for a mailbox agent whose mailbox doesn't exist yet) its cleanup cancels EVERY task in the
    # event loop, which took the whole Bureau down each time Genesis launched an agent.
    loop = asyncio.get_running_loop()
    a = evo.agent
    a.setup()

    async def guarded(coro, what):
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # noqa: BLE001  never let a new agent's failure stop the company
            logging.getLogger("evoryn").warning(f"{manifest['name']}: {what} stopped: {type(e).__name__}: {e}")

    if a._use_mailbox and a.mailbox_client is not None:
        loop.create_task(guarded(a.mailbox_client.run(), "mailbox client"))
    elif not a._use_mailbox:
        loop.create_task(guarded(a.start_server(), "server"))
    await asyncio.sleep(1.0)
    if config.AGENTVERSE_API_KEY and config.USE_MAILBOX and config.flag("EVORYN_PUBLISH", False):
        store.mark_registered(evo.skill, await evo.register_on_agentverse())
    return evo


def load_all() -> list[EvoAgent]:
    """At boot: re-create every previously generated agent so it keeps its identity and stays hireable."""
    out = []
    for folder in sorted(config.GENERATED_DIR.glob("*/manifest.json")):
        try:
            out.append(EvoAgent(make_spec(json.loads(folder.read_text()))))
        except Exception as e:  # a broken generated agent must not take the company down
            print(f"[genesis] skipping {folder.parent.name}: {e}")
    return out
