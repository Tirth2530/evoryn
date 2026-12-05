"""Fetching a cited page the way the Verifier needs it: the real page text, or an honest 'blocked'."""
from __future__ import annotations

import re

import httpx

from . import config
from .contracts import EvidenceCheck as C

_BLOCK = re.compile(r"just a moment|attention required|access denied|verify you are human|requiring captcha|"
                    r"target url returned error|enable javascript and cookies|cf-browser-verification", re.I)


def blocked_text(head: str) -> bool:
    return bool(_BLOCK.search(head or ""))


BROWSER = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}


def _html_text(body: str) -> str:
    import html as _html

    raw = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", body[:600_000])
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section|article)>", ". ", raw)  # keep sentence boundaries
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", raw)).replace("\xa0", " "))


async def read(url: str) -> tuple[str, str, str]:
    """(state, note, page text). Reachability alone never proves a claim; callers check the text.
    Many sites refuse scripts outright (HTTP 403). Then the page is read through a public reader service
    (EVORYN_READER, default r.jina.ai) so the Verifier still checks the real page text; set EVORYN_READER=off to disable."""
    status, err = None, ""
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True, headers=BROWSER) as c:
            r = await c.get(url)
        status = r.status_code
        if status < 400 and not blocked_text(r.text[:3000]):
            return C.CONFIRMED.value, f"fetched (HTTP {status})", _html_text(r.text)
        if status < 400:
            status = 403  # a bot check page served with 200 is still a refusal
        if status in {404, 410}:
            return C.FAILED.value, f"HTTP {status}", ""
    except Exception as e:
        err = type(e).__name__
    reader = config.env("EVORYN_READER", "https://r.jina.ai/").strip()
    if reader and reader.lower() != "off":
        try:
            async with httpx.AsyncClient(timeout=25, follow_redirects=True) as c:
                r = await c.get(reader + url, headers={"Accept": "text/plain", "X-Return-Format": "text"})
            if r.status_code < 400 and len(r.text) > 200 and not blocked_text(r.text[:1500]):
                return C.CONFIRMED.value, f"fetched via reader (site returned {status or err})", re.sub(r"\s+", " ", r.text[:600_000])
        except Exception:
            pass
    if status in {401, 403, 429}:
        return C.UNCONFIRMED.value, f"exists but blocked automated fetch (HTTP {status})", ""
    if status:
        return C.FAILED.value, f"HTTP {status}", ""
    return C.UNCONFIRMED.value, f"could not fetch ({err})", ""


