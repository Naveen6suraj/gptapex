# Odysseus APEX runtime foundation

This package adds an additive mission runtime and local planning intelligence to the
supplied Odysseus codebase.

## Current capabilities

- Durable SQLite mission records, metadata and append-only event history.
- Validated mission lifecycle transitions.
- Workspace-confined file listing, reading and atomic writing.
- Async subprocess execution with bounded timeouts and structured results.
- FastAPI API under `/api/apex` (registered in `app.py`).
- Mission create/list/read/transition/event endpoints.
- Workspace file list/read/write and restricted command-execution endpoints.
- Local Ollama availability/model discovery and structured implementation planning.
- Plans are persisted to the mission record; plan generation never executes steps.

## API overview

- `GET /api/apex/health`
- `GET /api/apex/intelligence/status`
- `GET /api/apex/missions`
- `POST /api/apex/missions`
- `GET /api/apex/missions/{mission_id}`
- `POST /api/apex/missions/{mission_id}/plan`
- `POST /api/apex/missions/{mission_id}/transition`
- `POST /api/apex/missions/{mission_id}/events`
- `GET /api/apex/workspace/files`
- `GET /api/apex/workspace/file`
- `PUT /api/apex/workspace/file`
- `POST /api/apex/workspace/command`

Workspace and mutation endpoints require administrator access and reject cross-site
mutations. The command policy is intentionally restrictive, not a general-purpose
shell.

## Local model policy

- Default Ollama endpoint: `http://127.0.0.1:11434`.
- Optional local override: `APEX_OLLAMA_URL`, accepted only for localhost/loopback.
- Only models already returned by Ollama `/api/tags` are selectable.
- No model downloads, paid APIs, or cloud fallback.
- If Ollama is unavailable, the API returns a clear unavailable status.
- Model-generated plans are treated as untrusted data and are not executed.

## Safety and limitations

- Workspace paths are validated by Odysseus' existing workspace vetter.
- File operations reject paths that resolve outside the workspace.
- Shell interpreters and shell operators are blocked.
- Only selected development executables are permitted.
- This is not an OS-level sandbox. Use a trusted local deployment, keep
  authentication enabled, and use a dedicated project workspace.
- Autonomous plan execution, approval UI, multi-agent delegation, browser automation
  and dashboard UI are not yet implemented by this phase.


## Phase 5: bounded mission orchestration

`POST /api/apex/missions/{mission_id}/inspect` accepts explicit structured actions. The orchestrator currently auto-runs only `list_files` and `read_file`, persists each step and result in SQLite, caps a batch at 10 actions, blocks path traversal and common secret/config files, and rejects duplicate step IDs. It does not interpret free-form plan text as executable instructions. Mutations and shell commands remain approval-gated; this phase does not auto-run model-generated plans. `GET /api/apex/missions/{mission_id}/steps` returns durable step history.

## Phase 6: evidence-based review and bounded recovery

- `POST /api/apex/missions/{mission_id}/review` evaluates persisted step outcomes, records a review report in mission metadata, and appends an audit event.
- `POST /api/apex/missions/{mission_id}/recover` accepts explicit step IDs and retries only failed, read-only `list_files` / `read_file` actions whose recorded error matches a narrow transient-error classification.
- Recovery is capped at two retries per original step and ten requested step IDs per batch. Permanent failures, mutating actions, command execution, and arbitrary plan text are never retried or executed.
- Review is evidence-based bookkeeping, not an independent LLM code review. It does not claim that source code is correct or that the whole application passed its tests.

## Phase 7: local AI mission review

- `POST /api/apex/missions/{mission_id}/ai-review` requests an advisory review from an already-installed local Ollama model.
- The reviewer receives bounded persisted mission-step evidence, treats evidence text as untrusted input, validates and bounds the returned JSON, and stores the report plus an audit event in SQLite.
- Findings include severity, category, message, supporting evidence, recommendation, and verification gaps.
- The reviewer is advisory only: it cannot modify files, execute commands, approve commands, or mark a mission complete. It does not claim a test passed without recorded evidence.
- No model downloads, paid APIs, or cloud fallback are used. If local Ollama is unavailable, the endpoint returns a clear service-unavailable response.

### Phase 7 API

- `POST /api/apex/missions/{mission_id}/ai-review` with optional `{"model":"installed-model-name"}`.

## Phase 8: restart recovery and Windows first-run experience

- Added `START-ODYSSEUS-APEX.bat` as a double-click Windows entry point and
  `START-HERE.txt` with the main file locations, prerequisites, startup steps,
  local URL, and troubleshooting guidance.
- Added `GET /api/apex/runtime/diagnostics` for Python/platform and local Ollama
  availability information. It reports local-only policy and does not install
  models or switch to a cloud provider.
- Added `POST /api/apex/missions/recover-interrupted` to mark missions left in
  planning/executing/verifying as interrupted after a process restart. Missions
  waiting for user approval are intentionally preserved.
- Added `POST /api/apex/missions/{mission_id}/resume` to return an interrupted
  mission to the queue. This is an explicit administrative action and does not
  start execution or run tools.
- Resume is deliberately manual; there is no background auto-resume or hidden
  execution on application startup.

**Phase 8 verification:** 46 APEX-focused tests passed; Python compile check
passed. The suite emits one existing SQLAlchemy deprecation warning. This does
not verify a complete Windows installation, real Ollama inference, or the full
upstream application boot.

## Phase 9: verification planning

- Added `POST /api/apex/missions/{mission_id}/verification/recommendations`.
- The planner detects Python test configuration and `tests/`, plus a valid
  `package.json` test script, and proposes bounded commands (`pytest -q` or
  `npm test`).
- Recommendations and supporting file markers are persisted in mission
  metadata and the event log.
- Recommendations are proposals only. No test command is executed; the user
  must prepare the exact command through the existing approval endpoint and
  approve it separately. Unknown projects receive no guessed command.
- `package.json` is read through workspace-confined file access with a size cap.

**Phase 9 verification:** 51 APEX-focused tests passed; Python compile check
passed. One existing SQLAlchemy deprecation warning remains. Test recommendations
are tested with fixtures; no test command was executed on the user's laptop.

## Phase 10: approval-gated verification execution

- Added `POST /api/apex/missions/{mission_id}/verification/prepare` to turn a
  previously persisted recommendation ID into an exact, one-time command approval.
  It accepts only the built-in `python-pytest` (`pytest -q`) and `node-npm-test`
  (`npm test`) recommendation IDs and revalidates the command against the workspace
  tool policy. Arbitrary client-supplied command strings are not accepted here.
- The endpoint only prepares an approval; it does not run tests. The existing
  `POST /api/apex/approvals/{approval_id}/approve` endpoint is still required to
  execute the exact command after the operator reviews it.
- Added `GET /api/apex/missions/{mission_id}/verification/results` to report
  persisted pytest/npm-test approval states, exit codes, errors, and captured output.
  Pending approvals are clearly reported as pending, not as test results.
- Approval expiry, one-time claim, command integrity binding, timeout bounds,
  and workspace validation continue to apply.

**Phase 10 verification:** 53 APEX-focused tests passed; `compileall` passed.
One pre-existing SQLAlchemy deprecation warning remains. The new tests verify
recommendation-to-approval flow and that preparation does not execute tests.
No test command was run against the user's Windows workspace. Full application
boot and real Ollama inference remain unverified.


## Phase 12: same-origin APEX Mission Console

- Open `http://127.0.0.1:7000/api/apex/dashboard` after starting the existing
  application. The page is served by the same FastAPI origin as the APEX API.
- Create and select missions, generate a local Ollama plan, run bounded read-only
  workspace inspection, request deterministic evidence review or advisory local
  AI review, and generate test recommendations.
- The UI uses `textContent` for mission-supplied text and makes same-origin API
  requests. Existing administrator checks remain enforced by the API.
- The dashboard does not approve commands or changes on the user's behalf.
  Command execution and workspace modifications still require the existing
  explicit approval endpoints.
- The dashboard is an initial operator console, not a replacement for the
  existing full Odysseus chat interface.

### Phase 13 operator controls

The APEX Mission Console now renders pending command approvals and workspace
change proposals. Operators can review exact commands and diffs, explicitly
approve execution or file changes, and roll back applied changes using their
verified backups. The browser UI is a convenience layer over the existing
admin-gated API; it does not bypass server-side authorization, approval expiry,
one-time approval, hash checks, or rollback integrity checks.

## Phase 14: local AI fix proposals

- `POST /api/apex/missions/{mission_id}/changes/generate` accepts a project-relative
  existing source path, actual error/test evidence, and optionally an already-installed
  Ollama model name.
- The generator reads only a bounded UTF-8 source file, uses loopback Ollama, and asks
  for a complete replacement file plus a concise summary, assumptions, and verification
  suggestions. Source and error text are treated as untrusted data.
- The generated replacement is passed to `ChangeProposalManager`; it is stored as a
  pending, hash-bound proposal with a unified diff. The source file is not written.
- The operator console now exposes this workflow. The resulting diff appears in the
  existing approval/change review area. Applying or rolling back still requires the
  separate explicit operator action and integrity checks.
- Model downloads, cloud fallback, arbitrary tool execution, and automatic file writes
  are disabled. This workflow requires an already-installed local Ollama model.

**Phase 14 verification:** 67 APEX-focused tests passed; Python compilation,
JavaScript syntax, dashboard-control presence, and ZIP integrity checks passed.
Tests mock the Ollama response; real local inference and full application startup
remain unverified on the user's Windows machine.

### Read-only environment check

From the extracted project root, run `py -3 scripts\\apex-doctor.py` on
Windows. This reports missing core dependencies, required files, whether the
local server port is available, and whether Ollama is reachable. It makes no
changes and never downloads models.

### Windows startup verification

The Windows launcher runs `scripts/apex-startup-check.py` after installing the
project requirements and before first-time setup. This imports the actual
FastAPI application and confirms that key APEX routes are registered. If an
import fails, the launcher stops before opening a server and prints the error.

You can run the check manually from the project root with:

```powershell
venv\Scripts\python.exe scripts\apex-startup-check.py
```

The read-only diagnostic also performs this check by default:

```powershell
venv\Scripts\python.exe scripts\apex-doctor.py
```

Use `--skip-app-import` only when you specifically want dependency and file
checks without importing the full application.


### Phase 17 installation preflight

The Windows launcher now runs `scripts/apex-doctor.py` after installing the
requirements and before creating runtime state. It checks required imports,
`pip check` consistency, required files, actual FastAPI import and key APEX route
registration, and whether the requested bind address/port is available. Ollama
status is informational for startup and remains optional until local AI features
are used.

Run manually from the project root:

```powershell
venv\Scripts\python.exe scripts\apex-doctor.py --host 127.0.0.1 --port 7000
```

To save a report intentionally:

```powershell
venv\Scripts\python.exe scripts\apex-doctor.py --json-out apex-diagnostic.json
```


### Workflow compiler integrity

Compiled plans are persisted atomically with their task rows, fingerprint, and
audit events. Compilation rejects non-boolean `requires_approval` values and
refuses to mix changed plans into an existing mission history. Compiled task
records remain planning artifacts; they are not executable instructions.

### Compiled workflow execution (Phase 20)

After creating a mission, generating a local plan, and compiling it, the Mission
Console displays the compiled tasks. An operator may explicitly run a read-only
file listing for an eligible task. The API accepts only `list_files` and
`read_file`, enforces task dependencies, blocks approval-required tasks, and
persists evidence. Natural-language task text is never converted into a command.
No write, shell, or arbitrary code execution is enabled by this workflow path.

## Specialist agents (Phase 22)

APEX includes four genuinely model-backed specialist roles: architecture, independent review, debugging, and verification. Each role makes a separate request to an already-installed local Ollama model and receives only bounded mission evidence. Reports are persisted in mission metadata and the event log. Agents have no tool interface and cannot execute commands, inspect files, apply changes, approve operations, or run tests. Their output is advisory and must be checked against actual project evidence. No model is downloaded and no cloud fallback is available.

API:
- `GET /api/apex/agents` — list specialist roles and their no-tools policy.
- `POST /api/apex/missions/{mission_id}/agents/run` — run one role with `{ "agent_id": "reviewer", "model": null }`.
- `GET /api/apex/missions/{mission_id}/agents/reports` — retrieve persisted reports.

The dashboard exposes the same specialist controls. Real inference requires Ollama to be running locally with an already-installed model.

## Phase 23: project intelligence and local preview inspection

Phase 23 adds two bounded, local-only capabilities:

- `POST /api/apex/missions/{mission_id}/project-index` builds a metadata inventory
  of an authorized workspace. It records relative paths, sizes, SHA-256 hashes,
  language counts, project-manifest hints and Python declaration names/line numbers.
  It skips common build/dependency directories, secret-like files, symlinks, binary
  and unsupported files, and files larger than 512 KiB. The inventory is persisted
  in mission metadata; source file contents are not persisted by the indexer.
- `GET /api/apex/missions/{mission_id}/project-index` retrieves the latest inventory.
- `POST /api/apex/missions/{mission_id}/preview/inspect` probes a caller-supplied
  HTTP(S) URL only when the host is `localhost` or an IP loopback address and an
  explicit valid port is present. It does not follow redirects, reads at most 512
  KiB, and summarizes HTML title, headings and links. It does not execute JavaScript,
  take screenshots, or provide full browser automation.

Both capabilities are admin-gated, same-origin mutation endpoints, and persist a
small audit event. The Mission Console exposes controls for both. No model download,
cloud service, or paid API is required.
