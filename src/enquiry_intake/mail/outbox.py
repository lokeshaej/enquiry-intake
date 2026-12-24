"""Outgoing mail. compose() builds the threaded reply. FileOutbox keeps drafts in pending/ until a person approves (config mail.approval_required),
then they move to sent/ (and are sent by SmtpSender when SMTP is configured). Nothing is ever sent to auto-replies, lists or no-reply addresses."""
import re
import smtplib
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import make_msgid
from pathlib import Path
from typing import Optional

from ..config import AppConfig
from ..settings import Settings


def compose(cfg: AppConfig, to: str, ref: str, subject: str, orig_msg_id: str, references: list[str], body: str) -> EmailMessage:
    subj = re.sub(r"(?i)^((re|fwd?):\s*)+", "", re.sub(r"\s*\[ENQ-\d{4}-\d{5}\]", "", subject)).strip()
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = cfg.mail.sales_address, to, f"Re: {subj} [{ref}]"
    if cfg.mail.sales_cc:
        m["Cc"] = ", ".join(cfg.mail.sales_cc)
    m["Message-ID"] = make_msgid(domain=cfg.mail.sales_address.split("@")[1])
    m["In-Reply-To"] = orig_msg_id
    m["References"] = " ".join(dict.fromkeys(references + [orig_msg_id]))
    m["Auto-Submitted"] = "auto-generated"
    m.set_content(body)
    return m


def safe_recipient(addr: str) -> bool:
    return bool(addr) and not re.search(r"(?i)no-?reply|mailer-daemon|donotreply", addr)


class SmtpSender:
    def __init__(self, st: Settings):
        self.st = st

    def configured(self) -> bool:
        return bool(self.st.smtp_user and self.st.smtp_password)

    def send(self, msg: EmailMessage):
        with smtplib.SMTP(self.st.smtp_host, self.st.smtp_port, timeout=30) as s:
            s.starttls(); s.login(self.st.smtp_user, self.st.smtp_password); s.send_message(msg)


class FileOutbox:
    def __init__(self, folder: Path, cfg: AppConfig, smtp: Optional[SmtpSender] = None):
        self.pending, self.sent = Path(folder) / "outbox_pending", Path(folder) / "sent"
        self.cfg, self.smtp = cfg, smtp
        self.pending.mkdir(parents=True, exist_ok=True); self.sent.mkdir(parents=True, exist_ok=True)

    def queue(self, msg: EmailMessage, name: str) -> tuple[Path, str]:
        """Returns (path, state). With approval on the draft waits in pending/; otherwise it is released at once."""
        if self.cfg.mail.approval_required:
            p = self.pending / name; p.write_bytes(bytes(msg)); return p, "PENDING_APPROVAL"
        return self._release(msg, name), "SENT"

    def approve(self, name: str) -> Path:
        p = self.pending / name
        msg = BytesParser(policy=policy.default).parsebytes(p.read_bytes())
        out = self._release(msg, name)
        p.unlink()
        return out

    def _release(self, msg, name: str) -> Path:
        p = self.sent / name
        p.write_bytes(bytes(msg))
        if self.smtp and self.smtp.configured():
            self.smtp.send(msg)
        return p

    def list_pending(self) -> list[str]:
        return sorted(f.name for f in self.pending.glob("*.eml"))
