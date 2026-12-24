"""Debug one mail: (1) print the exact text the AI is given, (2) run the extraction on chosen models (cache OFF) and show what each returned.
Run from the project folder:
  python try_extract.py data/samples/eml/S02.eml --text-only          # only show the text sent to the model (no AI calls)
  python try_extract.py data/samples/eml/S02.eml                      # also try the first 2 models of the extract chain
  python try_extract.py data/samples/eml/S02.eml --models gemini_flash_lite,gemini_flash
"""
import argparse
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")


def main():
    from enquiry_intake.config import get_config
    from enquiry_intake.documents.reader import blocks_to_text
    from enquiry_intake.mail.parser import parse_eml
    from enquiry_intake.runtime import build_runtime
    from enquiry_intake.settings import get_settings
    from enquiry_intake.stages.extract import run_extract, verify_items

    ap = argparse.ArgumentParser()
    ap.add_argument("eml"); ap.add_argument("--text-only", action="store_true"); ap.add_argument("--models", default="")
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp())                      # throw-away runtime: your real data/runtime is not touched
    cfg = get_config(); cfg.ai.cache = False
    rt = build_runtime(settings=get_settings(), cfg=cfg, runtime_dir=tmp)

    pm = parse_eml(Path(a.eml).read_bytes())
    blocks = [{"file": "mail body", "page": None, "kind": "mail", "ocr_conf": None,
               "text": f"Subject: {pm['subject']}\nFrom: {pm['from_name']} <{pm['from_email']}>\n\n{pm['body']}"}]
    for n, c, d in pm["attachments"]:
        r = rt.pipeline.reader.read(n, c, d)
        print(f"[reader] {n}: {r['status']} engine={r.get('engine', 'docling')} chars={sum(len(b['text']) for b in r['blocks'])} {r['reason']}")
        blocks += r["blocks"]
    text = blocks_to_text(blocks, cfg.limits.max_prompt_chars, cfg.limits.max_pages_llm)
    print("\n================ TEXT SENT TO THE MODEL ================\n" + text + "\n========================================================\n")
    if a.text_only:
        return

    names = [m for m in a.models.split(",") if m] or list(rt.cfg.models.chain("extract"))[:2]
    for name in names:
        rt.router.cfg.chains["extract"] = [name]          # force this one model for the extract task
        print(f"##### model: {name}")
        try:
            customer, raw_items = run_extract(rt.router, text)
            kept, rejected = verify_items(raw_items, blocks, cfg)
            print(f"  items returned={len(raw_items)} kept after quote-check={len(kept)} rejected={len(rejected)}")
            for i, it in enumerate(kept):
                print(f"  item {i}: " + ", ".join(f"{k}={[c['value'] for c in v]}" for k, v in it.items()))
        except Exception as e:                           # noqa: BLE001
            print(f"  FAILED: {type(e).__name__}: {str(e)[:300]}")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":          # required on Windows: Docling starts a worker process that re-imports this file
    main()