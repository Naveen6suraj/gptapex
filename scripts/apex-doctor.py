#!/usr/bin/env python3
"""Read-only local preflight for Odysseus APEX on Windows/macOS/Linux."""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
import importlib
import ipaddress
import socket
import subprocess
import sys
import tempfile
import logging
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_MODULES = {
    "fastapi": "fastapi", "uvicorn": "uvicorn", "pydantic": "pydantic",
    "sqlalchemy": "sqlalchemy", "bcrypt": "bcrypt", "mcp": "mcp",
    "markdown": "markdown", "multipart": "python-multipart",
}
REQUIRED_FILES = (
    "app.py", "requirements.txt", "routes/apex_routes.py",
    "static/apex-dashboard.html", "static/apex-dashboard.js",
    "static/apex-dashboard.css", "START-ODYSSEUS-APEX.bat",
    "VERIFY-ODYSSEUS-APEX.bat", "START-HERE.txt", "launch-windows.ps1",
    "scripts/apex-startup-check.py", "scripts/apex-release-check.py",
)

REQUIRED_APEX_PATHS = {
    "/api/apex/health", "/api/apex/missions", "/api/apex/intelligence/status",
    "/api/apex/dashboard", "/api/apex/missions/{mission_id}/plan",
    "/api/apex/missions/{mission_id}/inspect",
    "/api/apex/missions/{mission_id}/verification/recommendations",
    "/api/apex/missions/{mission_id}/changes/generate",
}

def pip_consistency() -> dict:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "check"], capture_output=True, text=True, timeout=25, check=False
        )
        detail = (result.stdout or result.stderr or "No dependency conflicts reported.").strip()
        return {"status": "passed" if result.returncode == 0 else "failed",
                "return_code": result.returncode, "detail": detail[:1200]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unavailable", "detail": str(exc)[:300]}

def port_available(host: str, port: int) -> bool:
    sock = socket.socket()
    try:
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()

def _validated_ollama_base() -> str | None:
    raw = os.environ.get("APEX_OLLAMA_URL", "http://127.0.0.1:11434").strip()
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return None
    if (parsed.scheme != "http" or not host or parsed.username or parsed.password
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)):
        return None
    loopback = host == "localhost"
    if not loopback:
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
    if not loopback:
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", "")).rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def ollama_status() -> dict:
    base = _validated_ollama_base()
    if base is None:
        return {"status": "blocked", "detail": "Only a credential-free HTTP loopback Ollama endpoint is permitted"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(base + "/api/tags", timeout=2) as response:
            payload = json.loads(response.read(1_000_000).decode("utf-8"))
        models = payload.get("models", []) if isinstance(payload, dict) else []
        return {"status": "available", "endpoint": base, "installed_model_count": len(models),
                "models": [str(x.get("name", "")) for x in models[:30] if isinstance(x, dict)]}
    except urllib.error.HTTPError as exc:
        detail = "Redirects are not followed by the local Ollama diagnostic" if 300 <= exc.code < 400 else f"Ollama returned HTTP {exc.code}"
        return {"status": "not_available", "endpoint": base, "detail": detail}
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return {"status": "not_available", "endpoint": base, "detail": str(exc)[:240]}

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7000)
    parser.add_argument("--skip-app-import", action="store_true", help="Skip the application import check")
    parser.add_argument("--skip-pip-check", action="store_true", help="Skip pip dependency consistency check")
    parser.add_argument("--json-out", help="Optional path for saving the diagnostic report as JSON")
    args = parser.parse_args()
    def module_available(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    modules = {name: module_available(name) for name in CORE_MODULES}
    missing = [display for module, display in CORE_MODULES.items() if not modules[module]]
    files = {item: (ROOT / item).is_file() for item in REQUIRED_FILES}
    app_import = {"status": "skipped"}
    if not args.skip_app_import:
        # app.py configures logging and the SQLAlchemy engine during import.
        # Point all normal application data paths at a temporary directory so
        # a read-only diagnostic cannot create data/, logs/, or a database in
        # the source checkout. Restore environment and root logger afterwards.
        previous_data_dir = os.environ.get("ODYSSEUS_DATA_DIR")
        root_logger = logging.getLogger()
        previous_handlers = list(root_logger.handlers)
        previous_level = root_logger.level
        try:
            with tempfile.TemporaryDirectory(prefix="odysseus-apex-doctor-", ignore_cleanup_errors=True) as isolated_data_dir:
                try:
                    os.environ["ODYSSEUS_DATA_DIR"] = isolated_data_dir
                    sys.path.insert(0, str(ROOT))
                    module = importlib.import_module("app")
                    application = getattr(module, "app", None)
                    if application is None or not hasattr(application, "routes"):
                        raise RuntimeError("app.py did not expose a FastAPI-compatible 'app'")
                    def _collect_paths(routes) -> set[str]:
                        collected: set[str] = set()
                        for route in routes:
                            path = getattr(route, "path", "")
                            if path:
                                collected.add(path)
                            nested = getattr(route, "routes", None)
                            if nested is None:
                                inner = getattr(route, "router", None) or getattr(route, "original_router", None)
                                nested = getattr(inner, "routes", None)
                            if nested:
                                collected.update(_collect_paths(nested))
                        return collected

                    paths = _collect_paths(application.routes)
                    missing_routes = sorted(REQUIRED_APEX_PATHS - paths)
                    app_import = {"status": "passed" if not missing_routes else "failed",
                                  "route_count": len(application.routes),
                                  "apex_route_count": sum(path.startswith("/api/apex/") for path in paths),
                                  "required_routes_missing": missing_routes,
                                  "isolated_data_directory": True}
                    if missing_routes:
                        app_import["error"] = "Required APEX routes are not registered"
                finally:
                    if previous_data_dir is None:
                        os.environ.pop("ODYSSEUS_DATA_DIR", None)
                    else:
                        os.environ["ODYSSEUS_DATA_DIR"] = previous_data_dir
                    # app.py replaces root handlers; close its temporary file handler
                    # before TemporaryDirectory cleanup, then restore caller handlers.
                    for handler in list(root_logger.handlers):
                        if handler not in previous_handlers:
                            root_logger.removeHandler(handler)
                            try:
                                handler.close()
                            except Exception:
                                pass
                    for handler in previous_handlers:
                        if handler not in root_logger.handlers:
                            root_logger.addHandler(handler)
                    root_logger.setLevel(previous_level)
        except Exception as exc:
            app_import = {"status": "failed", "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                          "isolated_data_directory": True}
    report = {
        "application": "Odysseus APEX preflight",
        "python": {"version": sys.version.split()[0], "executable": sys.executable,
                   "minimum_version_ok": sys.version_info >= (3, 11)},
        "core_dependencies": {"modules": modules, "missing": missing},
        "application_import": app_import,
        "pip_dependency_consistency": {"status": "skipped"} if args.skip_pip_check else pip_consistency(),
        "project_files": files,
        "server_port": {"host": args.host, "port": args.port,
                         "available": port_available(args.host, args.port)},
        "ollama": ollama_status(),
        "read_only": True,
        "model_downloads_performed": False,
        "paid_services_used": False,
    }
    hard_fail = (not report["python"]["minimum_version_ok"] or bool(missing)
                 or not all(files.values()) or app_import["status"] == "failed"
                 or report["pip_dependency_consistency"]["status"] == "failed"
                 or not report["server_port"]["available"])
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.json_out:
        try:
            Path(args.json_out).expanduser().write_text(rendered + "\n", encoding="utf-8")
        except OSError as exc:
            print(json.dumps({"report_write_error": str(exc)[:300]}), file=sys.stderr)
            return 1
    return 1 if hard_fail else 0

if __name__ == "__main__":
    raise SystemExit(main())
