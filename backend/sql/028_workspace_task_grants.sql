ALTER TABLE runs ADD COLUMN workspace_request_id UUID;
ALTER TABLE runs ADD COLUMN workspace_request_digest TEXT;
CREATE UNIQUE INDEX runs_workspace_intent ON runs(requested_by,workspace_request_id)
    WHERE workspace_request_id IS NOT NULL;

CREATE TABLE project_agent_grants (
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    agent_version INTEGER NOT NULL CHECK (agent_version > 0),
    issued_by UUID NOT NULL REFERENCES users(id),
    granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY(project_id,agent_id)
);

ALTER TABLE chat_generations ADD COLUMN agent_version INTEGER;
