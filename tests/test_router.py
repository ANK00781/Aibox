import unittest

from app.models import LLMRequest, Message
from app.orchestrator.router import classify


def req(prompt):
    return LLMRequest(messages=[Message("user", prompt)])


class RouterTests(unittest.TestCase):
    def test_no_providers(self):
        route = classify(req("hi"), available=0)
        self.assertEqual(route.strategy, "single")

    def test_explicit_strategy(self):
        route = classify(req("hi"), available=5, requested="vote")
        self.assertEqual(route.strategy, "vote")
        self.assertGreaterEqual(route.fanout, 2)

    def test_default_single(self):
        route = classify(req("what is 2+2"), available=5, requested="auto")
        self.assertEqual(route.strategy, "single")

    def test_comparison_triggers_vote(self):
        route = classify(req("compare these and give the best answer"), available=5)
        self.assertEqual(route.strategy, "vote")

    def test_long_prompt_triggers_map_reduce(self):
        route = classify(req("a" * 5000), available=5)
        self.assertEqual(route.strategy, "map_reduce")


if __name__ == "__main__":
    unittest.main()
