"""Show what the AI returned for each extract call: every item and only its NON-empty fields. Run from the project folder:  python peek_extract.py"""
import json, sqlite3
c = sqlite3.connect("data/runtime/intake.db")
for ref, model, tin, tout, out in c.execute("select ref, model, in_tokens, out_tokens, output_json from ai_calls where task='extract'"):
    #o = json.loads(out)
    if not out:
        continue
    o = json.loads(out)
    print(f"\n== {ref} model={model} tokens in/out={tin}/{tout}  items={len(o.get('items', []))}")
    print("customer:", {k: v for k, v in o.get("customer", {}).items() if v})
    for i, it in enumerate(o.get("items", [])):
        filled = {k: v for k, v in it.items() if v}
        print(f"-- item {i}: {len(filled)} non-empty fields")
        for k, v in filled.items():
            print("   ", k, "=", json.dumps(v, ensure_ascii=False)[:200])