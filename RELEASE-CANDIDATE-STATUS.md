# Odysseus APEX — Release Candidate Status

This archive is a release-candidate build, **not a production-certified final release**.

## Reproducible local verification

After the Windows launcher has created `venv` and installed `requirements.txt`,
run `VERIFY-ODYSSEUS-APEX.bat`. It runs:

1. All `tests/test_apex*.py` regression tests.
2. Python compilation for `apex`, `routes`, `scripts`, `tests`, and `src`.
3. A JavaScript syntax check when Node.js is installed (otherwise explicitly skipped).
4. The read-only installation doctor, including application import and required-route checks.

The command writes `apex-release-check.json`. The current packaging-environment run has **146 focused APEX tests passing**, but the full application doctor is blocked here because this environment could not install declared `bcrypt`, `mcp`, and `markdown` dependencies. A failed or blocked check returns a non-zero exit code. The verification script does not install packages, download models, start services, or edit source files.

## Release gates still requiring a real Windows run

- Install from a clean Windows 11 account using `START-ODYSSEUS-APEX.bat`.
- Confirm setup and the admin sign-in flow complete successfully.
- Open `http://127.0.0.1:7000` and `/api/apex/dashboard` in a browser.
- Exercise mission creation, project indexing, workflow execution, approvals, multi-file proposal/rollback, and specialist agent calls.
- Confirm Ollama reports only already-installed models and complete a real local inference.
- Confirm browser preview behavior against a local development server.
- Inspect `apex-release-check.json` and resolve every failed/blocked check.

## Constraints

- No paid API or cloud inference fallback is enabled by this release-candidate work.
- No model is downloaded by the verification script.
- Sensitive file changes and command execution remain approval-gated.
- Unit tests with mocked Ollama responses do not prove real model inference.
- A local development-container test does not prove Windows compatibility.

Do not describe this build as production-ready until the release gates above have
been completed and their results retained with the release artifact.

## GitHub publishing and Windows run instructions

See [`GITHUB-PUBLISH-AND-RUN.md`](GITHUB-PUBLISH-AND-RUN.md) for clean GitHub
repository setup, Windows 11 launch, local Ollama configuration, and
troubleshooting steps.
