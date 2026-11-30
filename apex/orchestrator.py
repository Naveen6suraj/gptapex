from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools, ToolError


class OrchestrationError(ValueError):
    pass


class MissionOrchestrator:
    """Executes only explicit, structured, read-only inspection actions."""
    MAX_STEPS = 10
    SENSITIVE_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519",
                       "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml"}

    def __init__(self, store: MissionStore, tools: WorkspaceTools):
        self.store, self.tools = store, tools

    def _safe_path(self, value: Any) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > 240:
            raise OrchestrationError("A valid workspace-relative path is required")
        path = PurePosixPath(value.replace("\\", "/"))
        if path.is_absolute() or any(part in {"..", ""} for part in path.parts):
            raise OrchestrationError("Absolute paths and traversal are not allowed")
        if any(part.lower() in self.SENSITIVE_NAMES or part.lower().startswith(".env.") for part in path.parts):
            raise OrchestrationError("Sensitive configuration and credential files cannot be inspected")
        return value

    def run_readonly(self, mission_id: str, actions: list[dict]) -> dict:
        mission = self.store.get(mission_id)
        if mission["state"] not in {"planning", "executing", "waiting_for_approval"}:
            raise OrchestrationError("Mission must be planning or executing before orchestration")
        if not isinstance(actions, list) or not actions or len(actions) > self.MAX_STEPS:
            raise OrchestrationError(f"Provide between 1 and {self.MAX_STEPS} structured actions")
        results = []
        for index, action in enumerate(actions, start=1):
            if not isinstance(action, dict):
                raise OrchestrationError("Each action must be an object")
            action_type = action.get("action")
            if action_type not in {"list_files", "read_file"}:
                raise OrchestrationError("Only list_files and read_file are enabled for automatic execution")
            path = self._safe_path(action.get("path", "." if action_type == "list_files" else None))
            key = action.get("id", f"inspect-{index}")
            if not isinstance(key, str) or not key.strip() or len(key) > 64:
                raise OrchestrationError("Action id must be a non-empty string up to 64 characters")
            parameters = {"path": path}
            step = self.store.create_step(mission_id, key, action_type, parameters)
            try:
                if action_type == "list_files":
                    output = self.tools.list_files(path)
                else:
                    output = self.tools.read_file(path, max_chars=30000)
                finished = self.store.finish_step(step["id"], "completed", {"ok": True, "output": output})
            except (ToolError, OSError, UnicodeError) as exc:
                finished = self.store.finish_step(step["id"], "failed", {"ok": False, "error": str(exc)})
            results.append(finished)
        return {"mission_id": mission_id, "steps": results,
                "completed": sum(x["status"] == "completed" for x in results),
                "failed": sum(x["status"] == "failed" for x in results),
                "execution_policy": "read_only_only", "model_plan_execution": False}
