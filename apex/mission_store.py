from __future__ import annotations

from contextlib import contextmanager
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATES = {
    "queued", "planning", "executing", "waiting_for_approval",
    "verifying", "interrupted", "completed", "partially_completed", "failed", "cancelled",
}
TERMINAL = {"completed", "partially_completed", "failed", "cancelled"}
TRANSITIONS = {
    "queued": {"planning", "cancelled"},
    "planning": {"executing", "waiting_for_approval", "interrupted", "failed", "cancelled"},
    "executing": {"waiting_for_approval", "verifying", "interrupted", "partially_completed", "failed", "cancelled"},
    "waiting_for_approval": {"executing", "cancelled", "failed"},
    "verifying": {"executing", "interrupted", "completed", "partially_completed", "failed", "cancelled"},
    "interrupted": {"queued", "failed", "cancelled"},
    "completed": set(),
    "partially_completed": set(),
    "failed": {"queued"},
    "cancelled": set(),
}

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

class MissionStore:
    """Durable SQLite mission/event store with validated state transitions."""

    def __init__(self, database: str | Path):
        self.database = str(database)
        Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def _initialize(self):
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS missions (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, request TEXT NOT NULL,
                workspace TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS mission_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, mission_id TEXT NOT NULL,
                event_type TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
                FOREIGN KEY(mission_id) REFERENCES missions(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_mission_events_mission
                ON mission_events(mission_id, id);
            CREATE TABLE IF NOT EXISTS mission_approvals (
                id TEXT PRIMARY KEY, mission_id TEXT NOT NULL, argv TEXT NOT NULL,
                timeout INTEGER NOT NULL, command_hash TEXT NOT NULL,
                status TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                consumed_at TEXT, result TEXT,
                FOREIGN KEY(mission_id) REFERENCES missions(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_mission_approvals_mission
                ON mission_approvals(mission_id, created_at);
            CREATE TABLE IF NOT EXISTS mission_steps (
                id TEXT PRIMARY KEY, mission_id TEXT NOT NULL, step_key TEXT NOT NULL,
                action TEXT NOT NULL, parameters TEXT NOT NULL, status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, result TEXT, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, UNIQUE(mission_id, step_key),
                FOREIGN KEY(mission_id) REFERENCES missions(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_mission_steps_mission
                ON mission_steps(mission_id, created_at);
            """)

    def create(self, title: str, request: str, workspace: str, metadata: dict | None = None) -> dict:
        if not title.strip() or not request.strip() or not workspace.strip():
            raise ValueError("title, request and workspace are required")
        mid, now = "mis_" + uuid.uuid4().hex[:12], _now()
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO missions(id,title,request,workspace,state,created_at,updated_at,metadata) VALUES(?,?,?,?,?,?,?,?)",
                (mid, title.strip(), request.strip(), str(Path(workspace).resolve()), "queued", now, now,
                 json.dumps(metadata or {}, ensure_ascii=False)),
            )
            self._event(db, mid, "mission_created", {"state": "queued"})
        return self.get(mid)

    def _event(self, db, mission_id: str, event_type: str, payload: dict):
        db.execute(
            "INSERT INTO mission_events(mission_id,event_type,payload,created_at) VALUES(?,?,?,?)",
            (mission_id, event_type, json.dumps(payload, ensure_ascii=False, default=str), _now()),
        )

    def transition(self, mission_id: str, state: str, reason: str = "") -> dict:
        if state not in STATES:
            raise ValueError(f"unknown mission state: {state}")
        with self._lock, self._connect() as db:
            row = db.execute("SELECT state FROM missions WHERE id=?", (mission_id,)).fetchone()
            if row is None:
                raise KeyError(mission_id)
            old = row["state"]
            if state not in TRANSITIONS[old]:
                raise ValueError(f"invalid mission transition: {old} -> {state}")
            now = _now()
            db.execute("UPDATE missions SET state=?,updated_at=? WHERE id=?", (state, now, mission_id))
            self._event(db, mission_id, "state_changed", {"from": old, "to": state, "reason": reason})
        return self.get(mission_id)

    def add_event(self, mission_id: str, event_type: str, payload: dict) -> dict:
        if not event_type.strip():
            raise ValueError("event_type is required")
        with self._lock, self._connect() as db:
            if not db.execute("SELECT 1 FROM missions WHERE id=?", (mission_id,)).fetchone():
                raise KeyError(mission_id)
            self._event(db, mission_id, event_type, payload)
        return self.get(mission_id)

    def get(self, mission_id: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT * FROM missions WHERE id=?", (mission_id,)).fetchone()
            if row is None:
                raise KeyError(mission_id)
            result = dict(row)
            result["metadata"] = json.loads(result["metadata"])
            result["events"] = [
                {**dict(e), "payload": json.loads(e["payload"])}
                for e in db.execute(
                    "SELECT id,event_type,payload,created_at FROM mission_events WHERE mission_id=? ORDER BY id",
                    (mission_id,),
                )
            ]
            return result

    def update_metadata(self, mission_id: str, updates: dict) -> dict:
        if not isinstance(updates, dict):
            raise ValueError("metadata updates must be an object")
        with self._lock, self._connect() as db:
            row = db.execute("SELECT metadata FROM missions WHERE id=?", (mission_id,)).fetchone()
            if row is None:
                raise KeyError(mission_id)
            metadata = json.loads(row["metadata"])
            metadata.update(updates)
            db.execute(
                "UPDATE missions SET metadata=?,updated_at=? WHERE id=?",
                (json.dumps(metadata, ensure_ascii=False, default=str), _now(), mission_id),
            )
            self._event(db, mission_id, "metadata_updated", {"keys": sorted(updates.keys())})
        return self.get(mission_id)


    def update_metadata_with_event(self, mission_id: str, updates: dict,
                                   event_type: str, payload: dict) -> None:
        """Persist a metadata patch and its domain event in one SQLite transaction."""
        if not isinstance(updates, dict):
            raise ValueError("metadata updates must be an object")
        if not isinstance(event_type, str) or not event_type.strip():
            raise ValueError("event_type is required")
        if not isinstance(payload, dict):
            raise ValueError("event payload must be an object")
        with self._lock, self._connect() as db:
            row = db.execute("SELECT metadata FROM missions WHERE id=?", (mission_id,)).fetchone()
            if row is None:
                raise KeyError(mission_id)
            metadata = json.loads(row["metadata"])
            metadata.update(updates)
            db.execute(
                "UPDATE missions SET metadata=?,updated_at=? WHERE id=?",
                (json.dumps(metadata, ensure_ascii=False, default=str), _now(), mission_id),
            )
            self._event(db, mission_id, "metadata_updated", {"keys": sorted(updates.keys())})
            self._event(db, mission_id, event_type, payload)

    def create_workflow(self, mission_id: str, plan_hash: str, tasks: list[dict]) -> tuple[list[dict], bool]:
        """Atomically persist a compiled workflow and its fingerprint.

        Returns (steps, reused). A concurrent compile of the same plan is
        idempotent; a different plan or orphaned planned_task history is refused.
        """
        now = _now()
        with self._lock, self._connect() as db:
            row = db.execute("SELECT state,metadata FROM missions WHERE id=?", (mission_id,)).fetchone()
            if row is None:
                raise KeyError(mission_id)
            if row["state"] not in {"planning", "waiting_for_approval"}:
                raise ValueError("Mission must have a saved plan before workflow compilation")
            metadata = json.loads(row["metadata"])
            previous_hash = metadata.get("compiled_plan_hash")
            existing_rows = db.execute(
                "SELECT id FROM mission_steps WHERE mission_id=? AND action='planned_task' ORDER BY created_at,id",
                (mission_id,),
            ).fetchall()
            if previous_hash:
                if previous_hash != plan_hash:
                    raise ValueError("A different plan is already compiled; create a new mission to avoid mixing task histories")
                steps = [self.get_step(item["id"]) for item in existing_rows]
                return steps, True
            if existing_rows:
                raise ValueError("Untracked planned tasks already exist; refusing to duplicate workflow records")

            created_ids = []
            for task in tasks:
                step_id = "stp_" + uuid.uuid4().hex[:12]
                step_key = "plan-" + task["id"]
                db.execute(
                    "INSERT INTO mission_steps(id,mission_id,step_key,action,parameters,status,attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (step_id, mission_id, step_key, "planned_task",
                     json.dumps(task, ensure_ascii=False), "queued", 0, now, now),
                )
                created_ids.append(step_id)
                self._event(db, mission_id, "step_queued", {
                    "step_id": step_id, "step_key": step_key, "action": "planned_task",
                })

            metadata["compiled_plan_hash"] = plan_hash
            metadata["workflow"] = {
                "version": 1,
                "task_count": len(created_ids),
                "execution_authorized": False,
                "status": "compiled_not_executed",
                "plan_hash": plan_hash,
            }
            db.execute(
                "UPDATE missions SET metadata=?,updated_at=? WHERE id=?",
                (json.dumps(metadata, ensure_ascii=False, default=str), now, mission_id),
            )
            self._event(db, mission_id, "workflow_compiled", {
                "task_count": len(created_ids), "plan_hash": plan_hash,
                "execution_authorized": False,
            })
        return [self.get_step(step_id) for step_id in created_ids], False

    def create_step(self, mission_id: str, step_key: str, action: str, parameters: dict) -> dict:
        now = _now()
        step_id = "stp_" + uuid.uuid4().hex[:12]
        with self._lock, self._connect() as db:
            if not db.execute("SELECT 1 FROM missions WHERE id=?", (mission_id,)).fetchone():
                raise KeyError(mission_id)
            try:
                db.execute(
                    "INSERT INTO mission_steps(id,mission_id,step_key,action,parameters,status,attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (step_id, mission_id, step_key, action, json.dumps(parameters), "queued", 0, now, now),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"Duplicate step key: {step_key}") from None
            self._event(db, mission_id, "step_queued", {"step_id": step_id, "step_key": step_key, "action": action})
        return self.get_step(step_id)

    def get_step(self, step_id: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT * FROM mission_steps WHERE id=?", (step_id,)).fetchone()
            if row is None:
                raise KeyError(step_id)
            item = dict(row)
            item["parameters"] = json.loads(item["parameters"])
            item["result"] = json.loads(item["result"]) if item["result"] else None
            return item

    def list_steps(self, mission_id: str) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT id FROM mission_steps WHERE mission_id=? ORDER BY created_at,id", (mission_id,)).fetchall()
        return [self.get_step(row["id"]) for row in rows]

    def finish_step(self, step_id: str, status: str, result: dict, attempts: int = 1) -> dict:
        if status not in {"completed", "failed", "blocked"}:
            raise ValueError("Invalid step status")
        now = _now()
        with self._lock, self._connect() as db:
            row = db.execute("SELECT mission_id,status FROM mission_steps WHERE id=?", (step_id,)).fetchone()
            if row is None:
                raise KeyError(step_id)
            if row["status"] != "queued":
                raise ValueError("Step is already claimed or finished")
            db.execute("UPDATE mission_steps SET status=?,attempts=?,result=?,updated_at=? WHERE id=?",
                       (status, attempts, json.dumps(result, ensure_ascii=False, default=str), now, step_id))
            self._event(db, row["mission_id"], "step_finished", {"step_id": step_id, "status": status, "attempts": attempts})
        return self.get_step(step_id)

    def claim_workflow_task(self, step_id: str, mission_id: str) -> dict:
        """Atomically claim one compiled workflow task for a single execution."""
        now = _now()
        with self._lock, self._connect() as db:
            row = db.execute(
                "SELECT mission_id,action,status FROM mission_steps WHERE id=?", (step_id,)
            ).fetchone()
            if row is None or row["mission_id"] != mission_id or row["action"] != "planned_task":
                raise ValueError("Compiled workflow task not found")
            changed = db.execute(
                "UPDATE mission_steps SET status='executing',attempts=attempts+1,updated_at=? "
                "WHERE id=? AND mission_id=? AND action='planned_task' AND status='queued'",
                (now, step_id, mission_id),
            ).rowcount
            if changed != 1:
                raise ValueError("Workflow task is already claimed or finished")
            self._event(db, mission_id, "workflow_task_claimed", {"step_id": step_id})
        return self.get_step(step_id)

    def finish_claimed_workflow_task(self, step_id: str, status: str, result: dict) -> dict:
        if status not in {"completed", "failed"}:
            raise ValueError("Invalid workflow task result status")
        now = _now()
        with self._lock, self._connect() as db:
            row = db.execute(
                "SELECT mission_id,status,attempts FROM mission_steps WHERE id=? AND action='planned_task'",
                (step_id,),
            ).fetchone()
            if row is None or row["status"] != "executing":
                raise ValueError("Workflow task is not currently executing")
            db.execute(
                "UPDATE mission_steps SET status=?,result=?,updated_at=? WHERE id=? AND status='executing'",
                (status, json.dumps(result, ensure_ascii=False, default=str), now, step_id),
            )
            self._event(db, row["mission_id"], "workflow_task_finished", {
                "step_id": step_id, "status": status, "attempts": row["attempts"],
            })
        return self.get_step(step_id)

    def create_approval(self, mission_id: str, argv: list[str], timeout: int,
                        command_hash: str, expires_at: str) -> dict:
        approval_id, now = "apr_" + uuid.uuid4().hex[:12], _now()
        with self._lock, self._connect() as db:
            mission = db.execute("SELECT state FROM missions WHERE id=?", (mission_id,)).fetchone()
            if mission is None:
                raise KeyError(mission_id)
            if mission["state"] not in {"planning", "executing", "waiting_for_approval"}:
                raise ValueError("Mission must be planning or executing before requesting command approval")
            db.execute(
                "INSERT INTO mission_approvals(id,mission_id,argv,timeout,command_hash,status,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?)",
                (approval_id, mission_id, json.dumps(argv), timeout, command_hash, "pending", now, expires_at),
            )
            self._event(db, mission_id, "command_approval_requested", {
                "approval_id": approval_id, "argv": argv, "timeout": timeout,
                "command_hash": command_hash, "expires_at": expires_at,
            })
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT * FROM mission_approvals WHERE id=?", (approval_id,)).fetchone()
            if row is None:
                raise KeyError(approval_id)
            result = dict(row)
            result["argv"] = json.loads(result["argv"])
            result["result"] = json.loads(result["result"]) if result["result"] else None
            return result

    def list_approvals(self, mission_id: str) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM mission_approvals WHERE mission_id=? ORDER BY created_at DESC",
                (mission_id,),
            ).fetchall()
            results = []
            for row in rows:
                item = dict(row)
                item["argv"] = json.loads(item["argv"])
                item["result"] = json.loads(item["result"]) if item["result"] else None
                results.append(item)
            return results

    def claim_approval(self, approval_id: str) -> dict:
        now = _now()
        with self._lock, self._connect() as db:
            row = db.execute("SELECT * FROM mission_approvals WHERE id=?", (approval_id,)).fetchone()
            if row is None:
                raise KeyError(approval_id)
            if row["status"] != "pending":
                raise ValueError("Approval is no longer pending and cannot be reused")
            if row["expires_at"] <= now:
                db.execute("UPDATE mission_approvals SET status='expired' WHERE id=?", (approval_id,))
                db.commit()
                raise ValueError("Approval has expired; prepare a new command for review")
            changed = db.execute(
                "UPDATE mission_approvals SET status='executing',consumed_at=? WHERE id=? AND status='pending'",
                (now, approval_id),
            ).rowcount
            if changed != 1:
                raise ValueError("Approval has already been claimed")
            self._event(db, row["mission_id"], "approved_command_claimed", {"approval_id": approval_id})
        return self.get_approval(approval_id)

    def finish_approval(self, approval_id: str, result: dict) -> dict:
        with self._lock, self._connect() as db:
            row = db.execute("SELECT mission_id,status FROM mission_approvals WHERE id=?", (approval_id,)).fetchone()
            if row is None:
                raise KeyError(approval_id)
            if row["status"] != "executing":
                raise ValueError("Approval is not in the executing state")
            status = "completed" if result.get("ok") else "failed"
            db.execute(
                "UPDATE mission_approvals SET status=?,result=? WHERE id=? AND status='executing'",
                (status, json.dumps(result, ensure_ascii=False, default=str), approval_id),
            )
            self._event(db, row["mission_id"], "approved_command_finished", {
                "approval_id": approval_id, "status": status, "result": result,
            })
        return self.get_approval(approval_id)

    def recover_interrupted(self) -> dict:
        """Mark non-terminal work that cannot survive a process restart as interrupted.

        Approval-waiting missions are deliberately left untouched because their
        pending approval is a user decision, not an in-flight operation.
        """
        active = ("planning", "executing", "verifying")
        placeholders = ",".join("?" for _ in active)
        now = _now()
        recovered = []
        with self._lock, self._connect() as db:
            rows = db.execute(
                f"SELECT id,state FROM missions WHERE state IN ({placeholders}) ORDER BY created_at",
                active,
            ).fetchall()
            for row in rows:
                db.execute(
                    "UPDATE missions SET state='interrupted',updated_at=? WHERE id=? AND state=?",
                    (now, row["id"], row["state"]),
                )
                self._event(db, row["id"], "mission_interrupted_on_restart", {
                    "previous_state": row["state"],
                    "resume_requires_explicit_action": True,
                })
                recovered.append(row["id"])
        return {"interrupted_count": len(recovered), "mission_ids": recovered}

    def resume_interrupted(self, mission_id: str) -> dict:
        """Return an interrupted mission to queued; execution is not started here."""
        mission = self.get(mission_id)
        if mission["state"] != "interrupted":
            raise ValueError("Only interrupted missions can be resumed")
        resumed = self.transition(
            mission_id, "queued", "Explicitly resumed by an administrator; no work auto-executed"
        )
        self.add_event(mission_id, "mission_resumed_to_queue", {
            "execution_started": False,
            "requires_new_explicit_action": True,
        })
        return resumed

    def list(self, limit: int = 100) -> list[dict]:
        limit = max(1, min(int(limit), 500))
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,title,request,workspace,state,created_at,updated_at FROM missions ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
