"""Regression & acceptance tests for Master Fixation V2:
- Local model discovery, inventory separation, and scoped selection.
- Strict conversation isolation (missions, contexts, scoped memories).
- Persistent localhost server registry & multi-conversation ownership.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from apex.local_intelligence import IntelligenceError, LocalIntelligence
from apex.mission_store import MissionStore
from src.agent_tools.localhost_tools import ManageLocalhostTool, stop_all_for_session
from src.tool_execution import _active_workspace


class LocalModelInventoryTests(unittest.TestCase):
    def test_inventory_separates_installed_recommended_not_installed_and_selected(self):
        async def _fake_call(self, url, payload=None, timeout=8.0):
            if url.endswith("/api/tags"):
                return {
                    "models": [
                        {"name": "qwen2.5-coder:3b", "size": 1929912626, "details": {"parameter_size": "3.1B", "quantization_level": "Q4_K_M", "family": "qwen2"}},
                        {"name": "qwen2.5:0.5b", "size": 397821319, "details": {"parameter_size": "0.5B", "quantization_level": "Q4_K_M", "family": "qwen2"}},
                    ]
                }
            if url.endswith("/api/show"):
                return {"capabilities": ["completion"], "model_info": {"qwen2.context_length": 32768}}
            raise AssertionError(f"Unexpected URL: {url}")

        with patch.object(LocalIntelligence, "_call", _fake_call):
            inv = asyncio.run(LocalIntelligence().inventory(selected_model="qwen2.5-coder:3b"))

        self.assertTrue(inv["ollama_online"])
        self.assertFalse(inv["model_downloads_enabled"])
        self.assertEqual(inv["currently_selected"]["name"], "qwen2.5-coder:3b")
        self.assertTrue(inv["currently_selected"]["installed"])

        installed_names = {m["name"] for m in inv["installed_ready"]}
        self.assertEqual(installed_names, {"qwen2.5-coder:3b", "qwen2.5:0.5b"})
        for m in inv["installed_ready"]:
            self.assertEqual(m["status"], "installed_ready")
            self.assertIs(m["tools_verified"], False)
            self.assertEqual(m["context_length"], 32768)

        not_inst_names = {m["name"] for m in inv["not_installed"]}
        self.assertIn("qwen2.5-coder:7b", not_inst_names)
        for m in inv["not_installed"]:
            self.assertFalse(m["installed"])
            self.assertEqual(m["status"], "not_installed")

    def test_inventory_handles_ollama_offline(self):
        async def _offline(self, url, payload=None, timeout=8.0):
            raise IntelligenceError("Local Ollama is unavailable: connection refused")

        with patch.object(LocalIntelligence, "_call", _offline):
            inv = asyncio.run(LocalIntelligence().inventory(selected_model="qwen2.5-coder:3b"))

        self.assertFalse(inv["ollama_online"])
        self.assertEqual(inv["installed_ready"], [])
        self.assertEqual(inv["currently_selected"]["status"], "ollama_offline")


class ModelSelectionRouteTests(unittest.TestCase):
    def test_select_rejects_uninstalled_and_persists_conversation_scope(self):
        from fastapi import FastAPI
        from routes.apex_routes import setup_apex_routes

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_path = Path(tmp) / "missions.sqlite3"
            app = FastAPI()
            app.include_router(setup_apex_routes())
            client = TestClient(app)

            async def _fake_call(self, url, payload=None, timeout=8.0):
                if url.endswith("/api/tags"):
                    return {"models": [{"name": "qwen2.5-coder:3b", "size": 1929912626, "details": {}}]}
                return {}

            with patch("routes.apex_routes._store", lambda: MissionStore(db_path)), \
                 patch.object(LocalIntelligence, "_call", _fake_call):
                bad = client.post("/api/apex/models/select", json={"model": "nonexistent:99b", "scope": "global"})
                self.assertEqual(bad.status_code, 400)

                ok = client.post("/api/apex/models/select", json={
                    "model": "qwen2.5-coder:3b", "scope": "conversation", "conversation_id": "conv_alpha",
                })
                self.assertEqual(ok.status_code, 200)
                self.assertEqual(ok.json()["selected_model"], "qwen2.5-coder:3b")

                inv_a = client.get("/api/apex/models/inventory?conversation_id=conv_alpha")
                self.assertEqual(inv_a.status_code, 200)
                self.assertEqual(inv_a.json()["currently_selected"]["name"], "qwen2.5-coder:3b")


class ConversationAndMemoryIsolationTests(unittest.TestCase):
    def test_missions_contexts_and_memories_isolated_across_conversations(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_path = Path(tmp) / "missions.sqlite3"
            store = MissionStore(db_path)

            ws_a = Path(tmp) / "proj_a"
            ws_b = Path(tmp) / "proj_b"
            ws_a.mkdir()
            ws_b.mkdir()

            m_a = store.create("Fake News", "Build fake news app", str(ws_a), conversation_id="conv_a", project_id="fake_news")
            m_b = store.create("Student Mgmt", "Build student app", str(ws_b), conversation_id="conv_b", project_id="student_mgmt")

            self.assertEqual([m["id"] for m in store.list(conversation_id="conv_a")], [m_a["id"]])
            self.assertEqual([m["id"] for m in store.list(conversation_id="conv_b")], [m_b["id"]])
            self.assertEqual(store.list(conversation_id="conv_c"), [])

            store.set_conversation_context("conv_a", active_project_id="fake_news", workspace_path=str(ws_a), selected_model="qwen2.5-coder:3b")
            store.set_conversation_context("conv_b", active_project_id="student_mgmt", workspace_path=str(ws_b), selected_model="qwen2.5:0.5b")

            self.assertEqual(store.get_conversation_context("conv_a")["selected_model"], "qwen2.5-coder:3b")
            self.assertEqual(store.get_conversation_context("conv_b")["selected_model"], "qwen2.5:0.5b")
            self.assertIsNone(store.get_conversation_context("conv_c"))

            store.add_scoped_memory("conv_a", "conversation", "User prefers scikit-learn", project_id="fake_news")
            store.add_scoped_memory("conv_b", "project", "Student DB uses SQLite", project_id="student_mgmt")

            mems_a = store.list_scoped_memories("conv_a", project_id="fake_news")
            self.assertEqual(len(mems_a), 1)
            self.assertIn("scikit-learn", mems_a[0]["content"])
            self.assertEqual(store.list_scoped_memories("conv_c"), [])


class MultiConversationLocalhostAcceptanceTest(unittest.TestCase):
    def test_two_projects_isolated_localhost_urls_and_fresh_third_conversation(self):
        async def _run():
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                root = Path(tmp)
                db_path = root / "missions.sqlite3"
                proj_a = root / "fake_news_app"
                proj_b = root / "student_mgmt_app"
                proj_a.mkdir()
                proj_b.mkdir()
                (proj_a / "index.html").write_text("<html><head><title>Fake News Detection</title></head><body>Fake News App</body></html>", encoding="utf-8")
                (proj_b / "index.html").write_text("<html><head><title>Student Management</title></head><body>Student App</body></html>", encoding="utf-8")

                tool = ManageLocalhostTool()
                tok = _active_workspace.set(str(root))
                try:
                    # Conversation A: launch Fake News Detection
                    res_a = await tool.execute(
                        json.dumps({"action": "start", "cwd": "fake_news_app", "project_id": "fake_news"}),
                        {"conversation_id": "conv_a", "mission_store_path": str(db_path), "project_id": "fake_news"},
                    )
                    self.assertEqual(res_a["exit_code"], 0, res_a)

                    # Conversation B: launch Student Management
                    res_b = await tool.execute(
                        json.dumps({"action": "start", "cwd": "student_mgmt_app", "project_id": "student_mgmt"}),
                        {"conversation_id": "conv_b", "mission_store_path": str(db_path), "project_id": "student_mgmt"},
                    )
                    self.assertEqual(res_b["exit_code"], 0, res_b)
                    self.assertNotEqual(res_a["url"], res_b["url"])
                    self.assertNotEqual(res_a["pid"], res_b["pid"])

                    # Ask Conversation B: "What is my localhost?"
                    status_b = await tool.execute(
                        json.dumps({"action": "status"}),
                        {"conversation_id": "conv_b", "mission_store_path": str(db_path)},
                    )
                    self.assertEqual(status_b["exit_code"], 0)
                    self.assertEqual(status_b["url"], res_b["url"])
                    self.assertEqual(status_b["health"]["title"], "Student Management")

                    # Ask Conversation A: "What is my localhost?"
                    status_a = await tool.execute(
                        json.dumps({"action": "status"}),
                        {"conversation_id": "conv_a", "mission_store_path": str(db_path)},
                    )
                    self.assertEqual(status_a["exit_code"], 0)
                    self.assertEqual(status_a["url"], res_a["url"])
                    self.assertEqual(status_a["health"]["title"], "Fake News Detection")

                    # Cross-conversation stop from B against A's server_id must fail
                    cross_stop = await tool.execute(
                        json.dumps({"action": "stop", "server_id": res_a["server_id"]}),
                        {"conversation_id": "conv_b", "mission_store_path": str(db_path)},
                    )
                    self.assertEqual(cross_stop["exit_code"], 1)

                    # Conversation C (fresh Calculator conversation): must have NO servers
                    list_c = await tool.execute(
                        json.dumps({"action": "list"}),
                        {"conversation_id": "conv_c", "mission_store_path": str(db_path)},
                    )
                    self.assertEqual(list_c["servers"], [])
                    status_c = await tool.execute(
                        json.dumps({"action": "status"}),
                        {"conversation_id": "conv_c", "mission_store_path": str(db_path)},
                    )
                    self.assertEqual(status_c["exit_code"], 1)
                finally:
                    stop_all_for_session("conv_a", mission_store_path=db_path)
                    stop_all_for_session("conv_b", mission_store_path=db_path)
                    _active_workspace.reset(tok)

        asyncio.run(_run())
