"""Monitoring (spec): counts by status, time to READY, auto-reply rate, review-queue rate, correction rate per field, plus AI tokens / latency / errors per model."""
from datetime import datetime

from .storage.db import Database


def collect(db: Database) -> dict:
    total = db.one("SELECT COUNT(*) n FROM enquiries")["n"] or 0
    by_status = {r["status"]: r["n"] for r in db.all("SELECT status, COUNT(*) n FROM enquiries GROUP BY status")}
    ready = db.all("SELECT created_at, ready_at FROM enquiries WHERE ready_at IS NOT NULL")
    mins = [(datetime.fromisoformat(r["ready_at"]) - datetime.fromisoformat(r["created_at"])).total_seconds() / 60 for r in ready if r["created_at"]]
    sent = db.one("SELECT COUNT(*) n FROM clarifications")["n"]
    ai = db.all("SELECT provider, model, COUNT(*) calls, SUM(ok) ok, SUM(in_tokens) in_tokens, SUM(out_tokens) out_tokens, ROUND(AVG(latency_ms)) avg_latency_ms "
                "FROM ai_calls GROUP BY provider, model ORDER BY calls DESC")
    corr = db.all("SELECT field, COUNT(*) n FROM corrections GROUP BY field ORDER BY n DESC")
    mails = db.all("SELECT status, COUNT(*) n FROM mails GROUP BY status")
    tok = db.one("SELECT AVG(t) a FROM (SELECT SUM(in_tokens + out_tokens) t FROM ai_calls WHERE ref IS NOT NULL GROUP BY ref)")["a"]
    return {"enquiries": total, "avg_tokens_per_enquiry": round(tok) if tok else None, "by_status": by_status, "minutes_to_ready_avg": round(sum(mins) / len(mins), 2) if mins else None,
            "review_queue_rate": round(by_status.get("NEEDS_REVIEW", 0) / total, 3) if total else 0,
            "clarification_mails": sent, "corrections_by_field": corr, "mails_by_status": {r["status"]: r["n"] for r in mails}, "ai_by_model": ai,
            "dead_letters_open": db.one("SELECT COUNT(*) n FROM dead_letters WHERE resolved=0")["n"]}
