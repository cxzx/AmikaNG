from dataclasses import dataclass


@dataclass(frozen=True)
class InterferenceConfig:
  enabled: bool = False
  seed: int = 42
  warn_cosine: float = 0.0
  alert_cosine: float = -0.5
  epsilon: float = 1e-12
