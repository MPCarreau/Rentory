-- Migration 003: Transactional notification outbox.
-- Stores notification tasks for asynchronous processing.

-- An outbox is a database table that stores tasks requiring communication with an external service.
-- It ensures that pending notifications are not lost if Rentory crashes or restarts.

CREATE TABLE IF NOT EXISTS outbox_events (

    id BIGSERIAL PRIMARY KEY,

    reservation_id BIGINT NOT NULL
        REFERENCES reservations(id),

    event_type VARCHAR(100) NOT NULL,

    payload JSONB NOT NULL,

    idempotency_key VARCHAR(255) NOT NULL UNIQUE,

    status VARCHAR(30) NOT NULL DEFAULT 'pending'
        CHECK (
            status IN (
                'pending',
                'processing',
                'completed',
                'needs_attention'
            )
        ),

    attempts INTEGER NOT NULL DEFAULT 0,

    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    last_error TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    processed_at TIMESTAMPTZ,

    locked_until TIMESTAMPTZ
);

-- Helps the worker efficiently find pending tasks.

CREATE INDEX IF NOT EXISTS idx_outbox_pending
ON outbox_events (status, next_attempt_at);