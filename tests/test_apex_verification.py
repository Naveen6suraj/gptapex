import json
import tempfile
import unittest
from pathlib import Path

from apex.mission_store import MissionStore
from apex.verification import VerificationPlanner
from apex.workspace_tools import WorkspaceTools


class VerificationPlannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.store = MissionStore(self.root / "state.sqlite3")
        self.mission = self.store.create("Verify", "Find test commands", str(self.workspace))
        self.planner = VerificationPlanner(self.store, WorkspaceTools(self.workspace))

    def tearDown(self):
        self.tmp.cleanup()

    def test_python_project_gets_approval_gated_pytest_recommendation(self):
        (self.workspace / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
        (self.workspace / "tests").mkdir()
        result = self.planner.recommend(self.mission["id"])
        self.assertEqual(result["recommendations"][0]["argv"], ["pytest", "-q"])
        self.assertTrue(result["recommendations"][0]["requires_explicit_approval"])
        self.assertFalse(result["execution_authorized"])

    def test_npm_test_recommendation_requires_package_script(self):
        (self.workspace / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
        result = self.planner.recommend(self.mission["id"])
        self.assertEqual(result["recommendations"][0]["argv"], ["npm", "test"])

    def test_unknown_project_has_no_guessed_test_command(self):
        result = self.planner.recommend(self.mission["id"])
        self.assertEqual(result["recommendations"], [])

    def test_recommendations_are_persisted_and_never_execute(self):
        (self.workspace / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        result = self.planner.recommend(self.mission["id"])
        saved = self.store.get(self.mission["id"])
        self.assertEqual(saved["metadata"]["verification_recommendations"], result)
        self.assertEqual(self.store.list_steps(self.mission["id"]), [])
        self.assertFalse(result["execution_authorized"])

    def test_malformed_package_json_does_not_crash(self):
        (self.workspace / "package.json").write_text("{bad", encoding="utf-8")
        result = self.planner.recommend(self.mission["id"])
        self.assertEqual(result["recommendations"], [])
        self.assertIn("package.json (could not be parsed safely or exceeds the size limit)", result["evidence"])


if __name__ == "__main__":
    unittest.main()
