"""Capability gateway routing adapter for the OpenSetRouter / HybridRouter path.

Public behavior:
- Route a request through the hybrid router.
- Dispatch to the registered capability when a capability is confidently selected.
- Abstain (and ask for confirmation) when the router selects nothing, below floor,
  or a capability id that is not in the registry. In abstain cases the executor is
  never called.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Optional, Tuple

Registry = Tuple[Mapping[str, object], ...]
Selector = Callable[[str], Optional[str]]
Executor = Callable[[str, str], object]


@dataclass(frozen=True)
class DispatchDecision:
    status: str  # "dispatched" | "abstain"
    capability_id: Optional[str]
    result: object = None
    needs_confirmation: bool = False
    reason: str = ""


class CapabilityGatewayRouter:
    """Thin adapter: score/abstain logic is delegated to the real HybridRouter.

    ``router_factory`` receives the closed-set selector plus ``open_floor`` and
    must return an object exposing ``route(text) -> Optional[str]``. Passing the
    factory (instead of a concrete class) keeps this module free of import-time
    coupling to the experimental openset module.
    """

    def __init__(
        self,
        router_factory: Callable[..., object],
        registry_provider: Callable[[], Registry],
        executor: Executor,
        *,
        open_floor: float = 0.55,
    ) -> None:
        self._router_factory = router_factory
        self._registry_provider = registry_provider
        self._executor = executor
        self._open_floor = open_floor

    def _registered_ids(self) -> set[str]:
        ids: set[str] = set()
        for entry in self._registry_provider():
            cap_id = entry.get("id")
            if isinstance(cap_id, str) and cap_id:
                ids.add(cap_id)
        return ids

    def route_and_dispatch(self, text: str) -> DispatchDecision:
        registry = self._registry_provider()
        ids = self._registered_ids()
        if not ids:
            return DispatchDecision(
                status="abstain",
                capability_id=None,
                needs_confirmation=True,
                reason="empty_registry",
            )

        router = self._router_factory(registry, open_floor=self._open_floor)
        selected = router.route(text)

        if not selected:
            return DispatchDecision(
                status="abstain",
                capability_id=None,
                needs_confirmation=True,
                reason="no_match",
            )
        if selected not in ids:
            return DispatchDecision(
                status="abstain",
                capability_id=None,
                needs_confirmation=True,
                reason="unknown_capability",
            )

        result = self._executor(selected, text)
        return DispatchDecision(
            status="dispatched",
            capability_id=selected,
            result=result,
        )
