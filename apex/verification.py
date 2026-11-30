"""Evidence-based project test recommendations; never executes commands."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools


class VerificationError(ValueError):
    pass


class VerificationPlanner:
    MAX_PACKAGE_BYTES = 256_000

    def __init__(self, store: MissionStore, tools: WorkspaceTools):
        self.store = store
        self.tools = tools

    def recommend(self, mission_id: str) -> dict:
        mission = self.store.get(mission_id)
        root = self.tools.workspace
        recommendations: list[dict[str, Any]] = []
        evidence: list[str] = []

        python_markers = ["pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg"]
        found_python = [name for name in python_markers if (root / name).is_file()]
        tests_dir = (root / "tests").is_dir()
        if found_python or tests_dir:
            evidence.extend(found_python)
            if tests_dir:
                evidence.append("tests/")
            recommendations.append({
                "id": "python-pytest",
                "label": "Run Python tests",
                "argv": ["pytest", "-q"],
                "reason": "Python test configuration or a tests/ directory was found.",
                "requires_explicit_approval": True,
            })

        package_file = root / "package.json"
        if package_file.is_file():
            try:
                package_text = self.tools.read_file("package.json", self.MAX_PACKAGE_BYTES)
                package = json.loads(package_text)
                scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
                if isinstance(scripts, dict) and isinstance(scripts.get("test"), str):
                    recommendations.append({
                        "id": "node-npm-test",
                        "label": "Run npm test script",
                        "argv": ["npm", "test"],
                        "reason": "package.json defines a test script.",
                        "requires_explicit_approval": True,
                    })
                    evidence.append("package.json:scripts.test")
            except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
                evidence.append("package.json (could not be parsed safely or exceeds the size limit)")

        result = {
            "mission_id": mission_id,
            "workspace": mission["workspace"],
            "recommendations": recommendations,
            "evidence": sorted(set(evidence)),
            "execution_authorized": False,
            "message": (
                "Review a recommendation and prepare its exact command for approval. "
                "No tests were executed."
            ),
        }
        self.store.update_metadata(mission_id, {"verification_recommendations": result})
        self.store.add_event(mission_id, "verification_recommendations_created", {
            "recommendation_ids": [item["id"] for item in recommendations],
            "execution_authorized": False,
        })
        return result
