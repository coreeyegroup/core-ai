-- Optional project-native COREI integration. Reuses encrypted external credentials.
CREATE TABLE project_corei_connections (
 project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
 connection_id uuid NOT NULL REFERENCES external_api_connections(id) ON DELETE CASCADE,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE project_trading_snapshots (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
 connection_id uuid REFERENCES external_api_connections(id) ON DELETE SET NULL,
 connection_version integer NOT NULL, created_by uuid NOT NULL REFERENCES users(id),
 source_id uuid REFERENCES documents(id) ON DELETE SET NULL,
 request jsonb NOT NULL, snapshot jsonb NOT NULL, max_age_seconds integer NOT NULL,
 max_quote_age_seconds integer NOT NULL, scan_job uuid, scan_request jsonb, scan_results jsonb,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX project_trading_snapshots_recent ON project_trading_snapshots(project_id,created_at DESC,id);
CREATE TABLE project_trading_analyses (
 run_id uuid PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
 snapshot_id uuid NOT NULL REFERENCES project_trading_snapshots(id) ON DELETE CASCADE,
 instrument text NOT NULL, submission jsonb, signal jsonb, risk jsonb,
 submitted_at timestamptz, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX project_trading_analyses_snapshot ON project_trading_analyses(snapshot_id);

-- Only the server-owned trading candidate schema is attached; generic task APIs cannot set it.
ALTER TABLE runs ADD COLUMN response_schema jsonb;
