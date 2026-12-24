"""The model router: tries Gemini models first, then Groq, always inside the free-tier limits (quota.py).
Each call uses TOOL CALLING (structured output with a strict pydantic schema). If the model's answer does not fit the schema,
we retry once in plain JSON mode with the error message. A 429 (rate limit) puts that model on cooldown and moves to the next one.
Everything is logged to the ai_calls table (model, tokens, latency, ok / error) and traced in LangSmith (nested runs)."""
import hashlib
import json
import re
import time
import warnings
from typing import Any, Callable, Optional, Type

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.output_parsers import JsonOutputParser
from pydantic import BaseModel, ValidationError

from ..config import ModelSpec, ModelsCfg
from ..settings import Settings
from .cache import LLMCache
from .prompts import PROMPT_VERSION
from .quota import QuotaManager, estimate_tokens


def _richness(result) -> int:
    """How much an answer holds: the number of non-empty fields over all its items (0 for answers without items)."""
    try:
        return sum(1 for it in getattr(result, "items", []) for v in it.model_dump().values() if v)
    except Exception:                                   # noqa: BLE001
        return 0


class LLMUnavailable(Exception):
    """Every model in the chain was skipped or failed (limits used up, keys missing, outages)."""


class SchemaFailure(Exception):
    """The models answered, but never in the required shape."""


def is_rate_limit(e: Exception) -> bool:
    s = f"{type(e).__name__} {e}".lower()
    return any(k in s for k in ("429", "rate limit", "ratelimit", "resource_exhausted", "resourceexhausted", "quota", "too many requests"))


def is_shape_error(e: Exception) -> bool:
    """The provider refused the tool call itself (wrong tool name, invalid arguments). Same as a bad answer shape: retry once in JSON mode."""
    s = str(e).lower()
    return any(k in s for k in ("tool call validation failed", "tool_use_failed", "was not in request.tools", "failed to call a function", "failed to generate json",
                                "malformed_function_call", "invalid_argument"))


def retry_after(e: Exception, default: float) -> float:
    m = re.search(r"(?:retry|try again)[^0-9]{0,20}(\d+(?:\.\d+)?)\s*(ms|s|sec|seconds|m)?", str(e), re.I)
    if not m:
        return default
    v = float(m.group(1)); unit = (m.group(2) or "s").lower()
    return v / 1000 if unit == "ms" else v * 60 if unit == "m" else v


def build_chat_model(spec: ModelSpec, cfg_timeout: int, settings: Settings):
    """Create the LangChain chat model for one registry entry. temperature 0: same answer every time."""
    warnings.filterwarnings("ignore", message=".*fixed sampling defaults.*")      # some new Gemini models ignore temperature: harmless
    if spec.provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=spec.model, google_api_key=settings.gemini_api_key, temperature=0, max_retries=0, timeout=cfg_timeout)
    from langchain_groq import ChatGroq
    return ChatGroq(model=spec.model, api_key=settings.groq_api_key, temperature=0, max_retries=0, timeout=cfg_timeout)


class Router:
    def __init__(self, cfg: ModelsCfg, quota: QuotaManager, settings: Settings, db=None,
                 factory: Optional[Callable[[ModelSpec], Any]] = None, sleep: Callable[[float], None] = time.sleep,
                 cache: Optional[LLMCache] = None):
        self.cfg, self.quota, self.settings, self.db, self.sleep = cfg, quota, settings, db, sleep
        self.factory = factory or (lambda spec: build_chat_model(spec, cfg.router.timeout_s, settings))
        self.cache = cache
        self._chats: dict[str, Any] = {}
        self.context: dict[str, Any] = {}          # ref / message_id of the mail being processed (set by the pipeline)

    # ------------------------------------------------------------------ public
    def structured(self, task: str, schema: Type[BaseModel], system: str, user: str, accept=None) -> BaseModel:
    #def structured(self, task: str, schema: Type[BaseModel], system: str, user: str) -> BaseModel:
        key = LLMCache.key(PROMPT_VERSION, task, schema, system, user) if self.cache else None
        if key and (hit := self.cache.get(key, schema)) is not None:
            if self.db:
                self.db.log_ai_call(ref=self.context.get("ref"), message_id=self.context.get("message_id"), task=task, provider="cache", model="cache", fallback_index=-1,
                                    attempt="cache", latency_ms=0, in_tokens=0, out_tokens=0, ok=1, error=None, input_hash=key[:16], input_chars=len(system) + len(user),
                                    output_json=hit.model_dump_json(), prompt_version=PROMPT_VERSION, confidence=getattr(hit, "confidence", None))
            return hit
        """result = self._structured(task, schema, system, user)
        if key:
            self.cache.put(key, task, result)
        return result"""
        result = self._structured(task, schema, system, user, accept)
        if key and (accept is None or accept(result)):          # a thin answer is never cached
            self.cache.put(key, task, result)
        return result

    def _structured(self, task: str, schema: Type[BaseModel], system: str, user: str, accept=None) -> BaseModel:
        names, skipped, errors, thin = self.cfg.chain(task), [], [], None
    #def _structured(self, task: str, schema: Type[BaseModel], system: str, user: str) -> BaseModel:
     #   names, skipped, errors = self.cfg.chain(task), [], []
        for idx, name in enumerate(names):
            spec = self.cfg.models[name]
            why = self._unusable(spec)
            if why:
                skipped.append(f"{name}: {why}"); continue
            est = estimate_tokens(system + user) + self.cfg.router.max_output_tokens
            if spec.max_input_tokens and estimate_tokens(system + user) > spec.max_input_tokens:
                skipped.append(f"{name}: input too long for this model"); continue
            v = self.quota.check(name, spec, est)
            if not v.ok:
                skipped.append(f"{name}: {v.reason}"); continue
            if v.wait > self.cfg.router.max_wait_seconds:
                skipped.append(f"{name}: would have to wait {v.wait:.0f}s"); continue
            if v.wait > 0:
                self.sleep(v.wait)
            self.quota.record(name, est)
            try:
                result, usage = self._call(name, spec, idx, task, schema, system, user)
                #self.quota.adjust(name, est, usage.get("total"))
                #return result
                self.quota.adjust(name, est, usage.get("total"))
                if accept is not None and not accept(result):
                    thin = result if thin is None or _richness(result) > _richness(thin) else thin      # keep the fullest thin answer, not the first
                    errors.append(f"{name}: answer looked incomplete, trying the next model")
                    continue
                return result
            except SchemaFailure as e:
                errors.append(f"{name}: schema failure ({e})")
            except Exception as e:                       # noqa: BLE001  any provider error moves us to the next model
                if is_rate_limit(e):
                    self.quota.cool(name, retry_after(e, self.cfg.router.cooldown_seconds))
                    errors.append(f"{name}: rate limited")
                else:
                    errors.append(f"{name}: {type(e).__name__}: {str(e)[:150]}")
        #detail = "; ".join(errors + skipped) or "no model configured"
        if thin is not None:
            return thin
        detail = "; ".join(errors + skipped) or "no model configured"
        if errors and all("schema failure" in x for x in errors) and not skipped:
            raise SchemaFailure(detail)
        raise LLMUnavailable(detail)

    # ------------------------------------------------------------------ internals
    def _unusable(self, spec: ModelSpec) -> Optional[str]:
        if not spec.enabled:
            return "disabled"
        key = self.settings.gemini_api_key if spec.provider == "gemini" else self.settings.groq_api_key
        return None if key else f"no {spec.provider.upper()}_API_KEY"

    def _chat(self, name: str, spec: ModelSpec):
        if name not in self._chats:
            self._chats[name] = self.factory(spec)
        return self._chats[name]

    def _call(self, name, spec, idx, task, schema, system, user):
        chat = self._chat(name, spec)
        msgs = [SystemMessage(content=system), HumanMessage(content=user)]
        meta = {"run_name": task, "tags": [task, spec.provider], "metadata": {"model": spec.model, "fallback_index": idx, "prompt_version": PROMPT_VERSION}}
        ihash = hashlib.sha1((system + user).encode()).hexdigest()[:16]
        usage = {"in": 0, "out": 0, "total": 0}
        last_err = ""
        for attempt in ("tool_calling", "json_retry"):
            t0 = time.time()
            try:
                if attempt == "tool_calling":
                    out = chat.with_structured_output(schema, include_raw=True).invoke(msgs, config=meta)
                    raw, parsed, perr = out.get("raw"), out.get("parsed"), out.get("parsing_error")
                    self._usage(usage, raw)
                    if parsed is None or perr:
                        raise ValueError(f"no valid tool call: {perr or 'empty'}")
                    obj = parsed if isinstance(parsed, schema) else schema.model_validate(parsed)
                else:
                    hint = (f"\n\nYour previous reply did not fit the required format ({last_err[:200]}). Reply with ONLY one JSON object "
                            f"that matches this JSON schema:\n{json.dumps(schema.model_json_schema())[:6000]}")
                    raw = chat.invoke(msgs + [HumanMessage(content=hint)], config={**meta, "run_name": task + "_json_retry"})
                    self._usage(usage, raw)
                    obj = schema.model_validate(JsonOutputParser().parse(raw.content if isinstance(raw.content, str) else json.dumps(raw.content)))
                self._log(task, spec, idx, attempt, t0, usage, True, None, ihash, len(system) + len(user), obj)
                return obj, usage
            except (ValueError, ValidationError, TypeError) as e:           # shape problems: retry once in JSON mode
                last_err = str(e)
                self._log(task, spec, idx, attempt, t0, usage, False, last_err[:300], ihash, len(system) + len(user), None)
                if attempt == "json_retry":
                    raise SchemaFailure(last_err[:200])
            except Exception as e:                                           # provider errors (429, outage): next model
                self._log(task, spec, idx, attempt, t0, usage, False, f"{type(e).__name__}: {str(e)[:300]}", ihash, len(system) + len(user), None)
                if attempt == "tool_calling" and is_shape_error(e):          # the provider rejected the tool call itself: try plain JSON mode once
                    last_err = str(e)
                    continue
                raise
        raise SchemaFailure(last_err)

    @staticmethod
    def _usage(acc: dict, raw):
        um = getattr(raw, "usage_metadata", None) or {}
        acc["in"] += um.get("input_tokens", 0); acc["out"] += um.get("output_tokens", 0)
        acc["total"] = acc["in"] + acc["out"] or None

    def _log(self, task, spec, idx, attempt, t0, usage, ok, err, ihash, in_chars, obj):
        if not self.db:
            return
        conf = getattr(obj, "confidence", None) if obj is not None else None
        self.db.log_ai_call(ref=self.context.get("ref"), message_id=self.context.get("message_id"), task=task, provider=spec.provider, model=spec.model,
                            fallback_index=idx, attempt=attempt, latency_ms=int((time.time() - t0) * 1000), in_tokens=usage["in"], out_tokens=usage["out"],
                            ok=int(ok), error=err, input_hash=ihash, input_chars=in_chars, prompt_version=PROMPT_VERSION, confidence=conf,
                            output_json=obj.model_dump_json() if obj is not None else None)
