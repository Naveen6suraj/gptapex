# Publish and run Odysseus APEX

This package is a source-code project, not a standalone Windows executable.
The Windows launcher creates a Python virtual environment, installs the
requirements, runs the preflight checks and starts the FastAPI server.

## Publish to your GitHub repository

1. Extract the complete ZIP archive into a folder, for example
   `C:\Users\<you>\Projects\odysseus-apex`.
2. On GitHub, create a **new empty repository**. Do not initialize it with a
   README, license, or `.gitignore`; this source bundle already contains those.
3. Install Git for Windows if `git --version` is not recognized.
4. Open PowerShell in the extracted project folder and run:

   ```powershell
   git init
   git add -A
   git status --short
   git commit -m "Prepare Odysseus APEX release candidate"
   git branch -M main
   git remote add origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git
   git push -u origin main
   ```

   Replace the remote URL with your repository URL. GitHub may ask you to
   authenticate in a browser. Do not put a personal access token in the remote
   URL or commit it to a file.

5. Before committing, inspect `git status --short`. The repository ignores
   local `.env` variants, databases, logs, virtual environments, backups and
   common credential/key files. Keep the supplied `.env.example`; never upload
   your actual `.env`, authentication database, tokens, or personal project data.

If you already initialized Git or configured a remote, do not repeat `git init`
blindly. Check `git status` and `git remote -v` first. Only if the existing
`origin` is wrong, run `git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-REPOSITORY.git`.

## Run on Windows 11

### Prerequisites

- 64-bit Windows 11.
- Python 3.11 or newer. Python 3.11 is the conservative choice for this bundle.
- Internet access for the initial `pip install -r requirements.txt` step.
- Ollama installed separately only for local-model features. The application
  can start without Ollama, but AI planning/review features need a running local
  Ollama service and an already-installed model.

### Start

1. In the extracted project folder, double-click `START-ODYSSEUS-APEX.bat`.
2. Keep the terminal window open. On first start, the launcher creates `venv`,
   installs dependencies, runs the application/route preflight, initializes
   local data, and starts Uvicorn.
3. When the terminal reports the server is running, open:
   - Main application: `http://127.0.0.1:7000`
   - APEX Mission Console: `http://127.0.0.1:7000/api/apex/dashboard`
4. Stop the server with `Ctrl+C` in the terminal.

The launcher binds to loopback (`127.0.0.1`) by default. It is not a public
internet URL. Do not change the bind host to `0.0.0.0` unless you understand
and configure the authentication and network exposure risks.

### Verify

After dependencies are installed, double-click `VERIFY-ODYSSEUS-APEX.bat`.
It runs the focused APEX regression tests, Python compilation, the dashboard
JavaScript syntax check when Node.js is available, and a full application
preflight. It writes `apex-release-check.json` in the project directory.
A skipped check is not reported as a full pass.

You can also run the read-only preflight directly:

```powershell
.\venv\Scripts\python.exe scripts\apex-doctor.py
```

### Local Ollama

Install and start Ollama separately. APEX only contacts a loopback Ollama URL
by default (`http://127.0.0.1:11434`) and lists models that are already
installed. This release does not automatically download an Ollama model or
fall back to a paid cloud API. Select an already-installed model in APEX.

## If startup fails

- Read the first reported dependency or import error in the terminal.
- Do not delete your existing `data/` or `.env` files to troubleshoot; they may
  contain your local user/database state.
- Run the preflight and keep the generated `apex-release-check.json` locally.
- If `pip install` fails, confirm Python 3.11+, internet access, and that your
  network is not blocking PyPI. Retry in the same project virtual environment.
- If port 7000 is occupied, start with another port:

  ```powershell
  powershell -ExecutionPolicy Bypass -File .\launch-windows.ps1 -Port 7001
  ```

  Then open `http://127.0.0.1:7001`.

Do not publish diagnostic JSON, `.env` files, database files, local logs or
user-uploaded content in a public repository.
