"""Start the whole EVORYN company: core + 15 specialists + 5 infrastructure agents + every Genesis-built
agent, plus the Mission Control dashboard at http://localhost:8787.

    python run.py
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

from uagents import Bureau

from evoryn import config, store
from evoryn.agents.core import EvorynCore
from evoryn.agents.infra import INFRA, make_agent
from evoryn.agents.specialists import INTEGRATIONS, SPECIALISTS, available_specialists
from evoryn.base import REGISTRY, EvoAgent
from evoryn.genesis.host import load_all
from evoryn.tools import chain

logging.basicConfig(level=os.getenv("EVORYN_LOG", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for noisy in ("httpx", "urllib3", "aiohttp.access", "uvicorn.access"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


def build() -> list[EvoAgent]:
    # 22 mailbox agents polling Agentverse every second from one machine is what produces the occasional
    # "503 upstream connect error" lines. Every 3 s is still quick for chat and much kinder to the server.
    import uagents.mailbox as _mb

    _mb.MAILBOX_POLL_INTERVAL_SECONDS = float(config.env("EVORYN_MAILBOX_POLL_S", "3"))
    core = EvorynCore()
    agents: list[EvoAgent] = [core]
    agents += [make_agent(s) for s in INFRA]
    agents += [EvoAgent(s) for s in available_specialists()]
    agents += load_all()

    return agents


async def _health_loop():
    """Watchdog: ping every agent over the work protocol; status shows in the registry and Mission Control."""
    wd = REGISTRY["watchdog"]
    ctx = wd.agent._build_context()
    while True:
        await asyncio.sleep(90)
        for a in store.agents():
            if a["skill"] != "watchdog":
                ok = await wd.ping(ctx, a["address"], timeout=10)
                store.set_agent_status(a["skill"], "online" if ok else "unreachable")


async def _treasury_check():
    tr = REGISTRY["treasurer"]
    addr = str(tr.wallet.address())
    bal = await chain.balance_fet(addr)
    store.kv_set("treasury", {"address": addr, "balance_fet": bal, "network": config.NETWORK})
    logging.getLogger("evoryn").info(f"Treasury wallet {addr} balance {bal} FET ({config.NETWORK})")
    if 0 <= bal < 1 and config.NETWORK == "testnet":
        await chain.faucet(addr)
        store.kv_set("treasury", {"address": addr, "balance_fet": await chain.balance_fet(addr), "network": config.NETWORK})


async def _payment_sweep():
    from evoryn import treasury

    while True:
        try:
            r = await treasury.sweep()
            if any(r.values()):
                logging.getLogger("evoryn").info(f"payment sweep {r}")
        except Exception as e:
            logging.getLogger("evoryn").error(f"payment sweep failed: {e}")
        await asyncio.sleep(float(config.env("EVORYN_SWEEP_S", "120")))


async def _fund_agents(agents):
    """Testnet only: give every agent wallet a little test FET so its Almanac contract registration succeeds.
    Staggered, because the faucet rate limits. Mailbox delivery works without this (Almanac API registration)."""
    if config.NETWORK != "testnet":
        return
    log = logging.getLogger("evoryn")
    for a in agents:
        addr = str(a.wallet.address())
        try:
            if 0 <= await chain.balance_fet(addr) < 0.5:
                ok = await chain.faucet(addr)
                log.info(f"faucet {'ok' if ok else 'failed'} for {a.spec.name}")
        except Exception as e:
            log.info(f"faucet skipped for {a.spec.name}: {e}")
        await asyncio.sleep(4)


async def _agentverse_refresh(agents):
    """Keeps the Agentverse listing honest. The listing's Active flag can stay 'inactive' for agents that the Almanac
    already shows as live and reachable. After startup settles, read the public listing, and for any agent it still
    shows inactive, re-announce it to the Almanac and re-publish it to Agentverse. Repeat every 45 s until all are
    active, then check every 15 minutes. Also removes agents this deployment doesn't run, so nothing dead is listed."""
    if not (config.AGENTVERSE_API_KEY and config.USE_MAILBOX and config.flag("EVORYN_PUBLISH", False)):
        return
    log = logging.getLogger("evoryn")
    from uagents.mailbox import unregister_in_agentverse
    from uagents_core.config import AgentverseConfig
    from uagents_core.identity import Identity
    from uagents_core.registration import AgentverseDisconnectRequest

    running = {a.skill for a in agents}
    for s in SPECIALISTS:
        if s.skill not in running:
            addr = Identity.from_seed(f"{config.SEED_PREFIX}:{s.skill}", 0).address
            try:
                r = await unregister_in_agentverse(AgentverseDisconnectRequest(user_token=config.AGENTVERSE_API_KEY), addr, AgentverseConfig())
                log.info(f"removed {s.name} from Agentverse (needs {' or '.join(INTEGRATIONS.get(s.skill, ()))}): {'ok' if r.success else r.detail}")
            except Exception as e:
                log.info(f"could not remove {s.name} from Agentverse: {e}")
    # Most important last (EVORYN is the one ASI:One talks to), so it is published freshest.
    prio = [x.strip() for x in config.env("EVORYN_AV_PRIORITY", "booker,scholar,verifier,treasurer,evoryn").split(",") if x.strip()]
    rank = {k: i for i, k in enumerate(prio)}
    ordered = sorted(agents, key=lambda a: rank.get(a.skill, -1))
    total = len(ordered)

    async def push(batch):
        # Tell the Almanac again that the agent is live, then re-publish it to Agentverse so the listing re-reads it.
        for a in batch:
            try:
                await a.agent._update_agent_status(True)
            except Exception:
                pass
            try:
                await a.register_on_agentverse()
            except Exception:
                pass
            await asyncio.sleep(1.5)

    await asyncio.sleep(75)
    rounds = 0
    published_once = False
    while True:
        status = await _listing_status([a.address for a in ordered])
        if status is None:
            # Can't read the listing (Agentverse puts a bot check in front of it). Re-publish once after startup, which
            # is what turns the dashboard Active, and then leave it alone: blind repeats flip the dashboard back to
            # Inactive even though the Almanac keeps every agent live.
            if not published_once:
                await push(ordered)
                published_once = True
                log.info(f"Agentverse status refreshed for {total} agents")
            await asyncio.sleep(900)
            continue
        stale = [a for a in ordered if status.get(a.address) != "active"]
        if not stale:
            if rounds:
                log.info(f"Agentverse shows all {total}/{total} agents active")
            rounds = 0
            await asyncio.sleep(900)
            continue
        rounds += 1
        log.info(f"Agentverse shows {total - len(stale)}/{total} active; re-publishing {', '.join(a.spec.name for a in stale)}")
        await push(stale)
        # Check again soon while things are still converging, then back off to the normal 15 minute rhythm.
        await asyncio.sleep(45 if rounds <= 6 else 900)


async def _listing_status(addresses: list[str]) -> dict[str, str] | None:
    """Reads the public Agentverse listing (the same data the My Agents page shows). Returns address -> status."""
    import httpx  # httpx ships its own CA bundle; aiohttp on a fresh macOS Python can't verify TLS

    want = set(addresses)
    try:
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": "Mozilla/5.0 (EVORYN status check)", "Accept": "application/json"}) as c:
            r = await c.post("https://agentverse.ai/v1/search/agents", json={"search_text": "EVORYN", "limit": 100})
        if r.status_code != 200:
            logging.getLogger("evoryn").info(f"Agentverse listing not readable (HTTP {r.status_code}); re-publishing everyone instead")
            return None
        return {x["address"]: x.get("status", "") for x in r.json().get("agents", []) if x.get("address") in want}
    except Exception as e:
        logging.getLogger("evoryn").info(f"Agentverse listing not readable ({type(e).__name__}: {str(e)[:120]}); re-publishing everyone instead")
        return None


def background_tasks(agents) -> list[asyncio.Task]:
    """Schedulers run as plain asyncio tasks so they don't depend on uAgents startup hooks (which wait on network)."""
    core = agents[0]
    return [asyncio.create_task(core.background()), asyncio.create_task(_health_loop()), asyncio.create_task(_treasury_check()),
            asyncio.create_task(_payment_sweep()), asyncio.create_task(_fund_agents(agents)),
            asyncio.create_task(_agentverse_refresh(agents))]


def _exit_cleanly_on_ctrl_c():
    """Ctrl+C: let the agents tell Agentverse they're going offline, then exit for sure. uagents' own shutdown can
    hang on Python 3.15 (a recursive task cancel), which used to swallow every later Ctrl+C."""
    import signal
    import threading

    prev = signal.getsignal(signal.SIGINT)
    stopping = {"on": False}

    def on_int(sig, frame):
        if stopping["on"]:
            os._exit(0)  # second Ctrl+C: leave now
        stopping["on"] = True
        print("\n  Stopping EVORYN: telling Agentverse the agents are going offline (Ctrl+C again to quit now)...", flush=True)
        t = threading.Timer(float(config.env("EVORYN_SHUTDOWN_S", "8")), lambda: os._exit(0))
        t.daemon = True
        t.start()
        if callable(prev):
            prev(sig, frame)
        else:
            raise KeyboardInterrupt

    signal.signal(signal.SIGINT, on_int)


async def main():
    _exit_cleanly_on_ctrl_c()
    probs = config.production_problems()
    blocking = config.blocking_problems()
    if blocking and config.flag("EVORYN_PUBLISH", False):
        print("Refusing to publish:\n  - " + "\n  - ".join(blocking))
        sys.exit(2)
    for p in probs:
        logging.getLogger("evoryn").warning(f"not production safe: {p}")
    agents = build()
    store.forget_agents_except({a.skill for a in agents})
    print("\n  EVORYN agents")
    for a in agents:
        print(f"   {a.spec.name:<28} {a.address}")
    print(f"\n  Connected: {', '.join(k for k, v in config.capabilities().items() if v)}")
    from evoryn.dashboard.app import bind_host, token

    print(f"  Mission Control: http://{bind_host()}:{config.DASHBOARD_PORT}/?token={token()}\n")

    # uagents gives Almanac API calls a 1 second timeout. One batch registration for 22 agents never finishes in 1 s,
    # so Agentverse never sees a fresh registration and shows the agents as inactive. Give it real time.
    import uagents.registration as _reg

    _reg.ALMANAC_API_TIMEOUT_SECONDS = float(config.env("EVORYN_ALMANAC_TIMEOUT_S", "45"))
    bureau = Bureau(agents=[a.agent for a in agents], port=config.BASE_PORT)
    tasks = background_tasks(agents)
    if "--no-dashboard" not in sys.argv:
        import uvicorn

        from evoryn.dashboard.app import app

        server = uvicorn.Server(uvicorn.Config(app, host=bind_host(), port=config.DASHBOARD_PORT, log_level="warning"))
        tasks.append(asyncio.create_task(server.serve()))
    await bureau.run_async()
    for t in tasks:
        t.cancel()


if __name__ == "__main__":
    asyncio.run(main())
