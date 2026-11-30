import tempfile
import unittest
from pathlib import Path

from apex.mission_store import MissionStore
from apex.orchestrator import MissionOrchestrator, OrchestrationError
from apex.workspace_tools import WorkspaceTools


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.store = MissionStore(self.root / "state.db")
        self.mission = self.store.create("Inspect", "Inspect source", str(self.workspace))
        self.store.transition(self.mission["id"], "planning")
        (self.workspace / "main.py").write_text("print('safe')", encoding="utf-8")
        self.agent = MissionOrchestrator(self.store, WorkspaceTools(self.workspace))

    def tearDown(self):
        self.tmp.cleanup()

    def test_structured_readonly_actions_are_persisted(self):
        result = self.agent.run_readonly(self.mission["id"], [
            {"id": "files", "action": "list_files", "path": "."},
            {"id": "source", "action": "read_file", "path": "main.py"},
        ])
        self.assertEqual(result["completed"], 2)
        self.assertEqual(result["execution_policy"], "read_only_only")
        self.assertIn("print('safe')", self.store.list_steps(self.mission["id"])[1]["result"]["output"])

    def test_arbitrary_command_action_is_rejected_without_execution(self):
        marker = self.workspace / "should_not_exist.txt"
        with self.assertRaises(OrchestrationError):
            self.agent.run_readonly(self.mission["id"], [{"action": "run_command", "path": "python -c"}])
        self.assertFalse(marker.exists())
        self.assertEqual(self.store.list_steps(self.mission["id"]), [])

    def test_sensitive_files_are_blocked(self):
        (self.workspace / ".env").write_text("TOKEN=secret", encoding="utf-8")
        with self.assertRaisesRegex(OrchestrationError, "Sensitive"):
            self.agent.run_readonly(self.mission["id"], [{"action": "read_file", "path": ".env"}])

    def test_path_traversal_is_blocked(self):
        with self.assertRaises(OrchestrationError):
            self.agent.run_readonly(self.mission["id"], [{"action": "read_file", "path": "../secret.txt"}])

    def test_duplicate_step_key_cannot_replay(self):
        self.agent.run_readonly(self.mission["id"], [{"id": "one", "action": "list_files"}])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.agent.run_readonly(self.mission["id"], [{"id": "one", "action": "list_files"}])

    def test_action_count_is_bounded(self):
        with self.assertRaisesRegex(OrchestrationError, "between 1"):
            self.agent.run_readonly(self.mission["id"], [{"action": "list_files"}] * 11)


if __name__ == "__main__":
    unittest.main()
