"""Stage 6, plain code: units to mm, quantities to pieces, free text to fixed values, conflicts between sources.
A raw item is {field: [candidate dicts]}. A normalised item is {"group", "f": {field: best candidate}, "conflicts", "unit_missing"}."""
import re

SIZE_FIELDS = ["length", "width", "side_gusset", "bottom_gusset", "gusset_unlabelled", "flap", "top_fold", "handle_size"]
INT_FIELDS = ["gsm", "print_colours", "print_sides", "pack_size", "print_coverage_pct"]
TEXT_FIELDS = ["packing_mode", "handle_type", "bag_type_phrase", "layers", "paper", "pallet", "size_unlabelled", "varnish", "window",
               "order_unit", "delivery_date", "delivery_place", "target_price", "customer_ref"]
LIST_FIELDS = ["features", "ink_names"]
UNIT_MM = {"mm": 1, "millimetre": 1, "millimeter": 1, "मिमी": 1, "cm": 10, "centimetre": 10, "centimeter": 10, "सेमी": 10,
           "m": 1000, "metre": 1000, "meter": 1000, "inch": 25.4, "inches": 25.4, "in": 25.4, '"': 25.4}
FRONT_BACK = re.compile(r"(?i)front and back|both sides|दोनों")


def tidy(x: float):
    return int(x) if float(x).is_integer() else round(x, 2)


def parse_number(v):
    m = re.search(r"\d+(?:\.\d+)?", str(v).replace(",", ""))
    return float(m.group(0)) if m else None


def to_mm(value, unit):
    """cm x 10, inch x 25.4. No unit written -> (value, False): the rules ask, we never assume."""
    n = parse_number(value)
    if n is None:
        return None, False
    k = UNIT_MM.get((unit or "").strip().lower())
    return (tidy(n * k), True) if k else (tidy(n), False)


def parse_quantity(raw):
    """'30k' = 30,000   '1 lakh' = 100,000   '1,00,000' = 100,000."""
    s = str(raw).lower().replace(",", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k|thousand|lakhs|lakh|lac|crore|million|m)?\b", s)
    if not m:
        return None
    mult = {"k": 1e3, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "crore": 1e7, "m": 1e6, "million": 1e6}.get(m.group(2), 1)
    return int(round(float(m.group(1)) * mult))


def _out(c, value, norm_from=None):
    return {"value": value, "raw_text": c.get("quote"), "source": c.get("source"), "page": c.get("page"),
            "confidence": float(c.get("confidence") or 0.9), "normalised_from": norm_from}


def normalise_group(raw: dict, group: int) -> dict:
    f, conflicts, unit_missing = {}, {}, []
    for name, cands in raw.items():
        outs = []
        for c in (cands or []):
            v, u = c.get("value"), c.get("unit")
            if v in (None, ""):
                continue
            if name in SIZE_FIELDS:
                mm, known = to_mm(v, u)
                if mm is None:
                    continue
                if not known:
                    unit_missing.append(name)
                outs.append(_out(c, mm, u if (known and (u or "").lower() != "mm") else None))
            elif name in INT_FIELDS:
                n = 2 if (name == "print_sides" and FRONT_BACK.search(str(c.get("quote", "")))) and parse_number(v) is None else parse_number(v)
                if n is not None:
                    outs.append(_out(c, int(n)))
            elif name == "quantities":
                q = parse_quantity(v)
                if q:
                    outs.append(_out(c, q, str(v) if str(v).replace(",", "") != str(q) else None))
            elif name in LIST_FIELDS:
                outs.append(_out(c, str(v).strip()))
            elif name in TEXT_FIELDS:
                s = str(v).strip()
                if name == "packing_mode":
                    low = s.lower()
                    s = "bundle" if "bundle" in low else "carton" if re.search(r"carton|box", low) else low
                outs.append(_out(c, s.lower() if name in ("packing_mode", "handle_type") else s))
        if not outs:
            continue
        if name == "quantities":
            best = {}
            for o in outs:                                   # same quantity from two sources = one tier
                if o["value"] not in best or o["confidence"] > best[o["value"]]["confidence"]:
                    best[o["value"]] = o
            outs = list(best.values())
        if name in LIST_FIELDS or name == "quantities":
            f[name] = outs
            continue
        f[name] = max(outs, key=lambda o: o["confidence"])
        if len({o["value"] for o in outs}) > 1 and (name not in TEXT_FIELDS or len({o["source"] for o in outs}) > 1):
            conflicts[name] = outs      # two sources disagree: rule V11 asks the customer
            # (a descriptive text field only conflicts across different sources: two phrases from one sentence are just the model splitting it)
    return {"group": group, "f": f, "conflicts": conflicts, "unit_missing": sorted(set(unit_missing))}


def expand_quantities(groups: list[dict]) -> list[dict]:
    """Each size x quantity is one line item (spec stage 5)."""
    items = []
    for g in groups:
        qs = g["f"].get("quantities") or [None]
        for i, q in enumerate(qs, 1):
            it = {**g, "f": {k: v for k, v in g["f"].items() if k != "quantities"}, "tier": i}
            if q:
                it["f"]["quantity"] = q
            items.append(it)
    return items


def val(item, name):
    return (item["f"].get(name) or {}).get("value")
