"""Stage 7: which of the 17 bag types? The AI proposes (with reasoning and confidence), plain code derives the type from the facts,
and the two must agree. Disagreement or low confidence -> review queue. Order of reasoning: gussets, then flap and handles, then layers."""
import json
import re
from typing import Optional

from ..config import AppConfig
from ..domain.models import BagTypeProposal
from ..llm import prompts
from .normalise import val


def shape_of(phrase: str, layers: str = "") -> Optional[str]:
    p = f"{phrase} {layers}".lower()
    for shape, pat in [("mfolder", r"m[- ]?folder|folding mailer"), ("foil", r"foil"), ("mailer", r"mailer|corrugat"), ("roll", r"\broll"),
                       ("hexagon", r"hexagon"), ("square", r"square|\bsos\b|s\.o\.s"), ("w", r"\bw[- /]|w-bottom|w bottom"),
                       ("v", r"\bv[- ]bottom|v bottom"), ("flat", r"flat bottom|flat bag|flat-bottom")]:
        if re.search(pat, p):
            return shape
    return None


def says_flap(item) -> Optional[bool]:
    p = (val(item, "bag_type_phrase") or "").lower()
    if re.search(r"(without|no|non)[- ]flap", p):
        return False
    return True if ("flap" in item["f"] or "flap" in p) else None


def resolve_gusset(item) -> dict:
    """'gusset 100' with no kind: V-bottom = side gusset, every other gusseted shape = bottom gusset. Unknown shape -> stays unlabelled (asked)."""
    if "gusset_unlabelled" in item["f"] and "side_gusset" not in item["f"] and "bottom_gusset" not in item["f"]:
        shape = shape_of(val(item, "bag_type_phrase") or "", val(item, "layers") or "") or ("square" if "handle_type" in item["f"] else None)
        if shape:
            item["f"]["side_gusset" if shape == "v" else "bottom_gusset"] = item["f"].pop("gusset_unlabelled")
    return item


def derive_type(item) -> tuple[Optional[int], float, str]:
    shape = shape_of(val(item, "bag_type_phrase") or "", val(item, "layers") or "")
    if shape is None:
        if "side_gusset" in item["f"] and "bottom_gusset" not in item["f"]:
            shape = "v"
        elif "bottom_gusset" in item["f"] and "handle_type" in item["f"]:
            shape = "square"
    if shape is None:
        return None, 0.5, "shape not stated"
    flap, handle = says_flap(item), (val(item, "handle_type") or "none")
    if shape == "flat":      t = 1 if flap else 2
    elif shape == "square":  t = {"twisted": 9, "flat": 10}.get(handle) or (3 if flap else 4)
    elif shape == "w":       t = 12 if handle == "twisted" else (5 if flap else 6)
    elif shape == "v":       t = 7 if flap else None
    elif shape == "hexagon": t = 13
    elif shape == "mailer":  t = 8
    elif shape == "foil":    t = 11
    elif shape == "mfolder": t = 17
    else:                    t = None
    return (t, 0.9, f"shape {shape}") if t else (None, 0.5, f"shape {shape} has no matching bag type")


def facts_for_ai(item) -> str:
    return json.dumps({k: (v["value"] if isinstance(v, dict) else [x["value"] for x in v]) for k, v in item["f"].items()}, ensure_ascii=False)


def assign_type(item: dict, cfg: AppConfig, router=None) -> dict:
    """Fill type_id / type_name / type_conf / type_why. router=None -> code only (offline tests)."""
    resolve_gusset(item)
    code_t, code_c, why = derive_type(item)
    ai_t, ai_c, ai_why = None, 0.0, ""
    skip_ai = cfg.ai.bag_type == "when_code_unsure" and code_t is not None and code_c >= cfg.confidence.bag_type_min
    if router is not None and not skip_ai:
        try:
            p: BagTypeProposal = router.structured("bag_type", BagTypeProposal, prompts.BAG_TYPE, f"Facts about one item:\n{facts_for_ai(item)}")
            ai_t, ai_c, ai_why = p.bag_type_id, p.confidence, p.reasoning
        except Exception as e:                                           # noqa: BLE001  AI unavailable: code decides alone
            ai_why = f"AI unavailable ({type(e).__name__})"
    item["type_ai"] = {"id": ai_t, "confidence": ai_c, "reasoning": ai_why}
    if code_t and ai_t and code_t != ai_t:
        item["type_id"], item["type_conf"], item["type_why"] = code_t, 0.5, f"AI said {ai_t}, rules said {code_t} (disagree)"
    elif code_t:
        item["type_id"], item["type_conf"], item["type_why"] = code_t, max(code_c, ai_c if ai_t == code_t else 0), why
    elif ai_t in cfg.bag_types and ai_c >= cfg.confidence.bag_type_min:
        item["type_id"], item["type_conf"], item["type_why"] = ai_t, ai_c, f"AI: {ai_why}"
    else:
        item["type_id"], item["type_conf"], item["type_why"] = None, 0.5, why
    item["type_name"] = cfg.bag_types[item["type_id"]].name if item["type_id"] else None
    return item
