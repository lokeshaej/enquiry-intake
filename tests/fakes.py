"""Test doubles: FakeRouter (canned answers per task) and FakeChat (a scripted chat model for testing the real Router)."""
import io
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace


def c(value, quote, unit=None, source="mail body", conf=0.95, page=None):
    return {"value": str(value), "unit": unit, "quote": quote, "source": source, "confidence": conf}


class FakeRouter:
    def __init__(self, responder):
        self.responder, self.calls, self.context = responder, [], {}

    def structured(self, task, schema, system, user, accept=None):
    #def structured(self, task, schema, system, user):
        self.calls.append(task)
        out = self.responder(task, schema, system, user)
        if out is None:
            raise RuntimeError("no canned answer for " + task)
        if isinstance(out, Exception):
            raise out
        return out if isinstance(out, schema) else schema.model_validate(out)


def make_eml(path, subject, body, frm="a@x.example", mid="<m1@x>", reply_to=None, atts=(), extra_headers=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = frm, "sales@paperbags.example", subject, mid
    if reply_to:
        m["In-Reply-To"] = reply_to
    for k, v in (extra_headers or {}).items():
        m[k] = v
    m.set_content(body)
    for name, data in atts:
        m.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    Path(path).write_bytes(bytes(m))
    return Path(path)


class FakeStructured:
    def __init__(self, script, usage):
        self.script, self.usage = script, usage

    def invoke(self, msgs, config=None):
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return {"raw": SimpleNamespace(usage_metadata=self.usage, content=""), "parsed": step.get("parsed"), "parsing_error": step.get("error")}


class FakeChat:
    """with_structured_output(...).invoke follows `script` (items: Exception | {"parsed": obj} | {"error": "..."}); plain invoke follows `json_script`."""
    def __init__(self, script=None, json_script=None, usage=None):
        self.script, self.json_script = list(script or []), list(json_script or [])
        self.usage = usage or {"input_tokens": 100, "output_tokens": 20}
        self.calls = 0

    def with_structured_output(self, schema, include_raw=True):
        self.calls += 1
        return FakeStructured(self.script, self.usage)

    def invoke(self, msgs, config=None):
        self.calls += 1
        step = self.json_script.pop(0)
        if isinstance(step, Exception):
            raise step
        return SimpleNamespace(content=step, usage_metadata=self.usage)


def plain_pdf() -> bytes:
    from pypdf import PdfWriter
    w = PdfWriter(); w.add_blank_page(100, 100); b = io.BytesIO(); w.write(b); return b.getvalue()


def encrypted_pdf() -> bytes:
    from pypdf import PdfWriter
    w = PdfWriter(); w.add_blank_page(100, 100); w.encrypt("pw"); b = io.BytesIO(); w.write(b); return b.getvalue()
