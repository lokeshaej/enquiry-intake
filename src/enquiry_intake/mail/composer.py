"""The clarification mail. Questions come from failed rules (plain code, wording in config/templates.yaml), so every question is there
and nothing else. One mail per enquiry per round. AI only rewrites the final wording into the customer's language; a check then
proves every number, option and the reference survived and nothing forbidden (prices, AI, rule ids) slipped in."""
import re
from collections import OrderedDict
from typing import Optional

from ..config import AppConfig
from ..domain.models import TextOut
from ..llm import prompts

LANG_NAME = {"hi": "Hindi", "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "bn": "Bengali", "gu": "Gujarati", "mr": "Marathi"}
BLOCKS = {"hi": r"[\u0900-\u097F]", "ta": r"[\u0B80-\u0BFF]", "te": r"[\u0C00-\u0C7F]", "kn": r"[\u0C80-\u0CFF]", "ml": r"[\u0D00-\u0D7F]",
          "bn": r"[\u0980-\u09FF]", "gu": r"[\u0A80-\u0AFF]"}


def detect_language(text: str) -> str:
    for code, pat in BLOCKS.items():
        if len(re.findall(pat, text)) >= 5:
            return code
    return "en"


def question_text(r: dict, tpl: dict) -> str:
    q, lab, p, k = tpl["questions"], tpl["labels"], dict(r["params"]), r["key"]
    if "fields" in p:
        p["fields"] = ", ".join(lab.get(x, x.replace("_", " ")) for x in p["fields"]) if k in ("missing_basic", "missing_required") else " and ".join(x.replace("_", " ") for x in p["fields"])
    if k == "conflict":
        p["field"] = p["field"].replace("_", " "); p["options"] = " or ".join(f"{o['value']} ({o['source']})" for o in p["options"])
    if k == "ink_count":
        p["n_inks"], p["inks"] = len(p["inks"]), ", ".join(p["inks"])
    return q[k].format(**p) if k in q else k


def _items_label(groups: list[int]) -> str:
    g = sorted(set(groups))
    return f"Item {g[0]}" if len(g) == 1 else "Items " + ", ".join(map(str, g[:-1])) + f" and {g[-1]}"


def build_questions(results: list[dict], unreadable: list[dict], tpl: dict) -> list[str]:
    grouped: "OrderedDict[str, list[int]]" = OrderedDict()
    for r in results:
        if r["severity"] == "BLOCKING":
            grouped.setdefault(question_text(r, tpl), []).append(r["group"])
    qs = [f"{_items_label(gs)}: {t}" if gs != [0] else t for t, gs in grouped.items()]
    qs += [tpl["questions"]["unreadable_file"].format(**u) for u in unreadable]
    return [q[0].upper() + q[1:] for q in qs]


def understood(items: list[dict]) -> list[str]:
    by: "OrderedDict[int, list]" = OrderedDict()
    for it in items:
        by.setdefault(it["group"], []).append(it)
    lines = []
    for g, its in by.items():
        a = its[0]; v = lambda n: (a["f"].get(n) or {}).get("value")
        parts = [a.get("type_name") or "Bag"]
        if v("width") and v("length"): parts.append(f"{v('width')} x {v('length')} mm")
        gus = v("bottom_gusset") or v("side_gusset")
        if gus: parts.append(f"gusset {gus} mm")
        if v("gsm"): parts.append(f"{v('gsm')} GSM" + (f" {v('paper')}" if v("paper") else ""))
        if v("print_colours") is not None: parts.append("plain" if v("print_colours") == 0 else f"{v('print_colours')} colours")
        qs = [q for q in (val_of(i, "quantity") for i in its) if q]
        if qs: parts.append(" and ".join(f"{q:,}" for q in qs) + " pcs")
        lines.append(f"Item {g}: " + ", ".join(parts) + ".")
    return lines


def val_of(it, n):
    return (it["f"].get(n) or {}).get("value")


def template_body(cfg: AppConfig, name: Optional[str], files: list[str], items: list[dict], questions: list[str], ref: str, reminder: bool) -> str:
    m = cfg.templates["mail"]
    if not files: seen = m["read_none"]
    elif len(files) == 1: seen = m["read_one"].format(files=files[0])
    else: seen = m["read_many"].format(files=", ".join(f'"{f}"' for f in files))
    lines = [m["greeting"].format(name=name or "Sir/Madam"), "", ((m["reminder"] + " ") if reminder else "") + m["thanks"] + " " + seen]
    if items:
        lines += [m["understood"], ""] + understood(items)
    lines += ["", m["need"], ""] + [f"{i}. {q}" for i, q in enumerate(questions, 1)]
    lines += ["", m["reply_hint"].format(ref=ref), "", m["regards"], cfg.mail.signature]
    return "\n".join(lines)


def check_draft(text: str, questions: list[str], ref: str, forbidden: list[str]) -> list[str]:
    """Problems found in an AI-worded draft. Empty list = the draft may be sent."""
    problems = []
    if ref not in text:
        problems.append("reference missing")
    nums = lambda s: sorted(re.findall(r"\d[\d,.]*", s))
    want = nums(" ".join(questions)); have = nums(text)
    for n in set(want):
        if want.count(n) > have.count(n):
            problems.append(f"number {n} lost")
    if len(re.findall(r"(?m)^\s*\d+\.\s", text)) != len(questions):
        problems.append("question count changed")
    for w in forbidden:
        pat = rf"\b{re.escape(w)}\b" if re.match(r"\w", w) else re.escape(w)
        if re.search(pat, text, re.I if w.islower() or len(w) > 3 else 0):
            problems.append(f"forbidden word {w}")
    return problems


def draft_mail(router, cfg: AppConfig, rec: dict, questions: list[str], reminder: bool = False) -> tuple[str, str]:
    """Returns (body, how). how says whether AI wording was used or the plain template (also when the AI draft failed the check)."""
    cust = rec["customer"]
    base = template_body(cfg, cust.get("contact_name") or cust.get("name"), rec["files"], rec["items"], questions, rec["ref"], reminder)
    lang = rec.get("language", "en")
    if lang == "en" and not cfg.mail.ai_wording_for_english:
        return base, "template"
    try:
        out: TextOut = router.structured("clarify", TextOut, prompts.REWRITE, f"Language: {LANG_NAME.get(lang, 'English')}\n\n{base}")
        problems = check_draft(out.text, questions, rec["ref"], cfg.templates["forbidden_words"])
        if not problems:
            return out.text, "ai"
        return base, "template (AI draft failed check: " + "; ".join(problems[:3]) + ")"
    except Exception as e:                                       # noqa: BLE001  quota, outage: the plain template always works
        return base, f"template (AI unavailable: {type(e).__name__})"
