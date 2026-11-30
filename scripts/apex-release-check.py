#!/usr/bin/env python3
"""Run a reproducible APEX release-candidate verification suite.

This tool never installs packages, downloads models, starts services, or edits
project source. It runs focused tests, Python compilation, an optional Node
syntax check, and the existing read-only installation doctor.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
APEX_TESTS = sorted(str(path.relative_to(ROOT)) for path in (ROOT / "tests").glob("test_apex*.py"))
JS_TARGETS = ["static/apex-dashboard.js"]


def run_step(name: str, command: list[str], timeout: int = 180) -> dict[str, Any]:
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                timeout=timeout, check=False)
        output = (result.stdout or "") + (result.stderr or "")
        return {"name": name, "status": "passed" if result.returncode == 0 else "failed",
                "return_code": result.returncode, "output": output[-5000:]}
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + (exc.stderr or "")
        return {"name": name, "status": "timeout", "return_code": None,
                "output": str(output)[-2000:]}
    except OSError as exc:
        return {"name": name, "status": "unavailable", "return_code": None,
                "output": f"{type(exc).__name__}: {exc}"[:2000]}


def build_report(include_doctor: bool = True) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    if not APEX_TESTS:
        steps.append({"name": "APEX regression tests", "status": "failed",
                      "return_code": 1, "output": "No tests/test_apex*.py files found"})
    else:
        steps.append(run_step("APEX regression tests",
                              [sys.executable, "-m", "pytest", "-q", *APEX_TESTS], timeout=240))
    steps.append(run_step("Python compilation",
                          [sys.executable, "-m", "compileall", "-q",
                           "apex", "routes", "scripts", "tests", "src"], timeout=120))

    node = shutil.which("node")
    if node:
        for target in JS_TARGETS:
            if (ROOT / target).is_file():
                steps.append(run_step(f"JavaScript syntax: {target}", [node, "--check", target], timeout=30))
            else:
                steps.append({"name": f"JavaScript syntax: {target}", "status": "failed",
                              "return_code": 1, "output": "Expected dashboard JavaScript file is missing"})
    else:
        steps.append({"name": "JavaScript syntax", "status": "skipped",
                      "return_code": None, "output": "Node.js is not installed; JavaScript syntax was not checked"})

    if include_doctor:
        doctor = ROOT / "scripts" / "apex-doctor.py"
        steps.append(run_step("Full installation doctor",
                              [sys.executable, str(doctor), "--skip-pip-check"], timeout=90))

    blocking = [step for step in steps if step["status"] in {"failed", "timeout", "unavailable"}]
    skipped = [step for step in steps if step["status"] == "skipped"]
    return {
        "application": "Odysseus APEX release candidate",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "root": str(ROOT),
        "apex_test_file_count": len(APEX_TESTS),
        "steps": steps,
        "passed": sum(step["status"] == "passed" for step in steps),
        "failed_or_blocked": len(blocking),
        "failed_or_blocked_steps": blocking,
        "skipped_count": len(skipped),
        "skipped_steps": skipped,
        "checks_without_failures": not blocking,
        "verification_complete": not blocking and not skipped,
        "release_candidate_checks_passed": not blocking and not skipped,
        "limitations": [
            "This local report does not prove compatibility on another computer.",
            "A successful unit suite does not replace a manual Windows startup and browser test.",
            "Real Ollama inference requires a locally running Ollama service and an installed model.",
            "A skipped Node.js check is not a JavaScript pass.",
        ],
        "read_only_source_checks": True,
        "packages_installed": False,
        "models_downloaded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-doctor", action="store_true", help="Skip full application import diagnostic")
    parser.add_argument("--json-out", help="Optional path to save the JSON report")
    args = parser.parse_args()
    report = build_report(include_doctor=not args.skip_doctor)
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.json_out:
        try:
            Path(args.json_out).expanduser().write_text(rendered + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"Could not write report: {exc}", file=sys.stderr)
            return 2
    return 0 if report["release_candidate_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
