"""The nine stages wired together. AI reads and writes; plain code checks and decides.
   1 intake  2 thread match  3 read files (Docling)  4 classify (AI)  5 extract (AI)  6 normalise  7 bag type (AI + rules)
   8 validate (rules)  9 decide -> READY | AWAITING_CUSTOMER (clarification mail) | NEEDS_REVIEW | DUPLICATE | NOT_ENQUIRY
Every stage writes to the audit log; one LangSmith trace per mail with a span per stage and the model calls nested inside."""
import contextlib
import hashlib
import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from langsmith import trace, traceable

from .config import AppConfig
from .documents.reader import DocumentReader, blocks_to_text
from .documents.safety import injection_hits
from .domain.models import FIELDS, Status as S
from .llm.router import LLMUnavailable, Router, SchemaFailure
from .mail import composer
from .mail.outbox import FileOutbox, compose, safe_recipient
from .mail.parser import is_auto_reply, parse_eml, strip_quoted, unwrap_forward
from .rules.engine import run_rules, unsure_fields
from .settings import Settings
from .stages import bag_type, normalise
from .stages.classify import run_classify
from .stages.extract import run_extract, verify_items
from .stages.merge import run_merge
from .status import check_transition
from .storage.db import Database

log = logging.getLogger("intake")

"""
def fingerprint(email: str, items: list[dict]) -> str:
    core = [{k: (v["value"] if isinstance(v, dict) else [x["value"] for x in v]) for k, v in it["f"].items() if k not in ("paper", "bag_type_phrase")} for it in items]
    #core = [{k: (v["value"] if isinstance(v, dict) else [x["value"] for x in v]) for k, v in it["f"].items() if k not in ("paper",)} for it in items]
    return hashlib.sha1(json.dumps([email, core], sort_keys=True, default=str).encode()).hexdigest()[:16]
""" 
FINGERPRINT_FIELDS = ("length", "width", "side_gusset", "bottom_gusset", "gusset_unlabelled", "size_unlabelled", "gsm", "quantity", "quantities",
                      "print_colours", "print_coverage_pct", "print_sides")      # the core spec only: free-text wording (features, phrase, paper) must not matter


def fingerprint(email: str, items: list[dict]) -> str:
    core = [{k: (v["value"] if isinstance(v, dict) else [x["value"] for x in v]) for k, v in it["f"].items() if k in FINGERPRINT_FIELDS} for it in items]
    return hashlib.sha1(json.dumps([email, core], sort_keys=True, default=str).encode()).hexdigest()[:16]

def working_days(a: datetime, b: datetime, weekend: list[int]) -> int:
    n, d = 0, a.date()
    while d < b.date():
        d += timedelta(days=1)
        if d.weekday() not in weekend:
            n += 1
    return n


class IntakePipeline:
    def __init__(self, cfg: AppConfig, db: Database, router: Router, reader: DocumentReader, outbox: FileOutbox, sink, runtime: Path, settings: Settings,
                 now=datetime.now):
        self.cfg, self.db, self.router, self.reader, self.outbox, self.sink = cfg, db, router, reader, outbox, sink
        self.runtime, self.settings, self.now = Path(runtime), settings, now
        (self.runtime / "raw").mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ entry points
    def process_file(self, path: str | Path) -> dict:
        path = Path(path)
        return self.process_raw(path.read_bytes(), path.name)

    def process_raw(self, raw: bytes, label: str) -> dict:
        """One mail in, one report out. Never raises: failures go to the dead-letter table or the review queue."""
        @traceable(name="process_mail", run_type="chain", metadata={"mail": label}, tags=["intake"])
        def _run(label: str):
            return self._process(raw, label)
        try:
            return _run(label)
        except LLMUnavailable as e:
            self.db.dead_letter(label, str(e)[:500])
            self.db.audit("dead_letter", by="rule", error=str(e)[:500], label=label)
            return {"file": label, "status": "RETRY_LATER", "error": str(e)[:300]}
        except Exception as e:                                                  # noqa: BLE001  one bad mail never stops the batch
            self.db.dead_letter(label, f"{type(e).__name__}: {e}")
            log.exception("failed %s", label)
            return {"file": label, "status": "ERROR", "error": f"{type(e).__name__}: {str(e)[:300]}"}

    # ------------------------------------------------------------------ helpers
    def _span(self, name: str):
        return trace(name, run_type="chain") if self.settings.tracing_on else contextlib.nullcontext()

    def _set(self, rec: dict, new: str, by: str, why: str):
        check_transition(rec.get("status"), new)
        if rec.get("status") != new:
            self.db.log_status(rec["ref"], rec.get("status"), new, by, why)
        rec["status"] = new
        if new == S.READY:
            rec["ready_at"] = self.now().isoformat(timespec="seconds")

    def _thread_ref(self, pm: dict) -> Optional[str]:
        for mid in [pm["in_reply_to"]] + pm["references"]:
            r = self.db.one("SELECT ref FROM clarifications WHERE message_id=?", (mid,))
            if r:
                return r["ref"]
        m = re.search(r"\[(ENQ-\d{4}-\d{5})\]", pm["subject"])
        return m.group(1) if m and self.db.get_enquiry(m.group(1)) else None

    # ------------------------------------------------------------------ the stages
    def _process(self, raw: bytes, label: str) -> dict:
        pm = parse_eml(raw)
        mid = pm["message_id"] or f"<no-id-{hashlib.sha1(raw).hexdigest()[:12]}@local>"
        rep = {"file": label, "message_id": mid, "from": pm["from_email"], "subject": pm["subject"], "stages": []}
        step = lambda name, **d: (rep["stages"].append({"stage": name, **d}), self.db.audit(name, ref=rep.get("ref"), message_id=mid, **d))

        # 1. intake: raw mail stored once, keyed by Message-ID, before anything else
        if self.db.mail_seen(mid):
            return {**rep, "status": "ALREADY_PROCESSED"}
        rawp = self.runtime / "raw" / (re.sub(r"[^\w.-]+", "_", mid)[:90] + ".eml")
        rawp.write_bytes(raw)
        self.db.add_mail(mid, rawp, pm["from_email"], pm["subject"], pm["date"])
        self.router.context = {"message_id": mid, "ref": None}
        step("intake", stored=str(rawp.name))

        why = is_auto_reply(pm)                                                   # out-of-office, lists, no-reply: never an enquiry (T13)
        if why:
            self.db.update_mail(mid, status=S.NOT_ENQUIRY, label="NOT_BUSINESS")
            step("classify", label="NOT_BUSINESS", reason=why)
            return {**rep, "status": S.NOT_ENQUIRY, "label": "NOT_BUSINESS", "note": "auto-reply ignored; the enquiry stays as it was"}

        with self._span("thread_match"):
            ref = self._thread_ref(pm)
        step("thread_match", matched_ref=ref)

        with self._span("read_files"):
            """body = strip_quoted(pm["body"]) if ref else pm["body"]
            body, fwd = unwrap_forward(body)"""
            body = strip_quoted(pm["body"]) if ref else pm["body"]
            ai_body = body                                  # the model sees the whole mail, forward header included
            body, fwd = unwrap_forward(body)
            cust_email = fwd["email"] if fwd else pm["from_email"]
            cust_name = fwd["name"] if fwd else pm["from_name"]
            atts = [self.reader.read(n, c, d) for n, c, d in pm["attachments"]]
            for (n, c, d), a in zip(pm["attachments"], atts):
                self.db.add_attachment(mid, n, hashlib.sha256(d).hexdigest(), a["status"], a["reason"], sum(len(b["text"]) for b in a["blocks"]))
            blocks = [{"file": "mail body", "page": None, "kind": "mail", "ocr_conf": None,
                                              "text": f"Subject: {pm['subject']}\nFrom: {cust_name} <{cust_email}>\n\n{ai_body}"}]
            for a in atts:
                blocks += a["blocks"]
            unreadable = [{"name": a["name"], "reason": a["reason"]} for a in atts if a["status"] == "unreadable"]
            sus = injection_hits([b["text"] for b in blocks])
        step("read_files", files=[{"name": a["name"], "status": a["status"], "reason": a["reason"]} for a in atts], suspicious=sus)
        text = blocks_to_text(blocks, self.cfg.limits.max_prompt_chars, self.cfg.limits.max_pages_llm)
        sha = ",".join(sorted(hashlib.sha256(d).hexdigest()[:16] for _, _, d in pm["attachments"]))

        if ref:
            return self._merge(rep, step, mid, ref, body, blocks)

        # 4. classify (AI)
        try:
            with self._span("classify"):
                cl = run_classify(self.router, pm["subject"], pm["from_email"], "\n".join(f"- {a['name']}: {a['status']}" for a in atts), text)
        except SchemaFailure as e:
            return self._review_only(rep, step, mid, pm, cust_email, cust_name, atts, f"classification failed the schema: {e}")
        step("classify", label=cl.label, confidence=cl.confidence, reason=cl.reason)
        self.db.update_mail(mid, label=cl.label, label_confidence=cl.confidence)
        if cl.confidence < self.cfg.confidence.classify_min:
            return self._review_only(rep, step, mid, pm, cust_email, cust_name, atts, f"classification unsure ({cl.label} {cl.confidence:.2f})")
        if cl.label != "QUOTATION_ENQUIRY":
            self.db.update_mail(mid, status=S.NOT_ENQUIRY)
            if cl.label == "PURCHASE_ORDER":
                self.db.notify(None, "purchase_order", f"Purchase order received from {cust_email}: {pm['subject']}")
            return {**rep, "status": S.NOT_ENQUIRY, "label": cl.label, "note": "logged only" + ("; sales told, no auto-reply" if cl.label == "PURCHASE_ORDER" else "")}

        # 5. extract (AI) + quote check
        try:
            with self._span("extract"):
                customer, raw_items = run_extract(self.router, text)
        except SchemaFailure as e:
            return self._review_only(rep, step, mid, pm, cust_email, cust_name, atts, f"extraction failed the schema: {e}")
        raw_items, rejected = verify_items(raw_items, blocks, self.cfg)
        step("extract", items=len(raw_items), rejected_without_proof=rejected)

        rec = {"ref": self.db.next_ref(self.cfg.enquiry.year, self.cfg.enquiry.seq_start), "status": None,
               "customer": {**customer, "email": cust_email, "name": cust_name}, "subject": pm["subject"], "orig_message_id": mid, "rounds": 0,
               "language": composer.detect_language(body), "files": [a["name"] for a in atts], "raw_items": raw_items, "unreadable": unreadable,
               "suspicious": sus, "att_hash": sha, "reminder_sent": 0}
        self._set(rec, S.EXTRACTED, "ai", "parameters read for all line items")
        rep["ref"] = rec["ref"]; self.router.context["ref"] = rec["ref"]
        self.db.update_mail(mid, enquiry_ref=rec["ref"], status=S.EXTRACTED)
        return self._evaluate(rep, step, rec)

    # ------------------------------------------------------------------ stages 6-9 (re-run after every reply or correction)
    def _evaluate(self, rep: dict, step, rec: dict) -> dict:
        cfg = self.cfg
        overrides = {}
        raw_items = []
        for i, r in enumerate(rec["raw_items"], 1):
            r = dict(r)
            if "_type_override" in r:
                overrides[i] = r.pop("_type_override")
            raw_items.append(r)
        with self._span("normalise"):
            items = normalise.expand_quantities([normalise.normalise_group(r, i) for i, r in enumerate(raw_items, 1)])
        with self._span("bag_type"):
            done: dict[int, dict] = {}
            for it in items:
                if it["group"] in done:                                        # quantity tiers of one size share the bag type: one AI call per size
                    bag_type.resolve_gusset(it)
                    it.update({k: done[it["group"]][k] for k in ("type_id", "type_conf", "type_why", "type_name", "type_ai")})
                else:
                    bag_type.assign_type(it, cfg, self.router)
                    done[it["group"]] = it
                if it["group"] in overrides:                                   # a person corrected the type on the review screen
                    t = int(overrides[it["group"]])
                    it.update(type_id=t, type_conf=1.0, type_why="corrected by a person", type_name=cfg.bag_types[t].name)
        with self._span("validate"):
            results = run_rules(items, cfg, rec["customer"])
        step("normalise", items=[{"group": i["group"], "fields": {k: (v["value"] if isinstance(v, dict) else [x["value"] for x in v]) for k, v in i["f"].items()}} for i in items])
        step("bag_type", types=[{"group": i["group"], "type": i["type_id"], "conf": i["type_conf"], "why": i["type_why"], "ai": i["type_ai"]} for i in items])
        step("validate", results=[{k: r[k] for k in ("rule", "severity", "group", "key")} for r in results])
        rec["rules"] = results
        self.db.replace_items(rec["ref"], [{**i, "status": "OPEN"} for i in items])
        rec["items"] = items

        # V10 duplicate: same customer and same specs (or same attachment) as another open enquiry
        fp = fingerprint(rec["customer"]["email"], items)
        rec["fingerprint"] = fp
        other = next((e for e in self.db.open_enquiries() if e["ref"] != rec["ref"] and rec["rounds"] == 0 and e["customer"].get("email") == rec["customer"]["email"]
                      and (e.get("fingerprint") == fp or (rec.get("att_hash") and e.get("att_hash") == rec["att_hash"]))), None)
        if other:
            rec["note"] = f"duplicate of {other['ref']}"
            self._set(rec, S.DUPLICATE, "rule", f"V10 same customer and specs as {other['ref']}")
            return self._finish(rep, rec, duplicate_of=other["ref"])

        # 9. decide
        unsure = unsure_fields(items, cfg) + [f"item {i['group']}: bag type ({i['type_why']})" for i in items if i["type_id"] and i["type_conf"] < cfg.confidence.bag_type_min]
        blocking = [r for r in results if r["severity"] == "BLOCKING"]
        qs = composer.build_questions(results, rec["unreadable"], cfg.templates)
        if rec["rounds"] >= cfg.mail.max_rounds and (blocking or rec["unreadable"]):
            self._set(rec, S.NEEDS_REVIEW, "rule", f"{cfg.mail.max_rounds} clarification rounds used")
            self.db.notify(rec["ref"], "needs_review", "3 clarification rounds used")
            return self._finish(rep, rec, note="3 clarification rounds used")
        if unsure:
            self._set(rec, S.NEEDS_REVIEW, "rule", "values read with low confidence: " + ", ".join(unsure[:4]))
            self.db.notify(rec["ref"], "needs_review", "low-confidence values: " + ", ".join(unsure[:4]))
            return self._finish(rep, rec, unsure=unsure, questions=qs)
        if blocking or rec["unreadable"]:
            return self._clarify(rep, rec, qs)
        if not items:
            self._set(rec, S.NEEDS_REVIEW, "rule", "no items found")
            return self._finish(rep, rec, note="no items found")
        self._set(rec, S.READY, "rule", "every BLOCKING rule passes")
        out = self.sink.send(self._ready_record(rec, items))
        step("sink", target=str(out))
        return self._finish(rep, rec)

    def _ready_record(self, rec: dict, items: list[dict], partial: bool = False) -> dict:
        return {"ref": rec["ref"], "status": "READY", "partial": partial, "customer": rec["customer"], "subject": rec["subject"], "language": rec["language"],
                "line_items": [{"group": i["group"], "tier": i["tier"], "bag_type_id": i["type_id"], "bag_type_name": i["type_name"],
                                "fields": {k: v for k, v in i["f"].items()}} for i in items],
                "warnings": [r for r in rec["rules"] if r["severity"] == "WARNING"], "suspicious": rec.get("suspicious") or [], "ready_at": rec.get("ready_at")}

    def _clarify(self, rep: dict, rec: dict, qs: list[str], reminder: bool = False) -> dict:
        to = rec["customer"].get("email") or rep.get("from", "")
        if not safe_recipient(to):
            self._set(rec, S.NEEDS_REVIEW, "rule", "recipient is a no-reply address: not mailed")
            return self._finish(rep, rec, questions=qs, note="not mailed (no-reply address)")
        with self._span("clarification_mail"):
            body, how = composer.draft_mail(self.router, self.cfg, rec, qs, reminder)
        msg = compose(self.cfg, to, rec["ref"], rec["subject"], rec["orig_message_id"], [], body)
        n = rec["rounds"] + (0 if reminder else 1)
        name = f"{rec['ref']}_{'reminder' if reminder else 'r%d' % n}.eml"
        path, state = self.outbox.queue(msg, name)
        self.db.run("INSERT INTO clarifications(ref,round,kind,file,message_id,how,questions_json,created_at,state) VALUES (?,?,?,?,?,?,?,?,?)",
                    (rec["ref"], n, "reminder" if reminder else "clarification", name, str(msg["Message-ID"]), how, json.dumps(qs, ensure_ascii=False),
                     self.now().isoformat(timespec="seconds"), state))
        if not reminder:
            rec["rounds"] = n
            rec["last_sent"] = self.now().isoformat(timespec="seconds")
        rec["open_questions"] = qs
        self._set(rec, S.AWAITING_CUSTOMER, "rule", "clarification mail " + ("reminder" if reminder else f"round {n}"))
        return self._finish(rep, rec, questions=qs, mail=name, mail_how=how, mail_state=state, mail_body=body)

    def _finish(self, rep: dict, rec: dict, **extra) -> dict:
        self.db.save_enquiry(rec)
        rep.update(status=rec["status"], ref=rec["ref"], **extra)
        items = rec.get("items") or []
        rep["items"] = [{"group": i["group"], "tier": i["tier"], "type": i["type_id"], "type_name": i["type_name"],
                         "fields": {k: (v["value"] if isinstance(v, dict) else [x["value"] for x in v]) for k, v in i["f"].items()}} for i in items]
        rep["rules"] = [{k: r[k] for k in ("rule", "severity", "group", "key")} for r in rec.get("rules", [])]
        if rec.get("suspicious"):
            rep["suspicious"] = rec["suspicious"]
        self.db.audit("decide", ref=rec["ref"], message_id=rep.get("message_id"), status=rec["status"], **{k: v for k, v in extra.items() if k != "mail_body"})
        return rep

    def _review_only(self, rep, step, mid, pm, email, name, atts, note: str) -> dict:
        """The AI was unsure or failed the schema: a person sees the mail (never dropped silently)."""
        rec = {"ref": self.db.next_ref(self.cfg.enquiry.year, self.cfg.enquiry.seq_start), "status": None, "customer": {"email": email, "name": name},
               "subject": pm["subject"], "orig_message_id": mid, "rounds": 0, "language": "en", "files": [a["name"] for a in atts],
               "raw_items": [], "unreadable": [], "suspicious": [], "note": note, "rules": [], "items": []}
        self._set(rec, S.NEEDS_REVIEW, "ai", note)
        self.db.update_mail(mid, enquiry_ref=rec["ref"], status=S.NEEDS_REVIEW)
        self.db.notify(rec["ref"], "needs_review", note)
        return self._finish(rep, rec, note=note)

    # ------------------------------------------------------------------ reply merge (T08)
    def _merge(self, rep, step, mid, ref, body, blocks):
        rec = self.db.get_enquiry(ref)
        rep["ref"] = ref; self.router.context["ref"] = ref
        if rec["status"] in (S.READY, S.DUPLICATE):
            self.db.notify(ref, "reply_after_complete", "Customer replied to a completed enquiry")
            self.db.update_mail(mid, status="REPLY_LOGGED", enquiry_ref=ref)
            return {**rep, "status": "REPLY_AFTER_COMPLETE", "note": "enquiry already complete; sales told"}
        with self._span("merge_reply"):
            applied, warnings = run_merge(self.router, rec, body, blocks)
        step("merge_reply", applied=applied, warnings=warnings)
        if rec["status"] == S.CLOSED_NO_RESPONSE:
            self._set(rec, S.AWAITING_CUSTOMER, "person", "customer wrote later")
        self._set(rec, S.EXTRACTED, "ai", "reply received and merged")
        self.db.update_mail(mid, status="MERGED", enquiry_ref=ref, label="CLARIFICATION_REPLY")
        rep["merged_into"], rep["merge_warnings"] = ref, warnings
        return self._evaluate(rep, step, rec)

    # ------------------------------------------------------------------ review screen actions
    def correct(self, ref: str, group: int, field: str, value: str, unit: Optional[str] = None, by: str = "sales") -> dict:
        """A person corrects a value (or the bag type with field='bag_type_id'). Logged, kept as a training example, then stages 6-9 re-run."""
        rec = self.db.get_enquiry(ref)
        raw = rec["raw_items"][group - 1]
        old = raw.get(field)
        if field == "bag_type_id":
            raw["_type_override"] = int(value)
        else:
            raw[field] = [{"value": str(value), "unit": unit, "quote": f"corrected by {by}", "source": "review screen", "confidence": 1.0, "page": None}]
        self.db.run("INSERT INTO corrections(at,ref,grp,field,old_json,new_json,by) VALUES (?,?,?,?,?,?,?)",
                    (self.now().isoformat(timespec="seconds"), ref, group, field, json.dumps(old, default=str), json.dumps(value), by))
        self._set(rec, S.EXTRACTED, "person", f"{by} corrected {field}")
        rep = {"file": "correction", "message_id": None, "from": by, "subject": rec["subject"], "stages": [], "ref": ref}
        return self._evaluate(rep, lambda n, **d: (rep["stages"].append({"stage": n, **d}), self.db.audit(n, ref=ref, by=by, **d)), rec)

    def release_complete_items(self, ref: str, by: str = "sales") -> dict:
        """Spec: 'release complete items' lets the items with no BLOCKING gap go ahead while the rest keep waiting."""
        rec = self.db.get_enquiry(ref)
        bad = {r["group"] for r in rec["rules"] if r["severity"] == "BLOCKING"}
        done = [i for i in rec["items"] if i["group"] not in bad and i.get("status") != "READY"]
        if not done:
            return {"released": 0}
        self.sink.send(self._ready_record({**rec, "ready_at": self.now().isoformat(timespec="seconds")}, done, partial=True))
        for i in done:
            self.db.run("UPDATE line_items SET status='READY' WHERE ref=? AND grp=? AND tier=?", (ref, i["group"], i["tier"]))
        self.db.audit("release_complete_items", ref=ref, by=by, groups=sorted({i["group"] for i in done}))
        return {"released": len(done)}

    # ------------------------------------------------------------------ timers (T14)
    def run_timers(self, now: Optional[datetime] = None) -> list[str]:
        now, log_ = now or self.now(), []
        for rec in self.db.list_enquiries(S.AWAITING_CUSTOMER):
            if not rec.get("last_sent"):
                continue
            d = working_days(datetime.fromisoformat(rec["last_sent"]), now, self.cfg.mail.weekend_days)
            if d >= self.cfg.mail.close_after_working_days:
                self._set(rec, S.CLOSED_NO_RESPONSE, "rule", f"no reply after {d} working days")
                self.db.save_enquiry(rec)
                self.db.notify(rec["ref"], "closed_no_response", "No reply: closed, sales person told")
                log_.append(f"{rec['ref']}: closed, no response (sales told)")
            elif d >= self.cfg.mail.reminder_after_working_days and not rec.get("reminder_sent"):
                rec["reminder_sent"] = 1
                self._clarify({"from": rec["customer"].get("email", "")}, rec, rec.get("open_questions") or [], reminder=True)
                log_.append(f"{rec['ref']}: reminder sent")
        return log_
