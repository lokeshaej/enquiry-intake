"""Review screen and admin API (FastAPI). The review screen shows every extracted value next to the place it came from (file, page,
quoted text), with confidence and warnings. A person can correct a value or the bag type, approve held mails, or release complete items."""
import html
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .. import metrics
from ..runtime import Runtime


class Correction(BaseModel):
    group: int
    field: str
    value: str
    unit: Optional[str] = None
    by: str = "sales"


def create_app(rt: Runtime) -> FastAPI:
    app = FastAPI(title="Enquiry intake")

    @app.get("/health")
    def health():
        return {"ok": True, "models": rt.quota.snapshot(rt.cfg.models.models)}

    @app.get("/metrics")
    def get_metrics():
        return metrics.collect(rt.db)

    @app.get("/enquiries")
    def list_enquiries(status: Optional[str] = None):
        return [{k: e[k] for k in ("ref", "status", "subject", "rounds", "note")} | {"customer": (e["customer"] or {}).get("email")} for e in rt.db.list_enquiries(status)]

    @app.get("/enquiries/{ref}")
    def get_enquiry(ref: str):
        e = rt.db.get_enquiry(ref)
        if not e:
            raise HTTPException(404, "unknown enquiry")
        return e

    @app.post("/enquiries/{ref}/correct")
    def correct(ref: str, c: Correction):
        if not rt.db.get_enquiry(ref):
            raise HTTPException(404, "unknown enquiry")
        rep = rt.pipeline.correct(ref, c.group, c.field, c.value, c.unit, c.by)
        return {"status": rep["status"], "rules": rep["rules"]}

    @app.post("/enquiries/{ref}/release")
    def release(ref: str):
        return rt.pipeline.release_complete_items(ref)

    @app.get("/outbox")
    def outbox():
        return rt.outbox.list_pending()

    @app.post("/outbox/{name}/approve")
    def approve(name: str):
        if name not in rt.outbox.list_pending():
            raise HTTPException(404, "no such pending mail")
        out = rt.outbox.approve(name)
        rt.db.run("UPDATE clarifications SET state='SENT' WHERE file=?", (name,))
        return {"sent": str(out)}

    @app.get("/review", response_class=HTMLResponse)
    def review_list():
        rows = "".join(f"<tr><td><a href='/review/{e['ref']}'>{e['ref']}</a></td><td>{e['status']}</td><td>{html.escape(str(e['subject']))}</td></tr>"
                       for e in rt.db.list_enquiries())
        return f"<h2>Enquiries</h2><table border=1 cellpadding=6><tr><th>ref</th><th>status</th><th>subject</th></tr>{rows}</table>"

    @app.get("/review/{ref}", response_class=HTMLResponse)
    def review_one(ref: str):
        e = rt.db.get_enquiry(ref)
        if not e:
            raise HTTPException(404, "unknown enquiry")
        out = [f"<h2>{ref} <small>{e['status']}</small></h2><p>{html.escape(str(e['subject']))} | {html.escape(str((e['customer'] or {}).get('email')))}</p>"]
        if e.get("suspicious"):
            out.append(f"<p style='color:#b00'><b>Suspicious text found in the files:</b> {html.escape(', '.join(e['suspicious']))}</p>")
        for it in e["items"]:
            out.append(f"<h3>Item {it['group']} (quantity tier {it['tier']}): {html.escape(str(it.get('type_name')))} <small>type confidence {it.get('type_conf')}</small></h3>"
                       "<table border=1 cellpadding=4><tr><th>field</th><th>value</th><th>confidence</th><th>source</th><th>quoted text</th><th>converted from</th></tr>")
            for k, c in it["f"].items():
                for x in (c if isinstance(c, list) else [c]):
                    low = " style='background:#fee'" if x["confidence"] < rt.cfg.confidence.field_unsure_below else ""
                    out.append(f"<tr{low}><td>{k}</td><td>{html.escape(str(x['value']))}</td><td>{x['confidence']:.2f}</td><td>{html.escape(str(x['source']))} p.{x.get('page') or '-'}</td>"
                               f"<td><mark>{html.escape(str(x['raw_text']))}</mark></td><td>{html.escape(str(x.get('normalised_from') or ''))}</td></tr>")
            out.append("</table>")
        out.append("<h3>Rule results</h3><ul>" + "".join(f"<li><b>{r['severity']}</b> {r['rule']} item {r['group']}: {r['key']}</li>" for r in e["rules"] or []) + "</ul>")
        return "".join(out)

    return app
