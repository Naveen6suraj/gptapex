"""Odysseus APEX mission and workspace API.

This router exposes the additive APEX foundation to the existing application.
All workspace paths are validated using the host application's workspace vetter,
and mutating/execution endpoints are admin-only.
"""
from __future__ import annotations

import os
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools, ToolError
from src.auth_helpers import get_current_user
from src.constants import DATA_DIR


class MissionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    request: str = Field(min_length=1, max_length=12000)
    workspace: str = Field(min_length=1, max_length=2048)
    conversation_id: str | None = Field(default=None, max_length=120)
    project_id: str | None = Field(default=None, max_length=160)


class ModelSelectRequest(BaseModel):
    model: str = Field(min_length=1, max_length=160)
    scope: str = Field(default="global", max_length=32)
    conversation_id: str | None = Field(default=None, max_length=120)


class ModelPullRequest(BaseModel):
    model: str = Field(min_length=1, max_length=160)
    confirmed: bool = False


class MissionTransition(BaseModel):
    state: str
    reason: str = Field(default="", max_length=1000)


class PlanRequest(BaseModel):
    model: str | None = Field(default=None, max_length=160)


class InspectAction(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=40)
    path: str | None = Field(default=None, max_length=240)

class InspectRequest(BaseModel):
    actions: list[InspectAction] = Field(min_length=1, max_length=10)


class WorkflowTaskExecute(BaseModel):
    task_id: str = Field(min_length=1, max_length=32)
    action: str = Field(min_length=1, max_length=40)
    path: str | None = Field(default=None, max_length=240)


class RecoveryRequest(BaseModel):
    step_ids: list[str] = Field(min_length=1, max_length=10)


class MissionEvent(BaseModel):
    event_type: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any] = Field(default_factory=dict)


class FileWrite(BaseModel):
    path: str = Field(min_length=1, max_length=2048)
    content: str = Field(max_length=1_000_000)


class CommandRun(BaseModel):
    argv: list[str] = Field(min_length=1, max_length=40)
    timeout: int = Field(default=60, ge=1, le=180)


class VerificationPrepare(BaseModel):
    recommendation_id: str = Field(min_length=1, max_length=80)
    timeout: int = Field(default=60, ge=1, le=180)


class ChangeProposalRequest(BaseModel):
    path: str = Field(min_length=1, max_length=240)
    content: str = Field(max_length=256_000)


class MultiFileChangeRequest(BaseModel):
    changes: list[dict[str, str]] = Field(min_length=1, max_length=10)


class AIFixRequest(BaseModel):
    path: str = Field(min_length=1, max_length=240)
    error_evidence: str = Field(min_length=1, max_length=8_000)
    model: str | None = Field(default=None, max_length=160)


class AgentRunRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=40)
    model: str | None = Field(default=None, max_length=160)


class PreviewInspectRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


def _require_admin(request: Request) -> None:
    auth_manager = getattr(request.app.state, "auth_manager", None)
    if auth_manager is None:
        # Never expose command/file mutation endpoints remotely when auth is
        # absent, even if the broader application has AUTH_ENABLED=false.
        client = getattr(request, "client", None)
        host = getattr(client, "host", "") if client else ""
        if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
            raise HTTPException(403, "Admin access required")
        return
    user = get_current_user(request)
    if not user or user == "api" or not auth_manager.is_admin(user):
        raise HTTPException(403, "Admin access required")


def _store() -> MissionStore:
    return MissionStore(Path(DATA_DIR) / "apex" / "missions.sqlite3")


def _reject_cross_site(request: Request) -> None:
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site request rejected")


def _workspace(path: str) -> Path:
    from src.tool_execution import vet_workspace
    vetted = vet_workspace(path)
    if not vetted:
        raise HTTPException(400, "Workspace path is not valid or is not permitted")
    return Path(vetted)


def _tools(path: str) -> WorkspaceTools:
    return WorkspaceTools(_workspace(path))


def setup_apex_routes() -> APIRouter:
    router = APIRouter(prefix="/api/apex", tags=["apex"])

    @router.get("/dashboard", include_in_schema=False)
    def apex_dashboard():
        # The operator UI is deliberately served from the same local origin as
        # the API; it does not embed credentials or expose a remote dashboard.
        dashboard = Path(__file__).resolve().parents[1] / "static" / "apex-dashboard.html"
        if not dashboard.is_file():
            raise HTTPException(503, "APEX dashboard assets are missing from this installation")
        return FileResponse(dashboard, media_type="text/html", headers={"Cache-Control": "no-store"})

    @router.get("/dashboard.js", include_in_schema=False)
    def apex_dashboard_js():
        asset = Path(__file__).resolve().parents[1] / "static" / "apex-dashboard.js"
        if not asset.is_file():
            raise HTTPException(503, "APEX dashboard JavaScript is missing")
        return FileResponse(asset, media_type="application/javascript", headers={"Cache-Control": "no-store"})

    @router.get("/dashboard.css", include_in_schema=False)
    def apex_dashboard_css():
        asset = Path(__file__).resolve().parents[1] / "static" / "apex-dashboard.css"
        if not asset.is_file():
            raise HTTPException(503, "APEX dashboard stylesheet is missing")
        return FileResponse(asset, media_type="text/css", headers={"Cache-Control": "no-store"})

    @router.get("/health")
    def health():
        return {"ok": True, "phase": "local-ai-review-and-recovery", "paid_services_required": False, "cloud_fallback_enabled": False}

    @router.get("/intelligence/status")
    async def intelligence_status(request: Request):
        _require_admin(request)
        from apex.local_intelligence import LocalIntelligence
        return await LocalIntelligence().status()

    @router.get("/models/inventory")
    async def models_inventory(request: Request, conversation_id: str | None = None):
        _require_admin(request)
        from apex.local_intelligence import LocalIntelligence
        from src.settings import get_setting
        selected = None
        if conversation_id:
            ctx = _store().get_conversation_context(conversation_id)
            if ctx and ctx.get("selected_model"):
                selected = ctx["selected_model"]
        if not selected:
            selected = str(get_setting("default_model", "") or "").strip() or None
        return await LocalIntelligence(timeout=6).inventory(selected_model=selected)

    @router.post("/models/select")
    async def select_local_model(body: ModelSelectRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.local_intelligence import LocalIntelligence
        inv = await LocalIntelligence(timeout=6).inventory(selected_model=body.model)
        if not inv["ollama_online"]:
            raise HTTPException(503, inv.get("reason") or "Local Ollama is unavailable")
        installed_names = {m["name"] for m in inv["installed_ready"]}
        if body.model not in installed_names:
            raise HTTPException(400, f"Model '{body.model}' is not installed locally; APEX will not download it automatically")
        scope = (body.scope or "global").strip().lower()
        if scope == "conversation":
            if not body.conversation_id:
                raise HTTPException(400, "conversation_id is required for conversation-scoped model selection")
            ctx = _store().set_conversation_context(body.conversation_id, selected_model=body.model)
            return {"ok": True, "scope": "conversation", "conversation_id": body.conversation_id, "selected_model": body.model, "context": ctx}
        from src.settings import update_setting
        update_setting("default_model", body.model)
        return {"ok": True, "scope": "global", "selected_model": body.model}

    @router.post("/models/pull", status_code=202)
    def pull_local_model(body: ModelPullRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.local_intelligence import LocalIntelligence, IntelligenceError
        intel = LocalIntelligence(timeout=10)
        if not body.confirmed:
            check = intel.validate_registry_tag(body.model)
            if not check.get("valid"):
                raise HTTPException(400, check.get("reason") or "Invalid model tag")
            raise HTTPException(
                409,
                f"Explicit confirmation required before downloading '{body.model}' "
                f"(estimated size: {round((check.get('size_bytes') or 0) / (1024**3), 2)} GB). "
                "Send confirmed=true after user approval.",
            )
        try:
            job = intel.start_pull(body.model, verify_registry=True)
            return {"pull": job}
        except IntelligenceError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.get("/models/pull/{pull_id}")
    def get_model_pull_status(pull_id: str, request: Request):
        _require_admin(request)
        from apex.local_intelligence import LocalIntelligence
        job = LocalIntelligence.get_pull_status(pull_id)
        if not job:
            raise HTTPException(404, "Pull job not found")
        return {"pull": job}

    @router.post("/models/pull/{pull_id}/cancel")
    def cancel_model_pull(pull_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.local_intelligence import LocalIntelligence
        job = LocalIntelligence.cancel_pull(pull_id)
        if not job:
            raise HTTPException(404, "Pull job not found")
        return {"pull": job}

    @router.get("/servers")
    def list_conversation_servers(request: Request, conversation_id: str, project_id: str | None = None):
        _require_admin(request)
        return {"conversation_id": conversation_id, "servers": _store().list_servers(conversation_id, project_id=project_id)}

    @router.get("/conversations/{conversation_id}/context")
    def get_conversation_context(conversation_id: str, request: Request):
        _require_admin(request)
        store = _store()
        ctx = store.get_conversation_context(conversation_id)
        servers = store.list_servers(conversation_id)
        missions = store.list(50, conversation_id=conversation_id)
        return {"conversation_id": conversation_id, "context": ctx, "servers": servers, "missions": missions}

    @router.get("/runtime/diagnostics")
    async def runtime_diagnostics(request: Request):
        _require_admin(request)
        import platform
        import sys
        from apex.local_intelligence import LocalIntelligence
        local = await LocalIntelligence(timeout=5).status()
        return {
            "application": "Odysseus APEX",
            "python_version": platform.python_version(),
            "python_executable": sys.executable,
            "platform": platform.platform(),
            "ollama": local,
            "paid_services_required": False,
            "cloud_fallback_enabled": False,
        }

    @router.post("/missions/recover-interrupted")
    def recover_interrupted_missions(request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        return {"recovery": _store().recover_interrupted()}

    @router.post("/missions/{mission_id}/resume")
    def resume_interrupted_mission(mission_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        try:
            mission = _store().resume_interrupted(mission_id)
            return {
                "mission": mission,
                "message": "Mission returned to the queue. No commands or tools were executed.",
            }
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.get("/missions")
    def list_missions(request: Request, limit: int = 100, conversation_id: str | None = None):
        _require_admin(request)
        return {"missions": _store().list(limit, conversation_id=conversation_id)}

    @router.post("/missions", status_code=201)
    def create_mission(body: MissionCreate, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        workspace = _workspace(body.workspace)
        mission = _store().create(
            body.title,
            body.request,
            str(workspace),
            conversation_id=body.conversation_id,
            project_id=body.project_id,
        )
        return {"mission": mission}

    @router.get("/missions/{mission_id}")
    def get_mission(mission_id: str, request: Request):
        _require_admin(request)
        try:
            return {"mission": _store().get(mission_id)}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None

    @router.post("/missions/{mission_id}/plan")
    async def plan_mission(mission_id: str, body: PlanRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.local_intelligence import LocalIntelligence, IntelligenceError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        if mission["state"] not in {"queued", "planning"}:
            raise HTTPException(409, "A plan can only be generated for queued or planning missions")
        try:
            if mission["state"] == "queued":
                store.transition(mission_id, "planning", "Local planning requested")
            plan = await LocalIntelligence().create_plan(
                mission["request"], mission["workspace"], body.model
            )
            updated = store.update_metadata(mission_id, {"plan": plan})
            store.add_event(mission_id, "plan_created", {
                "provider": plan["provider"], "model": plan["model"],
                "step_count": len(plan["steps"]), "execution_authorized": False,
            })
            return {"mission": store.get(mission_id), "plan": plan}
        except IntelligenceError as exc:
            store.add_event(mission_id, "planning_unavailable", {"reason": str(exc)})
            raise HTTPException(503, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/missions/{mission_id}/compile-plan")
    def compile_mission_plan(mission_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.workflow_compiler import WorkflowCompiler, WorkflowCompileError
        store = _store()
        try:
            result = WorkflowCompiler(store).compile(mission_id)
            return {"workflow": result}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        except WorkflowCompileError as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.get("/missions/{mission_id}/workflow")
    def get_mission_workflow(mission_id: str, request: Request):
        _require_admin(request)
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        workflow = mission.get("metadata", {}).get("workflow")
        tasks = [step for step in store.list_steps(mission_id) if step["action"] == "planned_task"]
        return {"workflow": workflow, "tasks": tasks, "execution_authorized": False}

    @router.post("/missions/{mission_id}/workflow/execute-inspection")
    def execute_workflow_inspection(mission_id: str, body: WorkflowTaskExecute, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.workflow_executor import WorkflowTaskExecutor, WorkflowExecutionError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            result = WorkflowTaskExecutor(store, _tools(mission["workspace"])).execute_inspection(
                mission_id, body.task_id, body.action, body.path
            )
            return {"task": result, "execution_authorized": True,
                    "execution_policy": "operator_selected_read_only_inspection"}
        except WorkflowExecutionError as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/missions/{mission_id}/verification/recommendations")
    def verification_recommendations(mission_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.verification import VerificationPlanner
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            result = VerificationPlanner(store, _tools(mission["workspace"])).recommend(mission_id)
            return {"verification": result}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post("/missions/{mission_id}/inspect")
    def inspect_mission(mission_id: str, body: InspectRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.orchestrator import MissionOrchestrator, OrchestrationError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            actions = [item.model_dump(exclude_none=True) for item in body.actions]
            result = MissionOrchestrator(store, _tools(mission["workspace"])).run_readonly(mission_id, actions)
            return {"result": result, "steps": store.list_steps(mission_id)}
        except OrchestrationError as exc:
            raise HTTPException(400, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/missions/{mission_id}/review")
    def review_mission(mission_id: str, request: Request):
        _require_admin(request)
        from apex.review_recovery import ReviewRecoveryEngine
        from apex.orchestrator import MissionOrchestrator
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        report = ReviewRecoveryEngine(store, MissionOrchestrator(
            store, _tools(mission["workspace"])
        )).review(mission_id)
        return {"review": report}

    @router.post("/missions/{mission_id}/ai-review")
    async def ai_review_mission(mission_id: str, body: PlanRequest, request: Request):
        _require_admin(request)
        from apex.ai_review import LocalAIReviewer, AIReviewError
        store = _store()
        try:
            store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            report = await LocalAIReviewer(store).review(mission_id, body.model)
            return {"review": report}
        except AIReviewError as exc:
            raise HTTPException(503, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/missions/{mission_id}/recover")
    def recover_mission(mission_id: str, body: RecoveryRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.review_recovery import ReviewRecoveryEngine, ReviewRecoveryError
        from apex.orchestrator import MissionOrchestrator
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        engine = ReviewRecoveryEngine(store, MissionOrchestrator(
            store, _tools(mission["workspace"])
        ))
        try:
            return {"recovery": engine.recover_transient(mission_id, body.step_ids)}
        except ReviewRecoveryError as exc:
            raise HTTPException(400, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.get("/missions/{mission_id}/steps")
    def list_mission_steps(mission_id: str, request: Request):
        _require_admin(request)
        try:
            _store().get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        return {"steps": _store().list_steps(mission_id)}

    @router.post("/missions/{mission_id}/transition")
    def transition_mission(mission_id: str, body: MissionTransition, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        try:
            return {"mission": _store().transition(mission_id, body.state, body.reason)}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/missions/{mission_id}/events")
    def add_mission_event(mission_id: str, body: MissionEvent, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        try:
            return {"mission": _store().add_event(mission_id, body.event_type, body.payload)}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None

    @router.get("/workspace/files")
    def list_workspace_files(request: Request, workspace: str, path: str = "."):
        _require_admin(request)
        try:
            return {"files": _tools(workspace).list_files(path)}
        except ToolError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.get("/workspace/file")
    def read_workspace_file(request: Request, workspace: str, path: str):
        _require_admin(request)
        try:
            return {"path": path, "content": _tools(workspace).read_file(path)}
        except ToolError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.put("/workspace/file")
    def write_workspace_file(body: FileWrite, request: Request, workspace: str):
        _reject_cross_site(request)
        _require_admin(request)
        raise HTTPException(
            409,
            "Direct workspace writes are disabled. Create a reviewable change proposal and approve its exact diff instead.",
        )

    @router.get("/missions/{mission_id}/approvals")
    def list_mission_approvals(mission_id: str, request: Request):
        _require_admin(request)
        try:
            _store().get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        rows = _store().list_approvals(mission_id)
        return {"approvals": [{
            "id": row["id"], "argv": row["argv"], "timeout": row["timeout"],
            "status": row["status"], "created_at": row["created_at"],
            "expires_at": row["expires_at"], "result": row["result"],
        } for row in rows]}

    @router.get("/missions/{mission_id}/verification/results")
    def verification_results(mission_id: str, request: Request):
        _require_admin(request)
        store = _store()
        try:
            store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        runs = []
        for row in store.list_approvals(mission_id):
            argv = row.get("argv") or []
            if argv not in (["pytest", "-q"], ["npm", "test"]):
                continue
            result = row.get("result") or {}
            runs.append({
                "approval_id": row["id"], "argv": argv, "status": row["status"],
                "ok": result.get("ok") if result else None,
                "exit_code": result.get("exit_code") if result else None,
                "error": result.get("error") if result else None,
                "output": result.get("output") if result else None,
                "created_at": row["created_at"],
            })
        return {"mission_id": mission_id, "runs": runs,
                "latest": runs[0] if runs else None}

    @router.post("/missions/{mission_id}/verification/prepare", status_code=201)
    def prepare_recommended_verification(mission_id: str, body: VerificationPrepare, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        if mission["state"] not in {"planning", "executing", "waiting_for_approval"}:
            raise HTTPException(409, "Mission must be planning or executing before test approval")
        saved = mission.get("metadata", {}).get("verification_recommendations") or {}
        recommendations = saved.get("recommendations", [])
        recommendation = next((item for item in recommendations
                               if item.get("id") == body.recommendation_id), None)
        if not recommendation:
            raise HTTPException(404, "Verification recommendation not found; generate recommendations first")
        argv = recommendation.get("argv")
        if argv not in (["pytest", "-q"], ["npm", "test"]):
            raise HTTPException(400, "Recommendation is not an approved test command")
        tools = _tools(mission["workspace"])
        rejection = tools.validate_command(argv)
        if rejection:
            raise HTTPException(400, rejection)
        timeout = min(body.timeout, 90)
        canonical = json.dumps({"argv": argv, "timeout": timeout, "workspace": mission["workspace"]},
                               sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        try:
            approval = store.create_approval(mission_id, argv, timeout, digest, expires)
            if mission["state"] != "waiting_for_approval":
                store.transition(mission_id, "waiting_for_approval", "Recommended test requires explicit approval")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        store.add_event(mission_id, "verification_approval_prepared", {
            "recommendation_id": body.recommendation_id,
            "approval_id": approval["id"], "argv": argv,
            "execution_authorized": False,
        })
        return {"approval": {
            "id": approval["id"], "argv": approval["argv"], "timeout": approval["timeout"],
            "status": approval["status"], "expires_at": approval["expires_at"],
        }, "execution_authorized": False,
         "message": "Review the exact test command. It will run only after explicit approval."}

    @router.post("/missions/{mission_id}/commands/prepare", status_code=201)
    def prepare_command(mission_id: str, body: CommandRun, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        if mission["state"] not in {"planning", "executing", "waiting_for_approval"}:
            raise HTTPException(409, "Mission must be planning or executing to request command approval")
        tools = _tools(mission["workspace"])
        rejection = tools.validate_command(body.argv)
        if rejection:
            raise HTTPException(400, rejection)
        timeout = min(body.timeout, 90)
        canonical = json.dumps({"argv": body.argv, "timeout": timeout, "workspace": mission["workspace"]},
                               sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        try:
            approval = store.create_approval(mission_id, body.argv, timeout, digest, expires)
            if mission["state"] != "waiting_for_approval":
                store.transition(mission_id, "waiting_for_approval", "Command requires explicit approval")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {
            "approval": {
                "id": approval["id"], "argv": approval["argv"], "timeout": approval["timeout"],
                "command_hash": approval["command_hash"], "status": approval["status"],
                "expires_at": approval["expires_at"],
            },
            "message": "Review this exact command. It will not run until you explicitly approve it.",
        }

    @router.post("/approvals/{approval_id}/approve")
    async def approve_command(approval_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        store = _store()
        try:
            approval = store.get_approval(approval_id)
            mission = store.get(approval["mission_id"])
        except KeyError:
            raise HTTPException(404, "Approval or mission not found") from None
        if mission["state"] not in {"waiting_for_approval", "executing"}:
            raise HTTPException(409, "Mission is not in an approval-capable execution state")
        canonical = json.dumps({
            "argv": approval["argv"], "timeout": approval["timeout"],
            "workspace": mission["workspace"],
        }, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(digest, approval["command_hash"]):
            raise HTTPException(409, "Approval integrity check failed; prepare the command again")
        try:
            claimed = store.claim_approval(approval_id)
            if mission["state"] == "waiting_for_approval":
                store.transition(approval["mission_id"], "executing", "User approved the exact command")
        except KeyError:
            raise HTTPException(404, "Approval not found") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        tools = _tools(mission["workspace"])
        rejection = tools.validate_command(claimed["argv"])
        if rejection:
            result_data = {"ok": False, "error": rejection, "exit_code": None}
        else:
            result = await tools.run_command(claimed["argv"], claimed["timeout"])
            result_data = {
                "execution_id": result.execution_id, "tool": result.tool, "ok": result.ok,
                "output": result.output, "error": result.error, "exit_code": result.exit_code,
            }
        finished = store.finish_approval(approval_id, result_data)
        return {"approval": {
            "id": finished["id"], "status": finished["status"], "result": finished["result"],
        }, "mission": store.get(approval["mission_id"])}

    @router.post("/missions/{mission_id}/changes/generate", status_code=201)
    async def generate_ai_change_proposal(mission_id: str, body: AIFixRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.ai_fix_generator import LocalAIFixGenerator, AIFixError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            report = await LocalAIFixGenerator(store, _tools(mission["workspace"])).generate(
                mission_id, body.path, body.error_evidence, body.model
            )
            return {**report, "message": "AI generated a reviewable proposal. No workspace file was modified."}
        except AIFixError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post("/missions/{mission_id}/changes/propose", status_code=201)
    def propose_workspace_change(mission_id: str, body: ChangeProposalRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.change_proposals import ChangeProposalManager, ChangeProposalError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            proposal = ChangeProposalManager(store, _tools(mission["workspace"])).propose(
                mission_id, body.path, body.content
            )
            return {"proposal": proposal, "execution_authorized": False,
                    "message": "Review the diff. The workspace file has not been changed."}
        except ToolError as exc:
            raise HTTPException(400, str(exc)) from None
        except ChangeProposalError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post("/missions/{mission_id}/multi-file-changes/propose", status_code=201)
    def propose_multi_file_change(mission_id: str, body: MultiFileChangeRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.multi_file_changes import MultiFileChangeManager, MultiFileChangeError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            result = MultiFileChangeManager(store, _tools(mission["workspace"])).propose(mission_id, body.changes)
            return {"change_set": result, "execution_authorized": False,
                    "message": "Review every file diff. No workspace files have been modified."}
        except (ToolError, MultiFileChangeError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None

    @router.get("/missions/{mission_id}/multi-file-changes")
    def list_multi_file_changes(mission_id: str, request: Request):
        _require_admin(request)
        from apex.multi_file_changes import MultiFileChangeManager
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        return {"change_sets": MultiFileChangeManager(store, _tools(mission["workspace"])).list(mission_id)}

    @router.post("/missions/{mission_id}/multi-file-changes/{change_set_id}/approve")
    def approve_multi_file_change(mission_id: str, change_set_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.multi_file_changes import MultiFileChangeManager, MultiFileChangeError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            result = MultiFileChangeManager(store, _tools(mission["workspace"])).apply(mission_id, change_set_id)
            return {"change_set": result, "message": "Approved change set applied; verified backups retained."}
        except KeyError:
            raise HTTPException(404, "Change set not found") from None
        except (ToolError, MultiFileChangeError) as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/missions/{mission_id}/multi-file-changes/{change_set_id}/rollback")
    def rollback_multi_file_change(mission_id: str, change_set_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.multi_file_changes import MultiFileChangeManager, MultiFileChangeError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            result = MultiFileChangeManager(store, _tools(mission["workspace"])).rollback(mission_id, change_set_id)
            return {"change_set": result, "message": "All original files restored from verified backups."}
        except KeyError:
            raise HTTPException(404, "Change set not found") from None
        except (ToolError, MultiFileChangeError) as exc:
            raise HTTPException(409, str(exc)) from None

    @router.get("/missions/{mission_id}/changes")
    def list_workspace_changes(mission_id: str, request: Request):
        _require_admin(request)
        from apex.change_proposals import ChangeProposalManager
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        return {"proposals": ChangeProposalManager(store, _tools(mission["workspace"])).list(mission_id)}

    @router.post("/missions/{mission_id}/changes/{proposal_id}/approve")
    def approve_workspace_change(mission_id: str, proposal_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.change_proposals import ChangeProposalManager, ChangeProposalError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            proposal = ChangeProposalManager(store, _tools(mission["workspace"])).apply(mission_id, proposal_id)
            return {"proposal": proposal, "message": "Approved change applied; original file backup retained."}
        except KeyError:
            raise HTTPException(404, "Change proposal not found") from None
        except (ToolError, ChangeProposalError) as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/missions/{mission_id}/changes/{proposal_id}/rollback")
    def rollback_workspace_change(mission_id: str, proposal_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.change_proposals import ChangeProposalManager, ChangeProposalError
        store = _store()
        try:
            mission = store.get(mission_id)
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        try:
            proposal = ChangeProposalManager(store, _tools(mission["workspace"])).rollback(mission_id, proposal_id)
            return {"proposal": proposal, "message": "Original file content restored from its verified backup."}
        except KeyError:
            raise HTTPException(404, "Change proposal not found") from None
        except (ToolError, ChangeProposalError) as exc:
            raise HTTPException(409, str(exc)) from None


    @router.post("/missions/{mission_id}/project-index")
    def build_project_index(mission_id: str, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.project_intelligence import ProjectIndexer
        try:
            mission = _store().get(mission_id)
            index = ProjectIndexer(_workspace(mission["workspace"])).build()
            _store().update_metadata(mission_id, {"project_index": index})
            _store().add_event(mission_id, "project_index_built", {
                "file_count": index["file_count"], "source_contents_persisted": False
            })
            return {"index": index}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        except ToolError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.get("/missions/{mission_id}/project-index")
    def get_project_index(mission_id: str, request: Request):
        _require_admin(request)
        try:
            index = _store().get(mission_id).get("metadata", {}).get("project_index")
            return {"index": index, "indexed": index is not None}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None

    @router.post("/missions/{mission_id}/preview/inspect")
    def inspect_local_preview(mission_id: str, body: PreviewInspectRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.project_intelligence import LocalPreviewInspector
        try:
            _store().get(mission_id)
            result = LocalPreviewInspector().inspect(body.url)
            _store().update_metadata(mission_id, {"latest_local_preview": result})
            _store().add_event(mission_id, "local_preview_inspected", {
                "url": result.get("url"), "status": result.get("status"), "ok": result.get("ok")
            })
            return {"preview": result, "browser_automation": False}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        except ToolError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.get("/agents")
    def list_specialist_agents(request: Request):
        _require_admin(request)
        from apex.agent_coordinator import AgentCoordinator
        return {"agents": AgentCoordinator.available_agents(), "provider": "local_ollama",
                "tools_enabled": False, "execution_authorized": False}

    @router.get("/missions/{mission_id}/agents/reports")
    def list_agent_reports(mission_id: str, request: Request):
        _require_admin(request)
        from apex.agent_coordinator import AgentCoordinator
        try:
            reports = AgentCoordinator(_store()).list_reports(mission_id)
            return {"reports": reports, "execution_authorized": False}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None

    @router.post("/missions/{mission_id}/agents/run")
    async def run_specialist_agent(mission_id: str, body: AgentRunRequest, request: Request):
        _reject_cross_site(request)
        _require_admin(request)
        from apex.agent_coordinator import AgentCoordinator, AgentCoordinationError
        from apex.local_intelligence import IntelligenceError
        try:
            report = await AgentCoordinator(_store()).run(mission_id, body.agent_id, body.model)
            return {"report": report, "tools_enabled": False, "execution_authorized": False}
        except KeyError:
            raise HTTPException(404, "Mission not found") from None
        except (AgentCoordinationError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
        except IntelligenceError as exc:
            raise HTTPException(503, str(exc)) from None

    @router.post("/workspace/command")
    async def run_workspace_command(body: CommandRun, request: Request, workspace: str):
        _reject_cross_site(request)
        _require_admin(request)
        raise HTTPException(
            409,
            "Direct command execution is disabled. Attach the command to a mission, review it, and use the explicit approval endpoint.",
        )

    return router
