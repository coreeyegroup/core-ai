-- A project roster organizes reusable agents without granting access to another user's agent.
CREATE TABLE project_agents (
 project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
 agent_id uuid NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
 project_role text NOT NULL DEFAULT '',
 assigned_by uuid NOT NULL REFERENCES users(id),
 assigned_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(project_id,agent_id)
);
CREATE INDEX project_agents_agent ON project_agents(agent_id);
-- NULL distinguishes historical runs from new, explicitly frozen project instructions.
ALTER TABLE runs ADD COLUMN project_instructions text;
