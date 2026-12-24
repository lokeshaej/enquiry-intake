import pytest

from enquiry_intake.stages import bag_type as B, normalise as N
from fakes import FakeRouter, c


def test_units_and_quantities():
    assert N.to_mm(26, "cm") == (260, True) and N.to_mm(10, "inch") == (254, True)
    assert N.to_mm(300, None) == (300, False)                           # no unit: never assumed
    assert N.parse_quantity("30k") == 30000 and N.parse_quantity("1 lakh") == 100000 and N.parse_quantity("1,00,000") == 100000


def test_conflict_tiers_and_conversion_trace():
    g = N.normalise_group({"gsm": [c(70, "70 GSM"), c(80, "80 GSM", source="spec.docx")], "quantities": [c("30k", "30k"), c("60k", "60k")],
                           "width": [c(26, "W 26 cm", "cm")]}, 1)
    assert "gsm" in g["conflicts"] and g["f"]["width"]["value"] == 260 and g["f"]["width"]["normalised_from"] == "cm" and g["f"]["width"]["raw_text"] == "W 26 cm"
    items = N.expand_quantities([g])
    assert [i["f"]["quantity"]["value"] for i in items] == [30000, 60000] and items[0]["f"]["quantity"]["normalised_from"] == "30k"


def test_front_and_back_means_two_sides():
    g = N.normalise_group({"print_sides": [{"value": "both", "quote": "Printing on front and back.", "source": "x", "confidence": .9}]}, 1)
    assert g["f"]["print_sides"]["value"] == 2


@pytest.mark.parametrize("phrase,extra,expected", [
    ("flat bottom paper bags with flap", {}, 1), ("flat bag", {}, 2), ("square bottom bag", {}, 4), ("SOS bag, twisted handle", {"handle_type": "twisted"}, 9),
    ("square bottom with flat handles", {"handle_type": "flat"}, 10), ("W-bottom, no flap", {}, 6), ("V-bottom bag with flap", {}, 7),
    ("Hexagon bag with flap", {}, 13), ("Corrugated mailer bag with peel & seal flap", {}, 8), ("Foil-lined bag", {}, 11), ("something odd", {}, None)])
def test_bag_type_by_code(cfg, phrase, extra, expected):
    raw = {"bag_type_phrase": [c(phrase, phrase)], **{k: [c(v, v)] for k, v in extra.items()}}
    it = B.assign_type(N.expand_quantities([N.normalise_group(raw, 1)])[0], cfg)
    assert it["type_id"] == expected


def test_unlabelled_gusset_resolved_by_shape_or_asked(cfg):
    mk = lambda ph: B.assign_type(N.expand_quantities([N.normalise_group({"bag_type_phrase": [c(ph, ph)] if ph else [], "gusset_unlabelled": [c(100, "G 100", "mm")]}, 1)])[0], cfg)
    assert "bottom_gusset" in mk("square bottom bag")["f"] and "side_gusset" in mk("V-bottom bag with flap")["f"]
    assert "gusset_unlabelled" in mk("")["f"]                            # 'gusset 100' and nothing else: asked, not guessed


def test_ai_and_rules_must_agree(cfg):
    cfg = cfg.model_copy(deep=True); cfg.ai.bag_type = "always"                         # production mode: AI proposes for every item
    raw = {"bag_type_phrase": [c("square bottom bag with twisted handles", "x")], "handle_type": [c("twisted", "x")]}
    mk = lambda: N.expand_quantities([N.normalise_group(raw, 1)])[0]
    agree = B.assign_type(mk(), cfg, FakeRouter(lambda *a: {"bag_type_id": 9, "confidence": 0.95, "reasoning": "r"}))
    clash = B.assign_type(mk(), cfg, FakeRouter(lambda *a: {"bag_type_id": 4, "confidence": 0.95, "reasoning": "r"}))
    down = B.assign_type(mk(), cfg, FakeRouter(lambda *a: RuntimeError("quota")))
    assert agree["type_id"] == 9 and agree["type_conf"] >= 0.9
    assert clash["type_conf"] < cfg.confidence.bag_type_min and "disagree" in clash["type_why"]       # -> review queue
    assert down["type_id"] == 9                                                                         # AI unavailable: rules decide alone


def test_ai_alone_used_only_when_confident(cfg):
    mk = lambda: N.expand_quantities([N.normalise_group({"bag_type_phrase": [c("odd thing", "x")]}, 1)])[0]
    assert B.assign_type(mk(), cfg, FakeRouter(lambda *a: {"bag_type_id": 2, "confidence": 0.9, "reasoning": "r"}))["type_id"] == 2
    assert B.assign_type(mk(), cfg, FakeRouter(lambda *a: {"bag_type_id": 2, "confidence": 0.5, "reasoning": "r"}))["type_id"] is None


def test_ai_bag_type_call_only_when_rules_are_unsure_and_once_per_size(cfg):
    calls = []
    router = FakeRouter(lambda t, s, sy, u: calls.append(t) or {"bag_type_id": 9, "confidence": 0.95, "reasoning": "r"})
    sure = N.expand_quantities([N.normalise_group({"bag_type_phrase": [c("square bottom bag with twisted handles", "x")], "handle_type": [c("twisted", "x")]}, 1)])[0]
    B.assign_type(sure, cfg, router)
    assert calls == []                                                                    # rules are confident: no AI call, no quota spent
    c2 = cfg.model_copy(deep=True); c2.ai.bag_type = "always"
    B.assign_type(N.expand_quantities([N.normalise_group({"bag_type_phrase": [c("square bottom bag with twisted handles", "x")], "handle_type": [c("twisted", "x")]}, 1)])[0], c2, router)
    assert calls == ["bag_type"]
