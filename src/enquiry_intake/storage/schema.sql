-- SQLite schema. Production: the same tables in Postgres.
CREATE TABLE IF NOT EXISTS mails (
  message_id TEXT PRIMARY KEY, raw_path TEXT, from_email TEXT, subject TEXT, received_at TEXT,
  status TEXT, label TEXT, label_confidence REAL, enquiry_ref TEXT, error TEXT, processed_at TEXT);
CREATE TABLE IF NOT EXISTS attachments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT, name TEXT, sha256 TEXT, status TEXT, reason TEXT, chars INTEGER);
CREATE INDEX IF NOT EXISTS ix_att_sha ON attachments(sha256);
CREATE TABLE IF NOT EXISTS enquiries (
  ref TEXT PRIMARY KEY, status TEXT NOT NULL, customer_json TEXT, subject TEXT, orig_message_id TEXT, fingerprint TEXT,
  rounds INTEGER DEFAULT 0, language TEXT DEFAULT 'en', last_sent TEXT, reminder_sent INTEGER DEFAULT 0,
  att_hash TEXT, raw_items_json TEXT, rules_json TEXT, unreadable_json TEXT, suspicious_json TEXT, open_questions_json TEXT,
  files_json TEXT, note TEXT, created_at TEXT, updated_at TEXT, ready_at TEXT);
CREATE TABLE IF NOT EXISTS line_items (
  ref TEXT, grp INTEGER, tier INTEGER, status TEXT, data_json TEXT, PRIMARY KEY (ref, grp, tier));
CREATE TABLE IF NOT EXISTS status_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT, at TEXT, from_status TEXT, to_status TEXT, by TEXT, why TEXT);
CREATE TABLE IF NOT EXISTS clarifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ref TEXT, round INTEGER, kind TEXT, file TEXT, message_id TEXT, how TEXT,
  questions_json TEXT, created_at TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS ai_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, ref TEXT, message_id TEXT, task TEXT, provider TEXT, model TEXT,
  fallback_index INTEGER, attempt TEXT, latency_ms INTEGER, in_tokens INTEGER, out_tokens INTEGER, ok INTEGER,
  error TEXT, input_hash TEXT, input_chars INTEGER, output_json TEXT, prompt_version TEXT, confidence REAL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, ref TEXT, message_id TEXT, stage TEXT, by TEXT, data_json TEXT);
CREATE TABLE IF NOT EXISTS corrections (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, ref TEXT, grp INTEGER, field TEXT, old_json TEXT, new_json TEXT, by TEXT);
CREATE TABLE IF NOT EXISTS quota_usage (model TEXT, day TEXT, requests INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, PRIMARY KEY (model, day));
CREATE TABLE IF NOT EXISTS dead_letters (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, path TEXT, error TEXT, retries INTEGER DEFAULT 0, resolved INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, ref TEXT, kind TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER);
