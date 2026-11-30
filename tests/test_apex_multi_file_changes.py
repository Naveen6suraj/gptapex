import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from apex.mission_store import MissionStore
from apex.multi_file_changes import MultiFileChangeError, MultiFileChangeManager
from apex.workspace_tools import WorkspaceTools


class MultiFileChangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "a.py").write_text("a = 1\n", encoding="utf-8")
        (self.workspace / "b.py").write_text("b = 1\n", encoding="utf-8")
        self.store = MissionStore(self.root / "state.sqlite3")
        self.mission = self.store.create("Multi edit", "Update two files", str(self.workspace))
        self.store.transition(self.mission["id"], "planning")
        self.manager = MultiFileChangeManager(self.store, WorkspaceTools(self.workspace))

    def tearDown(self):
        self.tmp.cleanup()

    def test_proposal_is_inert_and_contains_both_diffs(self):
        result = self.manager.propose(self.mission["id"], [
            {"path": "a.py", "content": "a = 2\n"},
            {"path": "b.py", "content": "b = 2\n"},
        ])
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(len(result["files"]), 2)
        self.assertEqual((self.workspace / "a.py").read_text(), "a = 1\n")

    def test_approval_applies_all_files_and_retains_backups(self):
        proposal = self.manager.propose(self.mission["id"], [
            {"path": "a.py", "content": "a = 2\n"},
            {"path": "b.py", "content": "b = 2\n"},
        ])
        applied = self.manager.apply(self.mission["id"], proposal["id"])
        self.assertEqual(applied["status"], "applied")
        self.assertEqual((self.workspace / "a.py").read_text(), "a = 2\n")
        self.assertEqual((self.workspace / "b.py").read_text(), "b = 2\n")
        for item in applied["files"]:
            self.assertTrue((self.workspace / item["backup"]).is_file())

    def test_apply_is_blocked_after_mission_is_completed(self):
        proposal = self.manager.propose(self.mission["id"], [{"path": "a.py", "content": "a = 2\n"}])
        self.store.transition(self.mission["id"], "executing")
        self.store.transition(self.mission["id"], "verifying")
        self.store.transition(self.mission["id"], "completed")
        with self.assertRaisesRegex(MultiFileChangeError, "Mission must be active"):
            self.manager.apply(self.mission["id"], proposal["id"])
        self.assertEqual((self.workspace / "a.py").read_text(), "a = 1\n")

    def test_stale_second_file_prevents_any_write(self):
        proposal = self.manager.propose(self.mission["id"], [
            {"path": "a.py", "content": "a = 2\n"},
            {"path": "b.py", "content": "b = 2\n"},
        ])
        (self.workspace / "b.py").write_text("outside = True\n")
        with self.assertRaisesRegex(MultiFileChangeError, "changed since review"):
            self.manager.apply(self.mission["id"], proposal["id"])
        self.assertEqual((self.workspace / "a.py").read_text(), "a = 1\n")

    def test_duplicate_paths_rejected(self):
        with self.assertRaisesRegex(MultiFileChangeError, "only once"):
            self.manager.propose(self.mission["id"], [
                {"path": "a.py", "content": "x\n"},
                {"path": "./a.py", "content": "y\n"},
            ])

    def test_secret_file_rejected(self):
        with self.assertRaises(Exception):
            self.manager.propose(self.mission["id"], [{"path": ".env", "content": "SECRET=x"}])

    def test_rollback_restores_all_files(self):
        proposal = self.manager.propose(self.mission["id"], [
            {"path": "a.py", "content": "a = 2\n"},
            {"path": "b.py", "content": "b = 2\n"},
        ])
        self.manager.apply(self.mission["id"], proposal["id"])
        rolled = self.manager.rollback(self.mission["id"], proposal["id"])
        self.assertEqual(rolled["status"], "rolled_back")
        self.assertEqual((self.workspace / "a.py").read_text(), "a = 1\n")
        self.assertEqual((self.workspace / "b.py").read_text(), "b = 1\n")

    def test_external_edit_after_apply_blocks_rollback(self):
        proposal = self.manager.propose(self.mission["id"], [{"path": "a.py", "content": "a = 2\n"}])
        self.manager.apply(self.mission["id"], proposal["id"])
        (self.workspace / "a.py").write_text("manual change\n")
        with self.assertRaisesRegex(MultiFileChangeError, "changed after application"):
            self.manager.rollback(self.mission["id"], proposal["id"])

    def test_write_failure_compensates_prior_file(self):
        proposal = self.manager.propose(self.mission["id"], [
            {"path": "a.py", "content": "a = 2\n"},
            {"path": "b.py", "content": "b = 2\n"},
        ])
        original_write = self.manager.tools.write_file
        calls = {"n": 0}
        def flaky(path, content):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated disk failure")
            return original_write(path, content)
        with patch.object(self.manager.tools, "write_file", side_effect=flaky):
            with self.assertRaisesRegex(OSError, "simulated disk failure"):
                self.manager.apply(self.mission["id"], proposal["id"])
        self.assertEqual((self.workspace / "a.py").read_text(), "a = 1\n")
        self.assertEqual((self.workspace / "b.py").read_text(), "b = 1\n")


if __name__ == "__main__":
    unittest.main()
