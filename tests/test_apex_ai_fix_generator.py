import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from apex.ai_fix_generator import AIFixError, LocalAIFixGenerator
from apex.local_intelligence import LocalIntelligence
from apex.mission_store import MissionStore
from apex.workspace_tools import WorkspaceTools


class AIFixGeneratorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.file = self.workspace / "app.py"
        self.file.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        self.store = MissionStore(self.root / "missions.db")
        self.mission = self.store.create("Fix bug", "Correct addition behavior", str(self.workspace))
        self.store.transition(self.mission["id"], "planning")
        self.generator = LocalAIFixGenerator(self.store, WorkspaceTools(self.workspace))

    def tearDown(self):
        self.tmp.cleanup()

    async def test_generates_proposal_without_modifying_workspace(self):
        replacement = "def add(a, b):\n    return a + b\n"
        response = {"message": {"content": json.dumps({
            "summary": "Correct the arithmetic operator", "content": replacement,
            "assumptions": ["The function is intended to add values"],
            "verification": ["Run the relevant unit tests"]
        })}}
        with patch.object(LocalIntelligence, "status", new=AsyncMock(return_value={
            "available": True, "models": [{"name": "qwen2.5-coder:3b"}]
        })), patch("apex.ai_fix_generator._base_url", return_value="http://127.0.0.1:11434"), \
             patch("apex.ai_fix_generator._request_json", return_value=response):
            result = await self.generator.generate(
                self.mission["id"], "app.py", "AssertionError: expected 5, got -1"
            )
        self.assertEqual(self.file.read_text(encoding="utf-8"), "def add(a, b):\n    return a - b\n")
        self.assertIn("-    return a - b", result["proposal"]["diff"])
        self.assertFalse(result["proposal"]["execution_authorized"])
        self.assertEqual(result["policy"], "proposal_only_requires_human_approval_no_file_written")
        self.assertEqual(self.store.get(self.mission["id"])["events"][-1]["event_type"], "ai_fix_proposal_generated")

    async def test_model_unavailable_does_not_create_proposal(self):
        with patch.object(LocalIntelligence, "status", new=AsyncMock(return_value={
            "available": False, "models": [], "reason": "Ollama is offline"
        })):
            with self.assertRaisesRegex(AIFixError, "Ollama is offline"):
                await self.generator.generate(self.mission["id"], "app.py", "test failed")
        self.assertEqual(self.store.get(self.mission["id"])["metadata"].get("change_proposals", []), [])

    async def test_secret_target_is_rejected(self):
        secret = self.workspace / ".env"
        secret.write_text("TOKEN=x", encoding="utf-8")
        with self.assertRaisesRegex(AIFixError, "secret"):
            await self.generator.generate(self.mission["id"], ".env", "error")

    async def test_invalid_model_output_is_rejected_without_file_change(self):
        response = {"message": {"content": '{"summary":"missing content"}'}}
        with patch.object(LocalIntelligence, "status", new=AsyncMock(return_value={
            "available": True, "models": [{"name": "qwen2.5-coder:3b"}]
        })), patch("apex.ai_fix_generator._base_url", return_value="http://127.0.0.1:11434"), \
             patch("apex.ai_fix_generator._request_json", return_value=response):
            with self.assertRaisesRegex(AIFixError, "complete replacement"):
                await self.generator.generate(self.mission["id"], "app.py", "test failed")
        self.assertIn("a - b", self.file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
