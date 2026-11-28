-- Preserve every project; opt-in modules are independent of project categories.
ALTER TABLE projects ADD COLUMN category text NOT NULL DEFAULT 'General' CHECK (char_length(category) BETWEEN 1 AND 80);
ALTER TABLE projects ADD COLUMN trading_enabled boolean NOT NULL DEFAULT false;
-- Preserve access to explicitly linked integrations and historical trading records.
UPDATE projects p SET trading_enabled=true WHERE EXISTS (SELECT 1 FROM project_corei_connections c WHERE c.project_id=p.id) OR EXISTS (SELECT 1 FROM project_trading_snapshots s WHERE s.project_id=p.id);
