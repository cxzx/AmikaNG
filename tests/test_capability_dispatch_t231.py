import unittest
from unittest.mock import Mock

from amika_ng.selfmodel.capability_dispatch import dispatch_capability


class CapabilityDispatchTest(unittest.TestCase):
  def test_dispatcher_accepts_a_newly_registered_id(self):
    registry = {}
    request = "校验星图瓦片索引"
    calls = []

    def select(text):
      return next((key for key, value in registry.items() if value == text), None)

    def execute(capability_id, text):
      calls.append((capability_id, text))
      return "ok"

    def dispatch():
      return dispatch_capability(request, select=select, execute=execute)

    self.assertEqual(dispatch()["status"], "abstain")
    registry["verify_starmap_tiles"] = request
    self.assertEqual(dispatch(), {
      "status": "routed",
      "capability_id": "verify_starmap_tiles",
      "result": "ok",
    })
    self.assertEqual(calls, [("verify_starmap_tiles", request)])

  def test_abstain_requires_confirmation_and_does_not_execute(self):
    execute = Mock()
    result = dispatch_capability("语义不明确的输入", select=lambda _: None, execute=execute)
    self.assertEqual(result["status"], "abstain")
    self.assertIs(result["requires_confirmation"], True)
    self.assertIn("请确认", result["message"])
    execute.assert_not_called()


if __name__ == "__main__":
  unittest.main()
