# Task management workspace

## Overview

The existing durable inference runs remain the source of truth. A separate task directory supports pagination (25, 50 or 100 rows per page), literal search, project/agent/model/status/type/priority/tag filters, stable ordering, page-level selection, recoverable Trash, archive and restore. The older /api/v1/runs response shape and recent-history limit remain compatible for existing integrations. The new /api/v1/task-manager endpoint provides the paginated view. Metadata and all execution records are retained in PostgreSQL; moving a task to Trash does not remove its output, artifacts or audit history.

## Editing and execution

- Create a task with title, priority, tags and notes; choose project, agent, model, skills and execution limits as before.
- Edit metadata independently of the run status. Optimistic revision checks prevent unnoticed concurrent changes.
- Change execution configuration only for queued standalone workspace tasks created after this release, by the original requester, with a matching revision; the worker row lock prevents changes after claim. Managed mission/API runs and historical runs without explicit provenance cannot be rewritten. Agent and skill configuration is re-evaluated at edit time; choose required skills again.
- Duplicate a standalone agent task or edit and rerun a terminal task. A terminal source is linked as retry_of; its output and provenance remain immutable. Durable research retains its own pause/resume/retry and scheduling workflow.
- Cancel active tasks before moving to archive/trash. Bulk actions are explicitly confirmed, apply only to selected page rows, and report partial failures. Restore returns a task to the active directory. No permanent purge is provided.
- Priority is organizational (sort/filter), not execution preemption. Scheduling and pause/resume remain supported by the existing durable research workflow; standard running tasks can be cancelled, not paused mid-inference.

## Resource controls

In Models > Execution & resource policy, set outstanding inference queue capacity (1–500) and workspace queue reserve (0–499, effective reserve is clamped below capacity). This admission limit counts outstanding inference work, including Chat, standard Tasks and automation. Existing environment defaults remain in effect if policy has not been configured. Default capacity 20; set 100 or 200 if required. The separate 1–4 concurrent inference limit remains unchanged. More queued work does not imply more GPU capacity. Lowering limits drains existing work without cancellation.

## Understand Anything build

The supplied upstream test log shows 21 failures with spawnSync git ENOENT, while 1006 tests passed. The isolated Debian-based OpenCode image lacked Git. The package-specific build now installs Git before its full upstream test suite; no upstream tests are suppressed. Run a fresh package review because the Dockerfile and approval digest change. Review and approve the new build manually. Existing Trading Skills package plan and its installed image are unchanged; the MCP adapter implementation digest includes package_runtime.py, so original MCP tool qualification requires a fresh review.

## Verification and deployment

Run full CI and deploy the same reviewed commit to both app and lab manager. Migration 025 adds task metadata/indexes without deleting existing task data. Before deployment, complete active jobs and review database backup/installer output. Verify the paginated directory, a queued edit, cancellation, linked new attempt, archive/restore and Trash/restore. Original upstream package installation and actual inference concurrency require server acceptance.
