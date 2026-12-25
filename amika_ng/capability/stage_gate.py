"""AmikaNG capability stage gate.

阶段门禁基础实现。
具体业务规则及现有接口兼容性待核实。
"""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class GateResult:
  allowed: bool
  stage: str
  reason: str


def check_stage_gate(
  stage: str,
  *,
  enabled: bool = True,
  reason: Optional[str] = None,
) -> GateResult:
  """检查阶段门禁是否允许执行。"""

  if not isinstance(stage, str) or not stage.strip():
    return GateResult(
      allowed=False,
      stage="",
      reason="stage must be a non-empty string",
    )

  stage = stage.strip()

  if not enabled:
    return GateResult(
      allowed=False,
      stage=stage,
      reason=reason or "Stage gate disabled",
    )

  return GateResult(
    allowed=True,
    stage=stage,
    reason=reason or "Stage gate passed",
  )
