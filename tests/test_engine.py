import unittest

from app.models import LLMRequest, Message, ProviderSpec
from app.orchestrator.engine import Orchestrator
from app.providers import MockProvider

from helpers import FakeRegistry, make_registry


def req(prompt="Explain the plan."):
    return LLMRequest(messages=[Message("user", prompt)])


def run(registry, prompt, strategy):
    return list(Orchestrator(registry).run(req(prompt), strategy))


def two_provider_registry(fail_rate_first):
    bad = ProviderSpec(name="Flaky", options={"fail_rate": fail_rate_first, "delay": 0})
    good = ProviderSpec(name="Good", options={"fail_rate": 0.0, "delay": 0})
    return FakeRegistry([bad, good], [MockProvider(bad), MockProvider(good)])


class EngineTests(unittest.TestCase):
    def test_single_streams_and_finalizes(self):
        reg = make_registry(["A", "B"])
        events = run(reg, "hello", "single")
        types = [e["type"] for e in events]
        self.assertIn("route", types)
        self.assertIn("token", types)
        self.assertIn("final", types)
        final = events[-1]
        self.assertEqual(final["type"], "final")
        self.assertIn("hello", final["text"])

    def test_single_falls_back_on_failure(self):
        events = run(two_provider_registry(1.0), "hi", "single")
        self.assertEqual(events[-1]["type"], "final")
        self.assertIn("hi", events[-1]["text"])

    def test_race_returns_a_winner(self):
        reg = make_registry(["A", "B"])
        events = run(reg, "race me", "race")
        types = [e["type"] for e in events]
        self.assertIn("final", types)
        self.assertEqual(events[-1]["type"], "final")
        self.assertTrue(events[-1]["text"])

    def test_vote_majority(self):
        reg = make_registry(["A", "B", "C"], style="concise")
        events = run(reg, "vote please", "vote")
        final = events[-1]
        self.assertEqual(final["type"], "final")
        self.assertIn("majority", final.get("vote", ""))

    def test_map_reduce_chunks(self):
        reg = make_registry(["A", "B"])
        events = run(reg, "z" * 6000, "map_reduce")
        final = events[-1]
        self.assertEqual(final["type"], "final")
        self.assertGreaterEqual(final.get("chunks", 0), 2)

    def test_all_fail_errors(self):
        reg = make_registry(["Bad"], fail_rate=1.0)
        events = run(reg, "hi", "single")
        self.assertEqual(events[-1]["type"], "error")


if __name__ == "__main__":
    unittest.main()
