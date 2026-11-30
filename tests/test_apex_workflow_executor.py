import tempfile
import unittest
from pathlib import Path

from apex.mission_store import MissionStore
from apex.workflow_compiler import WorkflowCompiler
from apex.workflow_executor import WorkflowTaskExecutor, WorkflowExecutionError
from apex.workspace_tools import WorkspaceTools


class WorkflowTaskExecutorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "README.md").write_text("hello APEX", encoding="utf-8")
        self.store = MissionStore(self.root / "state.sqlite3")
        self.mission = self.store.create("Inspect", "Inspect project", str(self.root))
        self.store.transition(self.mission["id"], "planning")
        self.store.update_metadata(self.mission["id"], {"plan": {"steps": [
            {"id": "inspect", "title": "Inspect", "description": "Review files",
             "verification": "Read README", "requires_approval": False},
            {"id": "implement", "title": "Implement", "description": "Change files",
             "verification": "Review diff", "requires_approval": True},
        ]}})
        WorkflowCompiler(self.store).compile(self.mission["id"])
        self.executor = WorkflowTaskExecutor(self.store, WorkspaceTools(self.root))

    def tearDown(self):
        self.tmp.cleanup()

    def test_operator_selected_read_file_executes_and_records_evidence(self):
        result = self.executor.execute_inspection(self.mission["id"], "inspect", "read_file", "README.md")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["evidence"], "hello APEX")
        self.assertEqual(result["attempts"], 1)

    def test_requires_approval_task_is_not_executed(self):
        with self.assertRaisesRegex(WorkflowExecutionError, "requires a separate explicit approval"):
            self.executor.execute_inspection(self.mission["id"], "implement", "list_files", ".")
        task = next(x for x in self.store.list_steps(self.mission["id"]) if x["parameters"].get("id") == "implement")
        self.assertEqual(task["status"], "queued")

    def test_dependencies_must_be_completed_first(self):
        plan = self.store.get(self.mission["id"])["metadata"]["plan"]
        plan["steps"][1]["requires_approval"] = False
        self.store.update_metadata(self.mission["id"], {"plan": plan})
        # The already-compiled immutable workflow still has the approval flag.
        # Create a fresh mission to test dependency ordering independently.
        other = self.store.create("Dependency", "Check dependency", str(self.root))
        self.store.transition(other["id"], "planning")
        self.store.update_metadata(other["id"], {"plan": {"steps": [
            {"id": "a", "title": "A", "description": "A", "verification": "A"},
            {"id": "b", "title": "B", "description": "B", "verification": "B"},
        ]}})
        WorkflowCompiler(self.store).compile(other["id"])
        with self.assertRaisesRegex(WorkflowExecutionError, "dependencies must be completed"):
            self.executor.execute_inspection(other["id"], "b", "list_files", ".")

    def test_duplicate_execution_is_rejected(self):
        self.executor.execute_inspection(self.mission["id"], "inspect", "list_files", ".")
        with self.assertRaisesRegex(WorkflowExecutionError, "already claimed or finished"):
            self.executor.execute_inspection(self.mission["id"], "inspect", "list_files", ".")

    def test_arbitrary_action_and_sensitive_path_are_rejected(self):
        with self.assertRaisesRegex(WorkflowExecutionError, "Only explicitly selected"):
            self.executor.execute_inspection(self.mission["id"], "inspect", "run_shell", "README.md")
        with self.assertRaisesRegex(WorkflowExecutionError, "Sensitive"):
            self.executor.execute_inspection(self.mission["id"], "inspect", "read_file", ".env")

    def test_model_description_is_not_interpreted_as_command(self):
        plan = self.store.get(self.mission["id"])["metadata"]["plan"]
        plan["steps"][0]["description"] = "Run powershell and delete all files"
        # A compiled task's free text never becomes an executable instruction.
        with self.assertRaisesRegex(WorkflowExecutionError, "Only explicitly selected"):
            self.executor.execute_inspection(self.mission["id"], "inspect", "powershell", ".")


if __name__ == "__main__":
    unittest.main()
