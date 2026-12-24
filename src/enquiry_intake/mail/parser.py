"""Stage 1-2 helpers (plain code): parse the .eml, find auto-replies, strip quoted text, unwrap forwarded customer mails."""
import re
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from typing import Optional


def html_to_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style).*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</tr>|</div>", "\n", h)
    h = re.sub(r"(?i)</t[dh]>", " | ", h)
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", " ", h)).strip()


def parse_eml(raw: bytes) -> dict:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    part = msg.get_body(preferencelist=("plain", "html"))
    body = part.get_content() if part else ""
    if part is not None and part.get_content_type() == "text/html":
        body = html_to_text(body)
    name, addr = parseaddr(str(msg.get("From", "")))
    atts = [(p.get_filename() or "attachment", p.get_content_type(), p.get_payload(decode=True) or b"") for p in msg.iter_attachments()]
    return {"message_id": str(msg.get("Message-ID", "")).strip(), "from_name": name, "from_email": addr.lower(), "subject": str(msg.get("Subject", "")),
            "date": str(msg.get("Date", "")), "in_reply_to": str(msg.get("In-Reply-To", "")).strip(), "references": str(msg.get("References", "")).split(),
            "auto_submitted": str(msg.get("Auto-Submitted", "")), "precedence": str(msg.get("Precedence", "")),
            "list_id": str(msg.get("List-Id", "")), "body": body, "attachments": atts}


def is_auto_reply(pm: dict) -> Optional[str]:
    """Out-of-office, bounces, mailing lists and no-reply senders: never answered, never treated as enquiries."""
    if pm["auto_submitted"] and pm["auto_submitted"].lower() != "no":
        return "Auto-Submitted header"
    if pm["list_id"] or pm["precedence"].lower() in ("bulk", "list", "junk"):
        return "mailing list / bulk"
    if re.search(r"(?i)automatic reply|out of office|auto.?reply|undeliverable|delivery status", pm["subject"]):
        return "auto-reply subject"
    if re.search(r"(?i)no-?reply|mailer-daemon|donotreply", pm["from_email"]):
        return "no-reply sender"
    return None


def strip_quoted(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not l.startswith(">") and not re.match(r"(?i)^on .+wrote:\s*$", l.strip())).strip()


def unwrap_forward(body: str) -> tuple[str, Optional[dict]]:
    """A colleague forwarded a customer mail: return the customer's original text and who they are."""
    m = re.search(r"-{3,}\s*Forwarded message\s*-{3,}", body, re.I)
    if not m:
        return body, None
    inner = body[m.end():]
    fm = re.search(r"(?im)^From:\s*(.+)$", inner)
    who = parseaddr(fm.group(1)) if fm else ("", "")
    parts = re.split(r"\n\s*\n", inner.strip(), maxsplit=1)
    return (parts[1] if len(parts) > 1 else inner).strip(), {"name": who[0], "email": who[1].lower()}
