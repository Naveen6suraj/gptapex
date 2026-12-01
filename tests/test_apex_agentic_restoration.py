"""Regression and end-to-end acceptance tests for Odysseus APEX agentic restoration.

Covers:
1. Chat-to-agent intent routing for project creation, debugging, and localhost requests.
2. Agent-loop domain detection & tool-schema availability (preventing low-signal fallback).
3. Workspace-relative path resolution when no explicit workspace is bound.
4. Managed localhost lifecycle (start, port auto-selection, health probe, logs, stop, security).
5. End-to-end fake-news detection project creation, test execution, and localhost launch.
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

from src.action_intents import classify_tool_intent
from src.agent_loop import _classify_agent_request, stream_agent_loop
from src.agent_tools import TOOL_HANDLERS, TOOL_TAGS
from src.agent_tools.localhost_tools import ManageLocalhostTool, stop_all_for_session
from src.tool_execution import _resolve_tool_path, _active_workspace, _AGENT_WORKDIR
from src.tool_parsing import parse_tool_blocks


class AgenticIntentRoutingTests(unittest.TestCase):
    def test_project_creation_and_localhost_promote_chat_to_agent(self):
        for prompt in (
            "Can you create me an application for fake news detection?",
            "Complete the project and open me the localhost.",
            "Open me the localhost.",
            "Build me a FastAPI web app",
        ):
            intent = classify_tool_intent(prompt)
            self.assertTrue(intent.needs_tools, f"Expected needs_tools=True for: {prompt}")
            self.assertIn(intent.category, {"engineering", "localhost", "shell"})

    def test_explanatory_how_to_stays_chat_only(self):
        intent = classify_tool_intent("How do I build a fake news detection app?")
        self.assertFalse(intent.needs_tools)

    def test_agent_request_classifier_seeds_files_domain(self):
        for prompt in (
            "Can you create me an application for fake news detection?",
            "Complete the project and open me the localhost.",
            "Open the localhost.",
        ):
            res = _classify_agent_request([{"role": "user", "content": prompt}], prompt)
            self.assertFalse(res["low_signal"], f"Unexpected low_signal for: {prompt}")
            self.assertIn("files", res["domains"], f"Missing 'files' domain for: {prompt}")


class ToolRegistryAndPathTests(unittest.TestCase):
    def test_manage_localhost_registered_and_parsed(self):
        self.assertIn("manage_localhost", TOOL_HANDLERS)
        self.assertIn("manage_localhost", TOOL_TAGS)
        blocks = parse_tool_blocks('```manage_localhost\n{"action": "list"}\n```')
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].tool_type, "manage_localhost")

    def test_relative_path_without_workspace_resolves_under_agent_workdir(self):
        token = _active_workspace.set(None)
        try:
            resolved = _resolve_tool_path("test_proj_rel/app.py")
            self.assertTrue(
                Path(resolved).resolve().is_relative_to(Path(_AGENT_WORKDIR).resolve()),
                f"Expected {resolved} under {_AGENT_WORKDIR}",
            )
            with self.assertRaises(ValueError):
                _resolve_tool_path("../../outside_escape.py")
        finally:
            _active_workspace.reset(token)


class ManageLocalhostTests(unittest.TestCase):
    def test_start_health_list_and_stop_static_server(self):
        async def _run():
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                root = Path(tmp)
                (root / "index.html").write_text("<html><head><title>Fake News App</title></head><body><h1>Ready</h1></body></html>", encoding="utf-8")
                tok = _active_workspace.set(str(root))
                tool = ManageLocalhostTool()
                db_path = root / "missions.sqlite3"
                ctx = {"session_id": "test_sess_lh", "mission_store_path": str(db_path)}
                try:
                    started = await tool.execute(json.dumps({"action": "start", "cwd": "."}), ctx)
                    self.assertEqual(started["exit_code"], 0, started)
                    self.assertTrue(started["ok"])
                    self.assertEqual(started["health"]["status"], 200)
                    self.assertEqual(started["health"]["title"], "Fake News App")
                    sid = started["server_id"]

                    listed = await tool.execute(json.dumps({"action": "list"}), ctx)
                    self.assertEqual(len(listed["servers"]), 1)
                    self.assertTrue(listed["servers"][0]["alive"])

                    status = await tool.execute(json.dumps({"action": "status", "server_id": sid}), ctx)
                    self.assertEqual(status["exit_code"], 0)
                    self.assertTrue(status["alive"])

                    stopped = await tool.execute(json.dumps({"action": "stop", "server_id": sid}), ctx)
                    self.assertEqual(stopped["exit_code"], 0)
                finally:
                    stop_all_for_session("test_sess_lh", mission_store_path=db_path)
                    _active_workspace.reset(tok)

        asyncio.run(_run())

    def test_rejects_shell_operators_and_crashed_process(self):
        async def _run():
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                root = Path(tmp)
                (root / "crash.py").write_text("import sys; sys.exit(2)\n", encoding="utf-8")
                tok = _active_workspace.set(str(root))
                tool = ManageLocalhostTool()
                ctx = {"session_id": "test_sess_err"}
                try:
                    bad_cmd = await tool.execute(json.dumps({"action": "start", "command": "python -m http.server 9999 && whoami"}), ctx)
                    self.assertEqual(bad_cmd["exit_code"], 1)
                    self.assertIn("not permitted", bad_cmd["error"])

                    crashed = await tool.execute(json.dumps({"action": "start", "command": "python crash.py"}), ctx)
                    self.assertEqual(crashed["exit_code"], 2)
                    self.assertIn("exited with code 2", crashed["error"])
                finally:
                    stop_all_for_session("test_sess_err")
                    _active_workspace.reset(tok)

        asyncio.run(_run())


class FakeNewsEndToEndAcceptanceTest(unittest.TestCase):
    def test_fake_news_project_creation_testing_and_localhost_launch(self):
        """Full regression test for:
        'Create me a fake news detection application, complete the project and open the localhost.'
        Executes real write_file, python/pytest, and manage_localhost tools via stream_agent_loop.
        """
        async def _run():
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                ws = Path(tmp)
                round_counter = {"n": 0}
                server_url_holder = {"url": "", "sid": ""}

                app_code = (
                    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
                    "import json, os, sys\n\n"
                    "SAMPLE_TRAINING_DATA = [\n"
                    "    ('Scientists publish peer reviewed climate dataset in Nature', 'REAL'),\n"
                    "    ('SHOCKING miracle pill cures all diseases overnight doctors hate this', 'FAKE'),\n"
                    "]\n\n"
                    "def classify_claim(text: str) -> dict:\n"
                    "    lower = (text or '').lower()\n"
                    "    fake_cues = ('shocking', 'miracle', 'overnight', 'secret', '100% guaranteed')\n"
                    "    score = sum(1 for cue in fake_cues if cue in lower)\n"
                    "    label = 'FAKE' if score >= 1 else 'REAL'\n"
                    "    return {'label': label, 'cue_hits': score}\n\n"
                    "class Handler(BaseHTTPRequestHandler):\n"
                    "    def do_GET(self):\n"
                    "        body = b'<html><head><title>Fake News Detector</title></head><body><h1>Fake News Detector</h1></body></html>'\n"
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
                    "from app import classify_claim\n\n"
                    "def test_detects_fake_and_real():\n"
                    "    assert classify_claim('SHOCKING miracle cure overnight')['label'] == 'FAKE'\n"
                    "    assert classify_claim('Peer reviewed study published')['label'] == 'REAL'\n"
                )

                async def fake_stream_llm(endpoints, messages, **kwargs):
                    round_counter["n"] += 1
                    r = round_counter["n"]
                    if r == 1:
                        text = (
                            "Creating the fake news detection project files.\n"
                            f"```write_file\nfake_news_app/app.py\n{app_code}```\n"
                            f"```write_file\nfake_news_app/test_app.py\n{test_code}```\n"
                        )
                    elif r == 2:
                        py = sys.executable.replace("\\", "/")
                        text = (
                            "Running pytest on the fake news detector.\n"
                            f"```bash\n\"{py}\" -m pytest -q fake_news_app/test_app.py\n```\n"
                        )
                    elif r == 3:
                        text = (
                            "Starting and verifying the localhost server.\n"
                            "```manage_localhost\n"
                            "{\"action\": \"start\", \"cwd\": \"fake_news_app\"}\n"
                            "```\n"
                        )
                    else:
                        # Extract the verified URL from the tool output fed back in messages
                        last_content = str(messages[-1].get("content", ""))
                        text = f"Fake news detection app created, tested, and running. {last_content[:400]}"
                    yield f"data: {json.dumps({'delta': text})}\n\n"
                    yield "data: [DONE]\n\n"

                events = []
                with patch("src.agent_loop.stream_llm_with_fallback", side_effect=fake_stream_llm):
                    async for chunk in stream_agent_loop(
                        endpoint_url="http://127.0.0.1:11434/api/chat",
                        model="qwen2.5-coder:3b",
                        messages=[{"role": "user", "content": "Create me a fake news detection application, complete the project and open the localhost."}],
                        session_id="test_fake_news_e2e",
                        owner="admin",
                        workspace=str(ws),
                    ):
                        if chunk.startswith("data: ") and not chunk.startswith("data: [DONE]"):
                            events.append(json.loads(chunk[6:]))

                try:
                    # 1. Verify real files created on disk
                    self.assertTrue((ws / "fake_news_app" / "app.py").is_file(), f"events={events}")
                    self.assertTrue((ws / "fake_news_app" / "test_app.py").is_file())

                    # 2. Verify real tool outputs occurred (write_file, bash pytest, manage_localhost)
                    tool_outputs = [e for e in events if e.get("type") == "tool_output"]
                    tools_run = [e.get("tool") for e in tool_outputs]
                    self.assertIn("write_file", tools_run)
                    self.assertIn("bash", tools_run)
                    self.assertIn("manage_localhost", tools_run)

                    lh_out = next(e for e in tool_outputs if e.get("tool") == "manage_localhost")
                    lh_json = json.loads(lh_out["output"])
                    self.assertTrue(lh_json["ok"])
                    server_url_holder["url"] = lh_json["url"]
                    server_url_holder["sid"] = lh_json["server_id"]

                    # 3. Probe the live localhost server directly
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with opener.open(server_url_holder["url"], timeout=3) as resp:
                        self.assertEqual(resp.status, 200)
                        html = resp.read().decode("utf-8")
                        self.assertIn("Fake News Detector", html)
                finally:
                    stop_all_for_session("test_fake_news_e2e")

        asyncio.run(_run())
