"""Hash-bound, approval-gated workspace change proposals with backup and rollback."""
from __future__ import annotations

import difflib
import hashlib
import uuid
import threading
from functools import wraps
from datetime import datetime, timezone
from pathlib import Path

from apex.mission_store import MissionStore
from apex.workspace_tools import ToolError, WorkspaceTools


class ChangeProposalError(ValueError):
    pass


def _serialized(method):
    """Serialize proposal operations across manager instances in this process."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


class ChangeProposalManager:
    _lock = threading.RLock()
    MAX_FILE_BYTES = 256_000
    BLOCKED_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"}
    BLOCKED_PARTS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".ssh"}

    def __init__(self, store: MissionStore, tools: WorkspaceTools):
        self.store = store
        self.tools = tools

    def _target(self, relative: str, *, allow_backup: bool = False) -> Path:
        try:
            path = self.tools._path(relative, allow_backup=allow_backup)
        except ToolError as exc:
            raise ChangeProposalError(str(exc)) from None
        rel = path.relative_to(self.tools.workspace)
        if any(part.lower() in self.BLOCKED_PARTS for part in rel.parts):
            raise ChangeProposalError("Changes inside protected directories are blocked")
        if path.name.lower() in self.BLOCKED_NAMES or path.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}:
            raise ChangeProposalError("Changes to secret or private-key files are blocked")
        cursor = self.tools.workspace
        for part in rel.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ChangeProposalError("Symbolic-link paths are not accepted for changes")
        if path.exists() and not path.is_file():
            raise ChangeProposalError("Target must be a regular file")
        return path

    @staticmethod
    def _digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @_serialized
    def propose(self, mission_id: str, relative: str, new_content: str) -> dict:
        mission = self.store.get(mission_id)
        if mission["state"] not in {"planning", "executing", "waiting_for_approval", "verifying"}:
            raise ChangeProposalError("Mission must be active to create a change proposal")
        if not isinstance(new_content, str) or len(new_content.encode("utf-8")) > self.MAX_FILE_BYTES:
            raise ChangeProposalError("Proposed text must be at most 256 KB")
        path = self._target(relative)
        if not path.exists():
            raise ChangeProposalError("New-file proposals are not enabled yet; target must already exist")
        original = path.read_bytes()
        if len(original) > self.MAX_FILE_BYTES:
            raise ChangeProposalError("Target file exceeds the 256 KB review limit")
        try:
            old_text = original.decode("utf-8")
        except UnicodeDecodeError:
            raise ChangeProposalError("Binary or non-UTF-8 files cannot be changed") from None
        proposal_id = "chg_" + uuid.uuid4().hex[:12]
        diff = "".join(difflib.unified_diff(
            old_text.splitlines(keepends=True), new_content.splitlines(keepends=True),
            fromfile=f"a/{relative}", tofile=f"b/{relative}",
        ))
        if len(diff) > 60_000:
            raise ChangeProposalError("Diff exceeds the 60 KB review limit; split the change into smaller proposals")
        proposal = {
            "id": proposal_id, "path": str(path.relative_to(self.tools.workspace)),
            "status": "pending", "created_at": datetime.now(timezone.utc).isoformat(),
            "original_sha256": self._digest(original),
            "proposed_sha256": self._digest(new_content.encode("utf-8")),
            "original_bytes": len(original), "proposed_bytes": len(new_content.encode("utf-8")),
            "diff": diff, "proposed_content": new_content,
            "execution_authorized": False,
        }
        metadata = self.store.get(mission_id).get("metadata", {})
        proposals = metadata.get("change_proposals", [])
        proposals.append(proposal)
        self.store.update_metadata_with_event(mission_id, {"change_proposals": proposals},
            "change_proposal_created", {
                "proposal_id": proposal_id, "path": proposal["path"],
                "original_sha256": proposal["original_sha256"],
                "proposed_sha256": proposal["proposed_sha256"],
                "execution_authorized": False,
            })
        return {k: v for k, v in proposal.items() if k != "proposed_content"}

    @_serialized
    def list(self, mission_id: str) -> list[dict]:
        metadata = self.store.get(mission_id).get("metadata", {})
        return [{k: v for k, v in item.items() if k != "proposed_content"}
                for item in metadata.get("change_proposals", [])]

    @_serialized
    def apply(self, mission_id: str, proposal_id: str) -> dict:
        mission = self.store.get(mission_id)
        if mission["state"] not in {"planning", "executing", "waiting_for_approval", "verifying"}:
            raise ChangeProposalError("Mission must be active to apply a proposed change")
        metadata = mission.get("metadata", {})
        proposals = metadata.get("change_proposals", [])
        proposal = next((p for p in proposals if p.get("id") == proposal_id), None)
        if not proposal:
            raise KeyError(proposal_id)
        if proposal.get("status") != "pending":
            raise ChangeProposalError("Proposal is no longer pending")
        path = self._target(proposal["path"])
        current = path.read_bytes()
        if self._digest(current) != proposal["original_sha256"]:
            raise ChangeProposalError("Target changed since review; create a fresh proposal")
        content = proposal.get("proposed_content")
        if not isinstance(content, str) or self._digest(content.encode("utf-8")) != proposal["proposed_sha256"]:
            raise ChangeProposalError("Proposal integrity check failed")
        backup_dir = self.tools.workspace / ".apex-backups"
        if backup_dir.is_symlink():
            raise ChangeProposalError("Backup directory cannot be a symbolic link")
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / f"{proposal_id}.bak"
        try:
            with backup_path.open("xb") as backup_file:
                backup_file.write(current)
        except FileExistsError:
            raise ChangeProposalError("Backup already exists; refusing to overwrite it") from None
        proposal["status"] = "applied"
        proposal["applied_at"] = datetime.now(timezone.utc).isoformat()
        proposal["applied_sha256"] = proposal["proposed_sha256"]
        proposal["backup"] = str(backup_path.relative_to(self.tools.workspace))
        try:
            self.tools.write_file(proposal["path"], content)
            self.store.update_metadata_with_event(mission_id, {"change_proposals": proposals},
                "change_proposal_applied", {
                    "proposal_id": proposal_id, "path": proposal["path"],
                    "backup": proposal["backup"], "applied_sha256": proposal["applied_sha256"],
                })
        except Exception:
            # Keep the only original backup if compensating restoration itself fails.
            restored = False
            try:
                self.tools.write_file(proposal["path"], current.decode("utf-8"))
                restored = True
            finally:
                if restored:
                    backup_path.unlink(missing_ok=True)
            raise
        return {k: v for k, v in proposal.items() if k != "proposed_content"}

    @_serialized
    def rollback(self, mission_id: str, proposal_id: str) -> dict:
        metadata = self.store.get(mission_id).get("metadata", {})
        proposals = metadata.get("change_proposals", [])
        proposal = next((p for p in proposals if p.get("id") == proposal_id), None)
        if not proposal:
            raise KeyError(proposal_id)
        if proposal.get("status") != "applied":
            raise ChangeProposalError("Only an applied proposal can be rolled back")
        path = self._target(proposal["path"])
        if self._digest(path.read_bytes()) != proposal.get("applied_sha256"):
            raise ChangeProposalError("Target changed after application; refusing unsafe rollback")
        backup = self._target(proposal["backup"], allow_backup=True)
        if not backup.is_file():
            raise ChangeProposalError("Rollback backup is missing")
        original = backup.read_bytes()
        if self._digest(original) != proposal["original_sha256"]:
            raise ChangeProposalError("Rollback backup integrity check failed")
        proposal["status"] = "rolled_back"
        proposal["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
        try:
            self.tools.write_file(proposal["path"], original.decode("utf-8"))
            self.store.update_metadata_with_event(mission_id, {"change_proposals": proposals},
                "change_proposal_rolled_back", {
                    "proposal_id": proposal_id, "path": proposal["path"],
                })
        except Exception:
            # If rollback metadata cannot be committed, leave the applied file in place.
            self.tools.write_file(proposal["path"], content=proposal["proposed_content"])
            raise
        return {k: v for k, v in proposal.items() if k != "proposed_content"}
