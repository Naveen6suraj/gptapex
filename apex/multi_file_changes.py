"""Approval-gated multi-file change sets with preflight hashing and compensating rollback.

A change set is inert until an operator approves its exact contents. Applying it
validates every target before writing any file, retains verified backups, and
restores already-written files if a later write or persistence step fails.
"""
from __future__ import annotations

import difflib
import hashlib
import threading
import uuid
from functools import wraps
from datetime import datetime, timezone
from typing import Any

from apex.change_proposals import ChangeProposalError, ChangeProposalManager
from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools


class MultiFileChangeError(ValueError):
    pass


def _serialized(method):
    """Serialize change-set metadata and filesystem operations across instances."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


class MultiFileChangeManager:
    MAX_FILES = 10
    MAX_TOTAL_BYTES = 1_000_000
    _lock = threading.RLock()

    def __init__(self, store: MissionStore, tools: WorkspaceTools):
        self.store = store
        self.tools = tools
        self.single = ChangeProposalManager(store, tools)

    @staticmethod
    def _digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @_serialized
    def propose(self, mission_id: str, changes: list[dict[str, Any]]) -> dict:
        mission = self.store.get(mission_id)
        if mission["state"] not in {"planning", "executing", "waiting_for_approval", "verifying"}:
            raise MultiFileChangeError("Mission must be active to create a change set")
        if not isinstance(changes, list) or not 1 <= len(changes) <= self.MAX_FILES:
            raise MultiFileChangeError(f"A change set must contain 1 to {self.MAX_FILES} files")
        seen: set[str] = set()
        total = 0
        entries = []
        for item in changes:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not isinstance(item.get("content"), str):
                raise MultiFileChangeError("Each change requires a text path and replacement content")
            relative, content = item["path"], item["content"]
            target = self.single._target(relative)
            canonical = str(target.relative_to(self.tools.workspace))
            if canonical.casefold() in seen:
                raise MultiFileChangeError("A file may appear only once in a change set")
            seen.add(canonical.casefold())
            if not target.is_file():
                raise MultiFileChangeError("New-file proposals are not enabled; every target must already exist")
            original = target.read_bytes()
            proposed = content.encode("utf-8")
            total += len(original) + len(proposed)
            if len(original) > self.single.MAX_FILE_BYTES or len(proposed) > self.single.MAX_FILE_BYTES:
                raise MultiFileChangeError("Each original and proposed file must be at most 256 KB")
            if total > self.MAX_TOTAL_BYTES:
                raise MultiFileChangeError("Combined original and proposed content exceeds 1 MB")
            try:
                old_text = original.decode("utf-8")
            except UnicodeDecodeError:
                raise MultiFileChangeError("Binary or non-UTF-8 files cannot be changed") from None
            diff = "".join(difflib.unified_diff(
                old_text.splitlines(keepends=True), content.splitlines(keepends=True),
                fromfile=f"a/{canonical}", tofile=f"b/{canonical}"))
            entries.append({
                "path": canonical,
                "original_sha256": self._digest(original),
                "proposed_sha256": self._digest(proposed),
                "original_content": old_text,
                "proposed_content": content,
                "diff": diff,
            })
        change_id = "mchg_" + uuid.uuid4().hex[:12]
        proposal = {
            "id": change_id, "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": entries, "execution_authorized": False,
        }
        metadata = mission.get("metadata", {})
        sets = metadata.get("multi_file_change_sets", [])
        sets.append(proposal)
        self.store.update_metadata_with_event(mission_id, {"multi_file_change_sets": sets},
            "multi_file_change_set_created", {
                "change_set_id": change_id, "paths": [x["path"] for x in entries],
                "execution_authorized": False,
            })
        return self._public(proposal)

    @staticmethod
    def _public(proposal: dict) -> dict:
        return {**proposal, "files": [{k: v for k, v in f.items() if k not in {"original_content", "proposed_content"}}
                                      for f in proposal["files"]]}

    @_serialized
    def list(self, mission_id: str) -> list[dict]:
        metadata = self.store.get(mission_id).get("metadata", {})
        return [self._public(x) for x in metadata.get("multi_file_change_sets", [])]

    def apply(self, mission_id: str, change_set_id: str) -> dict:
        with self._lock:
            mission = self.store.get(mission_id)
            if mission["state"] not in {"planning", "executing", "waiting_for_approval", "verifying"}:
                raise MultiFileChangeError("Mission must be active to apply a change set")
            sets = mission.get("metadata", {}).get("multi_file_change_sets", [])
            proposal = next((x for x in sets if x.get("id") == change_set_id), None)
            if proposal is None:
                raise KeyError(change_set_id)
            if proposal.get("status") != "pending":
                raise MultiFileChangeError("Change set is no longer pending")
            prepared = []
            for entry in proposal["files"]:
                path = self.single._target(entry["path"])
                if not path.is_file():
                    raise MultiFileChangeError(f"Target is no longer a regular file: {entry['path']}")
                current = path.read_bytes()
                if self._digest(current) != entry["original_sha256"]:
                    raise MultiFileChangeError(f"Target changed since review: {entry['path']}")
                proposed = entry.get("proposed_content")
                if not isinstance(proposed, str) or self._digest(proposed.encode("utf-8")) != entry["proposed_sha256"]:
                    raise MultiFileChangeError(f"Proposal integrity check failed: {entry['path']}")
                prepared.append((entry, path, current, proposed))

            backup_dir = self.tools.workspace / ".apex-backups"
            if backup_dir.is_symlink():
                raise MultiFileChangeError("Backup directory cannot be a symbolic link")
            backup_dir.mkdir(exist_ok=True)
            backups = []
            for entry, path, current, proposed in prepared:
                backup = backup_dir / f"{change_set_id}-{len(backups)}.bak"
                try:
                    with backup.open("xb") as handle:
                        handle.write(current)
                except FileExistsError:
                    for created in backups:
                        created.unlink(missing_ok=True)
                    raise MultiFileChangeError("A backup already exists; refusing to overwrite it") from None
                backups.append(backup)

            written: list[tuple[Any, bytes]] = []
            try:
                for (entry, path, current, proposed), backup in zip(prepared, backups):
                    written.append((entry, current))
                    self.tools.write_file(entry["path"], proposed)
                for entry, backup in zip(proposal["files"], backups):
                    entry["backup"] = str(backup.relative_to(self.tools.workspace))
                    entry["applied_sha256"] = entry["proposed_sha256"]
                proposal["status"] = "applied"
                proposal["applied_at"] = datetime.now(timezone.utc).isoformat()
                self.store.update_metadata_with_event(mission_id, {"multi_file_change_sets": sets},
                    "multi_file_change_set_applied", {
                        "change_set_id": change_set_id, "paths": [x["path"] for x in proposal["files"]],
                    })
            except Exception:
                for entry, original in reversed(written):
                    self.tools.write_file(entry["path"], original.decode("utf-8"))
                for backup in backups:
                    backup.unlink(missing_ok=True)
                raise
            return self._public(proposal)

    def rollback(self, mission_id: str, change_set_id: str) -> dict:
        with self._lock:
            mission = self.store.get(mission_id)
            sets = mission.get("metadata", {}).get("multi_file_change_sets", [])
            proposal = next((x for x in sets if x.get("id") == change_set_id), None)
            if proposal is None:
                raise KeyError(change_set_id)
            if proposal.get("status") != "applied":
                raise MultiFileChangeError("Only an applied change set can be rolled back")
            prepared = []
            for entry in proposal["files"]:
                path = self.single._target(entry["path"])
                if self._digest(path.read_bytes()) != entry["applied_sha256"]:
                    raise MultiFileChangeError(f"Target changed after application: {entry['path']}")
                backup = self.single._target(entry["backup"], allow_backup=True)
                original = backup.read_bytes()
                if self._digest(original) != entry["original_sha256"]:
                    raise MultiFileChangeError(f"Backup integrity check failed: {entry['path']}")
                prepared.append((entry, original))
            restored = []
            try:
                for entry, original in prepared:
                    self.tools.write_file(entry["path"], original.decode("utf-8"))
                    restored.append(entry)
                proposal["status"] = "rolled_back"
                proposal["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
                self.store.update_metadata_with_event(mission_id, {"multi_file_change_sets": sets},
                    "multi_file_change_set_rolled_back", {
                        "change_set_id": change_set_id, "paths": [x["path"] for x in proposal["files"]],
                    })
            except Exception:
                # Restore the applied versions if rollback itself cannot complete.
                for entry in reversed(restored):
                    self.tools.write_file(entry["path"], entry["proposed_content"])
                raise
            return self._public(proposal)
