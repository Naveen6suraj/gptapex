"""Compile a persisted natural-language plan into an auditable task graph.

Compilation is deliberately non-executing: plan text becomes inert task records.
No commands, file writes, or model-generated tool instructions are run here.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from apex.mission_store import MissionStore


class WorkflowCompileError(ValueError):
    pass


class WorkflowCompiler:
    MAX_TASKS = 12
    MAX_TITLE = 120
    MAX_DESCRIPTION = 1200
    MAX_VERIFICATION = 600

    def __init__(self, store: MissionStore):
        self.store = store

    @staticmethod
    def _clean(value: Any, field: str, limit: int, required: bool = True) -> str:
        if not isinstance(value, str):
            if required:
                raise WorkflowCompileError(f"Plan task {field} must be text")
            return ""
        result = value.strip()
        if required and not result:
            raise WorkflowCompileError(f"Plan task {field} cannot be empty")
        if len(result) > limit:
            raise WorkflowCompileError(f"Plan task {field} exceeds {limit} characters")
        return result

    def compile(self, mission_id: str) -> dict:
        mission = self.store.get(mission_id)
        if mission["state"] not in {"planning", "waiting_for_approval"}:
            raise WorkflowCompileError("Mission must have a saved plan before workflow compilation")
        plan = mission.get("metadata", {}).get("plan")
        if not isinstance(plan, dict) or not isinstance(plan.get("steps"), list):
            raise WorkflowCompileError("No valid saved plan exists for this mission")
        raw_steps = plan["steps"]
        if not raw_steps or len(raw_steps) > self.MAX_TASKS:
            raise WorkflowCompileError(f"Plan must contain between 1 and {self.MAX_TASKS} tasks")

        normalized = []
        seen_ids = set()
        for index, item in enumerate(raw_steps, 1):
            if not isinstance(item, dict):
                raise WorkflowCompileError("Every plan task must be an object")
            task_id = str(item.get("id", index)).strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", task_id) or task_id in seen_ids:
                raise WorkflowCompileError("Plan task IDs must be unique simple identifiers")
            seen_ids.add(task_id)
            approval_flag = item.get("requires_approval", False)
            if not isinstance(approval_flag, bool):
                raise WorkflowCompileError("Plan task requires_approval must be a boolean")
            normalized.append({
                "id": task_id,
                "title": self._clean(item.get("title"), "title", self.MAX_TITLE),
                "description": self._clean(item.get("description"), "description", self.MAX_DESCRIPTION),
                "verification": self._clean(item.get("verification", "Not specified"), "verification", self.MAX_VERIFICATION, False),
                "requires_approval": approval_flag,
            })

        # The current planner produces an ordered list, so the compiler creates
        # a conservative sequential dependency chain. It does not infer tools.
        for index, task in enumerate(normalized):
            task["depends_on"] = [normalized[index - 1]["id"]] if index else []
            task["execution_status"] = "not_started"
            task["executable"] = False

        canonical = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        try:
            created, reused = self.store.create_workflow(mission_id, digest, normalized)
        except ValueError as exc:
            raise WorkflowCompileError(str(exc)) from None
        return self._result(mission_id, digest, created, reused=reused)

    def _result(self, mission_id: str, digest: str, steps: list[dict], reused: bool) -> dict:
        tasks = []
        for step in steps:
            tasks.append({
                "step_id": step["id"],
                "task_key": step["step_key"],
                **step["parameters"],
                "status": step["status"],
            })
        return {
            "mission_id": mission_id,
            "plan_hash": digest,
            "tasks": tasks,
            "task_count": len(tasks),
            "execution_authorized": False,
            "reused_existing_workflow": reused,
            "status": "compiled_not_executed",
            "policy": "inert_task_graph_only",
        }
