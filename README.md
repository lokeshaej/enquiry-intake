# enquiry-intake: AI email enquiry intake and validation (paper bags)

Watches the sales mailbox, picks out quotation enquiries, reads the mail and every attachment (Docling), extracts the bag specs with
Gemini (Groq as fallback), checks them with plain-code rules V01-V34, and either mails the customer one clarification mail or saves a
complete enquiry as READY. **AI reads and writes; plain code checks and decides; no value is ever guessed.**

## Install (VS Code terminal)
```
python -m venv .venv
.venv\Scripts\activate                       (Mac/Linux: source .venv/bin/activate)
pip install -e ".[dev,llm,docling]"          (Docling is large: several minutes, models download on first use)
copy .env.example .env                       (paste GEMINI_API_KEY and GROQ_API_KEY; LangSmith key optional)
pytest -q                                    (114 tests, no keys needed)
```

## Layout
```
config/            admin-editable: app.yaml (limits, mail, timings), models.yaml (models + RPM/TPM/RPD + fallback chains),
                   rules.yaml (V01-V34 severity on/off), bag_types.yaml (17 types), templates.yaml (mail wording)
src/enquiry_intake/
  settings.py config.py        .env settings; YAML config validated at start-up
  domain/models.py             pydantic shapes = the strict JSON schemas given to the models (tool calling)
  documents/reader.py          Docling-only reading, isolated worker, password/zip/size rules
  mail/                        parser (forwards, auto-replies), composer (questions + body + draft check), outbox, sources (folder, IMAP)
  llm/                         router (Gemini -> Gemini -> Groq), quota (RPM/TPM/RPD/TPD), cache, prompts
  stages/                      classify, extract (+quote check), normalise, bag_type, merge
  rules/engine.py              rules V01-V34 driven by config
  pipeline.py                  the nine stages, status machine, timers, corrections, release items
  storage/                     SQLite schema + access (mails, attachments, enquiries, line_items, status_log, ai_calls, audit ...)
  api/app.py                   review screen + admin API      cli.py   command line      evaluation.py   accuracy check
tests/unit  tests/integration  (T01-T16 and failure paths)   tests/live  (real keys + Docling: pytest -m live)
data/samples/                  the 23 sample mails, the attachments, expected.yaml (labelled results)
docs/                          DESIGN.md  SPEC_TRACEABILITY.md  TESTING.md  OBSERVABILITY.md  PRODUCTION.md
```

## Commands
| | |
|---|---|
| `enquiry-intake ping` | keys, LangSmith, one real model call (shows which model answered) |
| `enquiry-intake models list` / `models status` | model ids your keys can use / today's usage against limits |
| `enquiry-intake evaluate [--only S01,S04] [--reader-only]` | accuracy per component, compared with the last run |
| `enquiry-intake process data/samples/eml --fresh` | the working prototype: folder of .eml in, decisions + mails out |
| `enquiry-intake serve` | review screen http://127.0.0.1:8000/review, API docs /docs, /metrics |
| `enquiry-intake approve --all` / `timers` / `retry-failed` | release held mails / reminders and closing / re-run dead letters |
| `enquiry-intake watch` | PRODUCTION: poll the real mailbox (IMAP/Gmail) |

**Start with `docs/TESTING.md`.** Do not connect a real mailbox until its gates are green.
