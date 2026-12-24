"""Where a READY enquiry goes. The spec ends the module here: 'treat the receiving system as a simple REST endpoint or queue'."""
import json
from pathlib import Path

import httpx

from .config import AppConfig


class FileSink:
    def __init__(self, folder: Path):
        self.dir = Path(folder) / "ready"; self.dir.mkdir(parents=True, exist_ok=True)

    def send(self, record: dict) -> str:
        p = self.dir / f"{record['ref']}{'_partial' if record.get('partial') else ''}.json"
        p.write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str), "utf-8")
        return str(p)


class RestSink:
    def __init__(self, url: str, client: httpx.Client | None = None, retries: int = 3):
        self.url, self.client, self.retries = url, client or httpx.Client(timeout=15), retries

    def send(self, record: dict) -> str:
        last = None
        for _ in range(self.retries):
            try:
                r = self.client.post(self.url, json=json.loads(json.dumps(record, default=str)))
                r.raise_for_status()
                return f"POST {self.url} -> {r.status_code}"
            except Exception as e:                                             # noqa: BLE001
                last = e
        raise RuntimeError(f"REST sink failed: {last}")


def make_sink(cfg: AppConfig, runtime: Path):
    return RestSink(cfg.sink.rest_url) if cfg.sink.kind == "rest" and cfg.sink.rest_url else FileSink(runtime)
