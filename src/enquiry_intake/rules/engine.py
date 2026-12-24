"""Stage 8: the rules V01-V34, plain code, driven by config/rules.yaml (severity, on/off) and config/app.yaml (limits).
A rule result: {"rule", "severity", "group", "key", "params"}. The mailer turns key + params into a question. AI never decides pass or fail."""
import re
from typing import Callable, Optional

from ..config import AppConfig
from ..stages.normalise import val


def check_item(item: dict, cfg: AppConfig) -> list[dict]:
    out, f, L = [], item["f"], cfg.limits
    T = cfg.bag_types.get(item.get("type_id") or 0)
    g: Callable = lambda n: val(item, n)

    def add(rid: str, key: str, **params):
        r = cfg.rule(rid)
        if r:
            out.append({"rule": rid, "severity": r.severity, "group": item["group"], "key": key, "params": params})

    """miss = [n for n in ("length", "width", "gsm", "quantity", "print_colours") if g(n) is None]
    bad = [n for n in ("length", "width", "gsm", "quantity") if g(n) is not None and g(n) <= 0]
    
    
    if miss or bad:
        add("V01", "missing_basic", fields=miss + bad)"""
    
    miss = [n for n in ("length", "width", "gsm", "quantity", "print_colours") if g(n) is None]
    bad = [n for n in ("length", "width", "gsm", "quantity") if g(n) is not None and g(n) <= 0]
    ask = [n for n in miss if not ("size_unlabelled" in f and n in ("length", "width"))]    # U02 already asks which number is which
    if ask or bad:
        add("V01", "missing_basic", fields=ask + bad)
    if item["unit_missing"]:
        add("U01", "unit_missing", fields=item["unit_missing"])
    if "size_unlabelled" in f and ("length" in miss or "width" in miss):
        add("U02", "size_order", text=g("size_unlabelled"))
    if not item.get("type_id"):
        add("V02", "type_unknown")
    if T:
        if T.gusset == "yes" and "side_gusset" not in f and "bottom_gusset" not in f:
            if "gusset_unlabelled" in f:
                add("V03", "gusset_kind", value=g("gusset_unlabelled"))
            else:
                add("V03", "missing_gusset")
        if T.flap and "flap" not in f:
            add("V03", "missing_required", fields=["flap"])
        if not T.flap and "flap" in f:
            add("V04", "contradiction", what="a flap", type=item["type_name"])
        if T.gusset == "no" and ("side_gusset" in f or "bottom_gusset" in f):
            add("V04", "contradiction", what="a gusset", type=item["type_name"])
        if T.handle == "none" and (g("handle_type") or "none") != "none":
            add("V04", "contradiction", what="handles", type=item["type_name"])
    gus = g("side_gusset") or g("bottom_gusset")
    if gus and g("width") and gus > g("width"):
        add("V05", "swapped", gusset=gus, width=g("width"))
    known = [x.lower() for x in cfg.features]
    odd = [c["value"] for c in f.get("features", []) if not any(k in c["value"].lower() for k in known)]
    if odd:
        add("V06", "unlisted_feature", features=odd)
    if g("gsm") and not L.gsm_min <= g("gsm") <= L.gsm_max:
        add("V07", "gsm_range", gsm=g("gsm"))
    for n in ("length", "width"):
        if g(n) and not L.size_min_mm <= g(n) <= L.size_max_mm:
            add("V08", "size_range", field=n)
    if g("quantity") and g("quantity") < L.min_order_qty:
        add("V09", "below_moq", qty=g("quantity"))
    for n, cands in item["conflicts"].items():
        add("V11", "conflict", field=n, options=[{"value": c["value"], "source": c["source"]} for c in cands])
    col = g("print_colours")
    if col is None and any(n in f for n in ("print_coverage_pct", "print_sides", "ink_names")):
        add("V20", "colours_missing")
    if col is not None and col > L.max_colours:
        add("V21", "too_many_colours", colours=col)
    if col and col > 0:
        if g("print_coverage_pct") is None:
            add("V22", "coverage_missing")
        if g("print_sides") is None:
            add("V23", "sides_missing")
        inks = f.get("ink_names", [])
        if inks and len({i["value"].lower() for i in inks}) != col:
            add("V24", "ink_count", colours=col, inks=[i["value"] for i in inks])
    ps, mode = g("pack_size"), g("packing_mode")
    if ps is not None and not L.pack_min <= ps <= L.pack_max:
        add("V30", "pack_range", pack=ps)
    if mode is None:
        add("V31", "packing_mode_missing")
    if ps and g("width") and g("length") and g("gsm"):
        kg = ps * (g("width") * g("length") * 2 / 1e6) * g("gsm") / 1000            # rough weight of one carton
        if kg > L.carton_max_kg:
            add("V32", "heavy_carton", kg=round(kg, 1))
    m = re.search(r"max(?:imum)?\.? height\D{0,6}(\d+(?:\.\d+)?)\s*m\b", g("pallet") or "", re.I)
    if m and float(m.group(1)) > L.pallet_max_height_m:
        add("V33", "pallet_height", height=float(m.group(1)), limit=L.pallet_max_height_m)
    if mode == "bundle" and ps is None:
        add("V34", "bundle_size_missing")
    return out


def run_rules(items: list[dict], cfg: AppConfig, customer: Optional[dict] = None) -> list[dict]:
    res = [r for it in items for r in check_item(it, cfg)]
    if customer is not None and not customer.get("company") and cfg.rule("U03"):
        res.append({"rule": "U03", "severity": cfg.rule("U03").severity, "group": 0, "key": "company_missing", "params": {}})
    return res


def unsure_fields(items: list[dict], cfg: AppConfig) -> list[str]:
    """Values read with low confidence (OCR, handwriting, question marks) send the enquiry to a person."""
    lo = cfg.confidence.field_unsure_below
    out = set()
    for it in items:
        for n, c in it["f"].items():
            for x in (c if isinstance(c, list) else [c]):
                if x["confidence"] < lo:
                    out.add(f"item {it['group']}: {n}")
    return sorted(out)
