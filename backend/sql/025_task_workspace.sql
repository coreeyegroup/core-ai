-- Task management metadata is separate from immutable execution evidence.
ALTER TABLE runs ADD COLUMN task_title text NOT NULL DEFAULT '',
 ADD COLUMN task_priority integer NOT NULL DEFAULT 1 CHECK(task_priority BETWEEN 0 AND 3),
 ADD COLUMN task_tags jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(task_tags)='array'),
 ADD COLUMN task_notes text NOT NULL DEFAULT '',
 ADD COLUMN task_revision integer NOT NULL DEFAULT 1,
 ADD COLUMN task_archived_at timestamptz,
 ADD COLUMN task_deleted_at timestamptz,
 ADD COLUMN task_workspace boolean NOT NULL DEFAULT false;
CREATE INDEX task_directory_created ON runs(created_at DESC,id DESC) WHERE task_deleted_at IS NULL;
CREATE INDEX task_directory_project ON runs(project_id,created_at DESC,id DESC);
CREATE INDEX task_directory_status ON runs(status,created_at DESC,id DESC);
CREATE INDEX task_directory_agent ON runs(agent_id,created_at DESC,id DESC);
