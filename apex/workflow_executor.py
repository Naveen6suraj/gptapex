"""Operator-bound, read-only execution for compiled workflow tasks.

Natural-language task descriptions are never interpreted as tools or commands.
An operator must explicitly select one of the narrow inspection actions.
"""
from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools, ToolError


class WorkflowExecutionError(ValueError):
    pass


class WorkflowTaskExecutor:
    ALLOWED_ACTIONS = {"list_files", "read_file"}
    SENSITIVE_NAMES = {
        ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519",
        "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml",
    }

    def __init__(self, store: MissionStore, tools: WorkspaceTools):
        self.store = store
        self.tools = tools

    def _path(self, value: Any, action: str) -> str:
        if action == "list_files" and value in (None, ""):
            return "."
        if not isinstance(value, str) or not value.strip() or len(value) > 240:
            raise WorkflowExecutionError("A valid workspace-relative path is required")
        path = PurePosixPath(value.replace("\\", "/"))
        if path.is_absolute() or any(part in {"..", ""} for part in path.parts):
            raise WorkflowExecutionError("Absolute paths and traversal are not allowed")
        if any(part.lower() in self.SENSITIVE_NAMES or part.lower().startswith(".env.") for part in path.parts):
            raise WorkflowExecutionError("Sensitive configuration and credential files cannot be inspected")
        return value

    def execute_inspection(self, mission_id: str, task_id: str, action: str, path: str | None = None) -> dict:
        mission = self.store.get(mission_id)
        if mission["state"] not in {"planning", "executing", "waiting_for_approval"}:
            raise WorkflowExecutionError("Mission is not in an executable workflow state")
        if action not in self.ALLOWED_ACTIONS:
            raise WorkflowExecutionError("Only explicitly selected list_files and read_file actions are enabled")
        steps = [s for s in self.store.list_steps(mission_id) if s["action"] == "planned_task"]
        target = next((s for s in steps if s["parameters"].get("id") == task_id), None)
        if target is None:
            raise WorkflowExecutionError("Compiled workflow task was not found")
        if target["status"] != "queued":
            raise WorkflowExecutionError("Workflow task is already claimed or finished")
        params = target["parameters"]
        if params.get("requires_approval") is True:
            raise WorkflowExecutionError("This task requires a separate explicit approval and cannot use read-only auto-execution")
        dependencies = params.get("depends_on", [])
        by_task_id = {s["parameters"].get("id"): s for s in steps}
        for dependency in dependencies:
            dep = by_task_id.get(dependency)
            if dep is None or dep["status"] != "completed":
                raise WorkflowExecutionError("Workflow dependencies must be completed first")
        safe_path = self._path(path, action)
        # The task is claimed by changing its durable status before tool use.
        # This prevents concurrent requests from executing the same task twice.
        claim = self.store.claim_workflow_task(target["id"], mission_id)
        try:
            output = (self.tools.list_files(safe_path) if action == "list_files"
                      else self.tools.read_file(safe_path, max_chars=30000))
            result = {"ok": True, "action": action, "path": safe_path, "evidence": output,
                      "execution_policy": "operator_selected_read_only_inspection"}
            return self.store.finish_claimed_workflow_task(target["id"], "completed", result)
        except (ToolError, OSError, UnicodeError) as exc:
            result = {"ok": False, "action": action, "path": safe_path, "error": str(exc)}
            return self.store.finish_claimed_workflow_task(target["id"], "failed", result)
