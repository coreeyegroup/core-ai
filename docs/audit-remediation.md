# CORE-AI audit remediation

The baseline audit reviewed release 1.11.0 at ca0cf7a. The running workstation reports its source commit in the public health response. Authenticated readiness adds migration and component evidence. Compare the public revision with both checkouts before counting a deployment as verified.

| Finding | Changes in this branch | Qualification still needed |
|---|---|---|
| G01 | Direct broker execution defaults to disabled. Explicit account, instrument, quantity, daily and per-order notional, quote freshness and price deviation limits. Separate approver by default, immutable intent and persisted broker reconciliation. | Use the simulated broker tests for release acceptance. A separate COREI proposal connector and real-account policy qualification are pending. |
| G02 | Chat and regular task streams require a terminal provider message. EOF retains partial output and records failure. | Measure stop latency against a silent production-model stream. |
| G03 | Missions accept versioned agent output contracts and typed references. Missing/skipped dependencies produce explicit validation failures. | Run representative contracts on installed models. |
| G04 | Bounded optional inference slots and per-model caps, fair project/client selection, queue telemetry and existing single-slot default. | Measure 100 mixed work items, interactive latency, model memory and program pressure on the intended hardware. The mission step cursor remains sequential. |
| G05 | Project-aware Agents, Tasks, Workflows and Connections, resource URL coordinates, and return navigation. | Signed-in browser validation across roles, split panes, desktop and mobile. |
| G06 | Use-only project grants pin agent versions and are rechecked at execution. Owner or administrator controls the profile. | Verify two independent project members using the same approved agent. |
| G07 | Disabled factory profiles can run bounded analysis-only tests before qualification and enablement. Missions track invalidated approvals and preserve effective reviewed skill snapshots. | Exercise qualified activation and invalidated-plan review with the installed models. |
| G08 | Current grants, actor and connector scope are checked at inference dispatch and completion and before webhook delivery. | Verify revocation timing and in-flight side effects during host and dependency failures. A request already transmitted requires reconciliation. |
| G09 | Workspace task, planner and mission starts support stable request IDs and payload matching. Replay has a distinct request intent and stable webhook event ID. | Verify loss of acknowledgement and retries with a real client. Receivers should deduplicate by event ID. |
| G10 | Reviewed profile test records link a source run to an exact agent version. Lab qualification separates runtime health, registration and representative recipe execution. | Full upstream native model-driven scenarios, evaluator datasets and scoring per model digest are pending. |
| G11 | Common lexical retrieval uses immutable source revisions and records method and truncation. Chat export and citation links preserve known versions. | Establish a multilingual citation benchmark and token-aware context measurement before considering hybrid retrieval. |
| G12 | Lab health binds to release identity and verifies the private launcher. Operator-disabled recipes are omitted from qualified dispatch. | Test isolated package builds, source trust and tool-result policy through real native and MCP workflows. General inbound MCP remains pending. |
| G13 | Local sessions exclude dedicated service principals. Project grants add collaboration without expanding installation-level authority. | Use separate installations on separate hosts or VMs for different institutions. Organization tenancy and federated identity are pending. |
| G14 | Dedicated automation identity, transferable ownership and service-scoped execution. Replay and revocation checks use current identity and scope. | Verify external client continuity across owner departure, key rotation and callback retry. |
| G15 | Optional strict provider metadata and digest admission with concurrency and queue visibility. Local private Ollama adapter remains available. | Verify Windows reachability, restart recovery and capacity at the expected context sizes. |
| G16 | Stable cursor options on task, chat, file and artifact lists, plus chat exports with source/file references and answer status. | Configurable retention and portable project bundles remain pending. |
| G17 | Public build identity, authenticated dependency status, lab protocol/launcher checks, and release gate. | Verify on the target services and configure monitoring for agreed thresholds. |
| G18 | Guided mission conditions, capability and project handoffs, plus visible prerequisites and factory steps. | Complete a first-time operator walkthrough on the signed-in application. |
| G19 | Lazy-loads major workspace modules and preserves the existing workbench settings. | Measure real cold load, keyboard focus, zoom, high contrast and small layouts. |
| G20 | Session startup distinguishes authorization from connectivity failure. Model interruption and timeout feedback retain partial results. | Verify signed-in browser recovery without losing drafts. |
| G21 | Private backup manifests verify file integrity before the same-host restore check, which records elapsed time. Release evidence identifies the source revision. | Set recovery objectives and complete an encrypted off-host restore with separate key custody. |
| G22 | CI provisions both broker and skill fixture databases and retains Ubuntu, Caddy and Unix gateway checks. | Confirm the GitHub CI run at the reviewed revision, including the Unix socket and installer jobs. |

## Ubuntu rollout

Keep the application and manager on the same reviewed revision. The integrated installer restarts the lab gateway, verifies a reviewed offline recipe, builds the app, backs up the existing installation and applies migrations. Use it on installations with the lab enabled. On an app-only installation, use the workstation installer from the same reviewed application checkout.

Before rollout, check that both working trees are clean and important jobs have drained. Keep live broker policy unset unless the operator has qualified the specific connection, accounts and limits. Neither health checks nor this rollout require an order.

After rollout, run `./core-ai doctor` from the app checkout. Verify the public `/health` revision, the three systemd services on a lab installation, and signed-in readiness. Verify chat with a harmless prompt and a mission with approved offline capability. During a restore drill, keep the target isolated from real broker, webhook and model credentials. Restore the database, service configuration and lab receipts using a separate encrypted backup and key custody. Record restore elapsed time, migration count, a recovered artifact hash and the reproduced offline test results.
