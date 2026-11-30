import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from apex.ai_review import AIReviewError, LocalAIReviewer
from apex.local_intelligence import LocalIntelligence
from apex.mission_store import MissionStore


class LocalAIReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.store = MissionStore(self.root / "state.db")
        self.mission = self.store.create("Review task", "Inspect project", str(self.workspace))
        self.store.transition(self.mission["id"], "planning")

    def tearDown(self):
        self.tmp.cleanup()

    def test_parser_bounds_and_normalizes_findings(self):
        parsed = LocalAIReviewer._parse(json.dumps({
            "summary": "Looks okay", "findings": [{
                "severity": "critical", "message": "x" * 1000,
                "recommendation": "review manually"
            }], "verification_gaps": ["No test evidence"]
        }))
        self.assertEqual(parsed["findings"][0]["severity"], "warning")
        self.assertEqual(len(parsed["findings"][0]["message"]), 600)
        self.assertEqual(parsed["verification_gaps"], ["No test evidence"])

    def test_invalid_review_schema_is_rejected(self):
        with self.assertRaises(AIReviewError):
            LocalAIReviewer._parse('{"summary":"missing findings"}')

    async def test_review_uses_local_model_and_persists_advisory_report(self):
        response = {"message": {"content": json.dumps({
            "summary": "One verification gap", "findings": [{
                "severity": "warning", "category": "verification",
                "message": "No test result was recorded", "evidence": "No test step",
                "recommendation": "Run the project test suite after approval"
            }], "verification_gaps": ["Test suite not executed"]
        })}}
        with patch.object(LocalIntelligence, "status", new=AsyncMock(return_value={
            "available": True, "models": [{"name": "qwen2.5-coder:3b"}]
        })), patch("apex.ai_review._base_url", return_value="http://127.0.0.1:11434"), \
             patch("apex.ai_review._request_json", return_value=response):
            report = await LocalAIReviewer(self.store).review(self.mission["id"])
        self.assertEqual(report["model"], "qwen2.5-coder:3b")
        self.assertEqual(report["policy"], "advisory_only_no_file_changes_no_command_execution")
        self.assertIn("latest_ai_review", self.store.get(self.mission["id"])["metadata"])
        events = self.store.get(self.mission["id"])["events"]
        self.assertTrue(any(e["event_type"] == "ai_mission_reviewed" for e in events))

    async def test_unavailable_local_model_fails_without_cloud_fallback(self):
        with patch.object(LocalIntelligence, "status", new=AsyncMock(return_value={
            "available": False, "reason": "Ollama is offline", "models": []
        })):
            with self.assertRaisesRegex(AIReviewError, "Ollama is offline"):
                await LocalAIReviewer(self.store).review(self.mission["id"])
        self.assertNotIn("latest_ai_review", self.store.get(self.mission["id"])["metadata"])


if __name__ == "__main__":
    unittest.main()
