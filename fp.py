import sqlite3
c = sqlite3.connect("data/runtime/intake.db")
for r in c.execute("select ref, status, fingerprint, json_extract(customer_json,'$.email') from enquiries"):
    print(r)
