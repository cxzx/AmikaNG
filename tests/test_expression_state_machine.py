"""Behavioral tests for the five-state expression machine."""

from amika_ng.expression.state_machine import (
  ExpressionState,
  ExpressionStateMachine,
  resolve_expression,
)


def test_initial_state_is_calm():
  machine = ExpressionStateMachine()

  assert machine.state == ExpressionState.CALM


def test_fixed_sequence_produces_expected_five_state_trajectory():
  machine = ExpressionStateMachine()

  events = [
    {"type": "idle"},
    {"type": "question"},
    {"type": "success"},
    {"type": "error"},
    {"type": "help"},
  ]

  trajectory = machine.run(events)

  assert trajectory == [
    ExpressionState.CALM,
    ExpressionState.CURIOUS,
    ExpressionState.HAPPY,
    ExpressionState.CONFUSED,
    ExpressionState.CARING,
  ]

  assert machine.state == ExpressionState.CARING


def test_repeated_runs_produce_identical_results():
  events = [
    "question",
    "success",
    "error",
    "help",
    "idle",
  ]

  first = ExpressionStateMachine().run(events)
  second = ExpressionStateMachine().run(events)

  assert first == second


def test_missing_emotion_defaults_to_calm():
  machine = ExpressionStateMachine()

  machine.transition("success")

  assert machine.state == ExpressionState.HAPPY

  assert machine.transition(None) == ExpressionState.CALM
  assert machine.transition({}) == ExpressionState.CALM


def test_unknown_event_defaults_to_calm():
  machine = ExpressionStateMachine()

  assert machine.transition(
    {"type": "unsupported_event"}
  ) == ExpressionState.CALM


def test_explicit_emotion_takes_priority():
  machine = ExpressionStateMachine()

  result = machine.transition({
    "type": "error",
    "emotion": "happy",
  })

  assert result == ExpressionState.HAPPY


def test_invalid_emotion_falls_back_to_event_type():
  machine = ExpressionStateMachine()

  result = machine.transition({
    "type": "question",
    "emotion": "unsupported",
  })

  assert result == ExpressionState.CURIOUS


def test_repeating_same_event_keeps_state():
  machine = ExpressionStateMachine()

  machine.transition("success")

  assert machine.transition("success") == ExpressionState.HAPPY
  assert machine.state == ExpressionState.HAPPY


def test_reset_restores_calm_state():
  machine = ExpressionStateMachine()

  machine.transition("help")

  assert machine.reset() == ExpressionState.CALM
  assert machine.state == ExpressionState.CALM


def test_resolver_accepts_direct_emotion():
  assert resolve_expression(
    {"emotion": "caring"}
  ) == ExpressionState.CARING


def test_event_normalization():
  machine = ExpressionStateMachine()

  assert machine.transition(
    " QUESTION "
  ) == ExpressionState.CURIOUS


def test_state_machine_instances_are_independent():
  first = ExpressionStateMachine()
  second = ExpressionStateMachine()

  first.transition("success")

  assert first.state == ExpressionState.HAPPY
  assert second.state == ExpressionState.CALM


def test_all_five_states_are_reachable():
  machine = ExpressionStateMachine()

  events = [
    "calm",
    "question",
    "success",
    "error",
    "help",
  ]

  assert set(machine.run(events)) == set(ExpressionState)


def test_explicit_initial_state():
  machine = ExpressionStateMachine(
    ExpressionState.CURIOUS
  )

  assert machine.state == ExpressionState.CURIOUS


def test_empty_sequence_preserves_current_state():
  machine = ExpressionStateMachine()

  machine.transition("success")

  assert machine.run([]) == []
  assert machine.state == ExpressionState.HAPPY
