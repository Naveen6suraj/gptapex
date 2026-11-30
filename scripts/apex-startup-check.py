#!/usr/bin/env python3
"""Verify that Odysseus can import its real FastAPI application before launch."""
from __future__ import annotations
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_APEX_PATHS = {
    "/api/apex/health", "/api/apex/missions", "/api/apex/intelligence/status",
    "/api/apex/dashboard", "/api/apex/missions/{mission_id}/plan",
    "/api/apex/missions/{mission_id}/inspect",
    "/api/apex/missions/{mission_id}/verification/recommendations",
    "/api/apex/missions/{mission_id}/changes/generate",
}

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


def main() -> int:
    sys.path.insert(0, str(ROOT))
    try:
        module = importlib.import_module("app")
        application = getattr(module, "app", None)
        if application is None or not hasattr(application, "routes"):
            raise RuntimeError("app.py does not expose a FastAPI-compatible app object")
        paths = _collect_paths(application.routes)
        report = {
            "status": "passed",
            "application": "Odysseus",
            "route_count": len(application.routes),
            "apex_routes_present": sorted(path for path in paths if path.startswith("/api/apex/")),
            "required_apex_routes_missing": sorted(path for path in REQUIRED_APEX_PATHS if path not in paths),
        }
        if report["required_apex_routes_missing"]:
            report["status"] = "failed"
            report["error"] = "One or more expected APEX routes are not registered"
    except Exception as exc:
        report = {"status": "failed", "error": f"{type(exc).__name__}: {str(exc)[:500]}"}
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1

if __name__ == "__main__":
    raise SystemExit(main())
