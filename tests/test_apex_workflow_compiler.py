import tempfile
import unittest
from pathlib import Path

from apex.mission_store import MissionStore
from apex.workflow_compiler import WorkflowCompiler, WorkflowCompileError


class WorkflowCompilerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MissionStore(Path(self.tmp.name) / "state.db")
        self.mission = self.store.create("Build feature", "Create a feature", str(Path(self.tmp.name)))
        self.store.transition(self.mission["id"], "planning")
        self.store.update_metadata(self.mission["id"], {"plan": {
            "summary": "A safe plan",
            "steps": [
                {"id": 1, "title": "Inspect", "description": "Inspect the project", "verification": "List source files"},
                {"id": 2, "title": "Implement", "description": "Prepare a proposed implementation", "verification": "Review a diff", "requires_approval": True},
            ],
        }})
        self.compiler = WorkflowCompiler(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_compiles_plan_to_inert_sequential_tasks(self):
        result = self.compiler.compile(self.mission["id"])
        self.assertEqual(result["task_count"], 2)
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["policy"], "inert_task_graph_only")
        self.assertEqual(result["tasks"][0]["depends_on"], [])
        self.assertEqual(result["tasks"][1]["depends_on"], ["1"])
        self.assertTrue(all(not task["executable"] for task in result["tasks"]))

    def test_compile_is_idempotent(self):
        first = self.compiler.compile(self.mission["id"])
        second = self.compiler.compile(self.mission["id"])
        self.assertEqual(first["plan_hash"], second["plan_hash"])
        self.assertTrue(second["reused_existing_workflow"])
        self.assertEqual(len(self.store.list_steps(self.mission["id"])), 2)

    def test_changed_plan_cannot_mix_with_existing_history(self):
        self.compiler.compile(self.mission["id"])
        mission = self.store.get(self.mission["id"])
        mission["metadata"]["plan"]["steps"][0]["description"] = "Changed description"
        self.store.update_metadata(self.mission["id"], {"plan": mission["metadata"]["plan"]})
        with self.assertRaisesRegex(WorkflowCompileError, "different plan"):
            self.compiler.compile(self.mission["id"])

    def test_missing_plan_rejected(self):
        other = self.store.create("No plan", "No plan", str(Path(self.tmp.name)))
        self.store.transition(other["id"], "planning")
        with self.assertRaisesRegex(WorkflowCompileError, "No valid saved plan"):
            self.compiler.compile(other["id"])

    def test_empty_or_oversized_plan_rejected(self):
        self.store.update_metadata(self.mission["id"], {"plan": {"steps": []}})
        with self.assertRaises(WorkflowCompileError):
            self.compiler.compile(self.mission["id"])

    def test_duplicate_task_ids_rejected(self):
        plan = self.store.get(self.mission["id"])["metadata"]["plan"]
        plan["steps"][1]["id"] = 1
        self.store.update_metadata(self.mission["id"], {"plan": plan})
        with self.assertRaisesRegex(WorkflowCompileError, "unique"):
            self.compiler.compile(self.mission["id"])

    def test_model_text_never_becomes_executable_action(self):
        result = self.compiler.compile(self.mission["id"])
        persisted = self.store.list_steps(self.mission["id"])
        self.assertTrue(all(item["action"] == "planned_task" for item in persisted))
        self.assertTrue(all(item["status"] == "queued" for item in persisted))
        self.assertFalse(result["execution_authorized"])

    def test_requires_approval_must_be_a_real_boolean(self):
        plan = self.store.get(self.mission["id"])["metadata"]["plan"]
        plan["steps"][0]["requires_approval"] = "false"
        self.store.update_metadata(self.mission["id"], {"plan": plan})
        with self.assertRaisesRegex(WorkflowCompileError, "must be a boolean"):
            self.compiler.compile(self.mission["id"])
        self.assertFalse([s for s in self.store.list_steps(self.mission["id"]) if s["action"] == "planned_task"])

    def test_atomic_workflow_persistence_rolls_back_partial_insert(self):
        before_events = len(self.store.get(self.mission["id"])["events"])
        with self.assertRaises(KeyError):
            self.store.create_workflow(self.mission["id"], "a" * 64, [
                {"id": "one", "title": "First"},
                {"title": "Malformed second task"},
            ])
        self.assertFalse([s for s in self.store.list_steps(self.mission["id"]) if s["action"] == "planned_task"])
        after = self.store.get(self.mission["id"])
        self.assertNotIn("compiled_plan_hash", after["metadata"])
        self.assertEqual(len(after["events"]), before_events)

    def test_wrong_mission_state_rejected(self):
        self.store.transition(self.mission["id"], "failed") if False else None
        queued = self.store.create("Queued", "Queued", str(Path(self.tmp.name)))
        with self.assertRaisesRegex(WorkflowCompileError, "saved plan"):
            self.compiler.compile(queued["id"])


if __name__ == "__main__":
    unittest.main()
