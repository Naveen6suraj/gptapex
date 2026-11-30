import os
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

import routes.apex_routes as apex_routes

class ApexRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.old_data_dir = apex_routes.DATA_DIR
        self.old_auth = os.environ.get("AUTH_ENABLED")
        apex_routes.DATA_DIR = str(self.base / "data")
        os.environ["AUTH_ENABLED"] = "false"
        app = FastAPI()
        app.include_router(apex_routes.setup_apex_routes())
        self.client = TestClient(app)

    def tearDown(self):
        apex_routes.DATA_DIR = self.old_data_dir
        if self.old_auth is None:
            os.environ.pop("AUTH_ENABLED", None)
        else:
            os.environ["AUTH_ENABLED"] = self.old_auth
        self.tmp.cleanup()

    def test_project_index_endpoint_persists_metadata_without_source_contents(self):
        (self.workspace / "main.py").write_text("def hello(): return 1\n", encoding="utf-8")
        (self.workspace / ".env").write_text("TOKEN=do-not-index", encoding="utf-8")
        created = self.client.post("/api/apex/missions", json={
            "title": "Index project", "request": "Understand project structure",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        response = self.client.post(f"/api/apex/missions/{mission_id}/project-index")
        self.assertEqual(response.status_code, 200, response.text)
        index = response.json()["index"]
        self.assertEqual(index["file_count"], 1)
        self.assertFalse(index["source_contents_persisted"])
        fetched = self.client.get(f"/api/apex/missions/{mission_id}/project-index")
        self.assertTrue(fetched.json()["indexed"])
        self.assertNotIn("do-not-index", str(fetched.json()))

    def test_preview_endpoint_rejects_non_loopback_urls(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Preview security", "request": "Inspect local preview",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        response = self.client.post(f"/api/apex/missions/{mission_id}/preview/inspect",
                                    json={"url": "http://example.com:80"})
        self.assertEqual(response.status_code, 400)

    def test_health_and_mission_lifecycle(self):
        self.assertEqual(self.client.get("/api/apex/health").status_code, 200)
        created = self.client.post("/api/apex/missions", json={
            "title": "Test mission", "request": "Build a tiny app",
            "workspace": str(self.workspace),
        })
        self.assertEqual(created.status_code, 201)
        mission_id = created.json()["mission"]["id"]
        changed = self.client.post(f"/api/apex/missions/{mission_id}/transition",
                                   json={"state": "planning"})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json()["mission"]["state"], "planning")

    def test_plan_compilation_creates_inert_workflow_and_is_idempotent(self):
        from apex.local_intelligence import LocalIntelligence
        from unittest.mock import patch
        created = self.client.post("/api/apex/missions", json={
            "title": "Compile plan", "request": "Inspect and improve project",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        async def fake_plan(self, request, workspace, model=None):
            return {"summary": "Safe plan", "steps": [
                {"id": 1, "title": "Inspect", "description": "Inspect project files", "verification": "Review inventory"},
                {"id": 2, "title": "Propose", "description": "Prepare a proposed change", "verification": "Review diff"},
            ], "execution_authorized": False, "provider": "ollama", "model": "mock-local"}
        with patch.object(LocalIntelligence, "create_plan", fake_plan):
            planned = self.client.post(f"/api/apex/missions/{mission_id}/plan", json={})
        self.assertEqual(planned.status_code, 200)
        compiled = self.client.post(f"/api/apex/missions/{mission_id}/compile-plan")
        self.assertEqual(compiled.status_code, 200, compiled.text)
        workflow = compiled.json()["workflow"]
        self.assertEqual(workflow["task_count"], 2)
        self.assertFalse(workflow["execution_authorized"])
        self.assertEqual(workflow["tasks"][1]["depends_on"], ["1"])
        again = self.client.post(f"/api/apex/missions/{mission_id}/compile-plan")
        self.assertTrue(again.json()["workflow"]["reused_existing_workflow"])
        fetched = self.client.get(f"/api/apex/missions/{mission_id}/workflow")
        self.assertEqual(fetched.status_code, 200)
        self.assertFalse(fetched.json()["execution_authorized"])

    def test_workspace_file_api_is_read_only_and_path_confined(self):
        target = self.workspace / "note.txt"
        target.write_text("hello", encoding="utf-8")
        written = self.client.put("/api/apex/workspace/file",
                                  params={"workspace": str(self.workspace)},
                                  json={"path": "note.txt", "content": "overwrite"})
        self.assertEqual(written.status_code, 409)
        self.assertEqual(target.read_text(encoding="utf-8"), "hello")
        read = self.client.get("/api/apex/workspace/file",
                               params={"workspace": str(self.workspace), "path": "note.txt"})
        self.assertEqual(read.json()["content"], "hello")
        escaped = self.client.get("/api/apex/workspace/file",
                                  params={"workspace": str(self.workspace), "path": "../outside"})
        self.assertEqual(escaped.status_code, 400)

    def test_workspace_file_api_blocks_secret_reads(self):
        (self.workspace / ".env").write_text("API_KEY=never-return", encoding="utf-8")
        response = self.client.get("/api/apex/workspace/file",
                                   params={"workspace": str(self.workspace), "path": ".env"})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("never-return", response.text)

    def test_readonly_inspection_endpoint_persists_steps(self):
        (self.workspace / "hello.txt").write_text("APEX_INSPECT_OK", encoding="utf-8")
        created = self.client.post("/api/apex/missions", json={
            "title": "Inspect", "request": "Inspect project files",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        response = self.client.post(f"/api/apex/missions/{mission_id}/inspect", json={
            "actions": [{"id": "readme", "action": "read_file", "path": "hello.txt"}]
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["result"]["completed"], 1)
        self.assertIn("APEX_INSPECT_OK", response.json()["steps"][0]["result"]["output"])
        history = self.client.get(f"/api/apex/missions/{mission_id}/steps")
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json()["steps"][0]["status"], "completed")

    def test_inspection_endpoint_rejects_mutating_action(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Reject mutation", "request": "Do not mutate",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        response = self.client.post(f"/api/apex/missions/{mission_id}/inspect", json={
            "actions": [{"action": "write_file", "path": "pwned.txt"}]
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse((self.workspace / "pwned.txt").exists())

    def test_review_endpoint_persists_evidence_report(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Review", "request": "Inspect project", "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        self.client.post(f"/api/apex/missions/{mission_id}/inspect", json={
            "actions": [{"id": "inventory", "action": "list_files", "path": "."}]
        })
        reviewed = self.client.post(f"/api/apex/missions/{mission_id}/review")
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.assertEqual(reviewed.json()["review"]["overall"], "passed")
        mission = self.client.get(f"/api/apex/missions/{mission_id}").json()["mission"]
        self.assertEqual(mission["metadata"]["latest_review"]["overall"], "passed")

    def test_recovery_endpoint_rejects_unknown_step(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Recovery", "request": "Inspect project", "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        response = self.client.post(f"/api/apex/missions/{mission_id}/recover", json={"step_ids": ["stp_unknown"]})
        self.assertEqual(response.status_code, 400)

    def test_ai_fix_generation_endpoint_returns_proposal_without_writing_file(self):
        from unittest.mock import AsyncMock, patch
        from apex.ai_fix_generator import LocalAIFixGenerator
        (self.workspace / "app.py").write_text("print('before')\n", encoding="utf-8")
        created = self.client.post("/api/apex/missions", json={
            "title": "AI fix", "request": "Correct the output", "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        async def fake_generate(self, mission_id, path, error_evidence, model=None):
            return {"proposal": {"id": "chg_test", "path": path, "diff": "-before\n+after\n",
                                 "status": "pending", "execution_authorized": False},
                    "summary": "Test proposal", "policy": "proposal_only"}
        with patch.object(LocalAIFixGenerator, "generate", fake_generate):
            response = self.client.post(f"/api/apex/missions/{mission_id}/changes/generate", json={
                "path": "app.py", "error_evidence": "AssertionError: expected after",
            })
        self.assertEqual(response.status_code, 201, response.text)
        self.assertFalse(response.json()["proposal"]["execution_authorized"])
        self.assertEqual((self.workspace / "app.py").read_text(encoding="utf-8"), "print('before')\n")

    def test_direct_command_execution_is_disabled(self):
        response = self.client.post(
            "/api/apex/workspace/command",
            params={"workspace": str(self.workspace)},
            json={"argv": ["python", "not-run.py"], "timeout": 10},
        )
        self.assertEqual(response.status_code, 409)

    def test_local_intelligence_status_is_free_only(self):
        response = self.client.get("/api/apex/intelligence/status")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["model_downloads_enabled"])
        self.assertFalse(payload["cloud_fallback_enabled"])

    def test_plan_endpoint_persists_local_plan(self):
        async def fake_plan(self, request, workspace, model=None):
            return {"summary": "Test plan", "steps": [{
                "id": 1, "title": "Inspect", "description": "Inspect source",
                "verification": "Review files", "status": "pending",
                "requires_approval": False,
            }], "execution_authorized": False, "provider": "ollama", "model": "mock-local"}

        created = self.client.post("/api/apex/missions", json={
            "title": "Plan test", "request": "Inspect this project",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        from apex.local_intelligence import LocalIntelligence
        from unittest.mock import patch
        with patch.object(LocalIntelligence, "create_plan", fake_plan):
            response = self.client.post(f"/api/apex/missions/{mission_id}/plan", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mission"]["state"], "planning")
        self.assertEqual(response.json()["mission"]["metadata"]["plan"]["summary"], "Test plan")
        self.assertFalse(response.json()["plan"]["execution_authorized"])

    def test_command_requires_exact_explicit_approval_and_cannot_replay(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Approved execution", "request": "Run a verified local script",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition",
                         json={"state": "planning"})
        (self.workspace / "safe.py").write_text("from pathlib import Path\nPath('approval-marker.txt').write_text('executed')\nprint('APPROVED_RUN_OK')\n", encoding="utf-8")
        prepared = self.client.post(
            f"/api/apex/missions/{mission_id}/commands/prepare",
            json={"argv": ["python", "safe.py"], "timeout": 10},
        )
        self.assertEqual(prepared.status_code, 201)
        approval_id = prepared.json()["approval"]["id"]
        self.assertEqual(prepared.json()["approval"]["status"], "pending")
        self.assertFalse((self.workspace / "approval-marker.txt").exists())
        executed = self.client.post(f"/api/apex/approvals/{approval_id}/approve")
        self.assertEqual(executed.status_code, 200)
        self.assertTrue(executed.json()["approval"]["result"]["ok"])
        self.assertTrue((self.workspace / "approval-marker.txt").exists())
        self.assertIn("APPROVED_RUN_OK", executed.json()["approval"]["result"]["output"]["stdout"])
        listed = self.client.get(f"/api/apex/missions/{mission_id}/approvals")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["approvals"][0]["status"], "completed")
        replay = self.client.post(f"/api/apex/approvals/{approval_id}/approve")
        self.assertEqual(replay.status_code, 409)

    def test_recommended_test_requires_explicit_approval_before_execution(self):
        (self.workspace / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        (self.workspace / "tests").mkdir()
        created = self.client.post("/api/apex/missions", json={
            "title": "Verify project", "request": "Run the project tests",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        planned = self.client.post(f"/api/apex/missions/{mission_id}/verification/recommendations")
        self.assertEqual(planned.status_code, 200, planned.text)
        prepared = self.client.post(f"/api/apex/missions/{mission_id}/verification/prepare", json={
            "recommendation_id": "python-pytest", "timeout": 10,
        })
        self.assertEqual(prepared.status_code, 201, prepared.text)
        approval = prepared.json()["approval"]
        self.assertEqual(approval["argv"], ["pytest", "-q"])
        self.assertEqual(approval["status"], "pending")
        self.assertFalse(prepared.json()["execution_authorized"])
        results = self.client.get(f"/api/apex/missions/{mission_id}/verification/results")
        self.assertEqual(results.status_code, 200)
        self.assertEqual(results.json()["latest"]["status"], "pending")
        self.assertIsNone(results.json()["latest"]["ok"])
        approvals = self.client.get(f"/api/apex/missions/{mission_id}/approvals").json()["approvals"]
        self.assertEqual(approvals[0]["status"], "pending")

    def test_verification_prepare_rejects_unknown_recommendation(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Unknown test", "request": "Do not guess tests",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        response = self.client.post(f"/api/apex/missions/{mission_id}/verification/prepare", json={
            "recommendation_id": "arbitrary-command", "timeout": 10,
        })
        self.assertEqual(response.status_code, 404)

    def test_invalid_command_cannot_be_prepared(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Reject command", "request": "No shell access",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition",
                         json={"state": "planning"})
        response = self.client.post(
            f"/api/apex/missions/{mission_id}/commands/prepare",
            json={"argv": ["powershell", "-Command", "echo nope"]},
        )
        self.assertEqual(response.status_code, 400)

    def test_cross_site_mutation_rejected(self):
        response = self.client.post(
            "/api/apex/missions",
            headers={"sec-fetch-site": "cross-site"},
            json={"title": "Blocked", "request": "Do not create", "workspace": str(self.workspace)},
        )
        self.assertEqual(response.status_code, 403)

    def test_invalid_transition_returns_conflict(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Test mission", "request": "Do nothing",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        response = self.client.post(f"/api/apex/missions/{mission_id}/transition",
                                    json={"state": "completed"})
        self.assertEqual(response.status_code, 409)

if __name__ == "__main__":
    unittest.main()

    def test_interrupted_mission_recovery_and_explicit_resume(self):
        created = self.client.post("/api/apex/missions", json={
            "title": "Restart recovery", "request": "Recover safely",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "planning"})
        self.client.post(f"/api/apex/missions/{mission_id}/transition", json={"state": "executing"})
        recovered = self.client.post("/api/apex/missions/recover-interrupted")
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json()["recovery"]["interrupted_count"], 1)
        resumed = self.client.post(f"/api/apex/missions/{mission_id}/resume")
        self.assertEqual(resumed.status_code, 200)
        self.assertEqual(resumed.json()["mission"]["state"], "queued")
        self.assertIn("No commands or tools were executed", resumed.json()["message"])

    def test_runtime_diagnostics_reports_local_policy(self):
        from unittest.mock import patch
        async def fake_status(self):
            return {"available": False, "reason": "Ollama not running", "model_downloads_enabled": False,
                    "cloud_fallback_enabled": False, "models": []}
        from apex.local_intelligence import LocalIntelligence
        with patch.object(LocalIntelligence, "status", fake_status):
            response = self.client.get("/api/apex/runtime/diagnostics")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["paid_services_required"])
        self.assertFalse(response.json()["ollama"]["available"])

    def test_verification_recommendations_do_not_execute_tests(self):
        (self.workspace / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        created = self.client.post("/api/apex/missions", json={
            "title": "Verification planning", "request": "Find test command",
            "workspace": str(self.workspace),
        })
        mission_id = created.json()["mission"]["id"]
        response = self.client.post(f"/api/apex/missions/{mission_id}/verification/recommendations")
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["verification"]
        self.assertEqual(result["recommendations"][0]["argv"], ["pytest", "-q"])
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(self.client.get(f"/api/apex/missions/{mission_id}/steps").json()["steps"], [])

    def test_dashboard_and_assets_are_served_from_same_origin(self):
        page = self.client.get("/api/apex/dashboard")
        self.assertEqual(page.status_code, 200, page.text)
        self.assertIn("APEX Mission Console", page.text)
        self.assertIn("/api/apex/dashboard.js", page.text)
        script = self.client.get("/api/apex/dashboard.js")
        style = self.client.get("/api/apex/dashboard.css")
        self.assertEqual(script.status_code, 200)
        self.assertIn("create-form", script.text)
        self.assertIn("Approve & execute this exact command", script.text)
        self.assertIn("Approve & apply change", script.text)
        self.assertIn("Rollback to verified backup", script.text)
        self.assertNotIn("innerHTML", script.text)
        self.assertEqual(style.status_code, 200)
        self.assertIn("--panel", style.text)
        self.assertIn("operator-controls", page.text)
