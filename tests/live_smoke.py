"""Check every real integration with your keys before the demo:  python tests/live_smoke.py

Read only by default. Pass --send to also send one real email/SMS to EVORYN_USER_EMAIL / EVORYN_USER_PHONE.
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evoryn import config, llm  # noqa: E402
from evoryn.tools import chain, web_tools  # noqa: E402


async def step(name, coro):
    try:
        r = await coro
        print(f"  ✅ {name}: {str(r)[:160]}")
    except Exception as e:
        print(f"  ❌ {name}: {type(e).__name__}: {str(e)[:200]}")


async def main():
    print("Capabilities:", config.capabilities())
    await step("LLM json", llm.json_call("Return {\"ok\": true}", "ping"))
    await step("Web search", llm.web_search("Current Fetch.ai FET token price"))
    await step("OpenStreetMap", web_tools.nearby("mechanic", "San Jose State University"))
    await step("Breach API", web_tools.email_breaches("test@example.com"))
    await step("Pwned passwords", web_tools.password_pwned_count("password123"))
    from run import build  # noqa: F401  (just to get the treasury address deterministically)
    from evoryn.base import REGISTRY
    from evoryn.agents.infra import TREASURER
    from evoryn.base import EvoAgent

    tr = REGISTRY.get("treasurer") or EvoAgent(TREASURER)
    addr = str(tr.wallet.address())
    await step(f"Treasury balance ({addr})", chain.balance_fet(addr))
    if config.capabilities()["email_read"]:
        from evoryn.tools import email_tools

        await step("IMAP inbox search", email_tools.search_inbox("confirmation", 1))
    if "--send" in sys.argv:
        if config.capabilities()["email_send"] and config.USER_EMAIL:
            from evoryn.tools import email_tools

            r = await email_tools.send_email(config.USER_EMAIL, "EVORYN smoke test", "If you see this, Courier works.")
            print("  ✅ email sent", r["message_id"])
            await asyncio.sleep(5)
            await step("Sent folder readback", email_tools.find_sent(r["message_id"]))
        if config.capabilities()["sms"] and config.USER_PHONE:
            from evoryn.tools import twilio_tools

            await step("SMS", twilio_tools.send_sms(config.USER_PHONE, "EVORYN smoke test: Courier SMS works."))


asyncio.run(main())
