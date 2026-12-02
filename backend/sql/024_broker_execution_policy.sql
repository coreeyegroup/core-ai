ALTER TABLE broker_analysis_tasks
    ADD COLUMN collected_at TIMESTAMPTZ,
    ADD COLUMN quote_evidence JSONB NOT NULL DEFAULT '{}';

ALTER TABLE broker_order_submissions
    ADD COLUMN account_id TEXT,
    ADD COLUMN intent_hash TEXT,
    ADD COLUMN policy_hash TEXT,
    ADD COLUMN notional NUMERIC,
    ADD COLUMN approved_by UUID REFERENCES users(id),
    ADD COLUMN approved_at TIMESTAMPTZ,
    ADD COLUMN submitted_at TIMESTAMPTZ,
    ADD COLUMN broker_state JSONB,
    ADD COLUMN reconciled_at TIMESTAMPTZ,
    ADD CONSTRAINT broker_independent_approval CHECK (approved_by IS DISTINCT FROM submitted_by),
    ADD CONSTRAINT broker_intent_notional_positive CHECK (notional > 0);

CREATE INDEX broker_account_submission_budget
    ON broker_order_submissions(account_id, submitted_at)
    WHERE submitted_at IS NOT NULL;
