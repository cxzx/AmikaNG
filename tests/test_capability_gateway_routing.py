from __future__ import annotations

import unittest

from amika_ng.selfmodel.capability_gateway_routing import CapabilityGatewayRouter


class _FakeRouter:
    def __init__(self, registry, open_floor=0.55, *, answer=None):
        self.registry = registry
        self.open_floor = open_floor
        self._answer = answer

    def route(self, text):
        return self._answer


def _factory(answer):
    def make(registry, open_floor=0.55):
        return _FakeRouter(registry, open_floor, answer=answer)
    return make


class GatewayRoutingTests(unittest.TestCase):
    def setUp(self):
        self.registry = ({"id": "cap.read"}, {"id": "cap.write"})
        self.calls = []

    def _executor(self, cap_id, text):
        self.calls.append((cap_id, text))
        return f"ran:{cap_id}"

    def test_confident_selection_dispatches(self):
        gw = CapabilityGatewayRouter(
            _factory("cap.read"), lambda: self.registry, self._executor
        )
        decision = gw.route_and_dispatch("read the file")
        self.assertEqual(decision.status, "dispatched")
        self.assertEqual(decision.capability_id, "cap.read")
        self.assertEqual(decision.result, "ran:cap.read")
        self.assertEqual(self.calls, [("cap.read", "read the file")])

    def test_no_match_abstains_and_never_dispatches(self):
        gw = CapabilityGatewayRouter(
            _factory(None), lambda: self.registry, self._executor
        )
        decision = gw.route_and_dispatch("something odd")
        self.assertEqual(decision.status, "abstain")
        self.assertIsNone(decision.capability_id)
        self.assertTrue(decision.needs_confirmation)
        self.assertEqual(self.calls, [])

    def test_unknown_capability_abstains_and_never_dispatches(self):
        gw = CapabilityGatewayRouter(
            _factory("cap.hallucinated"), lambda: self.registry, self._executor
        )
        decision = gw.route_and_dispatch("do the thing")
        self.assertEqual(decision.status, "abstain")
        self.assertEqual(decision.reason, "unknown_capability")
        self.assertEqual(self.calls, [])

    def test_empty_registry_abstains_before_routing(self):
        gw = CapabilityGatewayRouter(
            _factory("cap.read"), lambda: (), self._executor
        )
        decision = gw.route_and_dispatch("read")
        self.assertEqual(decision.status, "abstain")
        self.assertEqual(decision.reason, "empty_registry")
        self.assertEqual(self.calls, [])

    def test_floor_is_passed_to_router_factory(self):
        seen = {}

        def make(registry, open_floor=0.55):
            seen["floor"] = open_floor
            return _FakeRouter(registry, open_floor, answer="cap.read")

        gw = CapabilityGatewayRouter(
            make, lambda: self.registry, self._executor, open_floor=0.6
        )
        gw.route_and_dispatch("read")
        self.assertEqual(seen["floor"], 0.6)


if __name__ == "__main__":
    unittest.main()
