import os
import sys
from pathlib import Path

os.environ["LANGSMITH_TRACING"] = "false"          # tests never talk to LangSmith or any model API
for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "LANGSMITH_API_KEY"):
    os.environ[k] = ""
import tempfile
os.environ["ENQUIRY_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="intake_test_")
sys.path.insert(0, str(Path(__file__).parent))

import pytest

from enquiry_intake.config import load_config
from enquiry_intake.documents.reader import DocumentReader
from enquiry_intake.runtime import build_runtime
from enquiry_intake.settings import get_settings
from enquiry_intake.storage.db import Database
from fakes import FakeRouter


@pytest.fixture
def cfg():
    return load_config()


@pytest.fixture
def db():
    return Database()


@pytest.fixture
def make_rt(tmp_path, cfg):
    """Runtime with a FAKE router and a STUB Docling. Returns a factory so tests can set approval, router answers and the Docling text."""
    def factory(responder=None, docling_text="Paper: 80 GSM food grade brown kraft", approval=True, convert=None):
        c = cfg.model_copy(deep=True)
        c.mail.approval_required = approval
        c.docling.isolate = False
        fake = FakeRouter(responder or (lambda *a: {}))
        rd = DocumentReader(c, convert=convert or (lambda p: [(None, docling_text, None)]))
        rt = build_runtime(settings=get_settings(), cfg=c, runtime_dir=tmp_path / "rt", router=fake, reader=rd)
        return rt, fake
    return factory
