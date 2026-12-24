"""Stage 5 (AI) + the quote check. The model must give, for every value, the exact words it came from. Code then proves the quote
is really in the mail or file text and that the digits of the value are in the quote. A value without proof is thrown away and
the field stays empty, so the rule engine asks the customer. This is how we stop the AI from inventing values."""
import re
from typing import Optional

from ..config import AppConfig
from ..domain.models import FIELDS, Extraction
from ..llm import prompts

NUMBER_WORDS = {"1": r"one|single", "2": r"two|both|front and back|दोनों", "3": r"three", "4": r"four", "5": r"five", "6": r"six"}


def _squash(s) -> str:
    return re.sub(r"[\W_]+", "", str(s).lower())


def value_in_quote(value, quote: str) -> bool:
    v = str(value).replace(",", "").strip()
    if v in ("0", "0.0"):
        return bool(re.search(r"(?i)plain|no print|unprinted|without print|blank|0", quote))
    if v in NUMBER_WORDS and re.search(NUMBER_WORDS[v], quote, re.I):
        return True
    digits = re.findall(r"\d+", v)
    q = re.sub(r"[,\s]", "", quote)
    return all(d in q for d in digits)


def locate(cand: dict, blocks: list[dict]) -> Optional[dict]:
    """Find the block (file + page) whose text really contains the quote. Prefer the file the model named.
    A table value is often quoted with its column header ('Height (cm) | 25'): those two cells are never side by side in the text,
    so a quote with '|' is also proven when every piece of it is found in the same block."""
    raw = cand.get("quote") or ""
    q = _squash(raw)
    if not q:
        return None
    ordered = sorted(blocks, key=lambda b: b["file"] != cand.get("source"))
    hit = next((b for b in ordered if q in _squash(b["text"])), None)
    if hit or "|" not in raw:
        return hit
    parts = [p for p in (_squash(x) for x in raw.split("|")) if p]
    return next((b for b in ordered if all(p in _squash(b["text"]) for p in parts)), None) if len(parts) > 1 else None


SIZE_FIELDS = ("length", "width", "side_gusset", "bottom_gusset", "gusset_unlabelled", "flap", "top_fold", "handle_size")
# A unit the customer declared ONCE for the whole table or text: '(mm)' in a header, 'all dimensions in cm', 'sizes in inches'.
UNIT_DECL = re.compile(r"(?i)\(\s*(mm|cm|inch(?:es)?)\s*\)|\b(?:dimensions?|sizes?|measurements?)\s*(?:are\s*)?(?:given\s*)?(?:in|:)\s*(mm|cm|inch(?:es)?)\b")


def declared_unit(text: str) -> Optional[str]:
    """The size unit declared in this text, only if exactly one distinct unit is declared (never choose between mm and cm)."""
    units = {(m.group(1) or m.group(2)).lower() for m in UNIT_DECL.finditer(text)}
    return units.pop() if len(units) == 1 else None


HANDLE_IN_PHRASE = re.compile(r"(?i)\b(flat|twisted|rope)\s+handles?\b")


def repair_handle_type(clean: dict) -> None:
    """The model sometimes writes 'square bottom bags with flat handles' as the bag phrase but leaves handle_type empty.
    The customer DID say it, so fill it from those exact words (quote kept, flagged); a missing handle would give the wrong bag type."""
    if clean.get("handle_type") or not clean.get("bag_type_phrase"):
        return
    for ph in clean["bag_type_phrase"]:
        m = HANDLE_IN_PHRASE.search(str(ph.get("value") or ""))
        if m:
            clean["handle_type"] = [{**ph, "value": m.group(1).lower(), "quote": m.group(0), "unit": None, "repaired_from": "bag_type_phrase"}]
            return


SPEC_FIELDS = ("quantities", "width", "length", "gsm", "size_unlabelled", "gusset_unlabelled", "side_gusset", "bottom_gusset")


def drop_shell_items(kept: list[dict], rejected: list[dict]) -> list[dict]:
    """If some items carry real specs, an item holding only a reference or a bag phrase is a model artefact: drop it and log it."""
    real = [it for it in kept if any(f in it for f in SPEC_FIELDS)]
    if not real or len(real) == len(kept):
        return kept
    for it in kept:
        if it not in real:
            rejected.append({"field": "_item_without_specs", "value": {k: [c.get("value") for c in v] for k, v in it.items()}, "quote": None})
    return real


def verify_items(raw_items: list[dict], blocks: list[dict], cfg: AppConfig):
    """Returns (items with only proven candidates, list of rejected candidates)."""
    kept, rejected = [], []
    for it in raw_items:
        clean = {}
        for name in FIELDS:
            ok = []
            for c in it.get(name) or []:
                b = locate(c, blocks)
                if b is None or not value_in_quote(c.get("value"), c.get("quote") or ""):
                    rejected.append({"field": name, "value": c.get("value"), "quote": c.get("quote")})
                    continue
                if name in SIZE_FIELDS and not (c.get("unit") or "").strip():
                    du = declared_unit(b["text"])                           # unit written once in the table header or text
                    if du:
                        c = {**c, "unit": du, "unit_from": "declared once in the source"}
                conf = float(c.get("confidence") if c.get("confidence") is not None else 0.9)
                if b["kind"] == "image":                                # OCR / handwriting is never fully trusted
                    conf = min(conf, cfg.confidence.image_max, b["ocr_conf"] if isinstance(b.get("ocr_conf"), float) else 1.0)
                ok.append({**c, "source": b["file"], "page": b.get("page"), "confidence": conf})
            if ok:
                clean[name] = ok
        repair_handle_type(clean)
        kept.append(clean)
    return drop_shell_items(kept, rejected), rejected


SIZE_ANY = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*[x×*]\s*(\d+(?:\.\d+)?)(?:\s*[x×*]\s*(\d+(?:\.\d+)?))?")   # a size such as 300 x 400 or 300 x 120 x 380

# (what the mail text contains, the fields an answer must then hold somewhere). A model answer missing one of them is thin: try the next model.
CHECKS = (
    (re.compile(r"(?i)\bgsm\b"), ("gsm",)),
    (re.compile(r"(?i)\d\s*(?:colou?rs?|col)\b|colou?rs?\s*[:=]?\s*\d"), ("print_colours",)),
    (re.compile(r"(?i)\bqty\b|\bquantit|\b\d{1,3}(?:,\d{3})+\b|\b\d+\s*(?:pcs|pieces|nos)\b"), ("quantities",)),
    (re.compile(r"(?i)\d+(?:\.\d+)?\s*[x×*]\s*\d+"), ("length", "size_unlabelled")),      # a 2- or 3-number size needs its last number read
    (re.compile(r"(?i)\b(?:flat|twisted|rope|paper)\s+handles?\b"), ("handle_type",)),
    (re.compile(r"(?i)\d\s*(?:mm|cm|inch(?:es)?|in)?\s*(?:tall|high|height|long|length)\b|\b(?:height|length)\s*[:=]?\s*\d"), ("length", "size_unlabelled")),
    (re.compile(r"(?i)\d\s*(?:mm|cm|inch(?:es)?|in)?\s*(?:wide|width)\b|\bwidth\s*[:=]?\s*\d"), ("width", "size_unlabelled")),
)


def make_accept(text: str):
    """Is the model's answer complete for what the text plainly contains? If not, the router tries the next model."""
    needed = [fs for rx, fs in CHECKS if rx.search(text)]
    if not needed:
        return lambda ex: True

    def has(items, fs) -> bool:
        for i in items:
            if any(getattr(i, f, None) for f in fs):
                return True
            if "handle_type" in fs and any(HANDLE_IN_PHRASE.search(str(getattr(c, "value", "") or "")) for c in (getattr(i, "bag_type_phrase", None) or [])):
                return True                                          # 'square bottom with flat handles': repair_handle_type fills the field later
        return False

    def ok(ex):
        return not ex.items or all(has(ex.items, fs) for fs in needed)
    return ok


def merge_split_items(items: list[dict], text: str) -> list[dict]:
    """Weaker models sometimes scatter one bag's fields over several items. If the text shows exactly ONE bag size,
    there can only be one item: fold the pieces together (same value is kept once)."""
    if len(items) < 2 or len({m.groups() for m in SIZE_ANY.finditer(text)}) != 1:
        return items
    merged: dict = {}
    for it in items:
        for k, v in it.items():
            if isinstance(v, list) and v:
                seen = merged.setdefault(k, [])
                for c in v:
                    if not any(str(c.get("value")) == str(x.get("value")) for x in seen):
                        seen.append(c)
    return [merged]


def run_extract(router, text: str):
    ex: Extraction = router.structured("extract", Extraction, prompts.EXTRACT, text, accept=make_accept(text))
    return ex.customer.model_dump(), merge_split_items([i.model_dump() for i in ex.items], text)