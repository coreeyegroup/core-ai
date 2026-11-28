# Repository runtime and concurrent execution upgrade

## Architecture and compatibility

CORE-AI remains the control plane. Preserve repository source and native runtime rather than interpreting instructions as an executable implementation.

- Skills: existing collection/version controls and bounded instruction context; Tasks now have explicit automatic/manual/off selection and retain an exact approved skill snapshot.
- Programs: existing qualified recipes remain available. New reviewed CLI and MCP capabilities enter the same program catalog, agent permission scopes, durable jobs, mission steps and result history.
- Native profiles: original OpenCode plugins, hooks and registered skills remain separate from instruction-only use. Native tools require a qualification receipt for the precise repository/profile/model combination; registration alone is not qualification.
- Scheduler: one database-backed worker supervisor, 1–4 concurrent inference jobs shared by Chat, Tasks and API automation, a separately bounded automation admission limit, per-job cancellation and lease renewal. The existing program gateway still serializes isolated executable jobs. Mission scheduling does not wait for program execution.
- Missions: each launch specifies 1–4 independent steps. Prerequisites must be successful (or explicitly skipped by the existing condition mechanism). Failed branches stop admission and drain active siblings before retry. Existing sequential missions retain their behavior. Migration 024 adds parallelism and active_children to mission runs.

Start with concurrency 1. On a capable model host, enable 2 in Models > Execution & resource policy and leave the automation limit at 1. The real host may queue or slow concurrent requests. Reducing the configured capacity does not cancel running jobs.

## Original executable integration

In the lab manager checkout, use the read-only status commands:

    python3 lab/package_runtime.py status
    python3 lab/repository_mcp.py status
    python3 lab/repository_cli.py status
    python3 lab/native_execution.py status

For a reviewed pinned upstream source, acquire and inventory it with the existing manager:

    python3 lab/manager.py sync OWNER/REPO --commit FULL_COMMIT
    python3 lab/manager.py inventory OWNER/REPO --commit FULL_COMMIT

Do not run unreviewed third-party setup scripts. Use an approved runtime image that already contains the required dependencies.

For a CLI capability, create a descriptor outside the repository checkout, with these fields (illustrative only, not a runnable upstream recipe):

```json
{
  "schema": 1,
  "repository": "owner/repo",
  "commit": "FULL_40_CHARACTER_COMMIT",
  "image": "sha256:EXACT_LOCAL_IMAGE_ID",
  "name": "Original executable name",
  "argv": ["python3", "documented-entrypoint.py", {"parameter": 0}],
  "parameters": [{"name": "quantity", "type": "number"}],
  "fixture": [2],
  "expect": "EXPECTED_RESULT_MARKER",
  "timeout": 60
}
```

Review the actual source, entry point, image and fixture before approval. The adapter binds typed parameters to fixed arguments; it is not an arbitrary model-generated command runner. It copies the pinned source into an ephemeral isolated container workspace with no network, no host credentials, no Docker socket, and bounded execution and result sizes.

    python3 lab/repository_cli.py review /path/to/descriptor.json
    python3 lab/repository_cli.py qualify /path/to/descriptor.json --approve REVIEWED_DIGEST

For MCP, use the exact installed upstream package and advertised tool. Current supported package build recipes are understand-anything and trading-skills. Example review for a tool only if advertised by the installed build:

    python3 lab/repository_mcp.py review trading-skills get_version --fixture '{}' --expect '0.29.1'

If the review succeeds and the source and fixture are approved, run the corresponding qualify command with the exact reviewed digest. No tool is exposed as qualified unless the actual fixture result passes. An MCP tool's input is a single JSON argument object supplied as the program's one parameter. The original tool schema and result provenance are preserved. No external credentials or live market/order access are provided.

After qualification, refresh Tools and grant the exact capability to an agent through the existing program scope. Run it from Tools, a permitted agent or a mission. The source commit and image must still match when the job executes.

## Acceptance and boundaries

- Check two independent inference jobs are RUNNING together (capacity 2), and a third waits. Cancel one and inspect the other result; reduce capacity to 1 and ensure existing jobs drain.
- Launch a mission with two independent tasks and a third dependent on both. Both eligible steps may be admitted; the third must wait for their successful completion. Check pause, cancel, retry and child history.
- Test the exact CLI or MCP fixture on the Ubuntu runtime before enabling that capability in an agent. A receipt proves the reviewed fixture, not every function of its repository.
- Native Superpowers/Ponytail workflow completion is not yet established on the available Ollama host. Native execution remains gated; instruction-only use is distinct. No full upstream feature coverage is claimed.
- General dependency installation automation, arbitrary remote MCP/HTTP connectors, automatic host selection, dynamic agent creation/delegation, persistent repository-editing workspaces and arbitrary plugin ecosystems are not delivered by this upgrade. They require additional reviewed adapters and qualification.

## Deployment

Check CI for the exact commit. On Ubuntu, keep the application and lab-manager checkouts at the same reviewed commit and ensure both are clean. Use the existing lab/install-integration.sh --approve-deploy only after operator review, during a maintenance window with no active tasks. This uses the established application backup, build, schema migration and release workflow. Do not bypass qualification or overwrite existing receipts. Verify core-ai-api, core-ai-worker and core-ai-lab-gateway are active after deployment.
