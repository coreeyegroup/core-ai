-- Preserve existing sequential mission execution. Parallel execution is explicit per launch.
ALTER TABLE mission_runs ADD COLUMN parallelism integer NOT NULL DEFAULT 1 CHECK(parallelism BETWEEN 1 AND 4);
ALTER TABLE mission_runs ADD COLUMN active_children jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(active_children)='array');
