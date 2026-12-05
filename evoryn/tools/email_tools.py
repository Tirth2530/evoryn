"""Real email: SMTP to send, IMAP to search the inbox and read back what was sent.

Works with Gmail (use an App Password) or any SMTP/IMAP provider.
"""
from __future__ import annotations

import asyncio
import email
import email.utils
import imaplib
import smtplib
import ssl
from email.header import decode_header
from email.message import EmailMessage

from .. import config


class EmailNotConfigured(RuntimeError):
    pass


def _require():
    if not (config.SMTP_USER and config.SMTP_PASSWORD):
        raise EmailNotConfigured("SMTP_USER / SMTP_PASSWORD not set")


def _send_sync(to: str, subject: str, body: str, reply_to: str | None = None,
               attachments: list[tuple[str, bytes, str]] | None = None, message_id: str | None = None) -> dict:
    _require()
    msg = EmailMessage()
    msg["From"] = f"EVORYN <{config.SMTP_USER}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = message_id or email.utils.make_msgid(domain="evoryn.agent")
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    for name, data, mime in attachments or []:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    ctx = ssl.create_default_context()
    if config.SMTP_PORT == 465:
        with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, context=ctx, timeout=30) as s:
            s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            refused = s.send_message(msg)
    else:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
            s.starttls(context=ctx)
            s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            refused = s.send_message(msg)
    return {"message_id": msg["Message-ID"], "to": to, "subject": subject, "refused": refused or {}}


async def send_email(to: str, subject: str, body: str, reply_to: str | None = None,
                     attachments: list[tuple[str, bytes, str]] | None = None, message_id: str | None = None) -> dict:
    return await asyncio.to_thread(_send_sync, to, subject, body, reply_to, attachments, message_id)


def _decode(v: str | None) -> str:
    if not v:
        return ""
    out = []
    for part, enc in decode_header(v):
        out.append(part.decode(enc or "utf-8", "replace") if isinstance(part, bytes) else part)
    return "".join(out)


def _body(m: email.message.Message) -> str:
    if m.is_multipart():
        for p in m.walk():
            if p.get_content_type() == "text/plain" and not p.get("Content-Disposition"):
                return (p.get_payload(decode=True) or b"").decode(p.get_content_charset() or "utf-8", "replace")
        for p in m.walk():
            if p.get_content_type() == "text/html":
                return (p.get_payload(decode=True) or b"").decode(p.get_content_charset() or "utf-8", "replace")
        return ""
    return (m.get_payload(decode=True) or b"").decode(m.get_content_charset() or "utf-8", "replace")


def _imap() -> imaplib.IMAP4_SSL:
    _require()
    im = imaplib.IMAP4_SSL(config.IMAP_HOST)
    im.login(config.SMTP_USER, config.SMTP_PASSWORD)
    return im


def _search_sync(query: str, limit: int = 5, folder: str = "INBOX") -> list[dict]:
    im = _imap()
    try:
        im.select(f'"{folder}"' if " " in folder else folder, readonly=True)
        crit = f'(OR SUBJECT "{query}" BODY "{query}")' if query else "ALL"
        typ, data = im.search(None, crit)
        ids = (data[0] or b"").split()[-limit:]
        out = []
        for i in reversed(ids):
            typ, msg_data = im.fetch(i, "(RFC822)")
            m = email.message_from_bytes(msg_data[0][1])
            out.append({
                "message_id": m.get("Message-ID", ""),
                "from": _decode(m.get("From")),
                "subject": _decode(m.get("Subject")),
                "date": m.get("Date", ""),
                "body": _body(m)[:6000],
            })
        return out
    finally:
        try:
            im.logout()
        except Exception:
            pass


async def search_inbox(query: str, limit: int = 5) -> list[dict]:
    return await asyncio.to_thread(_search_sync, query, limit)


def _find_sent_sync(message_id: str) -> bool:
    im = _imap()
    try:
        for folder in ('"[Gmail]/Sent Mail"', "Sent", '"Sent Items"', "INBOX.Sent"):
            try:
                typ, _ = im.select(folder, readonly=True)
                if typ != "OK":
                    continue
                typ, data = im.search(None, f'(HEADER Message-ID "{message_id}")')
                if data and data[0]:
                    return True
            except Exception:
                continue
        return False
    finally:
        try:
            im.logout()
        except Exception:
            pass


async def find_sent(message_id: str) -> bool:
    """Read back from the provider's Sent folder: independent proof the email left."""
    return await asyncio.to_thread(_find_sent_sync, message_id)


async def replies_to(message_id: str) -> list[dict]:
    def _sync():
        im = _imap()
        try:
            im.select("INBOX", readonly=True)
            typ, data = im.search(None, f'(HEADER In-Reply-To "{message_id}")')
            out = []
            for i in (data[0] or b"").split()[-5:]:
                typ, msg_data = im.fetch(i, "(RFC822)")
                m = email.message_from_bytes(msg_data[0][1])
                out.append({"from": _decode(m.get("From")), "subject": _decode(m.get("Subject")), "body": _body(m)[:3000]})
            return out
        finally:
            im.logout()

    return await asyncio.to_thread(_sync)


async def find_message(message_id: str) -> dict | None:
    """Read a message back from the owner's INBOX by its Message-ID header (independent of whoever cited it)."""
    def _sync():
        im = _imap()
        try:
            im.select("INBOX", readonly=True)
            typ, data = im.search(None, f'(HEADER Message-ID "{message_id}")')
            ids = (data[0] or b"").split()
            if not ids:
                return None
            typ, msg_data = im.fetch(ids[-1], "(RFC822.HEADER)")
            m = email.message_from_bytes(msg_data[0][1])
            if m.get("Message-ID", "").strip() != message_id.strip():
                return None
            return {"message_id": m.get("Message-ID"), "subject": _decode(m.get("Subject")), "from": _decode(m.get("From"))}
        finally:
            try:
                im.logout()
            except Exception:
                pass

    return await asyncio.to_thread(_sync)
