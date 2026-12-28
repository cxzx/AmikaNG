from dataclasses import dataclass
from typing import Mapping


CAPABILITIES = (
  "creation",
  "reasoning",
  "coding",
  "memory",
  "expression",
)


@dataclass(frozen=True)
class GateConfig:
  stage_thresholds: tuple[float, ...] = (
    0.0,
    0.60,
    0.70,
    0.80,
    0.90,
  )
  max_regression: float = 0.05
  min_evidence_samples: int = 30


@dataclass(frozen=True)
class GateInput:
  current_stage: int
  metrics: Mapping[str, float]
  baseline: Mapping[str, float]
  evidence_samples: int


@dataclass(frozen=True)
class GateDecision:
  previous_stage: int
  target_stage: int
  decision: str
  regression_alerts: tuple[str, ...]
  triggered_rules: tuple[str, ...]
  reason: str


def evaluate_stage(
  data: GateInput,
  config: GateConfig = GateConfig(),
) -> GateDecision:
  if not 0 <= data.current_stage < len(config.stage_thresholds):
    raise ValueError("Invalid current stage")

  if data.evidence_samples < 0:
    raise ValueError("Invalid evidence sample count")

  if set(data.metrics) != set(CAPABILITIES):
    raise ValueError("Incomplete capability metrics")

  if set(data.baseline) != set(CAPABILITIES):
    raise ValueError("Incomplete baseline")

  for values in (data.metrics, data.baseline):
    for value in values.values():
      if not 0 <= value <= 1:
        raise ValueError("Metrics must be within [0, 1]")

  if data.evidence_samples < config.min_evidence_samples:
    return GateDecision(
      data.current_stage,
      data.current_stage,
      "insufficient_evidence",
      (),
      ("INSUFFICIENT_EVIDENCE",),
      "Evidence sample count below minimum",
    )

  regressions = tuple(
    name
    for name in CAPABILITIES
    if data.baseline[name] - data.metrics[name]
    > config.max_regression
  )

  if regressions:
    return GateDecision(
      data.current_stage,
      max(0, data.current_stage - 1),
      "demote",
      regressions,
      ("CRITICAL_REGRESSION",),
      "Critical capability regression detected",
    )

  score = min(data.metrics.values())

  eligible = [
    stage
    for stage, threshold in enumerate(config.stage_thresholds)
    if score >= threshold
  ]

  target = max(eligible)

  if target > data.current_stage:
    return GateDecision(
      data.current_stage,
      data.current_stage + 1,
      "promote",
      (),
      ("STAGE_THRESHOLD_MET",),
      "All capability thresholds satisfied",
    )

  return GateDecision(
    data.current_stage,
    data.current_stage,
    "hold",
    (),
    ("STAGE_THRESHOLD_NOT_MET",),
    "Promotion requirements not satisfied",
  )
