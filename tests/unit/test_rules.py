import pytest

from enquiry_intake.rules.engine import check_item, run_rules, unsure_fields
from enquiry_intake.stages import bag_type as B, normalise as N
from fakes import c


def build(cfg, **over):
    raw = {"length": [c(300, "x", "mm")], "width": [c(220, "x", "mm")], "gsm": [c(70, "x")], "quantities": [c(50000, "x")], "print_colours": [c(0, "x")],
           "bag_type_phrase": [c("flat bottom bag with flap", "x")], "flap": [c(40, "x", "mm")], "packing_mode": [c("carton", "x")], "pack_size": [c(500, "x")]}
    raw.update(over)
    return [B.assign_type(i, cfg) for i in N.expand_quantities([N.normalise_group(raw, 1)])]


def fired(cfg, **over):
    return {r["rule"] for r in run_rules(build(cfg, **over), cfg, {"company": "X"})}


def test_clean_item_passes_every_rule(cfg):
    assert fired(cfg) == set()


@pytest.mark.parametrize("over,rule", [
    ({"gsm": []}, "V01"), ({"quantities": []}, "V01"), ({"print_colours": []}, "V01"),
    ({"bag_type_phrase": []}, "V02"), ({"flap": []}, "V03"),
    ({"side_gusset": [c(50, "x", "mm")]}, "V04"), ({"bag_type_phrase": [c("square bottom bag", "x")], "flap": [], "bottom_gusset": [c(300, "x", "mm")]}, "V05"),
    ({"features": [c("tear tape", "x"), c("U notch", "x")]}, "V06"), ({"gsm": [c(500, "x")]}, "V07"), ({"length": [c(20, "x", "mm")]}, "V08"),
    ({"quantities": [c(1000, "x")]}, "V09"), ({"gsm": [c(70, "x"), c(80, "y")]}, "V11"),
    ({"print_colours": [], "print_sides": [c(1, "x")]}, "V20"), ({"print_colours": [c(7, "x")]}, "V21"), ({"print_colours": [c(2, "x")]}, "V22"),
    ({"print_colours": [c(2, "x")], "print_coverage_pct": [c(30, "x")]}, "V23"),
    ({"print_colours": [c(2, "x")], "print_coverage_pct": [c(30, "x")], "print_sides": [c(1, "x")], "ink_names": [c("P1", "x"), c("P2", "x"), c("P3", "x")]}, "V24"),
    ({"pack_size": [c(8000, "x")]}, "V30"), ({"packing_mode": []}, "V31"), ({"pack_size": [c(5000, "x")]}, "V32"),
    ({"pallet": [c("Euro pallet, max height 2.6 m", "x")]}, "V33"), ({"packing_mode": [c("bundle", "x")], "pack_size": []}, "V34"),
    ({"length": [c(300, "x")]}, "U01"), ({"size_unlabelled": [c("300 x 400", "x", "mm")], "length": [], "width": []}, "U02")])
def test_each_rule_fires(cfg, over, rule):
    assert rule in fired(cfg, **over)


def test_unlisted_feature_is_a_warning_and_listed_one_is_not(cfg):
    r = [x for x in run_rules(build(cfg, features=[c("tear tape", "x"), c("U notch", "x")]), cfg) if x["rule"] == "V06"]
    assert len(r) == 1 and r[0]["severity"] == "WARNING" and r[0]["params"]["features"] == ["U notch"]       # tear tape is fine


def test_severity_and_on_off_come_from_config(cfg):
    c2 = cfg.model_copy(deep=True)
    c2.rules["V06"].severity = "BLOCKING"; c2.rules["V07"].enabled = False
    assert {r["rule"]: r["severity"] for r in run_rules(build(c2, features=[c("U notch", "x")], gsm=[c(500, "x")]), c2)}.get("V06") == "BLOCKING"
    assert "V07" not in {r["rule"] for r in run_rules(build(c2, gsm=[c(500, "x")]), c2)}


def test_limits_come_from_config(cfg):
    c2 = cfg.model_copy(deep=True); c2.limits.min_order_qty = 100000
    assert "V09" in {r["rule"] for r in run_rules(build(c2), c2)}


def test_unsure_values_listed(cfg):
    assert unsure_fields(build(cfg, gsm=[c(70, "x", conf=0.4)]), cfg) == ["item 1: gsm"]


def test_missing_company_is_a_warning(cfg):
    r = run_rules(build(cfg), cfg, {"company": None})
    assert any(x["rule"] == "U03" and x["severity"] == "WARNING" for x in r)
