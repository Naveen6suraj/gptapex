import os
import unittest
from unittest.mock import patch

from apex.local_intelligence import LocalIntelligence, IntelligenceError, _base_url


class LocalIntelligenceTests(unittest.IsolatedAsyncioTestCase):
    def test_remote_endpoint_is_rejected(self):
        old = os.environ.get("APEX_OLLAMA_URL")
        os.environ["APEX_OLLAMA_URL"] = "http://example.com:11434"
        try:
            with self.assertRaises(IntelligenceError):
                _base_url()
        finally:
            if old is None:
                os.environ.pop("APEX_OLLAMA_URL", None)
            else:
                os.environ["APEX_OLLAMA_URL"] = old

    def test_selects_existing_coder_model_without_download(self):
        chosen = LocalIntelligence._choose_model(
            [{"name": "qwen2.5:0.5b"}, {"name": "qwen2.5-coder:3b"}], None
        )
        self.assertEqual(chosen, "qwen2.5-coder:3b")

    def test_requested_missing_model_is_not_downloaded(self):
        with self.assertRaisesRegex(IntelligenceError, "will not download"):
            LocalIntelligence._choose_model([{"name": "qwen2.5:0.5b"}], "missing:latest")

    def test_parses_and_bounds_plan(self):
        raw = '{"summary":"Build safely","steps":[{"title":"Inspect","description":"Review project","verification":"List files","requires_approval":false}]}'
        plan = LocalIntelligence._parse_plan(raw)
        self.assertEqual(plan["steps"][0]["title"], "Inspect")
        self.assertFalse(plan["execution_authorized"])

    def test_rejects_invalid_plan(self):
        with self.assertRaises(IntelligenceError):
            LocalIntelligence._parse_plan('not json')

    async def test_complete_json_uses_only_an_installed_local_model(self):
        from unittest.mock import AsyncMock
        intelligence = LocalIntelligence(timeout=10)
        intelligence.status = AsyncMock(return_value={"available": True, "models": [{"name": "qwen2.5-coder:3b"}]})
        intelligence._call = AsyncMock(return_value={"message": {"content": '{"summary":"reviewed"}'}})
        with patch("apex.local_intelligence._base_url", return_value="http://127.0.0.1:11434"):
            result = await intelligence.complete_json("You are a reviewer", "Review this evidence")
        self.assertEqual(result["report"]["summary"], "reviewed")
        self.assertEqual(result["model"], "qwen2.5-coder:3b")
        payload = intelligence._call.await_args.args[1]
        self.assertEqual(payload["model"], "qwen2.5-coder:3b")
        self.assertFalse(payload.get("download", False))

    async def test_complete_json_rejects_invalid_model_output(self):
        from unittest.mock import AsyncMock
        intelligence = LocalIntelligence(timeout=10)
        intelligence.status = AsyncMock(return_value={"available": True, "models": [{"name": "qwen2.5:0.5b"}]})
        intelligence._call = AsyncMock(return_value={"message": {"content": "not-json"}})
        with patch("apex.local_intelligence._base_url", return_value="http://127.0.0.1:11434"):
            with self.assertRaisesRegex(IntelligenceError, "invalid agent JSON"):
                await intelligence.complete_json("Reviewer", "Evidence")

if __name__ == "__main__":
    unittest.main()
