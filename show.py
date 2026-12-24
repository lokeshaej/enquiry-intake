import json, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
r = json.load(open(f"data/runtime/reports/{sys.argv[1]}.json", encoding="utf-8"))
print("status:", r.get("status"), "| ref:", r.get("ref"))
print("items:", len(r.get("items", [])), "| types:", [i["type"] for i in r.get("items", [])])
print("rules:", sorted({(x["rule"], x["severity"]) for x in r.get("rules", [])}))
for q in r.get("questions", []):
    print("Q:", q)
if r.get("mail_body"):
    print("---- mail (how:", r.get("mail_how"), ") ----")
    print(r["mail_body"])
