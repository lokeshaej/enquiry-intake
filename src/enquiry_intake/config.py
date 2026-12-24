"""Loads and VALIDATES config/*.yaml into typed objects. A typo or a missing rule fails at start-up, not in production."""
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field, model_validator

from .settings import get_settings

REQUIRED_RULES = [f"V{n:02d}" for n in list(range(1, 12)) + list(range(20, 26)) + list(range(30, 35))]


class Confidence(BaseModel):
    classify_min: float = 0.80
    bag_type_min: float = 0.80
    field_unsure_below: float = 0.70
    image_max: float = 0.60


class Limits(BaseModel):
    gsm_min: int = 40
    gsm_max: int = 400
    max_colours: int = 6
    pack_min: int = 10
    pack_max: int = 5000
    carton_max_kg: float = 25
    min_order_qty: int = 5000
    size_min_mm: int = 80
    size_max_mm: int = 700
    pallet_max_height_m: float = 2.4
    max_prompt_chars: int = 24000
    max_pages_llm: int = 20


class AiCfg(BaseModel):
    bag_type: Literal["always", "when_code_unsure"] = "when_code_unsure"
    cache: bool = True


class Security(BaseModel):
    max_attachment_mb: int = 25
    zip_depth: int = 2


class DoclingCfg(BaseModel):
    isolate: bool = True
    timeout_s: int = 180


class MailCfg(BaseModel):
    mailboxes: list[str] = []
    sales_address: str
    sales_cc: list[str] = []
    signature: str = "Sales team"
    approval_required: bool = True
    max_rounds: int = 3
    reminder_after_working_days: int = 2
    close_after_working_days: int = 5
    weekend_days: list[int] = [5, 6]
    poll_seconds: int = 90
    ai_wording_for_english: bool = False


class SinkCfg(BaseModel):
    kind: Literal["file", "rest"] = "file"
    rest_url: str = ""


class EnquiryCfg(BaseModel):
    year: int = 2026
    seq_start: int = 101


class RuleCfg(BaseModel):
    severity: Literal["BLOCKING", "WARNING", "INFO"] = "BLOCKING"
    enabled: bool = True


class BagType(BaseModel):
    name: str
    gusset: Literal["yes", "no", "optional"]
    flap: bool
    handle: Literal["none", "twisted", "flat"] = "none"
    layers: Optional[str] = None
    order_unit: Optional[str] = None


class ModelSpec(BaseModel):
    provider: Literal["gemini", "groq"]
    model: str
    rpm: int = 0                 # 0 = no limit
    tpm: int = 0
    rpd: int = 0
    tpd: int = 0
    max_input_tokens: int = 0
    enabled: bool = True


class RouterCfg(BaseModel):
    max_wait_seconds: float = 20
    cooldown_seconds: float = 60
    max_output_tokens: int = 3000
    timeout_s: int = 60


class ModelsCfg(BaseModel):
    models: dict[str, ModelSpec]
    chains: dict[str, list[str]]
    router: RouterCfg = RouterCfg()

    @model_validator(mode="after")
    def _chains_use_known_models(self):
        for task, names in self.chains.items():
            for n in names:
                if n not in self.models:
                    raise ValueError(f"chain '{task}' uses unknown model '{n}'")
        if "default" not in self.chains:
            raise ValueError("models.yaml needs chains.default")
        return self

    def chain(self, task: str) -> list[str]:
        return self.chains.get(task, self.chains["default"])


class AppConfig(BaseModel):
    enquiry: EnquiryCfg = EnquiryCfg()
    confidence: Confidence = Confidence()
    limits: Limits = Limits()
    security: Security = Security()
    ai: AiCfg = AiCfg()
    docling: DoclingCfg = DoclingCfg()
    mail: MailCfg
    sink: SinkCfg = SinkCfg()
    coverage_bands: list[int]
    features: list[str]
    rules: dict[str, RuleCfg]
    bag_types: dict[int, BagType]
    models: ModelsCfg
    templates: dict

    @model_validator(mode="after")
    def _all_spec_rules_present(self):
        missing = [r for r in REQUIRED_RULES if r not in self.rules]
        if missing:
            raise ValueError(f"rules.yaml is missing rules: {missing}")
        if sorted(self.bag_types) != list(range(1, 18)):
            raise ValueError("bag_types.yaml must define bag types 1 to 17")
        return self

    def rule(self, rid: str) -> Optional[RuleCfg]:
        r = self.rules.get(rid)
        return r if r and r.enabled else None


def _y(path: Path) -> dict:
    return yaml.safe_load(path.read_text("utf-8"))


def load_config(config_dir: Path | None = None) -> AppConfig:
    d = Path(config_dir or get_settings().config_dir)
    app, mod, rul, bag, tpl = (_y(d / f) for f in ("app.yaml", "models.yaml", "rules.yaml", "bag_types.yaml", "templates.yaml"))
    return AppConfig(**app, rules=rul["rules"], bag_types=bag["bag_types"], models=mod, templates=tpl)


@lru_cache
def get_config() -> AppConfig:
    return load_config()
