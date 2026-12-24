# Test plan before deployment

Run the levels in order. Each level says what "good" looks like. Send me the output of any level that fails.

| Level | Command | Needs | Good looks like |
|---|---|---|---|
| 0 Unit + scenario tests | `pytest -q` | nothing | `114 passed`. Covers config, units, bag types, every rule V01-V34, quota (RPM/TPM/RPD/TPD), router fallback and 429 handling, reader, composer, outbox, sinks, status machine, T01-T16, API |
| 1 Keys + model | `enquiry-intake ping` | keys | `model call : OK label=QUOTATION_ENQUIRY via gemini/...` |
| 2 Real model ids | `enquiry-intake models list`, then `enquiry-intake models probe` | keys | `models list` shows the ids your key can use; `probe` calls each configured model once and prints OK / NOT FOUND / RATE LIMITED. Fix ids in `config/models.yaml` until every Gemini line says OK; set rpm/rpd to YOUR AI Studio numbers |
| 3 Docling reads every file | `enquiry-intake evaluate --reader-only` | Docling | all sample attachments `read` with chars > 0; S12 `unreadable (password protected)`. The photo S06 is read by OCR: handwriting may come out poorly (then it is marked unsure) |
| 4 A few mails end to end | `enquiry-intake evaluate --only S01,S02,S03,S04,S08` | keys + Docling | S01 READY type 1; S02 READY 6 items; S03 READY (cm converted); S04 asks only the gusset; S08 merges into ENQ-2026-00104. S08 needs S01-S04 first because that is how the reference ENQ-2026-00104 is reached |
| 5 All samples | `enquiry-intake evaluate` | keys + Docling | accuracy table; run twice: the 2nd run is free (cache) and must give the same numbers |
| 6 Review screen + approval | `enquiry-intake process data/samples/eml --fresh`, then `serve`, open /review | keys | values next to their quoted source; correct a value; approve a held mail with `approve --all` |
| 7 Observability | open LangSmith, project `enquiry-intake` | LangSmith key | one `process_mail` trace per mail with spans (classify, extract ...) and model runs inside; tokens and latency visible |
| 8 Dummy mailbox | send test mails to a dummy Gmail, `enquiry-intake watch --once` | IMAP app password | see docs/PRODUCTION.md |

## Free-tier quota: how to run level 5 without hitting the daily limits
Your consoles show about 5 requests/minute and 20 requests/day per Gemini text model, and about 10 RPM / 100 RPD / 8K TPM / 200K TPD per Groq model.
One mail needs about 2-3 model calls (classify, extract, sometimes a reply merge or a translated mail). 23 samples = about 60 calls.
- The router rotates over three Gemini models (60 requests/day) and then two Groq models (200/day), so one full run fits in a day.
- Every answer is cached: **re-running costs nothing**, and an interrupted run resumes where it stopped.
- Use `enquiry-intake models status` to see usage. When everything is used the mail goes to the dead-letter table (`RETRY_LATER`); run `retry-failed` tomorrow.
- Groq's 8K tokens/minute means it can only take short inputs (classification, merge, translation, short extractions). Long documents need Gemini.

## Gates before connecting a real mailbox
| Gate | Target (spec) |
|---|---|
| `pytest -q` | all pass |
| Classification recall on the labelled set | >= 98% |
| Fields correct | >= 95% (start at 80% and tighten) |
| Invented values reaching READY | 0 (the quote check rejects them; see `rejected_without_proof` in the reports) |
| Sample set | the 23 samples are a smoke test. The spec needs 100+ real past enquiries labelled in `expected.yaml` before production |
| Privacy | free tiers may keep and train on prompts: use only synthetic or consented mails until a paid or self-hosted model is chosen |
