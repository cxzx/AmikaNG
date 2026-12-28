"""Stop dispatch when the capability selector abstains."""
from collections.abc import Callable
from typing import Literal, TypedDict, TypeVar


T = TypeVar("T")


class ConfirmationRequired(TypedDict):
  status: Literal["abstain"]
  requires_confirmation: Literal[True]
  message: str


def dispatch_capability(
  request: str,
  *,
  select: Callable[[str], str | None],
  invoke: Callable[[str, str], T],
) -> T | ConfirmationRequired:
  """Select an ID or None; on None, return a reply without invoking anything."""
  capability_id = select(request)
  if capability_id is None:
    return {
      "status": "abstain",
      "requires_confirmation": True,
      "message": "我还不能确定该用哪项能力。请确认能力名称，或补充你想完成的操作。",
    }
  return invoke(capability_id, request)
