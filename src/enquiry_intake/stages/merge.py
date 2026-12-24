"""Merge a customer reply into the enquiry (AI maps each answer to the open question; code applies it).
Only fields that were open (missing, or in conflict) can change. A change to a confirmed field is kept as it was and becomes a WARNING."""
from ..domain.models import ReplyMapping
from ..llm import prompts
from .extract import locate, value_in_quote


def run_merge(router, rec: dict, reply_body: str, blocks: list[dict]) -> tuple[list[str], list[str]]:
    open_q = "\n".join(f"{i}. {q}" for i, q in enumerate(rec.get("open_questions") or [], 1))
    mapping: ReplyMapping = router.structured("merge", ReplyMapping, prompts.MERGE, f"OPEN QUESTIONS:\n{open_q}\n\nCUSTOMER REPLY:\n{reply_body}")
    applied, warnings = [], []
    raw_items = rec["raw_items"]
    conflicted = {(it["group"], n) for it in rec.get("items", []) for n in it.get("conflicts", {})}
    for a in mapping.answers:
        cand = {"value": a.value, "unit": a.unit, "quote": a.quote, "source": "mail body", "confidence": a.confidence}
        b = locate(cand, blocks)
        if b is None or not value_in_quote(a.value, a.quote):
            continue                                               # an answer without a real quote is ignored
        cand["page"] = None
        targets = [a.item] if a.item else range(1, len(raw_items) + 1)
        for g in targets:
            if not 1 <= g <= len(raw_items):
                continue
            raw = raw_items[g - 1]
            if raw.get(a.field) and (g, a.field) not in conflicted and a.field != "gusset_unlabelled":
                warnings.append(f"item {g}: {a.field} was already confirmed and was kept (the reply tried to change it)")
                continue
            if a.field in ("side_gusset", "bottom_gusset", "gusset_unlabelled"):
                raw.pop("gusset_unlabelled", None)
            raw[a.field] = [cand]                                   # the customer's answer settles an open field or a conflict
            applied.append(f"item {g}: {a.field}")
    return applied, warnings
