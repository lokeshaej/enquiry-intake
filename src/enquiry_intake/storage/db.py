"""SQLite access in one small class. JSON columns hold lists/dicts. Every write is committed immediately."""
import json
import sqlite3
import threading
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any, Optional

JSON_COLS = {"customer_json", "raw_items_json", "rules_json", "unreadable_json", "suspicious_json", "open_questions_json", "files_json"}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.conn.executescript(resources.files("enquiry_intake.storage").joinpath("schema.sql").read_text("utf-8"))

    # ---- generic
    def run(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple = ()) -> Optional[dict]:
        rows = self.all(sql, params)
        return rows[0] if rows else None

    # ---- counters / refs
    def next_ref(self, year: int, seq_start: int) -> str:
        with self.lock:
            row = self.one("SELECT value FROM counters WHERE name='enquiry'")
            n = (row["value"] + 1) if row else seq_start
            self.run("INSERT OR REPLACE INTO counters VALUES ('enquiry', ?)", (n,))
        return f"ENQ-{year}-{n:05d}"

    # ---- mails
    def mail_seen(self, message_id: str) -> bool:
        return self.one("SELECT 1 FROM mails WHERE message_id=?", (message_id,)) is not None

    def add_mail(self, message_id, raw_path, from_email, subject, received_at, status="RECEIVED"):
        self.run("INSERT OR IGNORE INTO mails(message_id,raw_path,from_email,subject,received_at,status) VALUES (?,?,?,?,?,?)",
                 (message_id, str(raw_path), from_email, subject, received_at, status))

    def update_mail(self, message_id, **cols):
        sets = ", ".join(f"{k}=?" for k in cols)
        self.run(f"UPDATE mails SET {sets}, processed_at=? WHERE message_id=?", (*cols.values(), now_iso(), message_id))

    def add_attachment(self, message_id, name, sha, status, reason, chars):
        self.run("INSERT INTO attachments(message_id,name,sha256,status,reason,chars) VALUES (?,?,?,?,?,?)", (message_id, name, sha, status, reason, chars))

    # ---- enquiries
    def save_enquiry(self, e: dict):
        e = dict(e)
        e["updated_at"] = now_iso()
        e.setdefault("created_at", e["updated_at"])
        cols = ["ref", "status", "customer_json", "subject", "orig_message_id", "fingerprint", "att_hash", "rounds", "language", "last_sent", "reminder_sent",
                "raw_items_json", "rules_json", "unreadable_json", "suspicious_json", "open_questions_json", "files_json", "note",
                "created_at", "updated_at", "ready_at"]
        row = {c: (json.dumps(e.get(c[:-5]), ensure_ascii=False, default=str) if c in JSON_COLS else e.get(c)) for c in cols}
        self.run(f"INSERT OR REPLACE INTO enquiries({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(row[c] for c in cols))

    def _decode(self, r: Optional[dict]) -> Optional[dict]:
        if r is None:
            return None
        out = {k: v for k, v in r.items() if k not in JSON_COLS}
        for c in JSON_COLS:
            out[c[:-5]] = json.loads(r[c]) if r.get(c) else None
        out["items"] = [json.loads(x["data_json"]) | {"status": x["status"]} for x in self.all("SELECT * FROM line_items WHERE ref=? ORDER BY grp,tier", (r["ref"],))]
        return out

    def get_enquiry(self, ref: str) -> Optional[dict]:
        return self._decode(self.one("SELECT * FROM enquiries WHERE ref=?", (ref,)))

    def list_enquiries(self, status: Optional[str] = None) -> list[dict]:
        rows = self.all("SELECT * FROM enquiries" + (" WHERE status=?" if status else "") + " ORDER BY ref", (status,) if status else ())
        return [self._decode(r) for r in rows]

    def open_enquiries(self) -> list[dict]:
        q = ",".join("?" * 4)
        return [self._decode(r) for r in self.all(f"SELECT * FROM enquiries WHERE status IN ({q})", ("EXTRACTED", "NEEDS_REVIEW", "AWAITING_CUSTOMER", "READY"))]

    def replace_items(self, ref: str, items: list[dict]):
        with self.lock:
            self.conn.execute("DELETE FROM line_items WHERE ref=?", (ref,))
            for it in items:
                self.conn.execute("INSERT INTO line_items VALUES (?,?,?,?,?)", (ref, it["group"], it["tier"], it.get("status", "OPEN"),
                                                                                 json.dumps({k: v for k, v in it.items() if k != "status"}, ensure_ascii=False, default=str)))
            self.conn.commit()

    # ---- logs
    def log_status(self, ref, old, new, by, why):
        self.run("INSERT INTO status_log(ref,at,from_status,to_status,by,why) VALUES (?,?,?,?,?,?)", (ref, now_iso(), old, new, by, why))

    def audit(self, stage: str, ref: Optional[str] = None, message_id: Optional[str] = None, by: str = "rule", **data: Any):
        self.run("INSERT INTO audit(at,ref,message_id,stage,by,data_json) VALUES (?,?,?,?,?,?)",
                 (now_iso(), ref, message_id, stage, by, json.dumps(data, ensure_ascii=False, default=str)))

    def notify(self, ref: Optional[str], kind: str, text: str):
        self.run("INSERT INTO notifications(at,ref,kind,text) VALUES (?,?,?,?)", (now_iso(), ref, kind, text))

    def log_ai_call(self, **c):
        cols = ["at", "ref", "message_id", "task", "provider", "model", "fallback_index", "attempt", "latency_ms", "in_tokens", "out_tokens", "ok",
                "error", "input_hash", "input_chars", "output_json", "prompt_version", "confidence"]
        c.setdefault("at", now_iso())
        self.run(f"INSERT INTO ai_calls({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(c.get(k) for k in cols))

    # ---- quota
    def quota_get(self, model: str, day: str) -> tuple[int, int]:
        r = self.one("SELECT requests,tokens FROM quota_usage WHERE model=? AND day=?", (model, day))
        return (r["requests"], r["tokens"]) if r else (0, 0)

    def quota_add(self, model: str, day: str, requests: int, tokens: int):
        self.run("INSERT INTO quota_usage(model,day,requests,tokens) VALUES (?,?,?,?) ON CONFLICT(model,day) DO UPDATE SET "
                 "requests=requests+excluded.requests, tokens=tokens+excluded.tokens", (model, day, requests, tokens))

    # ---- dead letters
    def dead_letter(self, path: str, error: str):
        row = self.one("SELECT id,retries FROM dead_letters WHERE path=? AND resolved=0", (path,))
        if row:
            self.run("UPDATE dead_letters SET retries=retries+1,error=?,at=? WHERE id=?", (error, now_iso(), row["id"]))
        else:
            self.run("INSERT INTO dead_letters(at,path,error) VALUES (?,?,?)", (now_iso(), path, error))
