"""Hosts generated agents: each gets its own uAgent identity, chat + work protocols and Agentverse profile."""
from __future__ import annotations

import asyncio
import json

from .. import config, store
from ..base import REGISTRY, AgentSpec, EvoAgent, WorkContext, WorkOutput
from ..contracts import Evidence, TaskStatus
from ..tools import doc_tools
from .sandbox_run import run_code


def make_spec(manifest: dict) -> AgentSpec:
    folder = config.GENERATED_DIR / manifest["skill"]
    code = (folder / "handler.py").read_text()

    async def work(wc: WorkContext) -> WorkOutput:
        doc = doc_tools.load_document(wc.inputs) if not wc.inputs.get("text") else {"pages": [wc.inputs["text"]], "source": "text"}
        text = "\n".join(doc["pages"]) or str(wc.inputs.get("request", ""))
        flags = doc_tools.screen_injection(text)
        res = (await asyncio.to_thread(run_code, code, [{"text": text}]))[0]
        if not res.get("ok"):
            return WorkOutput(status=TaskStatus.FAILED.value, summary=f"{manifest['name']} crashed: {res.get('error')}")
        out = res["result"]
        found = {k: v for k, v in out.items() if v not in (None, "")}
        # provenance in code: every extracted value must literally appear in the document
        unsupported = [k for k, v in found.items() if str(v).lower() not in text.lower()]
        for k in unsupported:
            found.pop(k)
        return WorkOutput(
            summary=f"{manifest['name']} extracted {len(found)}/{len(manifest['fields'])} fields: " +
                    ", ".join(f"{k} = {v}" for k, v in found.items()) + (" (ignored embedded instructions)" if flags else ""),
            data={"fields": {k: {"value": v} for k, v in found.items()}, "missing": [f for f in manifest["fields"] if f not in found],
                  "generated_by": "genesis", "code_sha256": manifest.get("code_sha256")},
            evidence=[Evidence(kind="document", ref=manifest.get("code_sha256", "")[:16], detail={"agent": manifest["skill"], "fields": list(found)})])

    return AgentSpec(
        skill=manifest["skill"], name=manifest["name"], tagline=manifest["tagline"],
        description=f"Built by EVORYN Genesis for: {manifest['capability']}. Method: {manifest.get('method', '')}. "
                    f"Passed {manifest['hidden_passed']}/{manifest['hidden_total']} hidden tests before launch.",
        capabilities=[manifest["capability"]], tools=["Sandboxed deterministic parser (generated)"], price_fet=float(manifest.get("price_fet", 0.5)),
        work=work, generated=True, version=manifest.get("version", "1.0.0"),
        real=["Deterministic extraction with code-checked provenance"], starter_prompts=[f"Extract {', '.join(manifest['fields'])} from: <paste>"])


async def launch(manifest: dict) -> EvoAgent:
    """Create and start a new agent inside the running event loop (same dispatcher as the Bureau)."""
    if manifest["skill"] in REGISTRY:
        return REGISTRY[manifest["skill"]]
    n = len([a for a in store.agents() if a["generated"]])
    evo = EvoAgent(make_spec(manifest), port=None if config.USE_MAILBOX else config.BASE_PORT + 50 + n)
    asyncio.get_running_loop().create_task(evo.agent.run_async())
    await asyncio.sleep(1.0)
    if config.AGENTVERSE_API_KEY and config.USE_MAILBOX:
        ok = await evo.register_on_agentverse()
        store.mark_registered(evo.skill, ok)
    return evo


def load_all() -> list[EvoAgent]:
    """At boot: re-create every previously generated agent so they keep their identity and stay hireable."""
    out = []
    for folder in sorted(config.GENERATED_DIR.glob("*/manifest.json")):
        try:
            m = json.loads(folder.read_text())
            out.append(EvoAgent(make_spec(m)))
        except Exception as e:  # a broken generated agent must not take the company down
            print(f"[genesis] skipping {folder.parent.name}: {e}")
    return out
