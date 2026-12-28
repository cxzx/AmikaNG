from amika_ng.selfmodel.capability_dispatch import dispatch_capability


def test_abstain_requests_confirmation_without_dispatching():
  def unexpected_dispatch(capability_id, request):
    raise AssertionError("an abstained request must not dispatch")

  result = dispatch_capability(
    "unmatched request",
    select=lambda request: None,
    invoke=unexpected_dispatch,
  )

  assert result["status"] == "abstain"
  assert result["requires_confirmation"] is True
  assert result["message"]


def test_selected_capability_is_dispatched_with_original_request():
  calls = []

  def invoke(capability_id, request):
    calls.append((capability_id, request))
    return {"status": "done"}

  result = dispatch_capability(
    "original request",
    select=lambda request: "selected-capability",
    invoke=invoke,
  )

  assert calls == [("selected-capability", "original request")]
  assert result == {"status": "done"}
