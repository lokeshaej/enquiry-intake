# LangSmith, tokens, latency, quota

**Turn on:** in `.env` set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY=...`, `LANGSMITH_PROJECT=enquiry-intake`. `enquiry-intake ping` prints `LangSmith : ON`.
Without a key tracing is switched off automatically.

**What you see in LangSmith** (smith.langchain.com > Tracing > project):
- one `process_mail` trace per mail (name, tags `intake`, metadata `mail=<file>`);
- spans for the stages: `thread_match`, `read_files`, `classify`, `extract`, `normalise`, `bag_type`, `validate`, `clarification_mail`, `merge_reply`;
- under them the model runs, named by task (`classify`, `extract`, `bag_type`, `merge`, `clarify`, and `<task>_json_retry` when tool calling failed), tagged with the provider,
  with metadata `model`, `fallback_index` (0 = first choice, higher = a fallback answered) and `prompt_version`; tokens and latency come from LangSmith itself.
Use `LANGSMITH_HIDE_INPUTS=true` if mail text must not leave your machine.

**What you see in our own database** (works without LangSmith): table `ai_calls` has, for every model call: time, task, provider, model, fallback index, attempt
(`tool_calling` / `json_retry` / `cache`), latency ms, input and output tokens, ok / error, input hash, output JSON, prompt version, confidence, and the enquiry reference.
`enquiry-intake metrics` (or GET /metrics) summarises calls, tokens, average latency per model, counts by status, review-queue rate, corrections per field.
`enquiry-intake models status` shows today's requests and tokens against each model's limits and any cooldown.

**Free LangSmith plan:** one mail = one trace (the nested runs belong to it). The free plan allows a few thousand traces a month (about 5,000 when I checked), so 23 samples per run is cheap;
check your account page for the current number.

**How limits are enforced** (llm/quota.py): before each call the router estimates the tokens (about 3.5 characters per token + the reserved output) and asks the quota manager:
daily requests (RPD) or daily tokens (TPD) used up -> skip the model; request bigger than the per-minute token limit (TPM) -> skip; per-minute window full (RPM/TPM) -> wait if the wait is
under `router.max_wait_seconds` (20 s), else try the next model; an HTTP 429 puts the model on cooldown (the retry time from the error, else 60 s). Day counters live in the database, so a restart does not forget them.
Days are counted in UTC; the providers reset at their own time, so treat the counters as a safety margin and adjust `rpd` in `config/models.yaml` from your consoles.
