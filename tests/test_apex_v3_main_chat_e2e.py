"""Master Fixation V3 end-to-end regression & acceptance tests.

Covers:
1. Real user failure phrasing (bus ticket booking, 'Okay, then build...', 'open its localhost', 'Explain how...').
2. Per-conversation dedicated project workspace provisioning (never reusing unrelated portfolio projects).
3. Model registry validation, explicit pull confirmation, and cancellation.
4. End-to-end Bus Ticket Booking app creation, testing, and localhost verification via stream_agent_loop.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apex.local_intelligence import LocalIntelligence
from apex.mission_store import MissionStore
from apex.project_routing import resolve_conversation_project
from routes.apex_routes import setup_apex_routes
from src.action_intents import classify_tool_intent
from src.agent_loop import stream_agent_loop
from src.agent_tools.localhost_tools import stop_all_for_session


class V3IntentAndProjectRoutingTests(unittest.TestCase):
    def test_user_failure_phrasings_classify_correctly(self):
        self.assertTrue(classify_tool_intent("Hello, can you build me a bus ticket booking app application?").needs_tools)
        self.assertTrue(classify_tool_intent("Okay, then build me the application and open the localhost.").needs_tools)
        self.assertTrue(classify_tool_intent("Open its localhost.").needs_tools)
        self.assertTrue(classify_tool_intent("What is my localhost?").needs_tools)
        self.assertFalse(classify_tool_intent("Explain how bus ticket booking works.").needs_tools)

    def test_unrelated_portfolio_never_hijacks_new_conversations(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data_dir = Path(tmp)
            # Simulate an unrelated existing portfolio directory in data/
            (data_dir / "Naveensuraj-portfolio-website-").mkdir()

            ctx_a = resolve_conversation_project(
                "conv_bus_1",
                "Hello, can you build me a bus ticket booking app application?",
                explicit_workspace=None,
                model="qwen2.5-coder:3b",
                intent_category="engineering",
                data_dir=data_dir,
            )
            self.assertTrue(ctx_a["created_new"])
            self.assertIn("bus_ticket_booking", ctx_a["project_id"])
            self.assertNotIn("portfolio", ctx_a["workspace"].lower())
            self.assertTrue(Path(ctx_a["workspace"]).is_dir())

            # Follow-up in Conversation A restores the same bus workspace
            ctx_a2 = resolve_conversation_project(
                "conv_bus_1",
                "Okay, then build me the application and open the localhost.",
                explicit_workspace=None,
                model="qwen2.5-coder:3b",
                intent_category="engineering",
                data_dir=data_dir,
            )
            self.assertFalse(ctx_a2["created_new"])
            self.assertEqual(ctx_a2["workspace"], ctx_a["workspace"])

            # Fresh Conversation B gets its own fake-news workspace
            ctx_b = resolve_conversation_project(
                "conv_fake_2",
                "Build me a fake news detection application",
                explicit_workspace=None,
                model="qwen2.5-coder:3b",
                intent_category="engineering",
                data_dir=data_dir,
            )
            self.assertTrue(ctx_b["created_new"])
            self.assertIn("fake_news_detection", ctx_b["project_id"])
            self.assertNotEqual(ctx_b["workspace"], ctx_a["workspace"])


class V3ModelPullWorkflowTests(unittest.TestCase):
    def test_pull_requires_confirmation_and_rejects_invalid_tags(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_path = Path(tmp) / "missions.sqlite3"
            app = FastAPI()
            app.include_router(setup_apex_routes())
            client = TestClient(app)

            with patch("routes.apex_routes._store", lambda: MissionStore(db_path)), \
                 patch.object(LocalIntelligence, "validate_registry_tag", return_value={"valid": True, "name": "llama3.2:3b", "size_bytes": 2_000_000_000}):
                unconfirmed = client.post("/api/apex/models/pull", json={"model": "llama3.2:3b", "confirmed": False})
                self.assertEqual(unconfirmed.status_code, 409)
                self.assertIn("confirmation required", unconfirmed.json()["detail"].lower())

            with patch("routes.apex_routes._store", lambda: MissionStore(db_path)):
                bad_tag = client.post("/api/apex/models/pull", json={"model": "invalid tag!!", "confirmed": True})
                self.assertEqual(bad_tag.status_code, 400)


class V3BusBookingEndToEndTest(unittest.TestCase):
    def test_bus_booking_builds_in_dedicated_workspace_and_serves_correct_title(self):
        async def _run():
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                data_dir = Path(tmp)
                # Unrelated portfolio site sitting nearby must NOT be launched
                portfolio = data_dir / "Naveensuraj-portfolio-website-"
                portfolio.mkdir()
                (portfolio / "index.html").write_text("<title>Naveen Portfolio</title>", encoding="utf-8")

                ctx = resolve_conversation_project(
                    "conv_bus_e2e",
                    "Build me a complete bus ticket booking web application and open its localhost.",
                    explicit_workspace=None,
                    model="qwen2.5-coder:3b",
                    intent_category="engineering",
                    data_dir=data_dir,
                )
                ws = Path(ctx["workspace"])
                round_counter = {"n": 0}

                app_code = (
                    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
                    "import json, os, sqlite3\n\n"
                    "ROUTES = [{'id': 'R1', 'from': 'Bengaluru', 'to': 'Mysuru', 'seats': 12}]\n\n"
                    "def book_seat(route_id: str, passenger: str) -> dict:\n"
                    "    for r in ROUTES:\n"
                    "        if r['id'] == route_id and r['seats'] > 0:\n"
                    "            r['seats'] -= 1\n"
                    "            return {'ok': True, 'route': route_id, 'passenger': passenger, 'remaining': r['seats']}\n"
                    "    return {'ok': False}\n\n"
                    "class Handler(BaseHTTPRequestHandler):\n"
                    "    def do_GET(self):\n"
                    "        body = b'<html><head><title>Bus Ticket Booking</title></head><body><h1>Bus Ticket Booking</h1></body></html>'\n"
                    "        self.send_response(200)\n"
                    "        self.send_header('Content-Type', 'text/html')\n"
                    "        self.send_header('Content-Length', str(len(body)))\n"
                    "        self.end_headers()\n"
                    "        self.wfile.write(body)\n"
                    "    def log_message(self, *args):\n"
                    "        pass\n\n"
                    "if __name__ == '__main__':\n"
                    "    port = int(os.environ.get('PORT', '8000'))\n"
                    "    HTTPServer(('127.0.0.1', port), Handler).serve_forever()\n"
                )
                test_code = (
                    "from app import book_seat\n\n"
                    "def test_booking_decrements_seats():\n"
                    "    res = book_seat('R1', 'Asha')\n"
                    "    assert res['ok'] is True and res['remaining'] == 11\n"
                )

                async def fake_stream_llm(endpoints, messages, **kwargs):
                    round_counter["n"] += 1
                    r = round_counter["n"]
                    if r == 1:
                        text = (
                            f"```write_file\napp.py\n{app_code}```\n"
                            f"```write_file\ntest_app.py\n{test_code}```\n"
                        )
                    elif r == 2:
                        py = sys.executable.replace("\\", "/")
                        text = f'```bash\n"{py}" -m pytest -q test_app.py\n```\n'
                    elif r == 3:
                        text = '```manage_localhost\n{"action": "start", "cwd": "."}\n```\n'
                    else:
                        text = f"Bus Ticket Booking app is running. {str(messages[-1].get('content', ''))[:300]}"
                    yield f"data: {json.dumps({'delta': text})}\n\n"
                    yield "data: [DONE]\n\n"

                events = []
                with patch("src.agent_loop.stream_llm_with_fallback", side_effect=fake_stream_llm):
                    async for chunk in stream_agent_loop(
                        endpoint_url="http://127.0.0.1:11434/api/chat",
                        model="qwen2.5-coder:3b",
                        messages=[{"role": "user", "content": "Build me a complete bus ticket booking web application and open its localhost."}],
                        session_id="conv_bus_e2e",
                        owner="admin",
                        workspace=str(ws),
                        mission_id=ctx["mission_id"],
                        project_id=ctx["project_id"],
                    ):
                        if chunk.startswith("data: ") and not chunk.startswith("data: [DONE]"):
                            events.append(json.loads(chunk[6:]))

                try:
                    self.assertTrue((ws / "app.py").is_file())
                    self.assertTrue((ws / "test_app.py").is_file())
                    lh_out = next(e for e in events if e.get("type") == "tool_output" and e.get("tool") == "manage_localhost")
                    lh_json = json.loads(lh_out["output"])
                    self.assertTrue(lh_json["ok"])
                    self.assertEqual(lh_json["health"]["title"], "Bus Ticket Booking")
                    self.assertNotIn("portfolio", lh_json["health"]["title"].lower())
                finally:
                    stop_all_for_session("conv_bus_e2e")

        asyncio.run(_run())
