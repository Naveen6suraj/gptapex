import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools, ToolError

class MissionStoreTests(unittest.TestCase):
    def test_create_transition_and_event_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "state.sqlite3"
            store = MissionStore(db)
            mission = store.create("Demo", "Create a demo app", tmp)
            self.assertEqual(mission["state"], "queued")
            store.transition(mission["id"], "planning")
            store.transition(mission["id"], "executing", "plan approved")
            fetched = MissionStore(db).get(mission["id"])
            self.assertEqual(fetched["state"], "executing")
            self.assertEqual(len(fetched["events"]), 3)

    def test_metadata_and_domain_event_are_committed_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MissionStore(Path(tmp) / "state.db")
            mission = store.create("Atomic", "test atomic persistence", tmp)
            store.update_metadata_with_event(mission["id"], {"release": {"status": "applied"}},
                                             "release_applied", {"change_id": "change-1"})
            fetched = store.get(mission["id"])
            self.assertEqual(fetched["metadata"]["release"]["status"], "applied")
            self.assertIn("release_applied", [event["event_type"] for event in fetched["events"]])

    def test_invalid_transition_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MissionStore(Path(tmp) / "state.db")
            mission = store.create("Demo", "Do work", tmp)
            with self.assertRaises(ValueError):
                store.transition(mission["id"], "completed")

    def test_approval_expires_and_cannot_be_claimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MissionStore(Path(tmp) / "state.db")
            mission = store.create("Approval", "Run a test", tmp)
            store.transition(mission["id"], "planning")
            expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            approval = store.create_approval(
                mission["id"], ["python", "safe.py"], 10, "fixed-hash", expired
            )
            with self.assertRaisesRegex(ValueError, "expired"):
                store.claim_approval(approval["id"])
            self.assertEqual(store.get_approval(approval["id"])["status"], "expired")

    def test_unknown_mission_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MissionStore(Path(tmp) / "state.db")
            with self.assertRaises(KeyError):
                store.get("missing")

class WorkspaceToolTests(unittest.TestCase):
    def test_write_read_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = WorkspaceTools(tmp)
            result = tools.write_file("src/main.py", "print('hello')\n")
            self.assertEqual(result["bytes"], 15)
            self.assertIn("hello", tools.read_file("src/main.py"))
            self.assertEqual(tools.list_files("src")[0]["name"], "main.py")

    def test_write_does_not_follow_precreated_temporary_symlink(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = WorkspaceTools(root / "workspace")
            destination = root / "workspace" / "target.txt"
            destination.write_text("original", encoding="utf-8")
            outside = root / "outside.txt"
            outside.write_text("must stay unchanged", encoding="utf-8")
            temp_link = root / "workspace" / ".apex-fixed.tmp"
            try:
                temp_link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("Symlink creation is unavailable on this platform")
            with patch("apex.workspace_tools.uuid.uuid4", return_value=SimpleNamespace(hex="fixed")):
                with self.assertRaisesRegex(ToolError, "temporary write path"):
                    tools.write_file("target.txt", "replacement")
            self.assertEqual(outside.read_text(encoding="utf-8"), "must stay unchanged")
            self.assertEqual(destination.read_text(encoding="utf-8"), "original")

    def test_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = WorkspaceTools(tmp)
            with self.assertRaises(ToolError):
                tools.read_file("../outside.txt")

    def test_sensitive_files_cannot_be_read_or_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("TOKEN=private", encoding="utf-8")
            tools = WorkspaceTools(root)
            with self.assertRaisesRegex(ToolError, "sensitive"):
                tools.read_file(".env")
            with self.assertRaisesRegex(ToolError, "sensitive"):
                tools.write_file(".env", "TOKEN=changed")
            self.assertNotIn(".env", [row["name"] for row in tools.list_files(".")])
            for relative in (".npmrc", ".ssh/id_rsa", ".kube/config", "token.json", "server.pem"):
                with self.subTest(relative=relative):
                    with self.assertRaises(ToolError):
                        tools.read_file(relative)

    def test_workspace_backup_directory_is_not_directly_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = WorkspaceTools(tmp)
            backup_dir = Path(tmp) / ".apex-backups"
            backup_dir.mkdir()
            (backup_dir / "original.bak").write_text("private backup", encoding="utf-8")
            with self.assertRaisesRegex(ToolError, "backup"):
                tools.read_file(".apex-backups/original.bak")
            allowed_backup = backup_dir / "chg_0123456789ab.bak"
            allowed_backup.write_text("managed backup", encoding="utf-8")
            self.assertEqual(tools._path(".apex-backups/chg_0123456789ab.bak", allow_backup=True).read_text(),
                             "managed backup")
            with self.assertRaises(ToolError):
                tools._path(".apex-backups/token.json", allow_backup=True)

    def test_symlinked_workspace_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = WorkspaceTools(root)
            target = root / "target.txt"
            target.write_text("inside", encoding="utf-8")
            link = root / "linked.txt"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("Symlink creation is unavailable on this platform")
            with self.assertRaisesRegex(ToolError, "Symbolic-link"):
                tools.read_file("linked.txt")

    def test_windows_absolute_and_backslash_traversal_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = WorkspaceTools(tmp)
            for path in (r"C:\Users\someone\secret.txt", r"..\outside.txt"):
                with self.assertRaises(ToolError):
                    tools.read_file(path)

    def test_shell_and_unknown_executable_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = WorkspaceTools(tmp)
            shell = asyncio.run(tools.run_command(["powershell", "-Command", "echo hi"]))
            unknown = asyncio.run(tools.run_command(["curl", "https://example.com"]))
            self.assertFalse(shell.ok)
            self.assertFalse(unknown.ok)

    def test_real_python_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = WorkspaceTools(tmp)
            tools.write_file("hello.py", "print('APEX_EXECUTION_OK')\n")
            result = asyncio.run(tools.run_command(["python", "hello.py"], timeout=10))
            self.assertTrue(result.ok, result.error)
            self.assertIn("APEX_EXECUTION_OK", result.output["stdout"])

if __name__ == "__main__":
    unittest.main()
