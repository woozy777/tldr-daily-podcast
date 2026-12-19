from __future__ import annotations

import email
import imaplib
import logging
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import Message
from email.utils import parsedate_to_datetime

from src.models import RawEmail

logger = logging.getLogger(__name__)

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993
SENDER_DOMAIN = "tldrnewsletter.com"


def mask_email(address: str) -> str:
    """Mask an email address for safe logging (e.g. al***@gmail.com)."""
    if "@" not in address:
        return "***"
    local, domain = address.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(chunk)
    return "".join(decoded).strip()


def _extract_bodies(msg: Message) -> tuple[str, str]:
    html_parts: list[str] = []
    text_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disposition:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if content_type == "text/html":
                html_parts.append(decoded)
            elif content_type == "text/plain":
                text_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                text_parts.append(decoded)

    return "\n".join(html_parts), "\n".join(text_parts)


def _parse_received_datetime(meta_bytes: bytes | None, msg: Message) -> datetime | None:
    """Prefer IMAP INTERNALDATE (server receipt time); fall back to RFC 2822 Date header."""
    if meta_bytes:
        try:
            ts_struct = imaplib.Internaldate2tuple(meta_bytes)
            if ts_struct is not None:
                return datetime.fromtimestamp(time.mktime(ts_struct), tz=timezone.utc)
        except Exception:
            pass

    date_header = msg.get("Date")
    if not date_header:
        return None
    try:
        dt = parsedate_to_datetime(date_header)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _select_mailbox(client: imaplib.IMAP4_SSL, preferred_mailbox: str) -> str:
    """Select preferred mailbox read-only (quoting names with spaces), falling back to INBOX."""
    candidates = [preferred_mailbox]
    if preferred_mailbox.upper() != "INBOX":
        candidates.append("INBOX")

    for name in candidates:
        quoted = f'"{name}"' if (" " in name and not name.startswith('"')) else name
        status, _ = client.select(quoted, readonly=True)
        if status == "OK":
            if name != preferred_mailbox:
                logger.warning(
                    "Could not select mailbox '%s'; fell back to '%s'.",
                    preferred_mailbox,
                    name,
                )
            return name

    raise RuntimeError(f"Failed to select Gmail mailbox '{preferred_mailbox}' (and INBOX fallback).")


def fetch_recent_tldr_emails(
    gmail_user: str,
    gmail_app_password: str,
    lookback_hours: int = 24,
    mailbox: str = "[Gmail]/All Mail",
) -> list[RawEmail]:
    """Fetch emails from tldrnewsletter.com received within the last `lookback_hours`."""
    if not gmail_user or not gmail_app_password:
        raise ValueError(
            "GMAIL_USER and GMAIL_APP_PASSWORD must be set in environment variables."
        )

    now_utc = datetime.now(timezone.utc)
    cutoff_utc = now_utc - timedelta(hours=lookback_hours)
    # IMAP SINCE has day-level granularity and ignores timezones, so pad by 2 days
    # and filter precisely using INTERNALDATE / Date header afterward.
    since_date_str = (cutoff_utc - timedelta(days=2)).strftime("%d-%b-%Y")

    logger.info(
        "Connecting to %s:%s for %s (window: last %dh, IMAP SINCE %s)",
        IMAP_HOST,
        IMAP_PORT,
        mask_email(gmail_user),
        lookback_hours,
        since_date_str,
    )

    results: list[RawEmail] = []
    seen_ids: set[str] = set()

    with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT) as client:
        client.login(gmail_user, gmail_app_password)
        selected_box = _select_mailbox(client, mailbox)

        search_criteria = f'(FROM "{SENDER_DOMAIN}" SINCE "{since_date_str}")'
        status, data = client.search(None, search_criteria)
        if status != "OK" or not data or not data[0]:
            logger.info("No matching TLDR emails found in mailbox '%s'.", selected_box)
            return []

        msg_nums = data[0].split()
        logger.info(
            "Found %d candidate TLDR email(s) in '%s'; filtering by %dh window.",
            len(msg_nums),
            selected_box,
            lookback_hours,
        )

        for num in msg_nums:
            fetch_status, msg_data = client.fetch(num, "(INTERNALDATE RFC822)")
            if fetch_status != "OK" or not msg_data:
                continue

            meta_bytes: bytes | None = None
            raw_bytes: bytes | None = None
            for item in msg_data:
                if isinstance(item, tuple) and len(item) >= 2:
                    meta_bytes = item[0] if isinstance(item[0], bytes) else None
                    raw_bytes = item[1] if isinstance(item[1], bytes) else None
                    break
            if not raw_bytes:
                continue

            msg = email.message_from_bytes(raw_bytes)
            sender = _decode_mime_header(msg.get("From"))
            if SENDER_DOMAIN not in sender.lower():
                continue

            received_at = _parse_received_datetime(meta_bytes, msg)
            if received_at is None:
                logger.warning("Skipping email with unparseable receipt timestamp.")
                continue

            if received_at < cutoff_utc:
                continue

            message_id = (msg.get("Message-ID") or f"imap-{num.decode()}").strip()
            if message_id in seen_ids:
                continue
            seen_ids.add(message_id)

            subject = _decode_mime_header(msg.get("Subject"))
            html_body, text_body = _extract_bodies(msg)
            if not html_body.strip():
                logger.warning("Skipping email '%s' without HTML body.", subject)
                continue

            results.append(
                RawEmail(
                    message_id=message_id,
                    subject=subject,
                    sender=sender,
                    received_at=received_at,
                    html_body=html_body,
                    text_body=text_body,
                )
            )

    results.sort(key=lambda e: e.received_at, reverse=True)
    logger.info("Fetched %d TLDR email(s) within the last %d hours.", len(results), lookback_hours)
    return results
