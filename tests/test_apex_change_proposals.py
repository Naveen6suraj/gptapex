import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from apex.change_proposals import ChangeProposalError, ChangeProposalManager
from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools


class ChangeProposalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.file = self.workspace / "main.py"
        self.file.write_text("print('before')\n", encoding="utf-8")
        self.store = MissionStore(self.root / "state.sqlite3")
        self.mission = self.store.create("Change", "Improve main.py", str(self.workspace))
        self.store.transition(self.mission["id"], "planning")
        self.manager = ChangeProposalManager(self.store, WorkspaceTools(self.workspace))

    def tearDown(self):
        self.tmp.cleanup()

    def test_proposal_does_not_modify_file_and_persists_diff(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.assertEqual(self.file.read_text(encoding="utf-8"), "print('before')\n")
        self.assertIn("-print('before')", proposal["diff"])
        self.assertFalse(proposal["execution_authorized"])
        self.assertEqual(self.manager.list(self.mission["id"])[0]["id"], proposal["id"])

    def test_approval_applies_and_retains_verified_backup(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        applied = self.manager.apply(self.mission["id"], proposal["id"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "print('after')\n")
        backup = self.workspace / applied["backup"]
        self.assertEqual(backup.read_text(encoding="utf-8"), "print('before')\n")
        self.assertEqual(applied["status"], "applied")

    def test_rollback_restores_original_content(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.manager.apply(self.mission["id"], proposal["id"])
        rolled = self.manager.rollback(self.mission["id"], proposal["id"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "print('before')\n")
        self.assertEqual(rolled["status"], "rolled_back")

    def test_stale_file_rejected_before_apply(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.file.write_text("changed outside proposal\n", encoding="utf-8")
        with self.assertRaisesRegex(ChangeProposalError, "changed since review"):
            self.manager.apply(self.mission["id"], proposal["id"])

    def test_tampered_proposal_content_rejected(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        metadata = self.store.get(self.mission["id"])["metadata"]
        metadata["change_proposals"][0]["proposed_content"] = "print('tampered')\n"
        self.store.update_metadata(self.mission["id"], {"change_proposals": metadata["change_proposals"]})
        with self.assertRaisesRegex(ChangeProposalError, "integrity check"):
            self.manager.apply(self.mission["id"], proposal["id"])

    def test_secret_files_are_blocked(self):
        secret = self.workspace / ".env"
        secret.write_text("TOKEN=secret", encoding="utf-8")
        with self.assertRaisesRegex(ChangeProposalError, "secret"):
            self.manager.propose(self.mission["id"], ".env", "TOKEN=changed")

    def test_path_traversal_is_blocked(self):
        with self.assertRaises(Exception):
            self.manager.propose(self.mission["id"], "../outside.txt", "bad")

    def test_apply_is_blocked_after_mission_is_completed(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.store.transition(self.mission["id"], "executing")
        self.store.transition(self.mission["id"], "verifying")
        self.store.transition(self.mission["id"], "completed")
        with self.assertRaisesRegex(ChangeProposalError, "Mission must be active"):
            self.manager.apply(self.mission["id"], proposal["id"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "print('before')\n")

    def test_rollback_remains_available_after_mission_completion(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.manager.apply(self.mission["id"], proposal["id"])
        self.store.transition(self.mission["id"], "executing")
        self.store.transition(self.mission["id"], "verifying")
        self.store.transition(self.mission["id"], "completed")
        rolled = self.manager.rollback(self.mission["id"], proposal["id"])
        self.assertEqual(rolled["status"], "rolled_back")
        self.assertEqual(self.file.read_text(encoding="utf-8"), "print('before')\n")

    def test_duplicate_apply_is_rejected(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.manager.apply(self.mission["id"], proposal["id"])
        with self.assertRaisesRegex(ChangeProposalError, "no longer pending"):
            self.manager.apply(self.mission["id"], proposal["id"])

    def test_apply_restores_file_when_metadata_commit_fails(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        with patch.object(self.store, "update_metadata_with_event", side_effect=OSError("simulated database failure")):
            with self.assertRaisesRegex(OSError, "database failure"):
                self.manager.apply(self.mission["id"], proposal["id"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "print('before')\n")
        saved = self.manager.list(self.mission["id"])[0]
        self.assertEqual(saved["status"], "pending")
        self.assertFalse((self.workspace / ".apex-backups" / f"{proposal['id']}.bak").exists())

    def test_rollback_reapplies_change_when_metadata_commit_fails(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.manager.apply(self.mission["id"], proposal["id"])
        with patch.object(self.store, "update_metadata_with_event", side_effect=OSError("simulated database failure")):
            with self.assertRaisesRegex(OSError, "database failure"):
                self.manager.rollback(self.mission["id"], proposal["id"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "print('after')\n")
        self.assertEqual(self.manager.list(self.mission["id"])[0]["status"], "applied")

    def test_rollback_refuses_to_overwrite_later_manual_changes(self):
        proposal = self.manager.propose(self.mission["id"], "main.py", "print('after')\n")
        self.manager.apply(self.mission["id"], proposal["id"])
        self.file.write_text("someone changed this later\n", encoding="utf-8")
        with self.assertRaisesRegex(ChangeProposalError, "changed after application"):
            self.manager.rollback(self.mission["id"], proposal["id"])


if __name__ == "__main__":
    unittest.main()
