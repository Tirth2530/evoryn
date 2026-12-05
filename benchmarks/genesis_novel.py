"""Genesis on capabilities it was never templated for.

`genesis_eval.py` uses ten predefined task FAMILIES with fresh hidden examples. This benchmark is the harder question
from the v4 audit: held out task SPECIFICATIONS, written after the archetypes and prompts were frozen, including
multi step work and a constrained "API" the agent must page through inside the sandbox. Genesis gets only the spec,
one sample and two visible cases; the Designer picks the archetype itself; hidden cases are graded by code oracles.
Every failure is reported, as are wall time and model calls (the generation cost).

Needs OPENAI_API_KEY. Writes docs/GENESIS_NOVEL.md. Not run in this repository's CI: no key there.

    python benchmarks/genesis_novel.py
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import sys
import time
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("EVORYN_DATA_DIR", "/tmp/evoryn_novel")

from evoryn import llm  # noqa: E402
from evoryn.genesis.forge import PASS_RATIO, design, score, tournament  # noqa: E402
from evoryn.genesis.sandbox_run import backend  # noqa: E402


def g_business_days(r):
    a = date(2026, 1, 1) + timedelta(days=r.randint(0, 300))
    b = a + timedelta(days=r.randint(1, 40))
    hol = sorted({(a + timedelta(days=r.randint(0, 40))).isoformat() for _ in range(r.randint(0, 3))})
    n = sum(1 for i in range((b - a).days) if (a + timedelta(days=i)).weekday() < 5 and (a + timedelta(days=i)).isoformat() not in hol)
    return {"start": a.isoformat(), "end": b.isoformat(), "holidays": hol}, {"business_days": n}


def g_roman(r):
    n = r.randint(1, 3999)
    vals = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"),
            (4, "IV"), (1, "I")]
    s, k = "", n
    for v, sym in vals:
        while k >= v:
            s, k = s + sym, k - v
    return ({"text": s}, {"value": n}) if r.random() < 0.5 else ({"text": str(n)}, {"value": s})


def g_dupes(r):
    rows, exp = [], []
    for i in range(r.randint(4, 9)):
        d = date(2026, 3, 1) + timedelta(days=r.randint(0, 20))
        amt = r.choice([12.5, 40.0, 99.99, 7.25])
        rows.append({"id": f"t{i}", "date": d.isoformat(), "amount": amt, "merchant": r.choice(["A", "B", "C"])})
    rows.sort(key=lambda x: x["date"])
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if a["amount"] == b["amount"] and a["merchant"] == b["merchant"] and (date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days <= 2:
                exp.append(b["id"])
    return {"transactions": rows}, {"duplicates": sorted(set(exp))}


def g_pages(r):
    """Constrained API: items arrive in pages linked by cursors, out of order in the input; follow from 'start'."""
    n = r.randint(2, 5)
    ids = [f"c{r.randint(1000, 9999)}" for _ in range(n)]
    pages = {}
    total = 0
    for i, cid in enumerate(ids):
        items = [r.randint(1, 50) for _ in range(r.randint(1, 4))]
        total += sum(items)
        pages[cid] = {"items": items, "next": ids[i + 1] if i + 1 < n else None}
    pages["orphan"] = {"items": [999], "next": None}  # not reachable from start: must not be counted
    keys = list(pages)
    r.shuffle(keys)
    return {"start": ids[0], "pages": {k: pages[k] for k in keys}}, {"total": total}


def g_overlap(r):
    def ev(i):
        s = r.randint(8, 17) * 60 + r.choice([0, 30])
        return {"id": f"e{i}", "start": s, "end": s + r.choice([30, 60, 90])}
    a, b = [ev(i) for i in range(3)], [ev(i + 3) for i in range(3)]
    conf = sorted([[x["id"], y["id"]] for x in a for y in b if x["start"] < y["end"] and y["start"] < x["end"]])
    return {"mine": a, "theirs": b}, {"conflicts": conf}


def g_iban(r):
    import string

    cc = r.choice(["DE", "GB", "FR"])
    body = "".join(r.choices(string.digits, k=18))
    num = int("".join(str(int(c, 36)) for c in body + cc + "00"))
    iban = f"{cc}{98 - num % 97:02d}{body}"
    if r.random() < 0.4:
        iban = iban[:-1] + str((int(iban[-1]) + 1) % 10)
    rearr = iban[4:] + iban[:4]
    return {"iban": iban}, {"passed": int("".join(str(int(c, 36)) for c in rearr)) % 97 == 1}


SPECS = [
    ("Count business days from start (inclusive) to end (exclusive), skipping weekends and the given holidays", ["business_days"], g_business_days),
    ("Convert between Roman numerals and integers in either direction (input is one or the other)", ["value"], g_roman),
    ("Flag transactions that repeat the same amount and merchant within 2 days of an earlier one; return their ids sorted", ["duplicates"], g_dupes),
    ("Follow the cursor chain from 'start' through 'pages' and sum every item on reachable pages only", ["total"], g_pages),
    ("List every pair of my events and their events that overlap in time, as sorted [mine_id, their_id] pairs", ["conflicts"], g_overlap),
    ("Validate an IBAN with the mod 97 check", ["passed"], g_iban),
]


class _WC:
    def emit(self, *a, **k):
        pass


def cases(gen, n, seed):
    r = random.Random(seed)
    return [{"inputs": i, "expected": e} for i, e in (gen(r) for _ in range(n))]


async def main():
    if not llm.available():
        print("Needs OPENAI_API_KEY: this evaluation makes real model calls.")
        return
    calls = {"n": 0}
    real_json, real_text = llm._json_call_raw, llm._text_call_raw

    async def cj(*a, **k):
        calls["n"] += 1
        return await real_json(*a, **k)

    async def ct(*a, **k):
        calls["n"] += 1
        return await real_text(*a, **k)

    llm._json_call_raw, llm._text_call_raw = cj, ct
    rows = []
    for i, (desc, fields, gen) in enumerate(SPECS):
        visible, hidden = cases(gen, 2, 7000 + i), cases(gen, 12, 8000 + i)
        sample = json.dumps(visible[0]["inputs"])
        t0, c0 = time.time(), calls["n"]
        try:
            spec = await design(desc, sample, fields)
            arch = spec.get("archetype", "transform")
            code, best, entries = await tournament(_WC(), arch, spec, sample, fields, visible, hidden)
            hid = score(code, hidden) if code else {"passed": 0, "ratio": 0}
            err = ""
        except Exception as e:
            arch, hid, entries, err = "?", {"passed": 0, "ratio": 0}, [], f"{type(e).__name__}: {str(e)[:80]}"
        rows.append((desc, arch, hid["passed"], len(hidden), hid["ratio"] >= PASS_RATIO, round(time.time() - t0, 1), calls["n"] - c0, err))
        print(rows[-1])
    md = ["| Task (held out spec) | Archetype chosen | Hidden passed | Launched | Seconds | Model calls | Failure |", "|---|---|---|---|---|---|---|"]
    md += [f"| {d} | {a} | {p}/{t} | {'yes' if ok else 'no'} | {s} | {c} | {e or ''} |" for d, a, p, t, ok, s, c, e in rows]
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "GENESIS_NOVEL.md")
    with open(out, "w") as f:
        f.write(f"# Genesis on held out specifications\n\nIsolation backend: {backend()}. Launched {sum(r[4] for r in rows)}/{len(rows)}.\n\n"
                + "\n".join(md) + "\n")
    print("wrote", out)


if __name__ == "__main__":
    asyncio.run(main())
