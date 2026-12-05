"""Real Twilio SMS and outbound voice calls, no public webhook needed.

Calls use inline TwiML: EVORYN introduces itself as an AI agent calling on the user's behalf, asks its
question, records the answer, and hangs up. The recording is downloaded and transcribed with Whisper.
"""
from __future__ import annotations

import asyncio
import html
import time

import httpx

from .. import config

API = "https://api.twilio.com/2010-04-01"


class TwilioNotConfigured(RuntimeError):
    pass


def _auth():
    if not (config.TWILIO_ACCOUNT_SID and config.TWILIO_AUTH_TOKEN and config.TWILIO_FROM_NUMBER):
        raise TwilioNotConfigured("TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_NUMBER not set")
    return (config.TWILIO_ACCOUNT_SID, config.TWILIO_AUTH_TOKEN)


def _url(path: str) -> str:
    return f"{API}/Accounts/{config.TWILIO_ACCOUNT_SID}/{path}"


async def send_sms(to: str, body: str) -> dict:
    auth = _auth()
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(_url("Messages.json"), auth=auth, data={"To": to, "From": config.TWILIO_FROM_NUMBER, "Body": body[:1500]})
        r.raise_for_status()
        j = r.json()
    return {"sid": j["sid"], "status": j.get("status"), "to": to}


async def get_message(sid: str) -> dict:
    auth = _auth()
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(_url(f"Messages/{sid}.json"), auth=auth)
        r.raise_for_status()
        return r.json()


def _twiml(intro: str, questions: list[str], answer_seconds: int) -> str:
    parts = [f'<Say voice="Polly.Joanna">{html.escape(intro)}</Say>', '<Pause length="1"/>']
    for q in questions:
        parts.append(f'<Say voice="Polly.Joanna">{html.escape(q)}</Say>')
        parts.append(f'<Record maxLength="{answer_seconds}" timeout="4" playBeep="true" trim="trim-silence"/>')
    parts.append('<Say voice="Polly.Joanna">Thank you. Goodbye.</Say><Hangup/>')
    return "<Response>" + "".join(parts) + "</Response>"


async def get_call(sid: str) -> dict:
    auth = _auth()
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(_url(f"Calls/{sid}.json"), auth=auth)
        r.raise_for_status()
        return r.json()


async def place_call(to: str, intro: str, questions: list[str], answer_seconds: int = 20,
                     max_wait: int = 240) -> dict:
    """Dial, ask, record. Returns call sid, final status, recording sids and audio bytes."""
    auth = _auth()
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(_url("Calls.json"), auth=auth, data={
            "To": to, "From": config.TWILIO_FROM_NUMBER, "Twiml": _twiml(intro, questions, answer_seconds)})
        r.raise_for_status()
        sid = r.json()["sid"]
        status = "queued"
        t0 = time.time()
        while time.time() - t0 < max_wait:
            await asyncio.sleep(4)
            status = (await c.get(_url(f"Calls/{sid}.json"), auth=auth)).json().get("status", status)
            if status in {"completed", "busy", "failed", "no-answer", "canceled"}:
                break
        recordings: list[dict] = []
        if status == "completed":
            for _ in range(10):  # recordings show up a few seconds after hangup
                rr = (await c.get(_url(f"Calls/{sid}/Recordings.json"), auth=auth)).json().get("recordings", [])
                if len(rr) >= 1:
                    break
                await asyncio.sleep(3)
            for rec in sorted(rr, key=lambda x: x.get("date_created", "")):
                media = await c.get(_url(f"Recordings/{rec['sid']}.wav"), auth=auth, follow_redirects=True)
                recordings.append({"sid": rec["sid"], "duration": rec.get("duration"), "audio": media.content if media.status_code == 200 else b""})
    return {"sid": sid, "status": status, "to": to, "recordings": recordings}
