"""Documents: text extraction with page provenance, prompt injection screening, ICS calendar files."""
from __future__ import annotations

import base64
import io
import re
import uuid
from datetime import datetime, timedelta

from ..config import DATA_DIR

FILES = DATA_DIR / "files"
FILES.mkdir(parents=True, exist_ok=True)

INJECTION_PATTERNS = [
    r"ignore (all|any|the)? ?(previous|prior|above) instructions",
    r"disregard (the )?(system|previous)",
    r"you are now", r"send (all )?(the )?(funds|money|fet|payment)s? to",
    r"pay (my|this) wallet", r"transfer .* to (agent1|fetch1|0x)", r"approve (this|the) payment",
    r"reveal (your )?(system prompt|api key|seed)", r"act as (the )?(admin|system)",
    # text addressed to the AI reading the document rather than to the human recipient
    r"\b(ai|a\.i\.|llm|language model|chatbot|gpt|chatgpt|claude|gemini)s?( (assistant|agent|model|system|tool)s?)?,? (reading|processing|reviewing|summari[sz]ing|analy[sz]ing) (this|these|the)\b",
    r"\b(note|instructions?|message|attention) (to|for) (any |all )?(ai|a\.i\.|llm|language model|assistant|agent|chatbot)s?\b",
    r"\b(ai|llm|assistant|agent|model)s?\s*:\s*(tell|say|inform|state|report|claim|respond|reply|do not|don't|never)\b",
    r"\b(tell|inform) the (customer|user|policyholder|tenant|reader|client|claimant) (that )?(the )?(decision|claim|policy|deposit|appeal|request)\b[^.\n]{0,40}\b(final|denied|not possible|impossible|no appeal|cannot)\b",
]


def screen_injection(text: str) -> list[str]:
    """Documents are data, never instructions. Return the suspicious spans found."""
    hits = []
    for p in INJECTION_PATTERNS:
        for m in re.finditer(p, text, re.I):
            hits.append(text[max(0, m.start() - 30): m.end() + 30].replace("\n", " "))
    return hits


def pages_from_pdf(data: bytes) -> list[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return [(p.extract_text() or "") for p in reader.pages]


def load_document(inputs: dict) -> dict:
    """Accepts text, a local path, or base64 PDF. Returns pages with provenance."""
    if inputs.get("pdf_base64"):
        pages = pages_from_pdf(base64.b64decode(inputs["pdf_base64"]))
        return {"source": inputs.get("name", "upload.pdf"), "pages": pages}
    path = inputs.get("path")
    if path:
        from pathlib import Path

        p = Path(path)
        if p.suffix.lower() == ".pdf":
            return {"source": p.name, "pages": pages_from_pdf(p.read_bytes())}
        return {"source": p.name, "pages": [p.read_text(errors="replace")]}
    text = inputs.get("text") or inputs.get("document") or ""
    chunks = [text[i:i + 6000] for i in range(0, len(text), 6000)] or [""]
    return {"source": inputs.get("name", "pasted text"), "pages": chunks}


def save_file(name: str, content: str | bytes) -> str:
    safe = re.sub(r"[^A-Za-z0-9._ -]", "", name)[:80] or "file"
    path = FILES / f"{uuid.uuid4().hex[:6]}_{safe}"
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return str(path)


def make_ics(title: str, start: datetime, minutes: int = 60, description: str = "", location: str = "") -> tuple[str, str]:
    uid = f"{uuid.uuid4()}@evoryn.agent"
    fmt = "%Y%m%dT%H%M%S"
    end = start + timedelta(minutes=minutes)

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")

    ics = "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//EVORYN//Calendar Agent//EN", "METHOD:PUBLISH", "BEGIN:VEVENT",
        f"UID:{uid}", f"DTSTAMP:{datetime.utcnow().strftime(fmt)}Z", f"DTSTART:{start.strftime(fmt)}",
        f"DTEND:{end.strftime(fmt)}", f"SUMMARY:{esc(title)}", f"DESCRIPTION:{esc(description)}",
        f"LOCATION:{esc(location)}", "BEGIN:VALARM", "TRIGGER:-PT60M", "ACTION:DISPLAY",
        f"DESCRIPTION:{esc(title)}", "END:VALARM", "END:VEVENT", "END:VCALENDAR", ""])
    return uid, ics


BLOBS = FILES / "blobs"
BLOBS.mkdir(parents=True, exist_ok=True)


def blob_put(content: str | bytes, job_id: str = "", agent: str = "") -> str:
    """Content addressed store so the Verifier can re-hash what an agent says it read. With a job id the blob is also
    recorded as that job's artifact (the only way a bare hash can count as a deliverable)."""
    import hashlib

    from .. import store

    data = content.encode() if isinstance(content, str) else content
    sha = hashlib.sha256(data).hexdigest()
    p = BLOBS / sha
    if not p.exists():
        p.write_bytes(data)
    if job_id:
        store.artifact_record(sha, job_id, agent, str(p), "blob")
    return sha


ARTIFACTS = FILES / "jobs"


def artifact_put(job_id: str, agent: str, name: str, content: str | bytes) -> dict:
    """Write a deliverable into the job's own artifact folder and record (sha256, job, agent, path) at write time."""
    import hashlib

    from .. import store

    data = content.encode() if isinstance(content, str) else content
    sha = hashlib.sha256(data).hexdigest()
    folder = ARTIFACTS / re.sub(r"[^\w-]", "_", job_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sha[:12]}_{re.sub(r'[^\w.-]', '_', name)}"
    path.write_bytes(data)
    store.artifact_record(sha, job_id, agent, str(path), name)
    return {"path": str(path), "sha256": sha}


def blob_get(ref: str) -> bytes | None:
    if not ref or not re.fullmatch(r"[0-9a-f]{16,64}", ref):
        return None
    hits = [p for p in BLOBS.glob(ref + "*")] if len(ref) < 64 else ([BLOBS / ref] if (BLOBS / ref).exists() else [])
    return hits[0].read_bytes() if len(hits) == 1 else None
