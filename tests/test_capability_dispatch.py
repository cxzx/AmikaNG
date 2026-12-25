"""Behavior tests for the capability dispatch adapter (T231)."""

from __future__ import annotations

import unittest

from amika_ng.selfmodel.capability_dispatch import dispatch_capability


class _FixedRouter:
    def __init__(self, route):
        self._route = route
        self.calls = 0

    def route(self, request: str):
        self.calls += 1
        return self._route


class DispatchTests(unittest.TestCase):
    def test_selected_registered_capability_is_dispatched(self):
        called = []
        registry = {
            "summarize": lambda req: called.append(req) or f"summary:{req}",
        }
        router = _FixedRouter({"capability_id": "summarize"})

        out = dispatch_capability("帮我总结这段", router=router, registry=registry)

        self.assertEqual(out["status"], "dispatched")
        self.assertEqual(out["capability_id"], "summarize")
        self.assertEqual(out["result"], "summary:帮我总结这段")
        self.assertEqual(called, ["帮我总结这段"])

    def test_no_selection_abstains_and_never_dispatches(self):
        called = []
        registry = {"summarize": lambda req: called.append(req) or "x"}
        router = _FixedRouter(None)

        out = dispatch_capability("随便说点什么", router=router, registry=registry)

        self.assertEqual(out["status"], "abstain")
        self.assertTrue(out["requires_confirmation"])
        self.assertIn("message", out)
        self.assertEqual(called, [])

    def test_unknown_capability_abstains_and_never_dispatches(self):
        called = []
        registry = {"summarize": lambda req: called.append(req) or "x"}
        router = _FixedRouter({"capability_id": "not_registered"})

        out = dispatch_capability("帮我做点别的", router=router, registry=registry)

        self.assertEqual(out["status"], "abstain")
        self.assertTrue(out["requires_confirmation"])
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
