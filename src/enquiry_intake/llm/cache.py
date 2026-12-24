"""Answer cache: identical model input (same prompt version, task, schema and text) returns the stored answer.
Saves free-tier quota: re-running the evaluation or the tests costs nothing, and an interrupted evaluation resumes where it stopped."""
import hashlib
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional, Type

from pydantic import BaseModel


class LLMCache:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, task TEXT, output TEXT, at TEXT)")
        self.lock = threading.Lock()

    @staticmethod
    def key(prompt_version: str, task: str, schema: Type[BaseModel], system: str, user: str) -> str:
        return hashlib.sha256(f"{prompt_version}|{task}|{schema.__name__}|{system}|{user}".encode()).hexdigest()

    def get(self, key: str, schema: Type[BaseModel]) -> Optional[BaseModel]:
        with self.lock:
            r = self.conn.execute("SELECT output FROM cache WHERE key=?", (key,)).fetchone()
        return schema.model_validate_json(r[0]) if r else None

    def put(self, key: str, task: str, obj: BaseModel):
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?,?)", (key, task, obj.model_dump_json(), datetime.now().isoformat(timespec="seconds")))
            self.conn.commit()
