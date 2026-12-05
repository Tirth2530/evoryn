"""Durable state: jobs, the append only event ledger, payments, agent registry, chat sessions.

SQLite in WAL mode so the dashboard can read while agents write. Shared by every agent in the
process and by spawned Genesis agents (separate processes) through the same file.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

from .config import DB_PATH
from .contracts import PaymentRecord, dumps, new_id

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  job_id TEXT PRIMARY KEY, user TEXT, status TEXT, contract TEXT, created REAL, updated REAL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE, job_id TEXT, task_id TEXT,
  agent TEXT, type TEXT, detail TEXT, at REAL, idem TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS payments (
  payment_id TEXT PRIMARY KEY, job_id TEXT, task_id TEXT UNIQUE, payer TEXT, payee TEXT,
  amount REAL, rail TEXT, state TEXT, tx_ref TEXT, verified INTEGER, note TEXT, at REAL
);
CREATE TABLE IF NOT EXISTS agents (
  skill TEXT PRIMARY KEY, name TEXT, address TEXT, manifest TEXT, generated INTEGER,
  status TEXT, registered INTEGER DEFAULT 0, updated REAL
);
CREATE TABLE IF NOT EXISTS sessions (user TEXT PRIMARY KEY, state TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA busy_timeout=5000")
            _conn.executescript(SCHEMA)
        return _conn


def _q(sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    with _lock:
        return list(conn().execute(sql, args).fetchall())


def _x(sql: str, args: tuple = ()) -> None:
    with _lock:
        conn().execute(sql, args)


# --------------------------------------------------------------------------- events


def emit(job_id: str, agent: str, type_: str, detail: dict[str, Any] | None = None,
         task_id: str = "", idem: str | None = None) -> str:
    """Append an event. Idempotency key makes retries safe (duplicate keys are ignored)."""
    eid = new_id("evt")
    try:
        _x(
            "INSERT INTO events(event_id, job_id, task_id, agent, type, detail, at, idem) VALUES (?,?,?,?,?,?,?,?)",
            (eid, job_id, task_id, agent, type_, dumps(detail or {}), time.time(), idem),
        )
    except sqlite3.IntegrityError:
        return ""
    return eid


def events(job_id: str | None = None, after_id: int = 0, limit: int = 500) -> list[dict]:
    if job_id:
        rows = _q("SELECT * FROM events WHERE job_id=? AND id>? ORDER BY id LIMIT ?", (job_id, after_id, limit))
    else:
        rows = _q("SELECT * FROM events WHERE id>? ORDER BY id LIMIT ?", (after_id, limit))
    return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]


# --------------------------------------------------------------------------- jobs


def save_job(job_id: str, user: str, status: str, contract: dict) -> None:
    t = time.time()
    _x(
        "INSERT INTO jobs(job_id,user,status,contract,created,updated) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(job_id) DO UPDATE SET status=excluded.status, contract=excluded.contract, updated=excluded.updated",
        (job_id, user, status, dumps(contract), t, t),
    )


def get_job(job_id: str) -> dict | None:
    rows = _q("SELECT * FROM jobs WHERE job_id=?", (job_id,))
    if not rows:
        return None
    r = dict(rows[0])
    r["contract"] = json.loads(r["contract"] or "{}")
    return r


def list_jobs(limit: int = 50) -> list[dict]:
    rows = _q("SELECT job_id,user,status,created,updated,contract FROM jobs ORDER BY created DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        c = json.loads(r["contract"] or "{}")
        out.append({"job_id": r["job_id"], "user": r["user"], "status": r["status"], "created": r["created"],
                    "outcome": c.get("outcome", ""), "budget_fet": c.get("budget_fet", 0)})
    return out


# --------------------------------------------------------------------------- payments


def upsert_payment(p: PaymentRecord) -> None:
    _x(
        "INSERT INTO payments(payment_id,job_id,task_id,payer,payee,amount,rail,state,tx_ref,verified,note,at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state, "
        "tx_ref=excluded.tx_ref, verified=excluded.verified, note=excluded.note, rail=excluded.rail, at=excluded.at",
        (p.payment_id, p.job_id, p.task_id, p.payer, p.payee, p.amount_fet, p.rail, p.state, p.tx_ref,
         int(p.verified_settlement), p.note, time.time()),
    )


def payment_for_task(task_id: str) -> PaymentRecord | None:
    rows = _q("SELECT * FROM payments WHERE task_id=?", (task_id,))
    if not rows:
        return None
    r = rows[0]
    return PaymentRecord(payment_id=r["payment_id"], job_id=r["job_id"], task_id=r["task_id"], payer=r["payer"],
                         payee=r["payee"], amount_fet=r["amount"], rail=r["rail"], state=r["state"],
                         tx_ref=r["tx_ref"] or "", verified_settlement=bool(r["verified"]), note=r["note"] or "")


def payments(job_id: str | None = None) -> list[dict]:
    if job_id:
        return [dict(r) for r in _q("SELECT * FROM payments WHERE job_id=? ORDER BY at", (job_id,))]
    return [dict(r) for r in _q("SELECT * FROM payments ORDER BY at DESC LIMIT 200")]


def job_spend(job_id: str) -> dict[str, float]:
    rows = _q("SELECT state, SUM(amount) s FROM payments WHERE job_id=? GROUP BY state", (job_id,))
    return {r["state"]: float(r["s"] or 0) for r in rows}


# --------------------------------------------------------------------------- agents


def register_agent(skill: str, name: str, address: str, manifest: dict, generated: bool = False,
                   status: str = "online") -> None:
    _x(
        "INSERT INTO agents(skill,name,address,manifest,generated,status,updated) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(skill) DO UPDATE SET name=excluded.name, address=excluded.address, manifest=excluded.manifest, "
        "generated=excluded.generated, status=excluded.status, updated=excluded.updated",
        (skill, name, address, dumps(manifest), int(generated), status, time.time()),
    )


def mark_registered(skill: str, ok: bool) -> None:
    _x("UPDATE agents SET registered=? WHERE skill=?", (int(ok), skill))


def set_agent_status(skill: str, status: str) -> None:
    _x("UPDATE agents SET status=?, updated=? WHERE skill=?", (status, time.time(), skill))


def agents() -> list[dict]:
    out = []
    for r in _q("SELECT * FROM agents ORDER BY generated, skill"):
        d = dict(r)
        d["manifest"] = json.loads(d["manifest"] or "{}")
        out.append(d)
    return out


def agent(skill: str) -> dict | None:
    for a in agents():
        if a["skill"] == skill:
            return a
    return None


# --------------------------------------------------------------------------- sessions / kv


def get_session(user: str) -> dict:
    rows = _q("SELECT state FROM sessions WHERE user=?", (user,))
    return json.loads(rows[0]["state"]) if rows else {}


def set_session(user: str, state: dict) -> None:
    _x(
        "INSERT INTO sessions(user,state,updated) VALUES (?,?,?) ON CONFLICT(user) DO UPDATE SET "
        "state=excluded.state, updated=excluded.updated",
        (user, dumps(state), time.time()),
    )


def kv_get(k: str, default: Any = None) -> Any:
    rows = _q("SELECT v FROM kv WHERE k=?", (k,))
    return json.loads(rows[0]["v"]) if rows else default


def kv_set(k: str, v: Any) -> None:
    _x("INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, dumps(v)))
