import sys, email
from email import policy
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
m = email.message_from_binary_file(open(sys.argv[1], "rb"), policy=policy.default)
for h in ("From", "To", "Cc", "Subject", "In-Reply-To"):
    print(f"{h}: {m[h]}")
print()
print(m.get_body().get_content())
