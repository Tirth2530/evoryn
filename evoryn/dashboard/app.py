"""Mission Control: a read only live view of the EVORYN agent economy (optional; ASI:One is the product)."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

from .. import config, store
from ..tools.chain import explorer_url

app = FastAPI(title="EVORYN Mission Control")
STATIC = Path(__file__).parent / "static"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/state")
def state():
    agents = []
    for a in store.agents():
        m = a["manifest"]
        agents.append({"skill": a["skill"], "name": a["name"], "address": a["address"], "status": a["status"],
                       "registered": bool(a["registered"]), "generated": bool(a["generated"]), "infra": bool(m.get("infra")) or a["skill"] in {"treasurer", "verifier", "watchdog", "guardian", "genesis"},
                       "price": m.get("price_fet", 0), "tagline": m.get("tagline", ""), "core": a["skill"] == "evoryn",
                       "subcontracts": m.get("subcontracts", []), "real": m.get("real", []), "sandbox": m.get("sandbox", [])})
    pays = store.payments()
    for p in pays:
        p["explorer"] = explorer_url(p["tx_ref"]) if p.get("tx_ref") else ""
    return JSONResponse({"agents": agents, "jobs": store.list_jobs(30), "payments": pays[:60],
                         "capabilities": config.capabilities(), "treasury": store.kv_get("treasury", {}), "network": config.NETWORK})


@app.get("/api/events")
def events(after: int = 0, job: str | None = None):
    return JSONResponse(store.events(job, after_id=after, limit=300))


@app.get("/api/job/{job_id}")
def job(job_id: str):
    j = store.get_job(job_id)
    if not j:
        return JSONResponse({"error": "not found"}, status_code=404)
    pays = store.payments(job_id)
    for p in pays:
        p["explorer"] = explorer_url(p["tx_ref"]) if p.get("tx_ref") else ""
    return JSONResponse({"job": j, "events": store.events(job_id), "payments": pays, "spend": store.job_spend(job_id),
                         "budget": store.kv_get(f"budget:{job_id}", 0)})
