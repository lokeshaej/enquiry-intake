"""Environment settings (.env): API keys, paths, LangSmith. Business settings live in config/*.yaml (see config.py)."""
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

from dotenv import find_dotenv, load_dotenv
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    gemini_api_key: Optional[str] = Field(None, validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    groq_api_key: Optional[str] = Field(None, validation_alias=AliasChoices("GROQ_API_KEY"))
    langsmith_tracing: bool = Field(False, validation_alias=AliasChoices("LANGSMITH_TRACING"))
    langsmith_api_key: Optional[str] = Field(None, validation_alias=AliasChoices("LANGSMITH_API_KEY"))
    langsmith_project: str = Field("enquiry-intake", validation_alias=AliasChoices("LANGSMITH_PROJECT"))
    config_dir: Path = Field(PROJECT_ROOT / "config", validation_alias=AliasChoices("ENQUIRY_CONFIG_DIR"))
    runtime_dir: Path = Field(PROJECT_ROOT / "data" / "runtime", validation_alias=AliasChoices("ENQUIRY_RUNTIME_DIR"))
    imap_host: str = "imap.gmail.com"
    imap_user: Optional[str] = None
    imap_password: Optional[str] = None
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None

    @property
    def tracing_on(self) -> bool:
        return self.langsmith_tracing and bool(self.langsmith_api_key)

    @property
    def db_path(self) -> Path:
        return self.runtime_dir / "intake.db"


@lru_cache
def get_settings() -> Settings:
    load_dotenv(find_dotenv(usecwd=True))          # puts .env into os.environ: LangChain / LangSmith read it from there
    st = Settings()
    if os.environ.get("LANGSMITH_TRACING", "").lower() == "true" and not os.environ.get("LANGSMITH_API_KEY"):
        os.environ["LANGSMITH_TRACING"] = "false"   # no key, no tracing (avoids connection errors)
    for p in (st.config_dir, st.runtime_dir):
        p = Path(p)
    st.runtime_dir = Path(st.runtime_dir)
    st.config_dir = Path(st.config_dir)
    if not st.config_dir.is_absolute():
        st.config_dir = (Path.cwd() / st.config_dir) if (Path.cwd() / st.config_dir).exists() else PROJECT_ROOT / st.config_dir
    if not st.runtime_dir.is_absolute():
        st.runtime_dir = Path.cwd() / st.runtime_dir
    st.runtime_dir.mkdir(parents=True, exist_ok=True)
    return st
