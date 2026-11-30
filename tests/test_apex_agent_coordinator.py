import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from apex.agent_coordinator import AgentCoordinator, AgentCoordinationError
from apex.mission_store import MissionStore


class AgentCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MissionStore(Path(self.tmp.name) / "missions.db")
        self.mission = self.store.create("Improve app", "Review and improve this app", self.tmp.name)
        self.store.transition(self.mission["id"], "planning")
        self.store.update_metadata(self.mission["id"], {"plan": {"summary": "Inspect then improve", "steps": []}})
        self.intelligence = type("FakeIntelligence", (), {})()
        self.intelligence.complete_json = AsyncMock(return_value={
            "model": "qwen2.5-coder:3b", "provider": "ollama", "report": {
                "summary": "The plan needs stronger verification.",
                "findings": [{"severity": "warning", "title": "Missing tests", "evidence": "No test evidence supplied"}],
                "recommendations": ["Add focused regression tests"],
                "risks": ["Changes may cause regressions"], "confidence": "medium"
            }
        })
        self.coordinator = AgentCoordinator(self.store, self.intelligence)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_specialist_runs_real_local_intelligence_interface_and_persists_report(self):
        report = await self.coordinator.run(self.mission["id"], "reviewer")
        self.intelligence.complete_json.assert_awaited_once()
        self.assertEqual(report["agent_id"], "reviewer")
        self.assertEqual(report["provider"], "ollama")
        self.assertFalse(report["tools_enabled"])
        self.assertFalse(report["execution_authorized"])
        self.assertEqual(len(self.coordinator.list_reports(self.mission["id"])), 1)
        events = self.store.get(self.mission["id"])["events"]
        self.assertTrue(any(e["event_type"] == "specialist_agent_reported" for e in events))

    async def test_unknown_agent_is_rejected_without_model_call(self):
        with self.assertRaises(AgentCoordinationError):
            await self.coordinator.run(self.mission["id"], "shell")
        self.intelligence.complete_json.assert_not_awaited()

    async def test_terminal_mission_cannot_run_agents(self):
        # Reach a terminal state through the state machine.
        self.store.transition(self.mission["id"], "failed")
        with self.assertRaises(AgentCoordinationError):
            await self.coordinator.run(self.mission["id"], "reviewer")

    async def test_invalid_report_shape_is_rejected(self):
        self.intelligence.complete_json.return_value = {
            "model": "local", "provider": "ollama", "report": {
                "summary": "Bad shape", "findings": {}, "recommendations": [], "risks": []
            }
        }
        with self.assertRaisesRegex(AgentCoordinationError, "invalid report collections"):
            await self.coordinator.run(self.mission["id"], "tester")

    def test_agent_catalog_is_advisory_and_tool_free(self):
        agents = AgentCoordinator.available_agents()
        self.assertEqual({a["id"] for a in agents}, {"architect", "reviewer", "debugger", "tester"})
        self.assertTrue(all(a["tools_enabled"] is False and a["execution_authorized"] is False for a in agents))


if __name__ == "__main__":
    unittest.main()
