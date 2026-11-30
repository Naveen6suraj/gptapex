import tempfile
import unittest
from pathlib import Path

from apex.mission_store import MissionStore


class InterruptedMissionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = MissionStore(self.root / "state.sqlite3")
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def create_in_state(self, state):
        mission = self.store.create("Test", "Test restart recovery", str(self.workspace))
        if state != "queued":
            self.store.transition(mission["id"], "planning")
        if state in {"executing", "verifying", "waiting_for_approval"}:
            self.store.transition(mission["id"], "executing")
        if state == "verifying":
            self.store.transition(mission["id"], "verifying")
        if state == "waiting_for_approval":
            self.store.transition(mission["id"], "waiting_for_approval")
        return mission["id"]

    def test_restart_marks_active_missions_interrupted(self):
        ids = [self.create_in_state(s) for s in ("planning", "executing", "verifying")]
        result = self.store.recover_interrupted()
        self.assertEqual(result["interrupted_count"], 3)
        self.assertEqual(set(result["mission_ids"]), set(ids))
        self.assertTrue(all(self.store.get(mid)["state"] == "interrupted" for mid in ids))

    def test_pending_approval_mission_is_not_interrupted(self):
        mid = self.create_in_state("waiting_for_approval")
        result = self.store.recover_interrupted()
        self.assertEqual(result["interrupted_count"], 0)
        self.assertEqual(self.store.get(mid)["state"], "waiting_for_approval")

    def test_resume_only_requeues_without_execution(self):
        mid = self.create_in_state("executing")
        self.store.recover_interrupted()
        resumed = self.store.resume_interrupted(mid)
        self.assertEqual(resumed["state"], "queued")
        mission = self.store.get(mid)
        event = [e for e in mission["events"] if e["event_type"] == "mission_resumed_to_queue"][-1]
        self.assertFalse(event["payload"]["execution_started"])

    def test_non_interrupted_mission_cannot_be_resumed(self):
        mid = self.create_in_state("queued")
        with self.assertRaises(ValueError):
            self.store.resume_interrupted(mid)

    def test_recovery_is_idempotent(self):
        mid = self.create_in_state("planning")
        self.assertEqual(self.store.recover_interrupted()["interrupted_count"], 1)
        self.assertEqual(self.store.recover_interrupted()["interrupted_count"], 0)
        self.assertEqual(self.store.get(mid)["state"], "interrupted")


if __name__ == "__main__":
    unittest.main()
