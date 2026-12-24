# From tests to a real mailbox

1. All levels in TESTING.md green, including a labelled set of 100+ real past enquiries (privacy: see below).
2. **Dummy Gmail first.** Create a test Gmail, turn on 2-step verification, create an *app password* (Google account > Security > App passwords). In `.env`:
   `IMAP_HOST=imap.gmail.com IMAP_USER=... IMAP_PASSWORD=<app password> SMTP_USER=... SMTP_PASSWORD=<app password>`.
   Mail the test inbox from another address with the S01 / S04 texts, then `enquiry-intake watch --once`. Check: the mail is stored, a reply draft appears in
   `data/runtime/outbox_pending`, `enquiry-intake approve --all` sends it (SMTP), and replying to it merges into the same enquiry.
3. **Real sales mailbox** by IMAP (Gmail, Microsoft 365 with IMAP enabled, any IMAP). Native Gmail API / Microsoft Graph connectors are not built: add a class next to `ImapSource` with the same `fetch()`.
4. Keep `mail.approval_required: true` for the first weeks. Switch it off per the numbers in DESIGN.md (open question 4).
5. **Models for real customer data:** the free tiers are NOT suitable (providers may keep and train on prompts; the spec forbids it). Use a paid plan with a no-training agreement, or self-host.
   Self-hosting needs a new provider class in `llm/router.py:build_chat_model` (for example ChatOllama); the rest of the code does not change.
6. **Capacity:** the spec asks for 500 mails a day with peaks of 50 in 10 minutes and a decision in 3 minutes. The free limits (about 20 requests a day per Gemini model) allow roughly 30-60 mails a day.
   Paid limits fix the volume; for the peaks run several workers (the pipeline is stateless apart from the database; use Postgres and a queue such as Celery / RQ, one task per mail).
7. Run as a service: `enquiry-intake watch` (systemd / Docker) + `enquiry-intake serve` behind a login (the review screen has no authentication yet), alerts on `dead_letters_open` in /metrics.
8. Backups of the database and `data/runtime/raw` (the raw mails).
