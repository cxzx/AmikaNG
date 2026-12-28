from dataclasses import dataclass
from enum import Enum


class Decision(str, Enum):
  KEEP = "保留"
  REPLACE = "替换"
  COEXIST = "并存"
  CONFIRM = "待确认"


@dataclass(frozen=True)
class ArbitrationResult:
  decision: Decision
  reason: str
