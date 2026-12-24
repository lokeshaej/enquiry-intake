"""Where mails come from. FolderSource reads .eml files (tests, samples). ImapSource reads a real mailbox (Gmail with an app password,
Microsoft 365 or any IMAP) and is used in production AFTER all tests pass. Both yield (label, raw bytes); the pipeline stores the raw
mail first, keyed by Message-ID, so a mail is never processed twice."""
import imaplib
from pathlib import Path
from typing import Iterator

from ..settings import Settings


class FolderSource:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

    def fetch(self) -> Iterator[tuple[str, bytes]]:
        for f in sorted(self.folder.glob("*.eml")):
            yield f.name, f.read_bytes()


class ImapSource:
    def __init__(self, st: Settings, folder: str = "INBOX"):
        self.st, self.folder = st, folder

    def fetch(self, limit: int = 50) -> Iterator[tuple[str, bytes]]:
        """Unseen mails. A mail is marked seen only AFTER we yielded it, so a crash never loses a mail (the Message-ID check stops doubles)."""
        if not (self.st.imap_user and self.st.imap_password):
            raise RuntimeError("IMAP_USER / IMAP_PASSWORD missing in .env")
        m = imaplib.IMAP4_SSL(self.st.imap_host)
        try:
            m.login(self.st.imap_user, self.st.imap_password)
            m.select(self.folder)
            _, data = m.search(None, "UNSEEN")
            for num in data[0].split()[:limit]:
                _, msg = m.fetch(num, "(BODY.PEEK[])")
                yield f"imap-{num.decode()}", msg[0][1]
                m.store(num, "+FLAGS", "\\Seen")
        finally:
            try:
                m.logout()
            except Exception:                                                  # noqa: BLE001
                pass
