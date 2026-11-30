# Odysseus APEX — Final source-bundle audit

## Scope

This audit applies to the source bundle built from the supplied Phase 24
release-candidate archive plus the patches described below. It does not claim
that the application has been launched on the user's Windows laptop.

## Patches applied

- Pinned the Model Context Protocol Python SDK to `mcp>=1.28,<2`, because the
  checked-in integration uses SDK v1 imports/transports and has not been
  migrated to the breaking v2 API.
- Blocked direct workspace file writes through the generic API; source changes
  must use the reviewable proposal/approval flow.
- Prevented general workspace inspection from reading `.env` variants,
  credentials, private keys, common token/config files, `.git`, cloud
  credential directories, symlink paths, and APEX backup files.
- Limited internal backup access to correctly shaped APEX-generated backup
  filenames used by the rollback manager.
- Changed workspace writes to use exclusive, unpredictable temporary files
  before atomic replacement.
- Made single-file and multi-file proposal metadata plus audit events commit
  atomically; added compensating filesystem restoration when a metadata commit
  fails.
- Serialized change proposal operations across manager instances in the local
  process to avoid concurrent metadata replacement races.
- Blocked applying single-file or multi-file proposals once the mission is in a
  terminal state; rollback remains available as a recovery action.
- Tightened the loopback Ollama URL validation and prevent local HTTP requests
  from following redirects or inherited proxy settings.
- Disabled automatic FastEmbed model downloads by default; local cache-only
  mode is used until `FASTEMBED_ALLOW_MODEL_DOWNLOAD=true` is explicitly set.
- Made required-file omissions fail the installation doctor.
- Changed the release verifier so skipped checks are not counted as complete
  release verification.
- Extended `.gitignore` and `.dockerignore` for environment variants,
  credentials, database/log artifacts, private-key files, and `.apex-backups/`
  so source backups created during approved edits are not published.
- Removed the bundled local SQLite database and development log from the final
  source package; these were runtime artifacts, not source files.

## Checks run in the packaging environment

- `python -m pytest -q tests/test_apex*.py`: **146 passed**, with one existing
  SQLAlchemy `declarative_base()` deprecation warning and 5 subtests.
- `python -m compileall -q apex routes scripts tests src`: passed.
- Git-ignore rules: verified in an isolated Git repository; `.env.example` stays
  visible while local environment files, databases, logs, credentials, and
  `.apex-backups/` are ignored.
- `node --check static/apex-dashboard.js`: passed in the packaging environment.
- Full repository collection: attempted and blocked with six collection errors
  because this packaging environment does not have the declared `mcp` package
  (one test module) and `markdown` package (five visual-report test modules).
- Full application import: blocked because the environment does not have the
  declared `bcrypt` package. These three missing packages are listed in
  `requirements.txt`; they were not installed here because package-index
  network/DNS access was unavailable in the packaging environment.
- `pip check` in the packaging environment also sees a pre-existing
  `moviepy`/`Pillow` version conflict in the environment. `moviepy` is not a
  direct requirement in this source bundle; a clean project virtual environment
  must be checked after dependency installation.
- Live Windows startup, administrator setup, browser end-to-end behavior, and
  real Ollama inference were not executable from this Linux packaging session.

The focused APEX suite and static checks do not replace the clean Windows
installation and complete application verification described in
`GITHUB-PUBLISH-AND-RUN.md`.

## Release status

This is a patched GitHub-ready source bundle and a **release candidate**, not a
production-certified build. Use `VERIFY-ODYSSEUS-APEX.bat` after installing
requirements on Windows and resolve any failed or blocked checks before
calling it production-ready.
