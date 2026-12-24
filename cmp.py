import json
a = json.load(open("data/runtime/reports/S09a.json"))["items"][0]
b = json.load(open("data/runtime/reports/S09b.json"))["items"][0]
print("type:", a["type"], b["type"])
fa, fb = a["fields"], b["fields"]
for k in sorted(set(fa) | set(fb)):
    if fa.get(k) != fb.get(k):
        print("DIFF", k, "| S09a:", fa.get(k), "| S09b:", fb.get(k))
print("done")
