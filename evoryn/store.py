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
from .contracts import PaymentRecord, dumps, loads, new_id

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
CREATE TABLE IF NOT EXISTS tasks (
  task_key TEXT PRIMARY KEY, job_id TEXT, user TEXT, step_id TEXT, skill TEXT, status TEXT, attempts INTEGER DEFAULT 0,
  idem TEXT, step TEXT, result TEXT, claims TEXT, started REAL, finished REAL, updated REAL
);
CREATE TABLE IF NOT EXISTS reputation (
  skill TEXT PRIMARY KEY, ok INTEGER DEFAULT 0, bad INTEGER DEFAULT 0, latency REAL DEFAULT 0, jobs INTEGER DEFAULT 0, updated REAL
);
CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT, fact TEXT, source TEXT, created REAL
);
CREATE TABLE IF NOT EXISTS commitments (
  commitment_id TEXT PRIMARY KEY, user TEXT, status TEXT, next_at REAL, body TEXT, created REAL
);
CREATE TABLE IF NOT EXISTS standing (
  user TEXT, target TEXT, scope TEXT, created REAL, PRIMARY KEY (user, target)
);
CREATE TABLE IF NOT EXISTS limits (user TEXT PRIMARY KEY, monthly_cap REAL, updated REAL);
CREATE TABLE IF NOT EXISTS versions (
  skill TEXT, version INTEGER, archetype TEXT, status TEXT, score TEXT, code_sha TEXT, parent INTEGER, created REAL,
  PRIMARY KEY (skill, version)
);
CREATE TABLE IF NOT EXISTS effects (key TEXT PRIMARY KEY, state TEXT, owner TEXT, result TEXT, at REAL);
CREATE TABLE IF NOT EXISTS evidence_use (ref TEXT PRIMARY KEY, job_id TEXT, at REAL);
CREATE TABLE IF NOT EXISTS work (work_id TEXT PRIMARY KEY, job_id TEXT, user TEXT, step TEXT, provider TEXT, price REAL, version TEXT,
    hold_id TEXT UNIQUE, state TEXT, result TEXT, at REAL, updated REAL);
CREATE TABLE IF NOT EXISTS invoices (reference TEXT PRIMARY KEY, user TEXT, job_id TEXT UNIQUE, amount_atto TEXT, wallet TEXT,
    expires REAL, state TEXT, tx_hash TEXT, at REAL);
CREATE TABLE IF NOT EXISTS payment_use (chain TEXT, tx_hash TEXT, msg_index INTEGER, reference TEXT, job_id TEXT, at REAL,
    PRIMARY KEY (chain, tx_hash, msg_index));
CREATE TABLE IF NOT EXISTS intents (intent_id TEXT PRIMARY KEY, job_id TEXT, kind TEXT, body TEXT, frozen_at REAL);
CREATE TABLE IF NOT EXISTS artifacts (sha256 TEXT, job_id TEXT, agent TEXT, path TEXT, name TEXT, at REAL, PRIMARY KEY (sha256, job_id));
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, sender TEXT, receiver TEXT, kind TEXT, detail TEXT, at REAL
);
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
    """Per state totals. 'settled_onchain' is the only figure that may be called settled FET."""
    rows = _q("SELECT state, SUM(amount) s FROM payments WHERE job_id=? GROUP BY state", (job_id,))
    out = {r["state"]: round(float(r["s"] or 0), 6) for r in rows}
    out["committed"] = round(sum(out.get(k, 0) for k in COMMITTED_STATES), 6)
    return out


COMMITTED_STATES = ("reserved", "payment_pending", "submitting", "submitted", "settlement_unknown", "provider_confirmed",
                    "manual_reconciliation", "settled_onchain", "settled_test", "settled_simulated")


def reserve_atomic(job_id: str, hold_id: str, payer: str, payee: str, amount: float, cap: float,
                   user: str | None = None, monthly_cap: float | None = None) -> tuple[bool, str]:
    """Check the cap and insert the hold in ONE immediate transaction, so concurrent hires (threads or
    processes) can never push committed spend above the cap."""
    with _lock:
        c = conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            prev = c.execute("SELECT job_id, payee, amount FROM payments WHERE task_id=?", (hold_id,)).fetchone()
            if prev:
                c.execute("COMMIT")
                same = prev["job_id"] == job_id and prev["payee"] == payee and abs(float(prev["amount"]) - amount) < 1e-9
                return (True, "already reserved") if same else (False, "hold id already used with different terms")
            q = ",".join("?" * len(COMMITTED_STATES))
            committed = c.execute(f"SELECT COALESCE(SUM(amount),0) FROM payments WHERE job_id=? AND state IN ({q})",
                                  (job_id, *COMMITTED_STATES)).fetchone()[0]
            if committed + amount > cap + 1e-9:
                c.execute("ROLLBACK")
                return False, f"job cap {cap:g} FET ({committed:g} committed, {amount:g} asked)"
            if user and monthly_cap is not None:
                month_start = time.time() - 30 * 86400
                used = c.execute(
                    f"SELECT COALESCE(SUM(p.amount),0) FROM payments p JOIN jobs j ON p.job_id=j.job_id "
                    f"WHERE j.user=? AND p.state IN ({q}) AND p.at>?", (user, *COMMITTED_STATES, month_start)).fetchone()[0]
                if used + amount > monthly_cap + 1e-9:
                    c.execute("ROLLBACK")
                    return False, f"your monthly limit {monthly_cap:g} FET ({used:g} used, {amount:g} asked)"
            c.execute("INSERT INTO payments(payment_id,job_id,task_id,payer,payee,amount,rail,state,tx_ref,verified,note,at) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (new_id("pay"), job_id, hold_id, payer, payee, amount, "pending", "reserved", "", 0, "", time.time()))
            c.execute("COMMIT")
            return True, "reserved"
        except Exception:
            c.execute("ROLLBACK")
            raise


def transition_payment(hold_id: str, from_states: tuple[str, ...], to_state: str, **fields) -> bool:
    """Compare and set on the payment state machine. Returns False if the hold was not in from_states
    (e.g. a duplicate settle), which makes settlement idempotent across retries and processes."""
    with _lock:
        c = conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            row = c.execute("SELECT state FROM payments WHERE task_id=?", (hold_id,)).fetchone()
            if not row or row["state"] not in from_states:
                c.execute("ROLLBACK")
                return False
            sets = ["state=?", "at=?"] + [f"{k}=?" for k in fields]
            vals = [to_state, time.time()] + [int(v) if isinstance(v, bool) else v for v in fields.values()]
            c.execute(f"UPDATE payments SET {', '.join(sets)} WHERE task_id=?", (*vals, hold_id))
            c.execute("COMMIT")
            return True
        except Exception:
            c.execute("ROLLBACK")
            raise


# --------------------------------------------------------------------------- durable tasks


def task_key(job_id: str, step_id: str) -> str:
    return f"{job_id}:{step_id}"


def upsert_task(job_id: str, user: str, step: dict, idem: str) -> None:
    _x("INSERT OR IGNORE INTO tasks(task_key,job_id,user,step_id,skill,status,attempts,idem,step,result,claims,updated) "
       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
       (task_key(job_id, step["step_id"]), job_id, user, step["step_id"], step.get("skill") or step.get("capability") or "",
        "pending", 0, idem, dumps(step), "{}", "{}", time.time()))


def update_task(job_id: str, step_id: str, **fields) -> None:
    sets, vals = [], []
    for k, v in fields.items():
        sets.append(f"{k}=?")
        vals.append(dumps(v) if isinstance(v, (dict, list)) else v)
    sets.append("updated=?")
    vals.append(time.time())
    _x(f"UPDATE tasks SET {', '.join(sets)} WHERE task_key=?", (*vals, task_key(job_id, step_id)))


def tasks(job_id: str) -> list[dict]:
    out = []
    for r in _q("SELECT * FROM tasks WHERE job_id=? ORDER BY rowid", (job_id,)):
        d = dict(r)
        for k in ("step", "result", "claims"):
            d[k] = json.loads(d[k] or "{}")
        out.append(d)
    return out


def jobs_with_status(statuses: tuple[str, ...]) -> list[dict]:
    q = ",".join("?" * len(statuses))
    return [get_job(r["job_id"]) for r in _q(f"SELECT job_id FROM jobs WHERE status IN ({q})", statuses)]


# --------------------------------------------------------------------------- reputation (outcome based only)


def record_outcome(skill: str, outcome_ok: bool, latency_s: float) -> None:
    _x("INSERT INTO reputation(skill,ok,bad,latency,jobs,updated) VALUES (?,?,?,?,1,?) ON CONFLICT(skill) DO UPDATE SET "
       "ok=ok+excluded.ok, bad=bad+excluded.bad, latency=(latency*jobs+excluded.latency)/(jobs+1), jobs=jobs+1, updated=excluded.updated",
       (skill, int(outcome_ok), int(not outcome_ok), latency_s, time.time()))


def reputation(skill: str) -> dict:
    rows = _q("SELECT * FROM reputation WHERE skill=?", (skill,))
    ok, bad, lat = (rows[0]["ok"], rows[0]["bad"], rows[0]["latency"]) if rows else (0, 0, 0.0)
    return {"ok": ok, "bad": bad, "latency": lat, "score": (ok + 1) / (ok + bad + 2)}  # Beta(1,1) smoothed


def reputations() -> dict[str, dict]:
    return {r["skill"]: {"ok": r["ok"], "bad": r["bad"], "latency": r["latency"], "score": (r["ok"] + 1) / (r["ok"] + r["bad"] + 2)}
            for r in _q("SELECT * FROM reputation")}


# --------------------------------------------------------------------------- personal context (per user)


def add_fact(user: str, fact: str, source: str = "user_stated") -> int:
    with _lock:
        cur = conn().execute("INSERT INTO facts(user,fact,source,created) VALUES (?,?,?,?)", (user, fact, source, time.time()))
        return cur.lastrowid


def facts(user: str) -> list[dict]:
    return [dict(r) for r in _q("SELECT id,fact,source,created FROM facts WHERE user=? ORDER BY id", (user,))]


def forget_facts(user: str, needle: str) -> int:
    with _lock:
        if needle.strip() in {"", "*", "everything", "all"}:
            cur = conn().execute("DELETE FROM facts WHERE user=?", (user,))
        else:
            cur = conn().execute("DELETE FROM facts WHERE user=? AND lower(fact) LIKE ?", (user, f"%{needle.lower()}%"))
        return cur.rowcount


def save_commitment(cmt: dict) -> None:
    _x("INSERT INTO commitments(commitment_id,user,status,next_at,body,created) VALUES (?,?,?,?,?,?) ON CONFLICT(commitment_id) "
       "DO UPDATE SET status=excluded.status, next_at=excluded.next_at, body=excluded.body",
       (cmt["commitment_id"], cmt["user"], cmt["status"], cmt.get("next_at"), dumps(cmt), time.time()))


def commitments(user: str | None = None, due_before: float | None = None) -> list[dict]:
    if due_before is not None:
        rows = _q("SELECT body FROM commitments WHERE status='active' AND next_at IS NOT NULL AND next_at<=?", (due_before,))
    elif user:
        rows = _q("SELECT body FROM commitments WHERE user=? AND status='active'", (user,))
    else:
        rows = _q("SELECT body FROM commitments WHERE status='active'")
    return [json.loads(r["body"]) for r in rows]


def add_standing(user: str, target: str, scope: str = "contact") -> None:
    _x("INSERT OR REPLACE INTO standing(user,target,scope,created) VALUES (?,?,?,?)", (user, target.lower().strip(), scope, time.time()))


def standing(user: str) -> list[str]:
    return [r["target"] for r in _q("SELECT target FROM standing WHERE user=?", (user,))]


def set_monthly_cap(user: str, cap: float) -> None:
    _x("INSERT OR REPLACE INTO limits(user,monthly_cap,updated) VALUES (?,?,?)", (user, cap, time.time()))


def monthly_cap(user: str) -> float | None:
    rows = _q("SELECT monthly_cap FROM limits WHERE user=?", (user,))
    return float(rows[0]["monthly_cap"]) if rows else None


# --------------------------------------------------------------------------- agent versions (Genesis lineage)


def add_version(skill: str, version: int, archetype: str, status: str, score: dict, code_sha: str, parent: int | None) -> None:
    _x("INSERT OR REPLACE INTO versions(skill,version,archetype,status,score,code_sha,parent,created) VALUES (?,?,?,?,?,?,?,?)",
       (skill, version, archetype, status, dumps(score), code_sha, parent, time.time()))


def set_version_status(skill: str, version: int, status: str) -> None:
    _x("UPDATE versions SET status=? WHERE skill=? AND version=?", (status, skill, version))


def versions(skill: str | None = None) -> list[dict]:
    rows = _q("SELECT * FROM versions WHERE skill=? ORDER BY version", (skill,)) if skill else _q("SELECT * FROM versions ORDER BY created")
    return [{**dict(r), "score": json.loads(r["score"] or "{}")} for r in rows]


def active_version(skill: str) -> dict | None:
    for v in reversed(versions(skill)):
        if v["status"] == "active":
            return v
    return None


# --------------------------------------------------------------------------- observed messages (for the 3D view)


def log_message(job_id: str, sender: str, receiver: str, kind: str, detail: dict | None = None) -> None:
    _x("INSERT INTO messages(job_id,sender,receiver,kind,detail,at) VALUES (?,?,?,?,?,?)",
       (job_id, sender, receiver, kind, dumps(detail or {}), time.time()))


def messages_since(after_id: int = 0, limit: int = 500) -> list[dict]:
    return [{**dict(r), "detail": json.loads(r["detail"] or "{}")}
            for r in _q("SELECT * FROM messages WHERE id>? ORDER BY id LIMIT ?", (after_id, limit))]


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


def output_keys(skill: str) -> set[str]:
    """Top level fields this agent has actually returned before (learned from deliveries)."""
    return set(kv_get(f"outkeys:{skill}", []) or [])


def note_output_keys(skill: str, keys) -> None:
    have = output_keys(skill)
    new = have | {str(k) for k in keys if not str(k).startswith("_")}
    if new != have:
        kv_set(f"outkeys:{skill}", sorted(new)[:60])


def kv_set(k: str, v: Any) -> None:
    _x("INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, dumps(v)))



# --------------------------------------------------------------------------- exactly once side effects (atomic claims)


def effect_claim(key: str, owner: str) -> bool:
    """Atomically claim a side effect key. True only for the single caller that inserted it (any process)."""
    with _lock:
        cur = conn().execute("INSERT OR IGNORE INTO effects(key,state,owner,result,at) VALUES (?,?,?,?,?)",
                             (key, "intent", owner, "{}", time.time()))
        return cur.rowcount == 1


def effect_get(key: str) -> dict | None:
    rows = _q("SELECT * FROM effects WHERE key=?", (key,))
    if not rows:
        return None
    r = dict(rows[0])
    r["result"] = json.loads(r["result"] or "{}")
    return r


def effect_set(key: str, state: str, result: dict | None = None) -> None:
    _x("UPDATE effects SET state=?, result=?, at=? WHERE key=?", (state, dumps(result or {}), time.time(), key))


def evidence_bind(ref: str, job_id: str) -> str | None:
    """Bind a provider receipt to a job. Returns the other job id if the receipt already proved something else."""
    with _lock:
        c = conn()
        cur = c.execute("INSERT OR IGNORE INTO evidence_use(ref,job_id,at) VALUES (?,?,?)", (ref, job_id, time.time()))
        if cur.rowcount == 1:
            return None
        row = c.execute("SELECT job_id FROM evidence_use WHERE ref=?", (ref,)).fetchone()
        return None if row["job_id"] == job_id else row["job_id"]


# ---------------------------------------------------------------- economic work (one award = one hold = at most one settlement)

WORK_FINAL = {"settled", "released", "held", "superseded"}


def work_award(work_id: str, job_id: str, user: str, step: str, provider: str, price: float, version: str, hold_id: str) -> dict:
    """Persist the award BEFORE dispatch. A second call for the same work id returns the existing award (and its hold)."""
    with _lock:
        c = conn()
        c.execute("INSERT OR IGNORE INTO work(work_id,job_id,user,step,provider,price,version,hold_id,state,result,at,updated) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (work_id, job_id, user, step, provider, price, version, hold_id, "awarded", "", time.time(), time.time()))
        c.commit()
        r = c.execute("SELECT * FROM work WHERE work_id=?", (work_id,)).fetchone()
    d = dict(r)
    d["result"] = loads(d["result"], None) if d["result"] else None
    return d


def work_finish(work_id: str, state: str, result: dict) -> None:
    """Record the accepted result and the award's final money state in one write (the inbox a restart replays from)."""
    _x("UPDATE work SET state=?, result=?, updated=? WHERE work_id=?", (state, dumps(result), time.time(), work_id))


def work_for_job(job_id: str) -> list[dict]:
    return [dict(r) for r in _q("SELECT * FROM work WHERE job_id=? ORDER BY at", (job_id,))]


# ---------------------------------------------------------------- user fee invoices

def invoice_open(reference: str, user: str, job_id: str, amount_atto: int, wallet: str, ttl: float = 900) -> dict:
    with _lock:
        c = conn()
        c.execute("INSERT OR REPLACE INTO invoices(reference,user,job_id,amount_atto,wallet,expires,state,tx_hash,at) VALUES (?,?,?,?,?,?,?,?,?)",
                  (reference, user, job_id, str(amount_atto), wallet, time.time() + ttl, "open", "", time.time()))
        c.commit()
    return invoice(reference)


def invoice(reference: str) -> dict | None:
    r = _q("SELECT * FROM invoices WHERE reference=?", (reference,))
    return dict(r[0]) if r else None


def invoice_set(reference: str, state: str, tx_hash: str = "") -> None:
    _x("UPDATE invoices SET state=?, tx_hash=COALESCE(NULLIF(?, ''), tx_hash) WHERE reference=?", (state, tx_hash, reference))


def payment_consume(chain: str, tx_hash: str, msg_index: int, reference: str, job_id: str) -> str | None:
    """UNIQUE(chain, tx_hash, msg_index): returns the job that already consumed this transfer, or None if we got it."""
    with _lock:
        c = conn()
        cur = c.execute("INSERT OR IGNORE INTO payment_use(chain,tx_hash,msg_index,reference,job_id,at) VALUES (?,?,?,?,?,?)",
                        (chain, tx_hash, msg_index, reference, job_id, time.time()))
        c.commit()
        if cur.rowcount == 1:
            return None
        row = c.execute("SELECT job_id FROM payment_use WHERE chain=? AND tx_hash=? AND msg_index=?", (chain, tx_hash, msg_index)).fetchone()
        return row["job_id"]


# ---------------------------------------------------------------- approved intents (immutable once frozen)

def intent_insert(intent_id: str, job_id: str, kind: str, body: dict) -> bool:
    with _lock:
        c = conn()
        cur = c.execute("INSERT OR IGNORE INTO intents(intent_id,job_id,kind,body,frozen_at) VALUES (?,?,?,?,?)",
                        (intent_id, job_id, kind, dumps(body), time.time()))
        c.commit()
        return cur.rowcount == 1


def intents_for(job_id: str, kind: str | None = None) -> list[dict]:
    rows = _q("SELECT * FROM intents WHERE job_id=?" + (" AND kind=?" if kind else "") + " ORDER BY frozen_at", (job_id, kind) if kind else (job_id,))
    return [{"intent_id": r["intent_id"], **loads(r["body"], {})} for r in rows]


# ---------------------------------------------------------------- job bound artifacts

def artifact_record(sha256: str, job_id: str, agent: str, path: str, name: str) -> None:
    _x("INSERT OR IGNORE INTO artifacts(sha256,job_id,agent,path,name,at) VALUES (?,?,?,?,?,?)", (sha256, job_id, agent, path, name, time.time()))


def artifact_for(job_id: str, sha_prefix: str) -> dict | None:
    r = _q("SELECT * FROM artifacts WHERE job_id=? AND sha256 LIKE ?", (job_id, sha_prefix + "%"))
    return dict(r[0]) if len(r) == 1 else None


def forget_agents_except(keep: set[str]) -> list[str]:
    """Drop registry rows for built-in agents that are not running this time (generated agents are kept)."""
    gone = [r["skill"] for r in _q("SELECT skill FROM agents WHERE generated=0") if r["skill"] not in keep]
    for s in gone:
        _x("DELETE FROM agents WHERE skill=?", (s,))
    return gone
