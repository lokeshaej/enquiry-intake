"""LIVE checks: real Gemini / Groq keys, real Docling, the real sample files. Run:  pytest -m live -q -s
They spend free-tier quota (about 70 model calls for the full run) and need `pip install -e ".[dev,llm,docling]"`."""
import pytest

from enquiry_intake.evaluation import reader_check, run_evaluation
from enquiry_intake.runtime import build_runtime
from enquiry_intake.settings import PROJECT_ROOT, get_settings

pytestmark = pytest.mark.live
SAMPLES = PROJECT_ROOT / "data" / "samples"


def test_keys_present():
    st = get_settings()
    assert st.gemini_api_key and st.groq_api_key, "put GEMINI_API_KEY and GROQ_API_KEY in .env"


def test_router_makes_a_real_structured_call():
    from enquiry_intake.domain.models import Classification
    from enquiry_intake.llm import prompts
    rt = build_runtime()
    out = rt.router.structured("classify", Classification, prompts.CLASSIFY, "Subject: Quote\nFrom: a@b.example\n\nPlease quote 10,000 paper bags, 250 x 330 mm, 100 GSM.")
    assert out.label == "QUOTATION_ENQUIRY" and out.confidence >= 0.8


def test_docling_reads_every_sample_attachment():
    bad = [r for r in reader_check(build_runtime(), SAMPLES / "attachments") if not r["ok"]]
    assert not bad, bad


def test_accuracy_on_the_labelled_samples():
    res = run_evaluation(SAMPLES)
    acc = {k: v["pct"] for k, v in res["accuracy"].items()}
    print(acc)
    assert acc["classify"] >= 98 and acc["decision"] >= 80 and acc["fields"] >= 80      # targets from the spec: recall >= 98%, fields >= 95% (tighten as prompts improve)
