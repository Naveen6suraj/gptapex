"""Per-conversation project workspace & mission routing for Main Chat + APEX."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional


_STOP_WORDS = frozenset({
    "a", "an", "the", "me", "my", "for", "and", "or", "to", "of", "in", "on",
    "can", "could", "would", "will", "you", "please", "okay", "ok", "then",
    "hello", "hi", "hey", "create", "build", "make", "implement", "develop",
    "complete", "finish", "app", "application", "project", "website", "web",
    "simple", "full", "open", "its", "localhost", "launch", "it", "start",
})


def derive_project_slug(message: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", (message or "").lower())
    meaningful = [t for t in tokens if t not in _STOP_WORDS][:4]
    slug = "_".join(meaningful) if meaningful else "apex_project"
    return slug[:48]


def resolve_conversation_project(
    session_id: str,
    message: str,
    explicit_workspace: Optional[str],
    model: Optional[str],
    intent_category: Optional[str],
    *,
    data_dir: Optional[Path] = None,
    store_path: Optional[Path] = None,
) -> dict:
    """Resolve or provision an isolated per-conversation workspace, project_id, and mission_id."""
    from apex.mission_store import MissionStore
    from src.constants import DATA_DIR

    base_data = Path(data_dir or DATA_DIR)
    db_path = Path(store_path) if store_path else (base_data / "apex" / "missions.sqlite3")
    store = MissionStore(db_path)

    conv_ctx = store.get_conversation_context(session_id) or {}
    ws = (explicit_workspace or "").strip() or None
    mission_id = conv_ctx.get("active_mission_id")
    project_id = conv_ctx.get("active_project_id")
    created_new = False

    if not ws:
        saved_ws = (conv_ctx.get("workspace_path") or "").strip()
        if saved_ws and os.path.isdir(saved_ws):
            ws = saved_ws

    if not ws and intent_category in {"engineering", "localhost"}:
        slug = derive_project_slug(message)
        project_id = f"{slug}_{session_id[:8]}"
        project_dir = (base_data / "projects" / project_id).resolve()
        project_dir.mkdir(parents=True, exist_ok=True)
        ws = str(project_dir)
        mission = store.create(
            title=slug.replace("_", " ").title()[:120],
            request=message[:12000],
            workspace=ws,
            conversation_id=session_id,
            project_id=project_id,
        )
        store.transition(mission["id"], "planning", "Main chat engineering request")
        store.transition(mission["id"], "executing", "Autonomous workspace provisioned")
        mission_id = mission["id"]
        created_new = True
    elif ws and not project_id:
        project_id = Path(ws).name

    if session_id and (ws or model or project_id or mission_id):
        store.set_conversation_context(
            session_id,
            active_project_id=project_id,
            workspace_path=ws,
            active_mission_id=mission_id,
            selected_model=model,
        )

    return {
        "workspace": ws,
        "mission_id": mission_id,
        "project_id": project_id,
        "created_new": created_new,
    }
