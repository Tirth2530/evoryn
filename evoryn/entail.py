"""Claim support: does a retrieved passage actually STATE the claim?

Numeric co-occurrence is only retrieval. A claim is supported only by ONE sentence of the source that:
  - contains every figure of the claim with a compatible unit ($ vs days vs %), as whole numbers;
  - mentions the claim's subject (at least half of its content words, matched by stem);
  - carries no negation the claim lacks, no opposite comparison, and no conflicting year.
When a language model is configured (EVORYN_ENTAILMENT=model, the default when a key is present) the passage that
passed those rules must ALSO be judged 'entailed' by it. Anything uncertain is `unconfirmed`, never `confirmed`.
"""
from __future__ import annotations

import math
import re

from . import config, llm

GENERIC = set("""a an the and or of in on at for to is are was were be been by with from per than that this it its as into about
around approximately roughly usually typically typical generally often cost costs costing price prices priced pricing average averages
averaging averaged range ranges ranging between run runs running charge charges charged quoted quote estimate estimates estimated
most much many some can may might will would should could must under over up down more less higher lower above below greater fewer
rose fell increase increased decrease decreased exceeds exceed cheaper pricier also just only even still per each all any very
there their they them these those which who what when where while within without other""".split())
NEG = re.compile(r"\b(not|no|never|none|neither|nor|without|isn't|aren't|wasn't|weren't|doesn't|don't|didn't|cannot|can't|won't|no longer)\b")
UP = {"more", "higher", "above", "greater", "increase", "increased", "rose", "exceeds", "exceed", "over", "pricier"}
DOWN = {"less", "lower", "below", "fewer", "decrease", "decreased", "fell", "cheaper", "under"}
# Deadline and limit phrasing in laws and terms isn't a negation or a comparison ("no later than 21 days").
IDIOM = re.compile(r"\b(no|not) (later|earlier|sooner|more|less|fewer) than\b|\bnot to exceed\b|\bno less than\b|\bat least\b|\bat most\b")


def _deidiom(s: str) -> str:
    return IDIOM.sub(" within ", s.lower())
UNIT = {"$": "usd", "usd": "usd", "dollar": "usd", "dollars": "usd", "%": "pct", "percent": "pct", "day": "day", "days": "day",
        "week": "week", "weeks": "week", "month": "month", "months": "month", "year": "year", "years": "year", "mile": "mile",
        "miles": "mile", "hour": "hour", "hours": "hour", "minute": "minute", "minutes": "minute", "kwh": "kwh", "gb": "gb"}
FIG = re.compile(r"(\$|usd\s?)?(\d[\d,]*(?:\.\d+)?)\s*(%|percent|dollars?|usd|days?|weeks?|months?|years?|miles?|hours?|minutes?|kwh|gb)?(?![\w])",
                 re.I)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?;])\s+(?=[A-Z0-9$(\"'])|\n+", text or "") if s.strip()]


def figures(sent: str) -> tuple[list[dict], list[str]]:
    """[(value, unit)], [years]. Unitless members of a range inherit the unit of their partner ('350 to 650 dollars')."""
    out, years = [], []
    for m in FIG.finditer(sent):
        pre, num, post = m.group(1), m.group(2).replace(",", ""), m.group(3)
        if num.endswith("."):
            num = num[:-1]
        unit = UNIT.get((pre or "").strip().lower()) or UNIT.get((post or "").lower())
        if not unit and re.fullmatch(r"(19|20)\d\d", num):
            years.append(num)
            continue
        if not unit and len(num.replace(".", "")) < 2:
            continue
        out.append({"v": float(num), "unit": unit, "end": m.end(), "start": m.start()})
    for a, b in zip(out, out[1:]):
        gap = sent[a["end"]:b["start"]].strip().lower()
        if gap in {"to", "-", "–", "—", "and", "or", "through"}:
            a["unit"] = a["unit"] or b["unit"]
            b["unit"] = b["unit"] or a["unit"]
    return [{"v": f["v"], "unit": f["unit"]} for f in out], years


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z][a-z'-]+", s.lower())


def subject(sent: str) -> list[str]:
    return list(dict.fromkeys(w for w in _words(sent) if w not in GENERIC and w not in UNIT and len(w) > 2))


def direction(words: list[str]) -> set[str]:
    w = set(words)
    return ({"up"} if w & UP else set()) | ({"down"} if w & DOWN else set())


def make_claim(sentence: str) -> dict:
    figs, years = figures(sentence)
    return {"text": sentence.strip(), "figures": figs, "years": years, "subject": subject(sentence),
            "negated": bool(NEG.search(sentence.lower())), "direction": sorted(direction(_words(sentence)))}


def _stem(w: str) -> str:
    return w[:5]


def rule_check(passage: str, claim: dict, strict: bool = True) -> tuple[bool, str]:
    low = passage.lower()
    pf, py = figures(passage)
    for f in claim.get("figures") or []:
        if not any(abs(g["v"] - f["v"]) < 1e-9 and (f["unit"] is None or g["unit"] == f["unit"]) for g in pf):
            return False, f"figure {f['v']:g}{' ' + f['unit'] if f['unit'] else ''} not stated with that unit"
    for y in claim.get("years") or []:
        if y not in py:
            return False, f"year {y} not stated" + (f" (passage says {', '.join(py)})" if py else "")
    if py and claim.get("years") and not set(py) & set(claim["years"]):
        return False, "passage is about a different year"
    subj = claim.get("subject") or []
    if not subj:
        return False, "claim has no identifiable subject"
    pstems = {_stem(w) for w in _words(passage)}
    hit = [w for w in subj if _stem(w) in pstems]
    need = max(1, math.ceil(len(subj) / 2))
    if len(hit) < need:
        return False, f"passage is about something else (subject {subj[:4]} matched {hit})"
    if not claim.get("figures") and len(hit) < 2:
        return False, "too little overlap to support a claim without figures"
    if not strict:  # an entailment model makes the final call; these crude checks would only block good passages
        return True, "passage states the claim's figures and subject"
    low = _deidiom(low)
    if NEG.search(low) and not NEG.search(_deidiom(claim.get("text", ""))):
        return False, "passage negates the statement"
    pd, cd = direction(_words(low)), set(claim.get("direction") or [])
    if cd and pd and not (cd & pd):
        return False, "passage states the opposite comparison"
    if cd and not pd:
        return False, "passage does not state the comparison"
    return True, "passage states the claim"


def best_passage(text: str, claim: dict) -> tuple[str, str]:
    """('', why) if no single sentence supports the claim."""
    why = "no sentence contains the claim"
    strict = mode() == "rules"
    for s in sentences(text):
        ok, w = rule_check(s, claim, strict)
        if ok:
            return s, w
        if all(any(abs(g["v"] - f["v"]) < 1e-9 for g in figures(s)[0]) for f in claim.get("figures") or [{"v": -1.0}]):
            why = w  # the most informative rejection: the sentence that had the figures
    return "", why


def mode() -> str:
    m = config.env("EVORYN_ENTAILMENT", "").lower()
    if m in {"rules", "model"}:
        return m
    return "model" if llm.available() else "rules"


async def model_entails(passage: str, claim_text: str) -> tuple[str, str]:
    try:
        r = await llm.json_call("ENTAILMENT JUDGE. Decide if the PASSAGE supports the CLAIM's key facts: same subject, same figures and "
                                "units, same time, same direction. A faithful plain English paraphrase of the passage is entailed even if it "
                                "leaves out the passage's minor conditions or exceptions. Legal deadline phrasing such as 'no later than 21 "
                                "days' supports '21 days'. Contradicted only if the passage states something incompatible with the claim. "
                                "Unclear if the passage is about something else or lacks the claim's figures. Return JSON "
                                "{\"verdict\": \"entailed\"|\"contradicted\"|\"unclear\", \"reason\": short}.",
                                f"PASSAGE: {passage[:1500]}\nCLAIM: {claim_text[:600]}", max_tokens=200)
    except Exception as e:
        return "unclear", f"judge errored ({type(e).__name__})"
    return str((r or {}).get("verdict", "unclear")).lower(), str((r or {}).get("reason", ""))[:160]


async def supported(text: str, claim: dict) -> tuple[str, str, str]:
    """(state, note, passage) with state in confirmed / unconfirmed / failed."""
    passage, why = best_passage(text, claim)
    if not passage:
        return "unconfirmed", why, ""
    if mode() == "rules":
        return "confirmed", "rules: one sentence states it (no entailment model configured)", passage
    verdict, reason = await model_entails(passage, claim.get("text", ""))
    if verdict == "entailed":
        return "confirmed", f"passage entails the claim ({reason})" if reason else "passage entails the claim", passage
    if verdict == "contradicted":
        return "failed", f"passage contradicts the claim ({reason})", passage
    return "unconfirmed", f"entailment unclear ({reason})", passage
