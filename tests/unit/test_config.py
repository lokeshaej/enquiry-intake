import pytest
import yaml
from pydantic import ValidationError

from enquiry_intake.config import AppConfig, load_config
from enquiry_intake.settings import get_settings


def test_loads_and_has_all_spec_rules_and_17_types(cfg):
    assert sorted(cfg.bag_types) == list(range(1, 18))
    for r in [f"V{n:02d}" for n in list(range(1, 12)) + list(range(20, 26)) + list(range(30, 35))]:
        assert r in cfg.rules
    assert cfg.bag_types[3].gusset == "yes" and cfg.bag_types[1].gusset == "no"      # YAML "yes"/"no" are strings, not booleans


def test_severities_match_the_spec(cfg):
    assert cfg.rules["V06"].severity == "WARNING" and cfg.rules["V03"].severity == "BLOCKING"
    assert cfg.rule("V25") is None                                                   # disabled and documented


def test_missing_rule_fails_at_startup(tmp_path):
    d = tmp_path / "c"; d.mkdir()
    for f in get_settings().config_dir.glob("*.yaml"):
        (d / f.name).write_text(f.read_text("utf-8"), "utf-8")
    y = yaml.safe_load((d / "rules.yaml").read_text()); del y["rules"]["V11"]
    (d / "rules.yaml").write_text(yaml.dump(y))
    with pytest.raises(ValidationError):
        load_config(d)


def test_chain_with_unknown_model_fails(tmp_path):
    d = tmp_path / "c"; d.mkdir()
    for f in get_settings().config_dir.glob("*.yaml"):
        (d / f.name).write_text(f.read_text("utf-8"), "utf-8")
    y = yaml.safe_load((d / "models.yaml").read_text()); y["chains"]["default"].append("nope")
    (d / "models.yaml").write_text(yaml.dump(y))
    with pytest.raises(ValidationError):
        load_config(d)


def test_gemini_first_groq_last_in_every_chain(cfg):
    for name, chain in cfg.models.chains.items():
        providers = [cfg.models.models[m].provider for m in chain]
        assert providers[0] == "gemini" and providers == sorted(providers, key=lambda p: p != "gemini"), name   # all Gemini first, then Groq
