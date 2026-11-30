from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from apex.mission_store import MissionStore
from apex.orchestrator import MissionOrchestrator, OrchestrationError


class ReviewRecoveryError(ValueError):
    pass


class ReviewRecoveryEngine:
    """Evidence-based review and tightly bounded recovery for read-only steps."""

    MAX_RETRIES_PER_STEP = 2
    MAX_RECOVERY_BATCH = 10
    TRANSIENT_MARKERS = (
        "temporarily unavailable", "resource busy", "try again", "timed out",
        "temporary failure", "sharing violation",
    )

    def __init__(self, store: MissionStore, orchestrator: MissionOrchestrator):
        self.store = store
        self.orchestrator = orchestrator

    @staticmethod
    def _error_text(step: dict[str, Any]) -> str:
        result = step.get("result") or {}
        return str(result.get("error") or result.get("output") or "")

    def review(self, mission_id: str) -> dict:
        mission = self.store.get(mission_id)
        steps = self.store.list_steps(mission_id)
        findings = []
        for step in steps:
            result = step.get("result") or {}
            if step["status"] == "failed":
                error = self._error_text(step)
                transient = any(marker in error.casefold() for marker in self.TRANSIENT_MARKERS)
                findings.append({
                    "step_id": step["id"], "step_key": step["step_key"],
                    "action": step["action"], "severity": "warning" if transient else "error",
                    "category": "transient" if transient else "action_failed",
                    "message": error or "Step failed without a recorded error",
                    "recovery_available": transient and step["action"] in {"list_files", "read_file"}
                    and int(step.get("attempts", 0)) <= self.MAX_RETRIES_PER_STEP,
                })
            elif step["status"] == "completed" and not result.get("ok", False):
                findings.append({
                    "step_id": step["id"], "step_key": step["step_key"],
                    "action": step["action"], "severity": "warning",
                    "category": "evidence_inconsistent",
                    "message": "Step is marked completed but its result does not contain ok=true",
                    "recovery_available": False,
                })
        report = {
            "mission_id": mission_id,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "steps_reviewed": len(steps),
            "completed": sum(s["status"] == "completed" for s in steps),
            "failed": sum(s["status"] == "failed" for s in steps),
            "findings": findings,
            "overall": "needs_attention" if findings else "passed",
            "policy": "evidence_only_no_code_changes_no_command_execution",
        }
        self.store.update_metadata(mission_id, {"latest_review": report})
        self.store.add_event(mission_id, "mission_reviewed", {
            "overall": report["overall"], "steps_reviewed": len(steps),
            "finding_count": len(findings),
        })
        return report

    def recover_transient(self, mission_id: str, step_ids: list[str]) -> dict:
        mission = self.store.get(mission_id)
        if mission["state"] not in {"planning", "executing", "waiting_for_approval"}:
            raise ReviewRecoveryError("Mission must be active before recovery")
        if not isinstance(step_ids, list) or not step_ids or len(step_ids) > self.MAX_RECOVERY_BATCH:
            raise ReviewRecoveryError(f"Provide between 1 and {self.MAX_RECOVERY_BATCH} step IDs")

        existing = {step["id"]: step for step in self.store.list_steps(mission_id)}
        actions = []
        skipped = []
        for step_id in step_ids:
            step = existing.get(step_id)
            if not step:
                raise ReviewRecoveryError(f"Step does not belong to this mission: {step_id}")
            if step["status"] != "failed" or step["action"] not in {"list_files", "read_file"}:
                skipped.append({"step_id": step_id, "reason": "Only failed read-only inspection steps are recoverable"})
                continue
            error = self._error_text(step).casefold()
            if not any(marker in error for marker in self.TRANSIENT_MARKERS):
                skipped.append({"step_id": step_id, "reason": "Failure is not classified as transient"})
                continue
            root_id = step_id
            for candidate_id in existing:
                if step["step_key"].startswith(f"recovery-{candidate_id}-"):
                    root_id = candidate_id
                    break
            retry_prefix = f"recovery-{root_id}-"
            retry_count = sum(1 for item in existing.values()
                              if item["step_key"].startswith(retry_prefix))
            if retry_count >= self.MAX_RETRIES_PER_STEP:
                skipped.append({"step_id": step_id, "reason": "Retry limit reached"})
                continue
            actions.append({
                "id": f"{retry_prefix}{retry_count + 1}",
                "action": step["action"],
                "path": step["parameters"].get("path", "."),
            })

        if not actions:
            result = {"mission_id": mission_id, "retried": 0, "skipped": skipped, "steps": []}
        else:
            result = self.orchestrator.run_readonly(mission_id, actions)
            result["skipped"] = skipped
            result["retried"] = len(actions)
        self.store.add_event(mission_id, "recovery_attempted", {
            "requested_step_ids": step_ids, "retried": result["retried"],
            "skipped": skipped,
        })
        return result
