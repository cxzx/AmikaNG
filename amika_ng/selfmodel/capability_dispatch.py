"""Capability dispatch adapter for the OpenSetRouter / HybridRouter path.

Public behavior:
- Route a request through the hybrid router.
- Dispatch to the registered capability when a capability is confidently selected.
- Abstain (and ask for confirmation) when the router selects nothing, below
  floor, or a capability id that is not in the registry. In abstain cases the
  executor is never called.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal, TypedDict, TypeVar

T = TypeVar("T")


class ConfirmationRequired(TypedDict):
    status: Literal["abstain"]
    requires_confirmation: Literal[True]
    message: str


class DispatchResult(TypedDict):
    status: Literal["dispatched"]
    capability_id: str
    result: Any


def _extract_capability_id(route: Any) -> str | None:
    """Read a capability id from the router's return value.

    Accepts either a plain string or an object/dict carrying `capability_id`.
    Returns None when the router abstained or produced no id.
    """
    if route is None:
        return None
    if isinstance(route, str):
        return route.strip() or None
    if isinstance(route, Mapping):
        value = route.get("capability_id")
        if value is None:
            value = route.get("capability")
        return str(value).strip() if value else None
    value = getattr(route, "capability_id", None)
    if value is None:
        value = getattr(route, "capability", None)
    return str(value).strip() if value else None


def dispatch_capability(
    request: str,
    *,
    router: Any,
    registry: Mapping[str, Callable[[str], Any]],
    confirm_message: str = "无法确定要执行的能力，请确认具体要做什么。",
) -> DispatchResult | ConfirmationRequired:
    """Route a request and dispatch to a registered capability.

    `router` must expose `route(request)`. The result is dispatched only when
    the router yields a capability id that is present in `registry`; otherwise
    an abstain result is returned and no executor is invoked.
    """
    route = router.route(request)
    capability_id = _extract_capability_id(route)

    if capability_id is None or capability_id not in registry:
        return {
            "status": "abstain",
            "requires_confirmation": True,
            "message": confirm_message,
        }

    executor = registry[capability_id]
    return {
        "status": "dispatched",
        "capability_id": capability_id,
        "result": executor(request),
    }
