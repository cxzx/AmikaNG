def bind_event(event: str) -> tuple[str, EmotionView]:
  state = EVENTS.get(event, "calm")
  return state, STATES[state]
