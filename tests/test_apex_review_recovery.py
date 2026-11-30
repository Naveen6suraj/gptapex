import tempfile
import unittest
from pathlib import Path

from apex.mission_store import MissionStore
from apex.orchestrator import MissionOrchestrator
from apex.review_recovery import ReviewRecoveryEngine, ReviewRecoveryError
from apex.workspace_tools import WorkspaceTools, ToolError


class FlakyTools(WorkspaceTools):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.calls = 0

    def list_files(self, relative=".", limit=300):
        self.calls += 1
        if self.calls == 1:
            raise ToolError("Resource temporarily unavailable")
        return super().list_files(relative, limit)


class ReviewRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.store = MissionStore(self.root / "state.db")
        self.mission = self.store.create("Review", "Inspect", str(self.workspace))
        self.store.transition(self.mission["id"], "planning")
        self.tools = FlakyTools(self.workspace)
        self.orchestrator = MissionOrchestrator(self.store, self.tools)
        self.engine = ReviewRecoveryEngine(self.store, self.orchestrator)

    def tearDown(self):
        self.tmp.cleanup()

    def test_review_persists_failure_evidence_and_recovery_hint(self):
        result = self.orchestrator.run_readonly(self.mission["id"], [{"id": "scan", "action": "list_files"}])
        self.assertEqual(result["failed"], 1)
        report = self.engine.review(self.mission["id"])
        self.assertEqual(report["overall"], "needs_attention")
        self.assertTrue(report["findings"][0]["recovery_available"])
        self.assertIn("latest_review", self.store.get(self.mission["id"])["metadata"])

    def test_transient_readonly_failure_recovers(self):
        original = self.orchestrator.run_readonly(self.mission["id"], [{"id": "scan", "action": "list_files"}])
        failed_id = original["steps"][0]["id"]
        recovered = self.engine.recover_transient(self.mission["id"], [failed_id])
        self.assertEqual(recovered["retried"], 1)
        self.assertEqual(recovered["completed"], 1)
        self.assertEqual(self.tools.calls, 2)

    def test_permanent_failure_is_not_retried(self):
        self.tools.list_files = lambda *args, **kwargs: (_ for _ in ()).throw(ToolError("Directory does not exist"))
        result = self.orchestrator.run_readonly(self.mission["id"], [{"id": "missing", "action": "list_files", "path": "nope"}])
        recovery = self.engine.recover_transient(self.mission["id"], [result["steps"][0]["id"]])
        self.assertEqual(recovery["retried"], 0)
        self.assertIn("not classified as transient", recovery["skipped"][0]["reason"])

    def test_retry_limit_is_enforced(self):
        self.orchestrator.run_readonly(self.mission["id"], [{"id": "scan", "action": "list_files"}])
        original = self.store.list_steps(self.mission["id"])[0]
        self.tools.list_files = lambda *args, **kwargs: (_ for _ in ()).throw(ToolError("Resource temporarily unavailable"))
        first = self.engine.recover_transient(self.mission["id"], [original["id"]])
        self.assertEqual(first["retried"], 1)
        retry_step = self.store.list_steps(self.mission["id"])[-1]
        # The second failed attempt is allowed; a third is refused.
        second = self.engine.recover_transient(self.mission["id"], [retry_step["id"]])
        self.assertEqual(second["retried"], 1)
        second_failed = self.store.list_steps(self.mission["id"])[-1]
        third = self.engine.recover_transient(self.mission["id"], [second_failed["id"]])
        self.assertEqual(third["retried"], 0)
        self.assertIn("Retry limit", third["skipped"][0]["reason"])

    def test_recovery_rejects_foreign_step(self):
        with self.assertRaises(ReviewRecoveryError):
            self.engine.recover_transient(self.mission["id"], ["stp_not_here"])


if __name__ == "__main__":
    unittest.main()
