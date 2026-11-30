# Odysseus APEX — implementation status

## Current delivery: Phase 10 — approval-gated verification execution

This is an additive extension to the supplied Odysseus base repository.

### Implemented across Phases 1–3

- SQLite-backed mission persistence and append-only event history.
- Validated mission lifecycle transitions and mission metadata updates.
- Workspace-confined file listing, reading and atomic writing.
- Asynchronous command execution with bounded timeouts and structured results.
- Conservative executable policy: selected project-development executables only;
  shell interpreters, shell operators, unknown executables and write-capable Git
  commands are blocked.
- FastAPI router mounted at `/api/apex`.
- Mission create/list/read/transition/event endpoints.
- Workspace file list/read/write and command execution endpoints.
- Workspace validation through the host application's existing `vet_workspace`.
- Administrator gating and cross-site mutation request rejection.
- Local Ollama discovery through its loopback `/api/tags` endpoint.
- Local model selection from already-installed models only.
- Structured implementation-plan generation through Ollama `/api/chat`.
- Plan validation and durable storage in mission metadata/event history.
- Explicit `execution_authorized: false`: planning never executes generated steps.
- Remote endpoints, cloud fallback and model downloads disabled in this APEX path.

### Verification performed in this environment

- Phase 1 foundation tests: 7 passed.
- Phase 2 API integration tests: 7 passed.
- Phase 3 local intelligence tests: 5 passed.
- Combined new APEX test suite: **19 passed**.
- Python compile check: passed.
- Router import/registration check: passed in the prior phase.
- HTTP smoke tests: mission lifecycle, file read/write, actual Python script execution,
  path traversal rejection, command-policy rejection and cross-site mutation rejection
  passed in the prior phase.
- Local planning endpoint tested with a mocked local model response and verified to
  persist the plan without authorizing execution.

The test environment emits unrelated spreadsheet warmup and SQLite ResourceWarnings.
The APEX tests themselves pass; those environment warnings are not treated as proof
that the full application is healthy.

## Not yet implemented or verified

- Full application boot and full upstream regression suite.
- Real Ollama inference against the user's Windows Ollama service (not accessible
  from this build environment).
- An autonomous mission worker that safely executes approved plan steps.
- Human approval UI, cancellation propagation and restart recovery.
- Multi-agent delegation and independent reviewer/debugger roles.
- Browser automation, preview and screenshot/DOM evidence pipeline.
- APEX dashboard UI and integration into the existing chat composer.
- MCP/Figma orchestration from the mission runtime.

## Free-only and deployment notes

The new planning path uses the existing Python stack and Ollama's local HTTP API.
It does not download models, call paid APIs, or fall back to cloud inference.
It selects from models already installed on the local Ollama server. If Ollama is
not running or no model is installed, the API reports that clearly and does not
silently install or switch providers.

This archive was built from the supplied `odysseus-dev (1).zip`, whose README
identifies it as the upstream Odysseus workspace. It did not contain the separate
APEX workspace path mentioned in the earlier architecture brief. Treat this as an
additive, tested engineering foundation, not as a verified replacement for a live
APEX installation.


### Phase 5 — bounded mission orchestration
- Added durable SQLite mission step records and event history.
- Added a structured orchestrator limited to read-only file listing and file reading.
- Added a maximum of 10 actions per request, duplicate-step protection, workspace path traversal protection, and common secret/config file blocking.
- Added inspect and step-history API endpoints.
- Model-generated plan text is not interpreted or executed; writes and commands remain behind explicit approval.
- Automated verification: see Phase 5 test report in this package.

**Phase 5 verification (2026-11-30):** `python -m compileall -q apex routes tests` passed. Focused APEX regression suite: **25 passed**. One pre-existing SQLAlchemy deprecation warning is emitted during test import. The upstream full application boot and full repository regression suite remain unverified in this environment.

## Phase 6 — review and recovery

Implemented a persisted, evidence-based review report for mission steps and a narrowly scoped recovery endpoint. Recovery is limited to explicitly selected failed read-only inspection steps with recognized transient errors, at most two retries per original step. No source files are modified, no shell commands are run, and no model-generated instructions are executed by this phase. Automated review is currently deterministic status/evidence analysis, not yet an independent model-based code review.

Validation in the supplied development environment: APEX-focused test suite passes; this does not establish a full upstream application boot or Windows installation verification.

## Phase 7 — local AI mission review

Added `apex/ai_review.py` and `POST /api/apex/missions/{mission_id}/ai-review`. The reviewer selects only an already-installed Ollama model, sends bounded persisted mission evidence to the loopback Ollama API, treats evidence as untrusted data, validates/bounds the JSON response, and persists an advisory report and audit event. The reviewer cannot execute tools, modify files, approve commands, or mark a mission complete. No model downloads, paid APIs, or cloud fallback are enabled.

**Phase 7 verification (2026-11-30):** APEX-focused test suite: **41 passed**. Python compile check passed. One pre-existing SQLAlchemy deprecation warning remains. Tests mock the Ollama response; real inference against the user's Windows Ollama service, full application boot, and live Windows installation remain unverified.

## Phase 8 — restart recovery and operator onboarding

Added a double-click Windows launcher (`START-ODYSSEUS-APEX.bat`) and a root-level
`START-HERE.txt` that identifies `app.py`, the launcher, the APEX modules, and the
local browser address. Added runtime diagnostics for Python/platform and local
Ollama availability. Added explicit restart recovery: planning/executing/verifying
missions can be marked interrupted, while approval-waiting missions are preserved.
An administrator can explicitly requeue an interrupted mission; requeueing does
not execute any tools. No background auto-resume is performed.

**Phase 8 verification (2026-11-30):** `python -m compileall -q apex routes tests`
passed. APEX-focused regression suite: **46 passed**. One pre-existing SQLAlchemy
deprecation warning remains. Real Windows startup, real local Ollama inference,
and full upstream application boot remain unverified.

## Phase 9 — verification planning

Added evidence-based test-command discovery for Python projects and Node projects
with a declared npm test script. Recommendations are persisted with evidence and
explicitly state that execution is not authorized. Unknown project types receive
no guessed command. The exact command must still pass through the existing
one-time approval flow. Package metadata is read through workspace-confined
access with a bounded size.

**Phase 9 verification (2026-11-30):** `python -m compileall -q apex routes tests`
passed. APEX-focused regression suite: **51 passed**. One pre-existing SQLAlchemy
deprecation warning remains. No user-machine test command or real Windows startup
was executed.


## Phase 10 — approval-gated verification execution

Added an endpoint that converts only a persisted, recognized test recommendation
(`python-pytest` or `node-npm-test`) into a one-time approval record. It revalidates
the exact argv using the workspace command policy and records an audit event.
Preparation never executes the test command; the existing exact-command approval
endpoint remains mandatory. Added a verification-results endpoint that exposes
persisted approval status, exit code, error, and captured output for test commands.
Pending approvals are not represented as test results.

**Phase 10 verification (2026-11-30):** `python -m compileall -q apex routes tests`
passed. Combined APEX-focused suite: **53 passed**. One pre-existing SQLAlchemy
deprecation warning remains. Tests prove that a discovered test recommendation
can be prepared for approval without executing it, and that arbitrary recommendation
IDs are rejected. No test command was run on the user's Windows workspace. Full
application boot, live Windows startup, and real Ollama inference remain unverified.

## Phase 11 — reviewed change proposals, approval, and rollback

Added `apex/change_proposals.py` and admin-gated endpoints to create, list,
approve/apply, and roll back workspace file-change proposals. A proposal is
persisted with the original and proposed SHA-256 hashes and a unified diff; merely
creating it does not modify the workspace. Applying requires a separate explicit
approval request, rechecks both hashes, restricts changes to existing UTF-8 text
files inside the mission workspace, blocks common secret/private-key files and
protected directories, and stores the original bytes in a per-proposal backup.
Rollback is also explicit and refuses to overwrite a file that changed after the
proposal was applied. New-file creation, binary files, automatic AI patch creation,
and automatic patch application are intentionally not enabled.

**Phase 11 verification (2026-11-30):** Phase 10 archive SHA-256 matched the
previously published value and `unzip -t` passed. All 53 Phase 10 APEX tests
passed before changes. After Phase 11, `python -m compileall -q apex routes tests`
passed and the focused APEX suite passed **62 tests** (including nine new change
proposal safety tests). One pre-existing SQLAlchemy deprecation warning remains.
A full `import app` smoke test is blocked in this build environment because the
`bcrypt` dependency is not installed here; it is declared in `requirements.txt`
and the Windows launcher installs that file before startup. Therefore full app
boot, Windows startup, and live Ollama inference are not claimed as verified.


## Phase 12 — APEX Mission Console

Added a same-origin operator dashboard at `/api/apex/dashboard`, with separate
HTML, JavaScript and CSS assets. It supports mission creation/selection, local
plan requests, read-only project inventory, evidence review, advisory local AI
review, and verification recommendations. It displays persisted mission steps,
approvals and change proposals. It does not auto-approve commands or changes.
The UI writes untrusted mission text through DOM `textContent` rather than
interpolating it into HTML.

**Phase 12 verification (2026-11-30):** APEX-focused regression suite: 62 passed;
`python -m compileall -q apex routes tests` passed. Dashboard route and both static
assets are covered by an HTTP test. One pre-existing SQLAlchemy deprecation
warning remains. Full upstream app startup and live Windows/Ollama behavior are
still not certified in this environment.

## Phase 13 — operator approval and change review controls

Extended the same-origin APEX Mission Console so operators can inspect persisted
command approvals and change proposals directly in the browser. Pending command
approvals display the exact argv and expiry; execution requires a separate button
click plus a browser confirmation, then calls the existing one-time approval
endpoint. Pending change proposals display their unified diff and require an
explicit apply action; applied proposals expose an explicit rollback action.
Command output and diffs are rendered with DOM `textContent` (not `innerHTML`).
This phase adds no automatic execution, model downloads, cloud inference, or
background mutation.

**Phase 13 verification (2026-11-30):** Re-extracted the Phase 12 archive and
re-ran its baseline APEX-focused suite before editing: **62 passed**. After the
console changes, `python -m compileall -q apex routes tests` passed, the APEX
suite passed **62 tests**, and `node --check static/apex-dashboard.js` passed.
The dashboard HTTP asset test now also checks for approval/apply/rollback controls
and guards against `innerHTML` usage. One existing SQLAlchemy deprecation warning
remains. No full upstream application boot, browser-driven end-to-end test, live
Windows startup, or real Ollama inference was performed in this environment.

## Phase 14 — local AI fix proposal workflow

Added `apex/ai_fix_generator.py` and `POST /api/apex/missions/{mission_id}/changes/generate`.
The generator reads one existing, bounded UTF-8 source file through the same protected
change-target policy, sends bounded source and user-supplied error evidence to an
already-installed loopback Ollama model, validates the returned complete replacement,
and creates a pending hash-bound proposal. It never writes the workspace file. The
Mission Console now has a source-path/error-evidence form and displays the generated
diff through the existing approval review controls. Applying and rollback remain
separate explicit actions.

**Phase 14 verification:** 67 APEX-focused tests passed; `python -m compileall -q
apex routes tests`, `node --check static/apex-dashboard.js`, dashboard HTML control
checks, and ZIP integrity passed. One existing SQLAlchemy deprecation warning remains.
Ollama calls were mocked in tests; live model inference, complete upstream app boot,
and Windows installation remain unverified.

## Phase 15 — Read-only Windows preflight diagnostics

Added `scripts/apex-doctor.py`, a read-only preflight utility that reports the
Python version, core import availability, required app/dashboard/launcher
files, requested local port availability, and loopback Ollama status. It does
not install dependencies, download models, modify files, or start services.
`START-HERE.txt` documents the command and distinguishes Ollama as optional for
basic application startup but required for local AI functions.

Validation is limited to the APEX-focused test suite, Python compilation,
archive integrity, and static inspection in the development environment. A
real Windows startup, full upstream test suite, and live Ollama inference still
require verification on the user's machine.

## Phase 16 — Windows startup integration checks

- Added `scripts/apex-startup-check.py` to import the real FastAPI app and verify key APEX routes are registered.
- Windows launcher now runs this check after dependency installation and before first-time setup/server startup; failures stop launch with the exact import error.
- Extended `scripts/apex-doctor.py` to perform and report the actual application import check by default; `--skip-app-import` is available for dependency-only diagnostics.
- Updated Windows start instructions to explain the new preflight stage.
- Focused APEX regression suite: 74 passed; Python compileall passed.
- Current development container startup check is **blocked** by missing `bcrypt` (also `mcp` and `markdown` are absent in the container). This is reported rather than hidden. Windows startup and real Ollama inference remain unverified.


## Phase 17 — installation and startup preflight hardening

- Expanded `scripts/apex-doctor.py` to check pip dependency consistency, critical
  APEX route registration, required application/dashboard files, and port availability.
- Added optional `--json-out` for saving a diagnostic report when the operator
  explicitly requests it. The default diagnostic remains read-only.
- The Windows launcher now runs the comprehensive doctor after dependency
  installation and before setup or server startup. A failed preflight stops the
  launch and displays the structured findings.
- Expanded the standalone startup checker to require the dashboard, inspection,
  verification-planning, and AI-fix endpoints in addition to core mission routes.
- Ollama remains optional for basic application startup; no model download or
  paid/cloud fallback is performed.

**Phase 17 verification:** baseline Phase 16 APEX-focused suite passed **74 tests**
before changes. After changes, the APEX-focused suite passed **78 tests**;
`python -m compileall -q apex routes scripts tests` and
`node --check static/apex-dashboard.js` passed. The comprehensive doctor was run
in the development container and correctly failed closed: `bcrypt`, `mcp`, and
`markdown` are missing, `app.py` cannot import because `bcrypt` is absent, and
`pip check` reports an unrelated pre-existing `moviepy`/`Pillow` version conflict
in that container. Ollama is not running there. These findings are explicitly
reported; they are not claimed as Windows failures. ZIP integrity passed. A clean
Windows venv, complete Windows application startup, and live Ollama inference
remain unverified and must be tested on the target laptop.

## Phase 18 — plan compilation into an auditable task graph

Added `apex/workflow_compiler.py` and admin-gated compile/read workflow endpoints.
A saved local-model plan is validated and compiled into durable `planned_task`
records with bounded fields, unique simple task identifiers, a conservative
sequential dependency chain, and a SHA-256 plan fingerprint. Compilation is
idempotent for the same plan and refuses to mix a changed plan into an existing
mission task history. Crucially, compiled records are inert planning artifacts:
they do not map natural-language descriptions to tools, do not execute commands
or file operations, and report `execution_authorized: false`.

**Phase 18 verification (2026-11-30):** `python -m compileall -q apex routes tests`
passed. Full APEX-focused suite: **87 passed**. The suite includes workflow
validation, idempotency, changed-plan rejection, inert task enforcement, and
HTTP endpoint tests. One pre-existing SQLAlchemy deprecation warning remains.
Full upstream app boot, Windows installation, browser end-to-end use, and real
Ollama inference remain unverified in this build environment.


## Phase 19 — workflow integrity and atomic persistence

- Re-audited the Phase 18 APEX suite before changes: **87 passed**.
- Fixed a schema-validation weakness where truthy strings such as `"false"` could
  be interpreted as `requires_approval=true`; the compiler now accepts only a
  JSON boolean for that field.
- Replaced per-task writes followed by separate metadata writes with one SQLite
  transaction that persists every task, the plan fingerprint, workflow metadata,
  and audit events atomically. A failed write rolls back the entire workflow.
- Made concurrent compilation idempotent for the same plan and fail closed for
  a changed plan or orphaned planned-task history.
- Added regression tests for strict boolean validation and transaction rollback.

**Phase 19 verification:** APEX-focused tests: **89 passed**; Python compileall,
JavaScript syntax check, ZIP integrity, and launcher/static file checks passed.
This does not certify a clean Windows install, full upstream test suite, live
Ollama inference, or browser end-to-end operation.

## Phase 20 — operator-bound workflow task execution

Added `apex/workflow_executor.py` and an admin-gated
`POST /api/apex/missions/{mission_id}/workflow/execute-inspection` endpoint.
The endpoint executes only an explicitly selected `list_files` or `read_file`
action against a compiled task. It does not interpret the task's natural-language
title or description as a command. Sensitive paths and traversal are rejected;
tasks marked `requires_approval` cannot use this path; dependencies must already
be completed; and an atomic SQLite claim prevents concurrent/replayed execution.
Evidence and task status are persisted. The Mission Console now exposes workflow
compilation and a deliberate read-only listing action for eligible queued tasks.
Writes, shell commands, arbitrary code, and AI-directed execution remain disabled
in this workflow executor and continue to require their separate approval paths.

**Phase 20 verification (2026-12-01):** 95 APEX-focused tests passed, including
six new workflow execution tests for evidence persistence, approval-required task
rejection, dependency ordering, duplicate execution, sensitive path/action rejection,
and non-interpretation of model text. Python compileall and dashboard JavaScript
syntax checks passed; ZIP integrity passed. One pre-existing SQLAlchemy 2.x
`declarative_base()` deprecation warning remains. Full application boot, actual
Windows installation, browser end-to-end behavior, and real Ollama inference are
still not verified in this build environment.

## Phase 21 — Approval-gated multi-file change sets

- Added `MultiFileChangeManager` for proposals spanning up to 10 existing text files.
- Proposal creation is inert and returns per-file unified diffs and SHA-256 fingerprints.
- Apply preflights every target and proposed-content digest before the first write.
- Apply retains per-file backups and compensates by restoring previously attempted writes if a later write or metadata persistence fails.
- Rollback validates every current file and every backup before restoring any file; it compensates back to the applied versions if rollback persistence fails.
- Added admin-gated API endpoints to propose, list, approve/apply, and roll back change sets.
- Added tests for inert proposals, multi-file apply, stale-file rejection before writes, duplicate-path rejection, secret-file rejection, rollback, stale rollback protection, and simulated write failure recovery.
- Verification: 103 APEX-focused tests passed; Python compilation and JavaScript syntax checks passed. Full application startup and real Ollama inference remain unverified in this environment.

### Phase 22 — Specialist agent coordination
- Added four distinct model-backed local Ollama specialist roles: architect, reviewer, debugger, and tester.
- Each role receives bounded mission evidence and returns a structured advisory report.
- Reports are persisted in mission metadata and audit events.
- Added specialist catalog, run, and report retrieval APIs plus Mission Console controls.
- Specialist agents have no tools and cannot execute commands, read workspace files, modify files, approve changes, or run tests.
- No model downloads, paid APIs, or cloud fallback.
- Validation is limited to mocked model-response tests, syntax/compilation, and focused APEX regression tests; live Ollama and full Windows application startup remain unverified.
