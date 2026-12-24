"""Repeatable accuracy check (spec: labelled test set, run on every prompt or model change, compared with the last run).
For every sample mail the expected result is in data/samples/expected.yaml. Components checked per sample: read, classify, extraction count,
field values, bag type, rules, decision, clarification mail. Runs in a FRESH temporary runtime so old data never mixes in."""
import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional

import yaml

from .runtime import Runtime, build_runtime

COLS = ["read", "classify", "extract_count", "fields", "bag_type", "rules", "decision", "mail"]


def compare(rep: dict, exp: dict) -> dict:
    """One cell per component: True / False / None (nothing expected)."""
    items, stages = rep.get("items", []), {s["stage"]: s for s in rep["stages"]}
    cell = {}
    files = stages.get("read_files", {}).get("files")
    cell["read"] = None if not files else all(f["status"] == ("unreadable" if rep["file"].startswith("S12") else "read") for f in files)
    lab, got = exp.get("label"), rep.get("label") or stages.get("classify", {}).get("label")
    if lab == "CLARIFICATION_REPLY":
        cell["classify"] = rep.get("merged_into") == rep.get("ref")
    elif lab:
        cell["classify"] = got == lab
    elif exp["status"] != "NOT_ENQUIRY":
        cell["classify"] = got in (None, "QUOTATION_ENQUIRY")
    if "items" in exp:
        cell["extract_count"] = len(items) == exp["items"]
    if exp.get("fields"):
        ok = True
        for idx, want in exp["fields"].items():
            have = items[idx]["fields"] if idx < len(items) else {}
            for k, v in want.items():
                g = have.get(k[:-3] if k.endswith("_mm") else k)
                g = g[0] if isinstance(g, list) and g else g
                ok &= g == v
        cell["fields"] = ok
    if "bag_type" in exp:
        cell["bag_type"] = bool(items) and items[0]["type"] == exp["bag_type"]
    if "rules" in exp:
        have = {r["rule"] for r in rep.get("rules", [])} | ({"SECURITY"} if rep.get("suspicious") else set())
        extra = {r["rule"] for r in rep.get("rules", []) if r["severity"] == "BLOCKING"} - set(exp["rules"])
        cell["rules"] = set(exp["rules"]) <= have and not extra
    cell["decision"] = rep.get("status") == exp["status"] and exp.get("ref") in (None, rep.get("ref"))
    if "questions" in exp:
        cell["mail"] = len(rep.get("questions", [])) == exp["questions"]
    return cell


def reader_check(rt: Runtime, folder: Path) -> list[dict]:
    out = []
    for f in sorted(Path(folder).glob("*")):
        key, name = f.name.split(" ", 1)
        a = rt.pipeline.reader.read(name, "", f.read_bytes())
        want = "unreadable" if key == "S12" else "read"
        chars = sum(len(b["text"]) for b in a["blocks"])
        out.append({"sample": key, "file": name, "status": a["status"], "chars": chars, "reason": a["reason"], "ok": a["status"] == want and (want != "read" or chars > 20)})
    return out


def run_evaluation(samples: Path, only: Optional[list[str]] = None, runtime_dir: Optional[Path] = None, make_runtime=None, progress=print) -> dict:
    exp = yaml.safe_load((Path(samples) / "expected.yaml").read_text("utf-8"))
    tmp = Path(runtime_dir or tempfile.mkdtemp(prefix="eval_"))
    rt: Runtime = (make_runtime or build_runtime)(runtime_dir=tmp)
    cells, reports = {}, {}
    for f in sorted((Path(samples) / "eml").glob("*.eml")):
        if f.stem not in exp or (only and f.stem not in only):
            continue
        rep = rt.pipeline.process_file(f)
        reports[f.stem] = rep
        cells[f.stem] = compare(rep, exp[f.stem]) if "stages" in rep else {"decision": False}
        progress(f"{f.stem:<5} {rep.get('status', '?'):<18}" + "  ".join(f"{k}={'OK' if v else '-' if v is None else 'FAIL'}" for k, v in cells[f.stem].items()))
    acc = {}
    for k in COLS:
        vals = [c[k] for c in cells.values() if c.get(k) is not None]
        if vals:
            acc[k] = {"ok": sum(vals), "total": len(vals), "pct": round(100 * sum(vals) / len(vals), 1)}
    calls = rt.db.all("SELECT COUNT(*) calls, SUM(in_tokens) tin, SUM(out_tokens) tout, ROUND(AVG(latency_ms)) lat FROM ai_calls")[0]
    result = {"at": datetime.now().isoformat(timespec="seconds"), "samples": cells, "accuracy": acc, "ai": calls, "reports": reports}
    prev_dir = Path(rt.settings.runtime_dir) / "eval_runs"; prev_dir.mkdir(parents=True, exist_ok=True)
    prev = sorted(prev_dir.glob("*.json"))
    if prev:
        old = json.loads(prev[-1].read_text("utf-8"))
        result["vs_last_run"] = {k: round(acc[k]["pct"] - old["accuracy"].get(k, {}).get("pct", 0), 1) for k in acc}
        result["flipped"] = [s for s, c in cells.items() for k, v in c.items() if old["samples"].get(s, {}).get(k) is True and v is False]
    (prev_dir / (datetime.now().strftime("%Y%m%d_%H%M%S") + ".json")).write_text(json.dumps(result, indent=1, default=str), "utf-8")
    return result
