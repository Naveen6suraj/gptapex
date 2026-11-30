# Phase 11 re-verification report

Date: 2026-11-30

## Phase 10 input archive

- SHA-256: `8909e91d09b8fb7b933e652afc7933e17658138c4f455bfd1beb81e9dbc89564`
- ZIP integrity: passed (`unzip -t`)
- Focused APEX tests before Phase 11 changes: 53 passed

## Phase 11 output checks

- `python -m compileall -q apex routes tests`: passed
- `pytest -q tests/test_apex_*.py`: 62 passed
- Added nine tests for non-mutating proposal creation, explicit apply, backup,
  rollback, stale-file detection, proposal tamper detection, secret-file block,
  path traversal, duplicate apply, and post-apply manual-change protection.
- Full `import app` smoke test: blocked by missing `bcrypt` in the build container.
  `bcrypt` is declared in `requirements.txt`; the Windows launcher installs the
  declared requirements before running the server.
- Real Windows launcher and real Ollama inference: not run from this environment.

## Scope and safety limits

- Change proposals apply only to existing UTF-8 text files, at most 256 KB.
- Secret/private-key files and protected directories are blocked.
- A separate admin approval is required to apply each proposal.
- Original file content is backed up and rollback is guarded by SHA-256 checks.
- No automatic AI-generated patch is applied.
- This is an additive development archive, not a verified replacement for the
  user's separate live APEX workspace.
