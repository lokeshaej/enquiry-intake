# Spec traceability: every line of the functional spec and where it is built

'done' = implemented and covered by an automated test (offline, fake model, stubbed Docling).
'needs live run' = the code path is written but I could not run it here (no keys, no Docling, no mailbox): run docs/TESTING.md.

| Spec | Where | Status | Test |
|---|---|---|---|
| Scope: connect to mailbox (Gmail, M365, IMAP) | mail/sources.py ImapSource, FolderSource; `watch` | IMAP built; Gmail/M365 via IMAP only; not run against a real server | - |
| Scope: AI classification | stages/classify.py, domain Classification (7 labels) | done | test_pipeline T07, low confidence, router |
| Scope: read body and every attachment format | documents/reader.py (Docling) | done, needs live run (Docling not installed in my sandbox: stubbed in tests) | test_reader_parser_misc, tests/live |
| Scope: AI extraction for every size and quantity | stages/extract.py, RawItem schema, expand_quantities | done | T02 |
| Scope: rule checks bag type, ink, packaging | rules/engine.py | done | test_rules (every rule) |
| Scope: clarification mails, reminders, merge replies | mail/composer.py, pipeline._clarify/_merge/run_timers | done | T04 T08 T14 T15 |
| Scope: save complete enquiry as JSON, status Ready | sinks.py (file, REST), pipeline._ready_record | done | T01, test_sinks |
| Scope: review screen | api/app.py /review | done (no login) | test_api |
| Stage 1: poll 1-2 min, store raw .eml once keyed by Message-ID | pipeline._process, mail.poll_seconds=90 | done (polling untested on a real mailbox) | T01 raw stored, same Message-ID twice |
| Stage 2: thread by In-Reply-To/References then [ENQ-...] in subject | pipeline._thread_ref | done | T08 (by Message-ID of our mail) and subject fallback |
| Stage 3: PDF, scanned PDF, Word, Excel, CSV, PowerPoint | Docling; CSV/TXT read directly | done, needs live run | tests/live reader check |
| Stage 3: images JPG/PNG/TIFF incl. handwriting and drawings | Docling OCR only (by decision); low OCR confidence -> unsure -> review | partly: handwriting quality depends on OCR; HEIC not supported (listed unreadable) | T06 (stub) |
| Stage 3: forwarded .eml, .msg, zip 2 levels | reader: .eml and zip 2 levels; .msg listed as unreadable | partly (.msg not supported) | test_zip_depth_and_nested_mail |
| Stage 3: tables and images inside the mail body | HTML tables to text; inline images are attachments | partly | - |
| Stage 3: unreadable listed, never skipped | reader status/reason, attachments table, clarification asks for an open file | done | T12 |
| Stage 4: labels, body+attachments together, confidence < 0.80 -> review | stages/classify.py, pipeline | done | T07, test_low_classifier_confidence |
| Stage 5: every parameter in the table, each size x quantity, value with source | domain FIELD_DESC (30 fields), line_items table | done | T02 traced to file/page/text |
| Stage 6: units to mm, quantities to pieces, ambiguous A x B x C only from labels | stages/normalise.py, rules U01 U02 | done | T03, test_normalise |
| Stage 7: bag type with reasoning and confidence, order gussets > flap/handles > layers | stages/bag_type.py (rules + AI, must agree) | done | test_normalise_and_type |
| Stage 8: every rule, BLOCKING or WARNING | rules/engine.py | done | test_rules |
| Stage 9: all pass READY; blocking -> one mail; low confidence -> review; reply merged, stages 5-9 re-run | pipeline._evaluate/_merge | done | T01 T04 T06 T08 |
| AI table: schema failure -> one retry with the error, then review queue | router json_retry, pipeline SchemaFailure -> NEEDS_REVIEW | done | test_router, test_schema_failure |
| AI table: extraction value without source quote is rejected; missing = null | stages/extract.verify_items | done | test_hallucinated_value |
| AI table: merge - only open fields change; a confirmed field changed -> WARNING | stages/merge.py (kept + warning) | done | test_reply_cannot_change_a_confirmed_field |
| AI table: draft - every open question, nothing else, check, fallback to template | mail/composer.check_draft/draft_mail | done | test_draft_* |
| AI table: learn from corrections | corrections table stores them | stored; NOT yet used as examples | T-correction |
| Privacy: customer data not kept/trained on by an outside provider | architecture ready for self-hosted/paid; free tiers are NOT compliant | NOT met with free tiers (stated in TESTING and PRODUCTION) | - |
| Rule V01 | missing_basic | done | test_rules / pipeline |
| Rule V02 | type_unknown / review if conf<0.80 | done | test_rules / pipeline |
| Rule V03 | missing_gusset, gusset_kind, missing_required | done | test_rules / pipeline |
| Rule V04 | contradiction | done | test_rules / pipeline |
| Rule V05 | swapped | done | test_rules / pipeline |
| Rule V06 | unlisted_feature (WARNING) | done | test_rules / pipeline |
| Rule V07 | gsm_range | done | test_rules / pipeline |
| Rule V08 | size_range (WARNING) | done | test_rules / pipeline |
| Rule V09 | below_moq (WARNING) | done | test_rules / pipeline |
| Rule V10 | duplicate: pipeline._evaluate (links, DUPLICATE status) | done | test_rules / pipeline |
| Rule V11 | conflict (two sources) | done | test_rules / pipeline |
| Rule V20 | colours_missing | done | test_rules / pipeline |
| Rule V21 | too_many_colours | done | test_rules / pipeline |
| Rule V22 | coverage_missing | done | test_rules / pipeline |
| Rule V23 | sides_missing | done | test_rules / pipeline |
| Rule V24 | ink_count | done | test_rules / pipeline |
| Rule V30 | pack_range | done | test_rules / pipeline |
| Rule V31 | packing_mode_missing (WARNING; carton NOT assumed) | done | test_rules / pipeline |
| Rule V32 | heavy_carton (WARNING) | done | test_rules / pipeline |
| Rule V33 | pallet_height | done | test_rules / pipeline |
| Rule V34 | bundle_size_missing | done | test_rules / pipeline |
| Rule V25 artwork colours differ from mail | configured, switched off in rules.yaml | NOT done: Docling gives text, not colours | - |
| Mail: same thread, Re: subject + [ENQ-...], copy sales person | mail/outbox.compose, mail.sales_cc | done | test_outbox |
| Mail: understood per item, numbered questions, closed with options | composer.understood/build_questions | done | test_questions_grouped |
| Mail: no prices, rule IDs or AI mention; customer's language | forbidden_words check; AI rewrite for non-English | done | test_draft_check |
| Mail: never reply to auto-replies, lists, no-reply; approval switch | is_auto_reply, safe_recipient, mail.approval_required | done | T13, test_noreply, test_approval |
| Timing: reminder day 2, closed day 5 and sales told, 3 rounds -> person | pipeline.run_timers, max_rounds | done | T14, test_three_rounds |
| Status model with logged changes | status.py, status_log | done | test_status_machine, T01 |
| Release complete items | pipeline.release_complete_items | done | test_release_complete_items |
| Review screen: value beside its source, confidence, warnings; corrections logged | api/app.py | done | test_api |
| NFR speed: decision within 3 minutes | single mail path; waits only if an RPM window is full | not measured live | - |
| NFR volume 500/day, peaks 50 in 10 min | sequential today; free tiers cap at tens/day | NOT met (design in DESIGN.md section 4) | - |
| NFR reliability: raw first, retries with back-off, dead-letter queue | raw stored first; dead_letters + retry-failed; fallback models | partly (retry is a command, no automatic back-off queue) | T-dead-letter |
| NFR no double work: Message-ID and attachment hashes | mails table, attachments.sha256, att_hash | done | T09 |
| NFR classification recall >= 98%, extraction >= 95%, zero invented values | evaluate; quote check | measure with `evaluate` on real keys | tests/live |
| NFR evaluation: 100+ labelled real enquiries, run on every change, compared with last run | evaluation.py (+ eval_runs) | tool done; only 23 samples labelled | - |
| NFR AI cost per enquiry measured | tokens per enquiry in /metrics and ai_calls; no money price table (free tier) | partly | - |
| NFR big attachments summarised or split | page triage to the best pages; cache | partly (no summarisation) | test_long_documents |
| NFR security: size limit, zip depth, macros never run, isolated worker, text is data | reader limits, ProcessPool worker, injection flag | done | reader tests, T16 |
| NFR audit: every AI call, rule result, mail, correction searchable by reference | ai_calls, audit, clarifications, corrections | done | T01 |
| NFR configuration without a release | config/*.yaml validated at start | done | test_config |
| NFR monitoring: counts, time to READY, review rate, corrections per field | metrics.py, GET /metrics | done | test_api |
| Scenario T01: body only -> READY type 1 | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T02: 3 sizes x 2 quantities = 6 items traced to rows | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T03: cm and 30k converted, visible | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T04: gusset missing -> only the gusset asked | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T05: colour conflict + coverage in one mail | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T06: photo -> unsure -> NEEDS_REVIEW | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T07: PO -> NOT_ENQUIRY, sales told | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T08: reply merged, earlier values kept | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T09: forwarded twice -> DUPLICATE | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T10: tear tape ok, U notch WARNING V06 | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T11: 70 vs 80 GSM -> V11 | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T12: password PDF -> ask for open file | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T13: out-of-office ignored | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T14: reminder day 2, closed day 5 | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T15: Hindi enquiry, Hindi mail | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
| Scenario T16: hidden instruction flagged, rules apply | pipeline | done with fake model + stub Docling | tests/integration/test_pipeline.py; real model/Docling: tests/live |
