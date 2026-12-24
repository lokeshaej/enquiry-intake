# Technical design: AI email enquiry intake

## 1. Principle
AI reads and writes; plain code checks and decides. A rule that can be written as code is never left to the AI. A value the customer did not give is never filled in:
it stays empty and the customer is asked. Every value carries the exact words it came from, and code proves those words are in the mail or file.

## 2. Components and flow
```
mail source (folder / IMAP) -> 1 intake -> 2 thread match -> 3 read files (Docling) -> 4 classify (AI) -> 5 extract (AI) + quote check
   -> 6 normalise (code) -> 7 bag type (rules + AI) -> 8 validate (rules V01-V34) -> 9 decide
        READY -> sink (file or REST)        AWAITING_CUSTOMER -> clarification mail (outbox, approval switch)
        NEEDS_REVIEW -> review screen       NOT_ENQUIRY / DUPLICATE -> logged, linked
customer reply -> re-enters at 1 -> thread match -> merge (AI maps answers) -> stages 6-9 again
```
| Component | Choice and reason |
|---|---|
| Orchestration | One synchronous `IntakePipeline` (pipeline.py), stage functions in `stages/`. Simple to trace and test. Scale-out = one worker per mail (see 4) |
| Reading files | **Docling only** (PDF, Word, Excel, PowerPoint, HTML, images with OCR), in a separate worker process with a timeout; password-protected PDFs found with pypdf; zip 2 levels; nested .eml. No model code in the reader |
| Model access | `llm/router.py`: a chain of models per task (config/models.yaml). Tool calling with a strict pydantic schema; on a bad shape one JSON-mode retry with the error; then the next model |
| Limits | `llm/quota.py` enforces RPM, TPM, RPD, TPD per model; 429 puts the model on cooldown; answers cached by input hash |
| Rules | `rules/engine.py`: one function builds the results for V01-V34, severity and on/off from `config/rules.yaml`, limits from `config/app.yaml` |
| Storage | SQLite (Postgres in production): see 3 |
| Review and admin | FastAPI: review screen, corrections, approve mails, release items, metrics |
| Observability | LangSmith (one trace per mail, spans per stage, nested model runs) + the `ai_calls` and `audit` tables |

## 3. Data model (storage/schema.sql)
`mails` (Message-ID key, raw .eml path, label, status) - `attachments` (name, SHA-256, status, reason) - `enquiries` (ref ENQ-YYYY-NNNNN, status, customer, fingerprint, rounds, language, raw extracted
candidates, rule results, open questions) - `line_items` (one row per size x quantity, normalised values each with value, unit, raw text, source file, page, confidence, conversion) -
`clarifications` (round, kind, file, message id of OUR mail, how it was worded, state) - `status_log` (time, from, to, who: ai / rule / person, why) - `ai_calls` (every model call) -
`audit` (every stage result) - `corrections` (field, old, new, person) - `quota_usage`, `dead_letters`, `notifications`, `counters`.

## 4. Queues, retries, no double work
- The raw mail is stored first, keyed by Message-ID. A mail already stored is not processed again; attachment hashes plus a spec fingerprint detect the same enquiry sent twice (V10).
- A model outage or used-up quota raises `LLMUnavailable`: the mail goes to `dead_letters` (status RETRY_LATER) and `retry-failed` runs it again later. A schema that never fits sends the mail to the review queue.
- Today the pipeline runs mail by mail. For 500 mails a day with peaks: put Postgres behind it, one queue task per mail (the pipeline keeps no state in memory), a rate-limit shared by the workers (the quota table already is shared), and exponential back-off on the task retry.

## 5. What uses AI and what is plain code
| Step | Who | Why |
|---|---|---|
| Classify | AI (label, confidence, reason; below 0.80 -> review) | must read body and attachments together |
| Read files | Docling | deterministic conversion |
| Extract | AI (tool calling, strict schema, quote per value) | free-form layouts and languages |
| Quote check, units, quantities, conflicts | code | "30k" = 30,000, cm x 10: never left to a model |
| Bag type | code derives from the spec order (gussets, flap and handles, layers); AI proposes with reasoning when the code is unsure (or always, by config); they must agree, else review | checkable and explainable |
| Rules, decision, statuses, timers | code | the spec says so |
| Reply merge | AI maps answers to open questions; code applies only open fields | replies are free text |
| Clarification mail | questions from rules (code); AI only rewrites into the customer's language; a check proves numbers, options, reference and absence of prices / AI / rule ids; failure -> plain template | spec guardrail |

How the AI is stopped from guessing: missing = empty; a value without a quote that really occurs in the text (and whose digits occur in the quote) is thrown away, so the rules ask; sizes without labels are
never assigned to width or length (U02 asks); a unit that was not written is never assumed (U01 asks); photo / OCR values are capped at confidence 0.6 and send the enquiry to review;
mail and attachment text is only data (injection phrases are flagged and never obeyed).

## 6. Answers to the open questions
1. **"Gusset 100": side or bottom?** The bag shape decides: V-bottom = side gusset; square, W, hexagon, foil, M-folder = bottom gusset. If the shape is not stated, the customer gets the closed question "side or bottom?".
2. **Release complete items early?** Only by a sales person's action ("release complete items", POST /enquiries/{ref}/release): the finished items are sent as a partial record, the rest keep waiting. Never automatic, because one answer can change what all items share.
3. **Customer replies with new sizes?** The answers are mapped to open fields only; new sizes are not silently added (the merge ignores what it cannot map), the old questions stay open and are asked again, and after 3 rounds a person takes over. A reply that looks like a new enquiry should be reclassified by the person (review screen).
4. **When may mails go without approval?** Per question type, after at least 300 approved drafts with: edit rate under 5%, zero wrong-recipient, zero price or promise leaks, zero invented values, replies saying "that is not what I meant" under 2%. Then switch `mail.approval_required` off.
5. **60-page tender?** Docling converts once; only the first page plus the 19 pages with the most specification words (`limits.max_pages_llm`) go to the model; answers are cached by input hash; Groq models are skipped automatically when the input is too big for their token limit.

## 7. Trade-offs and honest gaps
- The free tiers (about 20 requests a day per Gemini model) cap volume at tens of mails a day and are not allowed for real customer data. Design and code are ready for paid or self-hosted models: only `config/models.yaml` and one provider class change.
- Handwriting depends on Docling OCR (no vision model, by decision): such values are marked unsure and go to a person. The page image and region of a value are not kept (the file, page and quoted text are).
- V25 (artwork colours) is configured but off: Docling gives text, not colours. Extra rules U01 (unit missing), U02 (unlabelled size order), U03 (company name) are my additions.
- Corrections are stored but not yet fed back into prompts as examples. The labelled set has 23 mails; the spec wants 100+.
- Review screen has no login; native Gmail / Graph connectors are not built (IMAP is).
