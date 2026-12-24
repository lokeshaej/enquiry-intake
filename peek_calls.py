import sqlite3
c = sqlite3.connect("data/runtime/intake.db")
for r in c.execute("select ref, task, model, ok, substr(coalesce(error,''),1,100), out_tokens from ai_calls order by rowid"):
    print(r)
