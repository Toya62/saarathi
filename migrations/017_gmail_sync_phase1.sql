-- Migration 017: Gmail OAuth/history sync, review queue fields, application timeline
-- Reference snapshot for PostgreSQL. The source of truth is setup_db() and
-- _apply_migrations() in src/db/database.py; do not apply this file blindly.

ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS gmail_message_id TEXT;
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS gmail_thread_id TEXT;
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS pre_filter_reason TEXT;
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS event_type TEXT;
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS classification_status TEXT;
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS classification_reason TEXT;

ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS event_type TEXT;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS action TEXT;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS deadline TEXT;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS evidence_quote TEXT;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS match_confidence REAL;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS match_basis TEXT;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS classification_status TEXT DEFAULT 'classified';
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS unclassified_reason TEXT;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS priority TEXT DEFAULT 'normal';
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS notified_at TEXT;
ALTER TABLE email_review_queue ADD COLUMN IF NOT EXISTS notification_error TEXT;

CREATE TABLE IF NOT EXISTS gmail_sync_state (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email_address TEXT,
    history_id TEXT,
    watch_expiration TEXT,
    watch_topic TEXT,
    watch_error TEXT,
    last_watch_attempt_at TEXT,
    last_poll_at TEXT,
    last_sync_at TEXT,
    last_sync_status TEXT DEFAULT 'connected',
    last_error TEXT,
    last_error_code TEXT,
    last_resync_at TEXT,
    health_state TEXT DEFAULT 'connected',
    health_reason TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS application_timeline (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    review_id INTEGER,
    event_type TEXT NOT NULL,
    summary TEXT,
    evidence_quote TEXT,
    deadline TEXT,
    occurred_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS unq_processed_emails_user_gmail_msg
    ON processed_emails(user_id, gmail_message_id);
CREATE INDEX IF NOT EXISTS idx_processed_emails_user_gmail_msg
    ON processed_emails(user_id, gmail_message_id);
CREATE INDEX IF NOT EXISTS idx_email_review_queue_user_state
    ON email_review_queue(user_id, review_state);
CREATE INDEX IF NOT EXISTS idx_email_review_queue_user_gmail
    ON email_review_queue(user_id, processed_email_id);
CREATE UNIQUE INDEX IF NOT EXISTS unq_application_timeline_review
    ON application_timeline(review_id);
CREATE INDEX IF NOT EXISTS idx_application_timeline_app
    ON application_timeline(user_id, application_id);
