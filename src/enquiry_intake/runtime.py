"""Wires everything together from settings + config. The CLI, the API and the tests all build the pipeline here."""
from dataclasses import dataclass
from pathlib import Path

from .config import AppConfig, get_config
from .documents.reader import DocumentReader
from .llm.cache import LLMCache
from .llm.quota import QuotaManager
from .llm.router import Router
from .mail.outbox import FileOutbox, SmtpSender
from .pipeline import IntakePipeline
from .settings import Settings, get_settings
from .sinks import make_sink
from .storage.db import Database


@dataclass
class Runtime:
    settings: Settings
    cfg: AppConfig
    db: Database
    quota: QuotaManager
    router: Router
    outbox: FileOutbox
    pipeline: IntakePipeline


def build_runtime(settings: Settings | None = None, cfg: AppConfig | None = None, runtime_dir: Path | None = None, router=None, reader=None, db=None) -> Runtime:
    settings = settings or get_settings()
    cfg = cfg or get_config()
    runtime_dir = Path(runtime_dir or settings.runtime_dir)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    db = db or Database(runtime_dir / "intake.db")
    quota = QuotaManager(db)
    cache = LLMCache(settings.runtime_dir / "llm_cache.db") if cfg.ai.cache else None      # shared across runtime dirs: evaluation re-runs are free
    router = router or Router(cfg.models, quota, settings, db, cache=cache)
    outbox = FileOutbox(runtime_dir, cfg, SmtpSender(settings))
    pipe = IntakePipeline(cfg, db, router, reader or DocumentReader(cfg), outbox, make_sink(cfg, runtime_dir), runtime_dir, settings)
    return Runtime(settings, cfg, db, quota, router, outbox, pipe)
