import importlib
import os
import unittest

CAPABILITY_ID = "t231_ephemeral_atlas"
DESCRIPTION = "合并星图观测批次并生成星历校验清单"
UNRELATED = "请翻译一份陶瓷釉配方"


def load_factory():
  spec = os.environ.get("T231_ROUTE_FACTORY", "")
  module, sep, name = spec.partition(":")
  if not (module and sep and name):
    raise SystemExit(
      "T231_ROUTE_FACTORY must name a product adapter as module:factory"
    )
  return getattr(importlib.import_module(module), name)


class HybridRoutingContract(unittest.TestCase):
  def setUp(self):
    factory = load_factory()
    self.route = self.enterContext(factory(
      capability_id=CAPABILITY_ID,
      description=DESCRIPTION,
      closed_confidence=0.54,
    ))

  def test_registered_capability_routes_without_retraining(self):
    decision = self.route(DESCRIPTION)
    self.assertEqual(decision["capability_id"], CAPABILITY_ID)
    self.assertFalse(decision["needs_confirmation"])
    self.assertEqual(decision["dispatched"], [CAPABILITY_ID])

  def test_low_score_abstains_without_dispatch(self):
    decision = self.route(UNRELATED)
    self.assertEqual(decision["status"], "abstain")
    self.assertTrue(decision["needs_confirmation"])
    self.assertEqual(decision["dispatched"], [])


if __name__ == "__main__":
  load_factory()
  unittest.main(verbosity=2)
