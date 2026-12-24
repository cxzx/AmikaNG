"""Deterministic five-state expression machine.

This module has no third-party dependencies.

The public interface is intentionally independent of any
external interaction-event protocol.
"""

from __future__ import annotations

from enum import Enum
from typing import Iterable, Mapping, Optional, Union


class ExpressionState(str, Enum):
  """Supported expression states."""

  CALM = "calm"
  CURIOUS = "curious"
  HAPPY = "happy"
  CONFUSED = "confused"
  CARING = "caring"


EVENT_TRANSITIONS = {
  "calm": ExpressionState.CALM,
  "reset": ExpressionState.CALM,
  "idle": ExpressionState.CALM,

  "question": ExpressionState.CURIOUS,
  "explore": ExpressionState.CURIOUS,
  "curiosity": ExpressionState.CURIOUS,

  "success": ExpressionState.HAPPY,
  "positive_feedback": ExpressionState.HAPPY,
  "celebration": ExpressionState.HAPPY,

  "error": ExpressionState.CONFUSED,
  "confusion": ExpressionState.CONFUSED,
  "unknown_intent": ExpressionState.CONFUSED,

  "help": ExpressionState.CARING,
  "comfort": ExpressionState.CARING,
  "concern": ExpressionState.CARING,
}


EventInput = Optional[
  Union[
    str,
    Mapping[str, object],
  ]
]


def resolve_expression(event: EventInput) -> ExpressionState:
  """Resolve an event into an expression state.

  Supported input formats:

    "question"

    {"type": "question"}

    {"emotion": "happy"}

  An explicit emotion takes precedence over event type.

  Missing, unsupported, or malformed values resolve to CALM.
  """

  if event is None:
    return ExpressionState.CALM

  if isinstance(event, str):
    return EVENT_TRANSITIONS.get(
      event.strip().lower(),
      ExpressionState.CALM,
    )

  if not isinstance(event, Mapping):
    return ExpressionState.CALM

  emotion = event.get("emotion")

  if isinstance(emotion, str):
    normalized = emotion.strip().lower()

    try:
      return ExpressionState(normalized)
    except ValueError:
      pass

  event_type = event.get("type")

  if isinstance(event_type, str):
    return EVENT_TRANSITIONS.get(
      event_type.strip().lower(),
      ExpressionState.CALM,
    )

  return ExpressionState.CALM


class ExpressionStateMachine:
  """A deterministic expression state machine.

  Public API:

    machine = ExpressionStateMachine()
    machine.state
    machine.transition(event)
    machine.run(events)
    machine.reset()

  Each transition returns the resulting state.
  """

  def __init__(
    self,
    initial_state: ExpressionState = ExpressionState.CALM,
  ) -> None:
    self._state = ExpressionState(initial_state)

  @property
  def state(self) -> ExpressionState:
    """Return the current expression state."""

    return self._state

  def transition(self, event: EventInput) -> ExpressionState:
    """Apply one event and return the resulting state."""

    self._state = resolve_expression(event)
    return self._state

  def run(
    self,
    events: Iterable[EventInput],
  ) -> list[ExpressionState]:
    """Apply events and return their resulting state trajectory.

    The initial state is not included in the returned trajectory.
    """

    trajectory = []

    for event in events:
      trajectory.append(self.transition(event))

    return trajectory

  def reset(self) -> ExpressionState:
    """Reset the machine to its default calm state."""

    self._state = ExpressionState.CALM
    return self._state
