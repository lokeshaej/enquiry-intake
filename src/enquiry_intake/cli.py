"""Command line.   enquiry-intake --help"""
import json
import time
from pathlib import Path
from typing import Optional

import httpx
import typer

from . import metrics as metrics_mod
from .runtime import build_runtime
from .settings import PROJECT_ROOT, get_settings

app = typer.Typer(help="AI email enquiry intake and validation", no_args_is_help=True)
models_app = typer.Typer(help="Model registry, limits and availability")
app.add_typer(models_app, name="models")
SAMPLES = PROJECT_ROOT / "data" / "samples"


@app.command()
def ping():
    """Check keys, LangSmith and make one real model call through the router (shows which model answered)."""
    st = get_settings(); rt = build_runtime()
    typer.echo(f"GEMINI_API_KEY : {'set' if st.gemini_api_key else 'MISSING'}\nGROQ_API_KEY   : {'set' if st.groq_api_key else 'MISSING'}")
    typer.echo(f"LangSmith      : {'ON, project ' + st.langsmith_project if st.tracing_on else 'off'}")
    from .domain.models import Classification
    from .llm import prompts
    try:
        r = rt.router.structured("classify", Classification, prompts.CLASSIFY, "Subject: test\nFrom: a@b.example\n\nPlease quote 10,000 paper bags.")
        last = rt.db.one("SELECT provider, model, latency_ms, in_tokens, out_tokens, fallback_index FROM ai_calls WHERE ok=1 ORDER BY id DESC LIMIT 1")
        typer.echo(f"model call     : OK label={r.label} via {last['provider']}/{last['model']} (fallback index {last['fallback_index']}, {last['latency_ms']} ms, {last['in_tokens']}+{last['out_tokens']} tokens)")
    except Exception as e:                                                      # noqa: BLE001
        typer.echo(f"model call     : FAIL {type(e).__name__}: {e}"); raise typer.Exit(1)


@models_app.command("list")
def models_list():
    """List the model ids your keys can really use (copy them into config/models.yaml)."""
    st = get_settings()
    if st.gemini_api_key:
        r = httpx.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": st.gemini_api_key, "pageSize": 200}, timeout=30)
        typer.echo("GEMINI (generateContent models):")
        for m in r.json().get("models", []):
            if "generateContent" in m.get("supportedGenerationMethods", []):
                typer.echo(f"  {m['name'].removeprefix('models/'):<40} in={m.get('inputTokenLimit')} out={m.get('outputTokenLimit')}")
    if st.groq_api_key:
        r = httpx.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {st.groq_api_key}"}, timeout=30)
        typer.echo("GROQ:")
        for m in r.json().get("data", []):
            typer.echo(f"  {m['id']:<45} context={m.get('context_window')}")


@models_app.command("probe")
def models_probe(only: Optional[str] = typer.Option(None, help="comma-separated registry names, e.g. gemini_flash,groq_gpt_oss_120b")):
    """Test every configured model ONCE with a tiny tool-calling request. Shows which ids work for your keys (costs 1 request per model)."""
    import time as _t
    from .domain.models import Classification
    from .llm import prompts
    from .llm.router import is_rate_limit
    rt = build_runtime()
    for name, spec in rt.cfg.models.models.items():
        if only and name not in only.split(","):
            continue
        why = rt.router._unusable(spec)
        if why:
            typer.echo(f"{name:<20} {spec.model:<32} SKIPPED ({why})"); continue
        t0 = _t.time(); rt.quota.record(name, 600)
        try:
            out, usage = rt.router._call(name, spec, 0, "probe", Classification, prompts.CLASSIFY, "Subject: Quote\nFrom: a@b.example\n\nPlease quote 10,000 paper bags.")
            typer.echo(f"{name:<20} {spec.model:<32} OK  {out.label} {int((_t.time() - t0) * 1000)} ms, {usage['in']}+{usage['out']} tokens")
        except Exception as e:                                                  # noqa: BLE001
            kind = "RATE LIMITED" if is_rate_limit(e) else "NOT FOUND (wrong id)" if "NOT_FOUND" in str(e) or "404" in str(e) else "FAILED"
            typer.echo(f"{name:<20} {spec.model:<32} {kind}: {str(e)[:160]}")


@models_app.command("status")
def models_status():
    """Today's usage of every configured model against its limits."""
    rt = build_runtime()
    for r in rt.quota.snapshot(rt.cfg.models.models):
        typer.echo(f"{r['model']:<20} {r['provider']:<7} {r['id']:<28} requests {r['requests_today']}/{r['rpd'] or '-'}  tokens {r['tokens_today']}/{r['tpd'] or '-'}  cooldown {r['cooldown_s']}s")


@app.command()
def process(folder: Path = typer.Argument(SAMPLES / "eml"), fresh: bool = typer.Option(False, help="Delete the runtime database first")):
    """Process every .eml in a folder (the working prototype)."""
    st = get_settings()
    if fresh:
        import shutil
        shutil.rmtree(st.runtime_dir, ignore_errors=True); st.runtime_dir.mkdir(parents=True, exist_ok=True)
    rt = build_runtime()
    for f in sorted(Path(folder).glob("*.eml")):
        rep = rt.pipeline.process_file(f)
        (st.runtime_dir / "reports").mkdir(exist_ok=True)
        (st.runtime_dir / "reports" / f"{f.stem}.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False, default=str), "utf-8")
        q = len(rep.get("questions", []))
        typer.echo(f"{f.stem:<8} {rep.get('status', '?'):<18} {rep.get('ref', '-'):<15} {('questions=%d' % q) if q else rep.get('note', rep.get('error', ''))}")


@app.command()
def watch(once: bool = False):
    """PRODUCTION: poll the real mailbox (IMAP / Gmail app password) every poll_seconds. Use only after evaluate is green."""
    from .mail.sources import ImapSource
    rt = build_runtime(); src = ImapSource(rt.settings)
    while True:
        for label, raw in src.fetch():
            rep = rt.pipeline.process_raw(raw, label)
            typer.echo(f"{label} {rep.get('status')} {rep.get('ref', '')}")
        rt.pipeline.run_timers()
        if once:
            break
        time.sleep(rt.cfg.mail.poll_seconds)


@app.command("retry-failed")
def retry_failed():
    """Re-process mails that landed in the dead-letter table (for example after the daily model quota resets)."""
    rt = build_runtime()
    for d in rt.db.all("SELECT * FROM dead_letters WHERE resolved=0"):
        p = Path(d["path"])
        cands = [p] if p.exists() else list((SAMPLES / "eml").glob(p.name))
        raw_row = rt.db.one("SELECT raw_path FROM mails WHERE raw_path LIKE ?", (f"%{p.stem}%",))
        src = cands[0] if cands else (Path(raw_row["raw_path"]) if raw_row else None)
        if not src or not src.exists():
            typer.echo(f"{d['path']}: source not found"); continue
        rt.db.run("DELETE FROM mails WHERE raw_path=?", (str(src),)) if raw_row else None
        rep = rt.pipeline.process_raw(src.read_bytes(), p.name)
        if rep.get("status") not in ("RETRY_LATER", "ERROR"):
            rt.db.run("UPDATE dead_letters SET resolved=1 WHERE id=?", (d["id"],))
        typer.echo(f"{d['path']}: {rep.get('status')}")


@app.command()
def timers(now: Optional[str] = None):
    """Reminder after 2 working days, CLOSED_NO_RESPONSE after 5."""
    from datetime import datetime
    rt = build_runtime()
    typer.echo("\n".join(rt.pipeline.run_timers(datetime.fromisoformat(now) if now else None)) or "nothing to do")


@app.command()
def approve(name: Optional[str] = typer.Argument(None), all_: bool = typer.Option(False, "--all")):
    """Approve held clarification mails (approval_required = true in config/app.yaml)."""
    rt = build_runtime()
    for n in (rt.outbox.list_pending() if all_ else [name]):
        typer.echo(f"sent {rt.outbox.approve(n)}")
        rt.db.run("UPDATE clarifications SET state='SENT' WHERE file=?", (n,))


@app.command()
def serve(port: int = 8000):
    """Review screen: http://localhost:8000/review   API docs: /docs   metrics: /metrics"""
    import uvicorn
    from .api.app import create_app
    uvicorn.run(create_app(build_runtime()), host="127.0.0.1", port=port)


@app.command()
def metrics():
    typer.echo(json.dumps(metrics_mod.collect(build_runtime().db), indent=2, default=str))


@app.command()
def evaluate(only: Optional[str] = None, reader_only: bool = False, samples: Path = SAMPLES):
    """Run the labelled samples, print accuracy per component, compare with the last run. Needs keys + Docling."""
    from .evaluation import reader_check, run_evaluation
    rt = build_runtime()
    typer.echo("Reader (Docling):")
    for r in reader_check(rt, samples / "attachments"):
        typer.echo(f"  {r['sample']:<4} {r['status']:<11} {r['chars']:>6} chars  {'OK' if r['ok'] else 'FAIL'}  {r['reason']}")
    if reader_only:
        return
    res = run_evaluation(samples, only.split(",") if only else None, progress=typer.echo)
    typer.echo("\nAccuracy per component:")
    for k, v in res["accuracy"].items():
        d = res.get("vs_last_run", {}).get(k)
        typer.echo(f"  {k:<14} {v['ok']}/{v['total']} ({v['pct']}%)" + (f"   vs last run {d:+}" if d is not None else ""))
    typer.echo(f"AI calls: {res['ai']}")
    if res.get("flipped"):
        typer.echo(f"Got worse since last run: {res['flipped']}")
