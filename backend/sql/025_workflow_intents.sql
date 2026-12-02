CREATE TABLE workflow_intents (
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    operation text NOT NULL,
    request_id uuid NOT NULL,
    body_digest text NOT NULL,
    response jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id, operation, request_id)
);

CREATE INDEX master_plans_mission_index ON master_plans(mission_id) WHERE mission_id IS NOT NULL;

CREATE TABLE agent_factory_tests (
    run_id uuid PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    record_id uuid NOT NULL REFERENCES agent_factory_records(id) ON DELETE CASCADE
);
