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
# Enquiry Intake

Reads sales emails about paper packaging, decides whether each one is a quotation enquiry, extracts the specifications
(with the exact quote and source for every value), checks them against configurable rules, and then either saves the enquiry as
**READY**, drafts one clarification mail to the customer, or sends it to a person for review.

**AI reads and writes; plain code checks and decides.** Architecture and design reasoning: `docs/DESIGN.md`.

```
mail ─► intake ─► thread match ─► read files ─► classify (AI) ─► extract (AI) ─► normalise ─► bag type ─► rules ─► decision
                                                                                                           │
                         READY (JSON file or REST) ◄───────────────────────────────────────────────────────┤
                         AWAITING_CUSTOMER (one mail, approval, reminders) ◄───────────────────────────────┤
                         NEEDS_REVIEW / DUPLICATE ◄────────────────────────────────────────────────────────┘
```

## Requirements

- Python 3.10 or newer
- A **Gemini** API key and/or a **Groq** API key (both have free tiers):
  - Gemini: https://aistudio.google.com/apikey
  - Groq: https://console.groq.com/keys

## 1. Install

```powershell
git clone <your-repo-url>
cd <repo-folder>
python -m venv .venv
.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -e ".[llm,docling]"     # add ,dev to run the tests
```

`docling` reads PDF, Word, Excel, PowerPoint and images. It is large, and the first run downloads model files.
`pip install -e ".[llm,docling,fallback]"` also adds backup readers.

## 2. Add your keys

```powershell
copy .env.example .env
```

Open `.env` and paste your keys:

```
GEMINI_API_KEY=your-key
GROQ_API_KEY=your-key
```

`.env` is in `.gitignore`. Never commit it.

Check that everything works:

```powershell
enquiry-intake ping
enquiry-intake models status
```

## 3. Way 1: run on a folder of .eml files (no mailbox needed)

```powershell
enquiry-intake process data\samples\eml --fresh     # or any folder of .eml files
enquiry-intake approve --all                        # release held clarification mails
enquiry-intake serve                                # review page and API
```

- `--fresh` deletes `data/runtime/` first, which also clears the AI answer cache. Leave it out to keep earlier results.
- Each mail gets one line with its status, and a full report in `data/runtime/reports/<name>.json`
  (classification, items with source and confidence, rule results, decision, questions).
- Clarification mails wait in `data/runtime/outbox_pending/`. `approve` moves them to `data/runtime/sent/`.
- READY enquiries are written to `data/runtime/ready/ENQ-YYYY-NNNNN.json`.

### Try one mail

```powershell
mkdir one
copy data\samples\eml\S01.eml one\
enquiry-intake process one --fresh
```

## 4. Way 2: real mailbox (IMAP)

1. In `.env`, set `IMAP_HOST`, `IMAP_USER` and `IMAP_PASSWORD`.
   For Gmail, turn on 2-step verification and create an **app password**; do not use your normal password.
2. Optional: set the `SMTP_*` values so approved mails are really sent. Without them they are only written to `data/runtime/sent/`.
3. Set your sales address and other options in `config/app.yaml` (section `mail`).
4. Run:

```powershell
enquiry-intake watch --once      # fetch unseen mails once, process them, run reminder timers
enquiry-intake approve --all     # approve clarification mails
enquiry-intake watch             # keep polling (every poll_seconds, default 90)
```

When the customer replies, the next `watch` matches the reply by mail headers or the `[ENQ-…]` reference in the subject
and merges the answers into the same enquiry.

`approval_required: true` in `config/app.yaml` means nothing is sent until a person approves it. Keep it on at first.

## 5. Examples: what you will see

Reference numbers (ENQ-…) count up from 00101 in a new database, so yours will differ. Examples B and D come from real runs; in A and C the status line is shortened to show the format.

### Example A: a complete mail becomes READY (sample S01)

Mail body: *“Please quote for 50,000 flat bottom paper bags with flap. Size: 220 x 300 mm (width x length), flap 40 mm. Paper: 70 GSM
white kraft. Printing: plain. Packing: cartons of 500 pcs.”*

```
> enquiry-intake process one --fresh
S01      READY              ENQ-2026-00101
```

Nothing is missing, so the enquiry is saved to `data/runtime/ready/`.

### Example B: values taken from a PDF attachment, units converted (sample S21)

```
> enquiry-intake process t21
S21      READY              ENQ-2026-00106
```

The PDF lists two sizes in inches. The result has 2 line items, both bag type 2 (flat bottom without flap):

| Item | Written in the PDF | Stored (mm) | GSM | Quantity |
|---|---|---|---|---|
| 1 | `8 x 12` (inches) | width 203.2, length 304.8 | 70 | 50,000 |
| 2 | `10 x 14` (inches) | width 254, length 355.6 | 80 | 30,000 |

Every value keeps its source file, quoted text and confidence, for example
`"length": {"value": 304.8, "raw_text": "8 x 12", "source": "S21 Harbour_Bakery_bag_spec.pdf", "confidence": 0.9, "normalised_from": "inches"}`.

### Example C: something is missing, so one clarification mail is drafted (sample S04)

```
> enquiry-intake process t04
S04      AWAITING_CUSTOMER  ENQ-2026-00101   questions=1
> dir data\runtime\outbox_pending
ENQ-2026-00101_r1.eml
> enquiry-intake approve ENQ-2026-00101_r1.eml
sent ...\data\runtime\sent\ENQ-2026-00101_r1.eml
```

The mail the customer receives, as a reply in the same thread:

```
Subject: Re: Enquiry for handle bags [ENQ-2026-00101]

Dear Kavya Iyer,

Thank you for your enquiry. We have read your mail.
This is what we understood:

Item 1: Square bottom with twisted handles, 250 x 330 mm, 100 GSM brown kraft, 1 colours, 20,000 pcs.

To prepare your quotation we need:

1. Item 1: the gusset (bottom depth) in mm

You can simply reply to this mail. Reference: ENQ-2026-00101.
```

Only the missing value is asked. Values already given are kept.

### Example D: live mailbox, question and reply

```
> enquiry-intake watch --once
imap-12 AWAITING_CUSTOMER ENQ-2026-00104      # new enquiry, a value is missing
> enquiry-intake approve --all
sent ...\data\runtime\sent\ENQ-2026-00104_r1.eml
> enquiry-intake watch --once
imap-13 READY ENQ-2026-00104                  # the customer's reply was merged into the same enquiry
> enquiry-intake watch --once
imap-15 NOT_ENQUIRY                           # not a quotation enquiry: logged only
```

### Example E: reading results

```powershell
enquiry-intake serve
```

Open http://127.0.0.1:8000/review for the list, then click a reference for the item table (value, confidence, source, quoted text
highlighted, unit converted from). See the screenshots at the end.

## 6. Review page and API

Start with `enquiry-intake serve`, then open http://127.0.0.1:8000/review. The root address `/` has no page and returns 404.

| Endpoint | Purpose |
|---|---|
| `GET /review` and `/review/{ref}` | Review pages (HTML) |
| `GET /enquiries` and `/enquiries/{ref}` | Enquiries as JSON |
| `POST /enquiries/{ref}/correct` | Sales correction of a value |
| `POST /enquiries/{ref}/release` | Release an enquiry |
| `GET /outbox` | Draft mails waiting for approval |
| `POST /outbox/{name}/approve` | Approve and send a draft |
| `GET /metrics` | Counts for monitoring |
| `GET /health` | Health check and model quota |
| `GET /docs` | Interactive API page |

The server listens on `127.0.0.1` only and has **no login**. Do not expose it to a network.

To post READY enquiries to another system, set `sink: { kind: rest, rest_url: "https://…" }` in `config/app.yaml`.

## 7. Other commands

| Command | Use |
|---|---|
| `enquiry-intake evaluate` | Run the labelled samples and print accuracy per component (real model calls) |
| `enquiry-intake evaluate --only S03,S05` | Only some samples |
| `enquiry-intake timers` | Run the 2-day reminder and 5-day closing timers |
| `enquiry-intake retry-failed` | Retry mails that failed when no model was available |
| `enquiry-intake metrics` | Print metrics |
| `enquiry-intake models list` | Show the configured models |

## 8. Configuration

| File | Content |
|---|---|
| `config/rules.yaml` | Validation rules V01–V34, severity BLOCKING or WARNING |
| `config/app.yaml` | Limits, thresholds, mail settings, timers, sink |
| `config/models.yaml` | Model order and quotas |
| `config/bag_types.yaml` | The 17 packaging types and their required fields |

## 9. Tests

```powershell
pip install -e ".[dev]"
pytest -q              # offline, uses a fake model
pytest -m live -q -s   # needs real keys and Docling
```

## 10. Troubleshooting

- **404 at `/`**: open `/review` or `/docs`.
- **`No such command 'dead-letters'`**: use `enquiry-intake retry-failed`.
- **Database**: `data/runtime/intake.db` (SQLite). The AI answer cache is `data/runtime/llm_cache.db`; delete it to force fresh model calls.
- **`ALREADY_PROCESSED`**: that Message-ID was seen before. Use `--fresh` for a clean run.
- **`RETRY_LATER`**: no model was available (quota or network). Wait, then run `retry-failed`.
- **Slow runs**: free-tier models can take from a few seconds to several minutes per mail, and the first Docling run downloads models.
- **Tracing errors**: set `LANGSMITH_TRACING=false` if you have no LangSmith key.

## 11. Next steps

Planned work, roughly in priority order:

1. **Measure accuracy.** Run `enquiry-intake evaluate` on a larger labelled set (100+ real enquiries) and publish the per-component results.
2. **Fix known gaps.**
   - Start the reminder and closing clock when a mail is *sent*, not when the draft is queued.
   - Make `retry-failed` find the stored mail by Message-ID.
   - Allow a controlled reopen of a READY enquiry so corrections work.
   - Chunk long documents instead of cutting them at 24,000 characters.
   - Check the sender before merging a reply into an enquiry.
3. **Security.** Add login and roles to the review page and API.
4. **Reliability.** A real queue with automatic retries, PostgreSQL instead of SQLite, and alerts on failed mails.
5. **Learning from corrections.** Review sales corrections weekly and turn repeated ones into prompt examples and test cases.
6. **Wider mail support.** Add `.msg` and HEIC files; add image analysis for rule V25 (artwork colours).
7. **Automatic sending.** Only after the approval edit rate is low and no wrong mails have gone out.

## 12. Security notes

- Keep `.env` out of git. If a key was ever shared or committed, revoke it and create a new one.
- Customer mail contains personal data. Do not use free model tiers with real customer data without checking their data terms.
- Do not post screenshots or logs that contain real customer addresses.

## 13. Screenshots

**Enquiries as JSON** (`GET /enquiries`): status, rounds and customer for each enquiry.

![Enquiries API] <img width="700" height="815" alt="image" src="https://github.com/user-attachments/assets/1726f914-a71a-4afa-b1c2-8500af6e7a80" />


**Review page** (`/review`): all enquiries and their status.

![Review list]<img width="700" height="338" alt="image" src="https://github.com/user-attachments/assets/9fe8d3e3-c6ec-4a20-a622-dab06a4d1736" />


**One enquiry** (`/review/ENQ-2026-00101`): every value with confidence, source file and the quoted text it came from.

![Review detail]<img width="1310" height="916" alt="image" src="https://github.com/user-attachments/assets/eb618176-7c3f-476d-8735-0692ae630c60" />


**LLM tracing with LangSmith: one mail.** Stages `thread_match`, `read_files`, `classify`, `extract` and `validate`, with model, time and tokens for each call.

![LangSmith trace]<img width="1920" height="868" alt="image" src="https://github.com/user-attachments/assets/7b56dfe7-c5fb-4aaa-9c4c-0a5009913e73" />


**LLM tracing with LangSmith: runs.** One `process_mail` run per mail, with status and latency.

![LangSmith runs]<img width="1920" height="845" alt="image" src="https://github.com/user-attachments/assets/315e681d-adb2-4d88-b82f-d268ea95ab58" />


**Live mailbox: question and reply in Gmail.** The system's clarification mail asks for the three missing values (gusset, print coverage, number of sides). The customer answers in one short reply, and the next `watch` merges it into the same enquiry, which becomes READY (Example D).

![Gmail clarification and reply]<img width="785" height="595" alt="image" src="https://github.com/user-attachments/assets/517aa85b-bc00-43de-ae70-c6f86760ad06" />
)


**One enquiry as JSON** (`GET /enquiries/ENQ-2026-00105`): status, fingerprint for duplicate detection, rounds, reminder state, customer details (hidden here) and the extracted `raw_items`. Each value carries its unit, the exact quote, the source file (here a PDF requirement sheet) and a confidence.
 
![Enquiry detail JSON]<img width="930" height="887" alt="image" src="https://github.com/user-attachments/assets/a2dd36f2-f772-4b09-b34f-e2c05ff36a77" />

 
**LLM monitoring in LangSmith** (last 7 days): trace count, trace latency, error rate, LLM calls and latency, total cost and token use. The peaks are the days when the sample set and the live mailbox were run.
 
![LangSmith monitoring]<img width="1170" height="1746" alt="image" src="https://github.com/user-attachments/assets/3e71afc3-9060-4615-bd93-2f05809150b9" />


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

Note: API Keys setup dont forgot 
