import json

import pytest

from enquiry_intake.config import ModelSpec
from enquiry_intake.domain.models import Classification
from enquiry_intake.llm.quota import QuotaManager
from enquiry_intake.llm.router import LLMUnavailable, Router, SchemaFailure, is_rate_limit, retry_after
from enquiry_intake.settings import Settings
from fakes import FakeChat


class Clock:
    def __init__(self): self.t = 1_000_000.0
    def __call__(self): return self.t


def spec(**kw):
    return ModelSpec(**{"provider": "gemini", "model": "m", **kw})


# ------------------------------------------------------------------ quota
def test_rpm_wait_then_ok():
    clk = Clock(); q = QuotaManager(clock=clk); s = spec(rpm=2)
    for _ in range(2): q.record("m", 10)
    v = q.check("m", s, 10)
    assert v.ok and 55 < v.wait <= 61
    clk.t += 61
    assert q.check("m", s, 10).wait == 0


def test_daily_request_limit_exhausts(db):
    q = QuotaManager(db, clock=Clock()); s = spec(rpd=3)
    for _ in range(3): q.record("m", 5)
    v = q.check("m", s, 5)
    assert not v.ok and "daily" in v.reason


def test_daily_counter_survives_restart(db):
    clk = Clock(); QuotaManager(db, clock=clk).record("m", 100)
    assert QuotaManager(db, clock=clk)._day_usage("m") == (1, 100)


def test_tpm_too_big_and_waits_for_window():
    clk = Clock(); q = QuotaManager(clock=clk); s = spec(tpm=1000)
    assert not q.check("m", s, 2000).ok
    q.record("m", 800)
    assert 0 < q.check("m", s, 500).wait <= 61


def test_tpd_limit():
    q = QuotaManager(clock=Clock()); s = spec(tpd=1000); q.record("m", 900)
    assert not q.check("m", s, 200).ok


def test_cooldown_after_429_and_adjust():
    clk = Clock(); q = QuotaManager(clock=clk); q.cool("m", 30)
    assert 29 < q.check("m", spec(), 1).wait <= 30
    q.record("x", 500); q.adjust("x", 500, 120)
    assert q.window["x"][-1][1] == 120


def test_error_helpers():
    assert is_rate_limit(RuntimeError("429 RESOURCE_EXHAUSTED")) and not is_rate_limit(ValueError("bad json"))
    assert retry_after(RuntimeError("Please retry in 12.5s"), 60) == 12.5 and retry_after(RuntimeError("boom"), 60) == 60


# ------------------------------------------------------------------ router
def make_router(cfg, db, chats, keys=("g", "q"), clock=None, sleeps=None):
    c = cfg.model_copy(deep=True)
    st = Settings(GEMINI_API_KEY=keys[0] or None, GROQ_API_KEY=keys[1] or None)
    clk = clock or Clock()
    r = Router(c.models, QuotaManager(db, clock=clk), st, db, factory=lambda s: chats[s.model], sleep=(sleeps.append if sleeps is not None else lambda s: None))
    return r, c


OK = Classification(label="QUOTATION_ENQUIRY", confidence=0.9, reason="r")


def chats_for(cfg, **by_model):
    return {s.model: by_model.get(n, FakeChat([{"parsed": OK}])) for n, s in cfg.models.models.items()}


def test_first_gemini_answers_and_usage_is_logged(cfg, db):
    ch = chats_for(cfg); r, _ = make_router(cfg, db, ch)
    assert r.structured("classify", Classification, "s", "u").label == "QUOTATION_ENQUIRY"
    row = db.one("SELECT * FROM ai_calls")
    assert row["ok"] == 1 and row["fallback_index"] == 0 and row["in_tokens"] == 100 and row["out_tokens"] == 20 and row["provider"] == "gemini" and row["latency_ms"] >= 0


def test_429_cools_model_and_falls_to_next_gemini_then_groq(cfg, db):
    boom = RuntimeError("429 RESOURCE_EXHAUSTED retry in 30s")
    ch = chats_for(cfg, **{n: FakeChat([boom]) for n, sp in cfg.models.models.items() if sp.provider == "gemini"})
    r, c = make_router(cfg, db, ch)
    r.structured("default", Classification, "s", "u")
    used = [x["model"] for x in db.all("SELECT model FROM ai_calls WHERE ok=1")]
    assert used == [c.models.models["groq_gpt_oss_120b"].model]                 # all Gemini rate-limited -> Groq answered
    assert r.quota.cooldown["gemini_flash"] > r.quota.clock()                   # and the limited models are skipped for a while


def test_schema_failure_retries_in_json_mode(cfg, db):
    good = json.dumps({"label": "NOT_BUSINESS", "confidence": 0.9, "reason": "spam"})
    ch = chats_for(cfg, gemini_flash=FakeChat([{"parsed": None, "error": "bad tool call"}], json_script=[good]))
    r, _ = make_router(cfg, db, ch)
    assert r.structured("extract", Classification, "s", "u").label == "NOT_BUSINESS"
    assert [x["attempt"] for x in db.all("SELECT attempt FROM ai_calls ORDER BY id")] == ["tool_calling", "json_retry"]


def test_schema_failure_twice_moves_to_next_model(cfg, db):
    ch = chats_for(cfg, gemini_flash=FakeChat([{"parsed": None, "error": "x"}], json_script=["not json"]))
    r, _ = make_router(cfg, db, ch)
    assert r.structured("extract", Classification, "s", "u").label == "QUOTATION_ENQUIRY"
    assert db.one("SELECT COUNT(*) n FROM ai_calls WHERE ok=0")["n"] == 2


def test_all_models_failing_with_bad_schema_raises_schema_failure(cfg, db):
    bad = lambda: FakeChat([{"parsed": None, "error": "x"}], json_script=["nope"])
    ch = {s.model: bad() for s in cfg.models.models.values()}
    r, _ = make_router(cfg, db, ch)
    with pytest.raises(SchemaFailure):
        r.structured("extract", Classification, "s", "u")


def test_daily_limit_skips_model(cfg, db):
    ch = chats_for(cfg); r, c = make_router(cfg, db, ch)
    for _ in range(c.models.models["gemini_flash"].rpd): r.quota.record("gemini_flash", 10)
    r.structured("extract", Classification, "s", "u")
    assert db.one("SELECT model FROM ai_calls")["model"] == c.models.models["gemini_flash_lite"].model


def test_long_input_skips_small_groq_models(cfg, db):
    boom = RuntimeError("500 outage")
    ch = chats_for(cfg, **{n: FakeChat([boom]) for n, sp in cfg.models.models.items() if sp.provider == "gemini"})
    r, _ = make_router(cfg, db, ch)
    with pytest.raises(LLMUnavailable) as e:
        r.structured("default", Classification, "s", "x" * 60000)               # ~17k tokens: too big for Groq's 8K TPM
    assert "too long" in str(e.value)


def test_missing_keys_are_skipped(cfg, db):
    ch = chats_for(cfg); r, c = make_router(cfg, db, ch, keys=("", "q"))
    r.structured("default", Classification, "s", "u")
    assert db.one("SELECT provider FROM ai_calls")["provider"] == "groq"
    r2, _ = make_router(cfg, db, ch, keys=("", ""))
    with pytest.raises(LLMUnavailable):
        r2.structured("default", Classification, "s", "u")


def test_full_rpm_window_waits_if_short_else_uses_next_model(cfg, db):
    ch = chats_for(cfg); r, c = make_router(cfg, db, ch)
    for _ in range(c.models.models["gemini_flash"].rpm): r.quota.record("gemini_flash", 10)
    r.structured("extract", Classification, "s", "u")                                   # a 60 s wait is longer than max_wait (20 s): next model answers
    assert db.one("SELECT model FROM ai_calls")["model"] == c.models.models["gemini_flash_lite"].model
    sleeps = []
    ch2 = chats_for(cfg); r2, c2 = make_router(cfg, db, ch2, sleeps=sleeps)
    c2.models.router.max_wait_seconds = 100
    for _ in range(c2.models.models["gemini_flash"].rpm): r2.quota.record("gemini_flash", 10)
    r2.structured("extract", Classification, "s", "u")                                  # now it is willing to wait for the first choice
    assert sleeps and 55 < sleeps[0] < 62 and db.all("SELECT model FROM ai_calls ORDER BY id")[-1]["model"] == c2.models.models["gemini_flash"].model


def test_cache_hit_costs_no_quota_and_is_logged(cfg, db, tmp_path):
    from enquiry_intake.llm.cache import LLMCache
    ch = chats_for(cfg); r, c = make_router(cfg, db, ch); r.cache = LLMCache(tmp_path / "c.db")
    r.structured("classify", Classification, "s", "u"); calls_before = sum(x.calls for x in ch.values())
    again = r.structured("classify", Classification, "s", "u")
    assert again.label == "QUOTATION_ENQUIRY" and sum(x.calls for x in ch.values()) == calls_before
    assert db.one("SELECT COUNT(*) n FROM ai_calls WHERE provider='cache'")["n"] == 1
    r.structured("classify", Classification, "s", "different input")                  # different text: a real call again
    assert sum(x.calls for x in ch.values()) > calls_before


def test_provider_tool_validation_error_is_retried_in_json_mode(cfg, db):
    """Groq gpt-oss sometimes calls the tool with the wrong name (400 'was not in request.tools'): that is a shape problem, not an outage."""
    bad = RuntimeError("Error code: 400 - tool call validation failed: attempted to call tool 'classification' which was not in request.tools")
    good = json.dumps({"label": "NOT_BUSINESS", "confidence": 0.9, "reason": "spam"})
    ch = chats_for(cfg, gemini_flash=FakeChat([bad], json_script=[good]))
    r, _ = make_router(cfg, db, ch)
    assert r.structured("extract", Classification, "s", "u").label == "NOT_BUSINESS"
    assert [x["attempt"] for x in db.all("SELECT attempt FROM ai_calls ORDER BY id")] == ["tool_calling", "json_retry"]


def test_404_model_not_found_moves_on_and_is_logged(cfg, db):
    nf = RuntimeError("404 NOT_FOUND: this model is no longer available to new users")
    ch = chats_for(cfg, gemini_flash=FakeChat([nf]))
    r, c = make_router(cfg, db, ch)
    r.structured("extract", Classification, "s", "u")
    rows = db.all("SELECT model, ok, error FROM ai_calls ORDER BY id")
    assert rows[0]["ok"] == 0 and "NOT_FOUND" in rows[0]["error"] and rows[1]["ok"] == 1 and rows[1]["model"] == c.models.models["gemini_flash_lite"].model
