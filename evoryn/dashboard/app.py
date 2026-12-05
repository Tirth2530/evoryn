"""Mission Control v2: read only live view of the EVORYN agent economy. Optional; ASI:One is the product.

Security: binds to 127.0.0.1 by default and every /api route needs the dashboard token (header X-Evoryn-Token or
?token=). The token comes from EVORYN_DASHBOARD_TOKEN or is generated once and stored in the data folder.
User identities are shortened and goal text truncated in API responses.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import config, store
from ..tools.chain import explorer_url

app = FastAPI(title="EVORYN Mission Control", docs_url=None, redoc_url=None, openapi_url=None)
STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")  # vendored three.js: works offline at the venue
INFRA = {"treasurer", "verifier", "watchdog", "guardian", "genesis"}


def token() -> str:
    t = os.getenv("EVORYN_DASHBOARD_TOKEN", "").strip()
    if t:
        return t
    f = config.DATA_DIR / "dashboard_token"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(24))
        f.chmod(0o600)
    return f.read_text().strip()


def bind_host() -> str:
    return os.getenv("EVORYN_DASHBOARD_HOST", "127.0.0.1")


@app.middleware("http")
async def auth(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        given = request.headers.get("x-evoryn-token") or request.query_params.get("token") or ""
        if not secrets.compare_digest(given, token()):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
    resp = await call_next(request)
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


import re as _re

_EMAIL = _re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = _re.compile(r"\+?\d[\d\s().-]{7,}\d")


def redact(x):
    """Minimize personal data even behind the token: emails and phone numbers are masked everywhere."""
    if isinstance(x, str):
        x = _EMAIL.sub(lambda m: m.group(0)[0] + "***@" + m.group(0).split("@")[1], x)
        return _PHONE.sub(lambda m: "***" + _re.sub(r"\D", "", m.group(0))[-2:], x)
    if isinstance(x, dict):
        return {k: redact(v) for k, v in x.items()}
    if isinstance(x, list):
        return [redact(v) for v in x]
    return x


def _short(user: str | None) -> str:
    return (user[:10] + "…" + user[-4:]) if user and len(user) > 16 else (user or "")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/state")
def state():
    reps = store.reputations()
    earnings: dict[str, dict] = {}
    for p in store.payments():
        e = earnings.setdefault(p["payee"], {"onchain": 0.0, "test": 0.0, "simulated": 0.0, "released": 0.0})
        key = {"settled_onchain": "onchain", "settled_test": "test", "settled_simulated": "simulated", "released": "released"}.get(p["state"])
        if key:
            e[key] += p["amount"]
    agents = []
    for a in store.agents():
        m = a["manifest"]
        agents.append({"skill": a["skill"], "name": a["name"], "address": a["address"], "status": a["status"],
                       "registered": bool(a["registered"]), "generated": bool(a["generated"]), "core": a["skill"] == "evoryn",
                       "infra": bool(m.get("infra")) or a["skill"] in INFRA, "price": m.get("price_fet", 0), "tagline": m.get("tagline", ""),
                       "tags": m.get("capability_tags", []), "archetype": m.get("archetype", ""), "subcontracts": m.get("subcontracts", []),
                       "criteria": [c.get("description") for c in m.get("criteria", [])], "real": m.get("real", []), "sandbox": m.get("sandbox", []),
                       "reputation": reps.get(a["skill"], {"ok": 0, "bad": 0, "score": 0.5, "latency": 0}),
                       "earnings": earnings.get(a["skill"], {}), "versions": store.versions(a["skill"]) if a["generated"] else []})
    jobs = []
    for j in store.list_jobs(40):
        if j["job_id"].startswith("monitor"):
            continue
        jobs.append(redact({**j, "user": _short(j["user"]), "outcome": (j.get("outcome") or "")[:140]}))
    return JSONResponse({"agents": agents, "jobs": jobs, "capabilities": config.capabilities(),
                         "treasury": store.kv_get("treasury", {}), "network": config.NETWORK,
                         "spend": _totals()})


def _totals() -> dict:
    t = {"settled_onchain": 0.0, "settled_test": 0.0, "settled_simulated": 0.0, "released": 0.0, "reserved": 0.0}
    for p in store.payments():
        if p["state"] in t:
            t[p["state"]] += p["amount"]
    return {k: round(v, 4) for k, v in t.items()}


@app.get("/api/events")
def events(after: int = 0, job: str | None = None):
    evs = store.events(job, after_id=after, limit=400)
    for e in evs:
        e["detail"].pop("text", None) if e["type"] == "GOAL_RECEIVED" else None
    return JSONResponse(redact(evs))


@app.get("/api/messages")
def messages(after: int = 0):
    return JSONResponse(redact(store.messages_since(after, 600)))


@app.get("/api/job/{job_id}")
def job(job_id: str):
    j = store.get_job(job_id)
    if not j:
        return JSONResponse({"error": "not found"}, status_code=404)
    pays = store.payments(job_id)
    for p in pays:
        p["explorer"] = explorer_url(p["tx_ref"]) if p.get("tx_ref") else ""
    c = j["contract"]
    tasks = [{"step_id": t["step_id"], "skill": t["skill"], "status": t["status"], "attempts": t["attempts"],
              "depends_on": (t["step"] or {}).get("depends_on", []), "goal": (t["step"] or {}).get("goal", "")[:120],
              "claims": t["claims"], "agent": (t["result"] or {}).get("skill"), "recovery": (t["result"] or {}).get("recovery"),
              "market": bool((t["result"] or {}).get("market")), "started": t["started"], "finished": t["finished"]}
             for t in store.tasks(job_id)]
    trace = [{"id": m["id"], "at": m["at"], "from": m["sender"], "to": m["receiver"], "protocol": m["kind"],
              "detail": {k: v for k, v in m["detail"].items() if k in {"tx", "rail", "amount", "status", "latency", "capability", "hold"}}}
             for m in store.messages_since(0, 5000) if m["job_id"] == job_id][:300]
    return JSONResponse(redact({"job_id": job_id, "status": j["status"], "user": _short(j["user"]), "outcome": c.get("outcome", "")[:200],
                         "budget": store.kv_get(f"budget:{job_id}", 0), "tasks": tasks, "payments": pays, "spend": store.job_spend(job_id),
                         "trace": trace}))


@app.get("/api/replay/{job_id}")
def replay(job_id: str):
    evs = [e for e in store.events(job_id, limit=2000) if e["type"] != "GOAL_RECEIVED"]
    msgs = [m for m in store.messages_since(0, 5000) if m["job_id"] == job_id]
    return JSONResponse(redact({"events": evs, "messages": msgs}))
