"""Reasoning engine gateway. OpenAI by default, ASI:One (OpenAI compatible) when LLM_PROVIDER=asi1.

The LLM is never the state store, the payment authority or the verifier. It proposes; code decides.
"""
from __future__ import annotations

import json
import re
from typing import Any

from . import config


class LLMUnavailable(RuntimeError):
    pass


_client = None
_openai = None


def _clients():
    global _client, _openai
    if _client is not None:
        return _client, _openai
    try:
        from openai import AsyncOpenAI
    except ImportError as e:  # pragma: no cover
        raise LLMUnavailable("openai package missing") from e
    if config.OPENAI_API_KEY:
        _openai = AsyncOpenAI(api_key=config.OPENAI_API_KEY)
    if config.LLM_PROVIDER == "asi1" and config.ASI1_API_KEY:
        _client = AsyncOpenAI(api_key=config.ASI1_API_KEY, base_url="https://api.asi1.ai/v1")
    else:
        _client = _openai
    if _client is None:
        raise LLMUnavailable("No LLM key configured (OPENAI_API_KEY or ASI1_API_KEY)")
    return _client, _openai


def _model() -> str:
    return config.ASI1_MODEL if config.LLM_PROVIDER == "asi1" and config.ASI1_API_KEY else config.OPENAI_MODEL


def _extract_json(text: str) -> Any:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=0)
    return json.loads(text[start:])


async def _create(client, kwargs: dict) -> Any:
    """Newer reasoning models reject `temperature` and want `max_completion_tokens` instead of `max_tokens`.
    Try the request as written, then drop/rename whatever the API says it doesn't support."""
    kw = dict(kwargs)
    learned = _ADJUST.setdefault(kw.get("model", ""), set())
    if not learned and re.match(r"^(gpt-[5-9]|o\d)", str(kw.get("model", ""))):
        learned |= {"max_tokens", "temperature"}  # reasoning models: known up front, no wasted 400s
    for fix in learned:  # apply what this model already told us, so we don't pay for the same 400 every call
        _apply(kw, fix)
    for _ in range(3):
        try:
            return await client.chat.completions.create(**kw)
        except Exception as e:
            msg = str(e).lower()
            fix = ("max_tokens" if "max_tokens" in msg and "max_tokens" in kw else
                   "temperature" if "temperature" in msg and "temperature" in kw else
                   "response_format" if "response_format" in msg and "response_format" in kw else None)
            if not fix:
                raise
            learned.add(fix)
            _apply(kw, fix)
    return await client.chat.completions.create(**kw)


_ADJUST: dict[str, set] = {}


def _apply(kw: dict, fix: str) -> None:
    if fix == "max_tokens" and "max_tokens" in kw:
        kw["max_completion_tokens"] = kw.pop("max_tokens")
    elif fix in kw:
        kw.pop(fix)


async def _json_call_raw(system: str, user: str, temperature: float = 0.2, max_tokens: int = 2500) -> Any:
    client, _ = _clients()
    kwargs: dict[str, Any] = dict(
        model=_model(),
        messages=[{"role": "system", "content": system + "\nRespond with valid JSON only."},
                  {"role": "user", "content": user}],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if config.LLM_PROVIDER != "asi1":
        kwargs["response_format"] = {"type": "json_object"}
    resp = await _create(client, kwargs)
    return _extract_json(resp.choices[0].message.content or "{}")


async def _text_call_raw(system: str, user: str, temperature: float = 0.4, max_tokens: int = 1200) -> str:
    client, _ = _clients()
    resp = await _create(client, dict(
        model=_model(),
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=temperature,
        max_tokens=max_tokens,
    ))
    return (resp.choices[0].message.content or "").strip()


async def _web_search_raw(query: str, instructions: str = "") -> dict:
    """Live web search through the OpenAI Responses API. Returns answer text and real citations."""
    _, oa = _clients()
    if oa is None:
        raise LLMUnavailable("web search needs OPENAI_API_KEY")
    last_err: Exception | None = None
    for tool in ("web_search", "web_search_preview"):
        try:
            resp = await oa.responses.create(
                model=config.OPENAI_SEARCH_MODEL,
                tools=[{"type": tool}],
                input=(instructions + "\n\n" if instructions else "") + query,
            )
            break
        except Exception as e:  # older accounts only have the preview tool name
            last_err = e
            resp = None
    if resp is None:
        raise LLMUnavailable(f"web search failed: {last_err}")
    answer = getattr(resp, "output_text", "") or ""
    citations: list[dict] = []
    seen = set()
    for item in getattr(resp, "output", []) or []:
        for c in getattr(item, "content", []) or []:
            for a in getattr(c, "annotations", []) or []:
                url = getattr(a, "url", None)
                if url and url not in seen:
                    seen.add(url)
                    citations.append({"url": url, "title": getattr(a, "title", "") or url})
    return {"answer": answer, "citations": citations}


async def transcribe(audio: bytes, filename: str = "call.wav") -> str:
    _, oa = _clients()
    if oa is None:
        raise LLMUnavailable("transcription needs OPENAI_API_KEY")
    resp = await oa.audio.transcriptions.create(model="whisper-1", file=(filename, audio))
    return resp.text


def available() -> bool:
    try:
        _clients()
        return True
    except LLMUnavailable:
        return False


# ----------------------------------------------------------------------------- public, shape guaranteed
# Everything outside this module calls these. They never hand back a shape the caller didn't ask for: a model that
# answers with prose instead of JSON gets one retry, then the call fails cleanly (callers turn that into a friendly
# message); search results always have a string answer and a list of {url, title} with real http(s) URLs.


async def json_call(system: str, user: str, temperature: float = 0.2, max_tokens: int = 2500) -> Any:
    last: Exception | None = None
    for _ in range(2):
        try:
            r = await _json_call_raw(system, user, temperature=temperature, max_tokens=max_tokens)
        except LLMUnavailable:
            raise
        except (ValueError, TypeError) as e:  # not JSON (json.JSONDecodeError is a ValueError)
            last = e
            continue
        return r if isinstance(r, (dict, list)) else {}
    raise LLMUnavailable(f"model did not return JSON ({type(last).__name__})")


async def text_call(system: str, user: str, temperature: float = 0.4, max_tokens: int = 1200) -> str:
    r = await _text_call_raw(system, user, temperature=temperature, max_tokens=max_tokens)
    return r.strip() if isinstance(r, str) else ""


def clean_search(r: Any) -> dict:
    r = r if isinstance(r, dict) else {}
    answer = r.get("answer") if isinstance(r.get("answer"), str) else ""
    cites, seen = [], set()
    for c in r.get("citations") if isinstance(r.get("citations"), list) else []:
        if not isinstance(c, dict):
            continue
        url = c.get("url") if isinstance(c.get("url"), str) else ""
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        title = c.get("title") if isinstance(c.get("title"), str) and c.get("title") else url
        cites.append({"url": url, "title": title[:200]})
    # Some responses carry the links only inline in the text, with no annotations. Those are still the model's sources;
    # the Verifier fetches each one, so a made up link fails there rather than being trusted.
    for title, url in re.findall(r"\[([^\]]{1,200})\]\((https?://[^\s)]+)\)", answer):
        if url not in seen:
            seen.add(url)
            cites.append({"url": url, "title": title})
    return {"answer": answer.strip(), "citations": cites}


SOURCE_HINT = ("Cite pages anyone can open without a login, CAPTCHA or bot check: official government and court pages "
               "(.gov, selfhelp.courts.ca.gov), public code sites (california.public.law, codes.findlaw.com), Wikipedia, "
               "manufacturer and publisher pages. Avoid sites that block automated readers (justia, nolo, apartments.com, "
               "zillow, yelp, reddit, rentcafe). Put each source's link right after the sentence it supports.")


async def _readable(citations: list[dict]) -> list[dict]:
    import asyncio

    from . import fetch

    async def ok(c):
        try:
            st, _, _ = await fetch.read(c["url"])
            return st == "confirmed"
        except Exception:
            return False
    flags = await asyncio.gather(*(ok(c) for c in citations[:6]))
    return [c for c, f in zip(citations, flags) if f]


async def web_search(query: str, instructions: str = "") -> dict:
    """Live search whose sources the Verifier can actually read. If none of the cited pages can be opened (bot walls),
    search once more excluding those sites, and keep whichever answer has more readable sources."""
    from urllib.parse import urlparse

    first = clean_search(await _web_search_raw(query, (instructions + "\n" if instructions else "") + SOURCE_HINT))
    if config.flag("EVORYN_TEST_MODE", False) or not first["citations"] or not config.flag("EVORYN_SEARCH_RECHECK", True):
        return first
    good = await _readable(first["citations"])
    if good:
        return first
    bad = sorted({urlparse(c["url"]).netloc.removeprefix("www.") for c in first["citations"]})
    try:
        second = clean_search(await _web_search_raw(query, (instructions + "\n" if instructions else "") + SOURCE_HINT
                                                    + f" Do NOT cite these sites, they refuse automated readers: {', '.join(bad)}."))
    except Exception:
        return first
    return second if second["citations"] and await _readable(second["citations"]) else first
