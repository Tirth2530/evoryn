"""Start the whole EVORYN company: core + 15 specialists + 5 infrastructure agents + every Genesis-built
agent, plus the Mission Control dashboard at http://localhost:8787.

    python run.py
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

from uagents import Bureau, Context

from evoryn import config, store
from evoryn.agents.core import EvorynCore
from evoryn.agents.infra import INFRA
from evoryn.agents.specialists import SPECIALISTS
from evoryn.base import REGISTRY, EvoAgent
from evoryn.genesis.host import load_all
from evoryn.tools import chain

logging.basicConfig(level=os.getenv("EVORYN_LOG", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for noisy in ("httpx", "urllib3", "aiohttp.access", "uvicorn.access"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


def build() -> list[EvoAgent]:
    core = EvorynCore()
    agents: list[EvoAgent] = [core]
    agents += [EvoAgent(s) for s in INFRA]
    agents += [EvoAgent(s) for s in SPECIALISTS]
    agents += load_all()

    wd = REGISTRY["watchdog"]

    @wd.agent.on_interval(period=90.0)
    async def health(ctx: Context):
        for a in store.agents():
            if a["skill"] == "watchdog":
                continue
            ok = await wd.ping(ctx, a["address"], timeout=10)
            store.set_agent_status(a["skill"], "online" if ok else "unreachable")

    tr = REGISTRY["treasurer"]

    @tr.agent.on_event("startup")
    async def fund(ctx: Context):
        addr = str(tr.wallet.address())
        bal = await chain.balance_fet(addr)
        store.kv_set("treasury", {"address": addr, "balance_fet": bal, "network": config.NETWORK})
        ctx.logger.info(f"Treasury wallet {addr} balance {bal} FET ({config.NETWORK})")
        if 0 <= bal < 1 and config.NETWORK == "testnet":
            ok = await chain.faucet(addr)
            bal = await chain.balance_fet(addr)
            store.kv_set("treasury", {"address": addr, "balance_fet": bal, "network": config.NETWORK})
            ctx.logger.info(f"Faucet request {'sent' if ok else 'failed'}; balance now {bal}")

    return agents


async def main():
    agents = build()
    print("\n  EVORYN agents")
    for a in agents:
        print(f"   {a.spec.name:<28} {a.address}")
    print(f"\n  Capabilities: {config.capabilities()}")
    print(f"  Mission Control: http://localhost:{config.DASHBOARD_PORT}\n")

    bureau = Bureau(agents=[a.agent for a in agents], port=config.BASE_PORT)
    tasks = []
    if "--no-dashboard" not in sys.argv:
        import uvicorn

        from evoryn.dashboard.app import app

        server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=config.DASHBOARD_PORT, log_level="warning"))
        tasks.append(asyncio.create_task(server.serve()))
    await bureau.run_async()
    for t in tasks:
        t.cancel()


if __name__ == "__main__":
    asyncio.run(main())
