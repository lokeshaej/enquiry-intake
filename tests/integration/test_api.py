from fastapi.testclient import TestClient

from enquiry_intake.api.app import create_app
from integration.test_pipeline import S04, S04_TEXT, responder
from fakes import make_eml


def client(make_rt, tmp_path):
    fn, st = responder(S04); rt, _ = make_rt(fn)
    ref = rt.pipeline.process_file(make_eml(tmp_path / "s04.eml", "Enquiry for handle bags", S04_TEXT, "kavya@brewhouse.example", "<s04@x>"))["ref"]
    return TestClient(create_app(rt)), rt, ref


def test_review_screen_shows_value_beside_source_with_confidence(make_rt, tmp_path):
    cl, rt, ref = client(make_rt, tmp_path)
    page = cl.get(f"/review/{ref}").text
    assert "250 mm wide, 330 mm tall" in page and "mail body" in page and "0.95" in page and "missing_gusset" in page
    assert ref in cl.get("/review").text and cl.get("/review/NOPE").status_code == 404


def test_correct_then_ready_and_list_and_metrics(make_rt, tmp_path):
    cl, rt, ref = client(make_rt, tmp_path)
    assert cl.get("/enquiries", params={"status": "AWAITING_CUSTOMER"}).json()[0]["ref"] == ref
    r = cl.post(f"/enquiries/{ref}/correct", json={"group": 1, "field": "bottom_gusset", "value": "110", "unit": "mm", "by": "anita"})
    assert r.json()["status"] == "READY"
    m = cl.get("/metrics").json()
    assert m["by_status"] == {"READY": 1} and m["corrections_by_field"] == [{"field": "bottom_gusset", "n": 1}] and m["minutes_to_ready_avg"] is not None
    assert cl.get(f"/enquiries/{ref}").json()["status"] == "READY"
    assert cl.post("/enquiries/ENQ-0/correct", json={"group": 1, "field": "x", "value": "1"}).status_code == 404


def test_approve_held_mail(make_rt, tmp_path):
    cl, rt, ref = client(make_rt, tmp_path)
    name = cl.get("/outbox").json()[0]
    assert cl.post(f"/outbox/{name}/approve").status_code == 200 and cl.get("/outbox").json() == []
    assert rt.db.one("SELECT state FROM clarifications")["state"] == "SENT" and cl.post("/outbox/nope.eml/approve").status_code == 404


def test_health_shows_model_quota(make_rt, tmp_path):
    cl, rt, ref = client(make_rt, tmp_path)
    h = cl.get("/health").json()
    assert h["ok"] and {m["model"] for m in h["models"]} >= {"gemini_flash", "groq_gpt_oss_120b"}
