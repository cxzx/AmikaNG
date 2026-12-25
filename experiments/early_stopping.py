"""T233 早停与过拟合监控（依据 docs/p0_gpu_50k_result.md 的 5 万步结论）。

旧跑事实（来自 docs/p0_gpu_50k_result.md 摘要，待实跑复核）：
- 50000 步跑满，best gate 1.1309 @ 5000 步，之后单调恶化约 33%；
- 训练 loss 0.0519，dropout=0.0，语料仅 738 行。

设计要点：
1) 以 gate 指标最优检查点为产物，不以最终训练 loss 或最后一步为准；
2) patience=2 个 eval 周期无改善即停；
3) 只做监控与判定，不修改训练主循环；由训练入口在每个 eval 点调用。
4) 纯标准库，无第三方依赖，可在本机与 Kaggle 直接跑。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class EarlyStoppingConfig:
    metric: str = "gate"
    mode: str = "min"          # min | max
    patience: int = 2          # 连续多少个 eval 周期无改善即停
    min_delta: float = 0.0     # 改善阈值
    eval_steps: int = 2500     # 评估间隔（与训练配置保持一致）


@dataclass
class EarlyStoppingState:
    best_value: Optional[float] = None
    best_step: Optional[int] = None
    best_ckpt: Optional[str] = None
    bad_epochs: int = 0
    history: List[Dict[str, Any]] = field(default_factory=list)


class EarlyStopping:
    """按 gate 指标早停；可选把最优检查点路径写进结果，便于训练入口落盘。"""

    def __init__(self, config: Optional[EarlyStoppingConfig] = None) -> None:
        self.cfg = config or EarlyStoppingConfig()
        if self.cfg.mode not in ("min", "max"):
            raise ValueError(f"mode 必须是 min 或 max，收到 {self.cfg.mode!r}")
        if self.cfg.patience < 0:
            raise ValueError("patience 不能为负")
        self.state = EarlyStoppingState()

    def _is_improvement(self, value: float) -> bool:
        if self.state.best_value is None:
            return True
        if self.cfg.mode == "min":
            return value < self.state.best_value - self.cfg.min_delta
        return value > self.state.best_value + self.cfg.min_delta

    def update(self, step: int, value: float, ckpt: Optional[str] = None) -> bool:
        """每个 eval 点调用一次。返回 True 表示触发早停。"""
        improved = self._is_improvement(value)
        if improved:
            self.state.best_value = value
            self.state.best_step = step
            self.state.best_ckpt = ckpt
            self.state.bad_epochs = 0
        else:
            self.state.bad_epochs += 1
        self.state.history.append(
            {
                "step": step,
                "value": value,
                "improved": improved,
                "best_value": self.state.best_value,
                "best_step": self.state.best_step,
                "bad_epochs": self.state.bad_epochs,
                "ckpt": ckpt,
            }
        )
        return self.should_stop()

    def should_stop(self) -> bool:
        return self.state.bad_epochs >= self.cfg.patience

    def summary(self) -> Dict[str, Any]:
        return {
            "metric": self.cfg.metric,
            "mode": self.cfg.mode,
            "patience": self.cfg.patience,
            "eval_steps": self.cfg.eval_steps,
            "best_value": self.state.best_value,
            "best_step": self.state.best_step,
            "best_ckpt": self.state.best_ckpt,
            "bad_epochs": self.state.bad_epochs,
            "stopped": self.should_stop(),
            "history": self.state.history,
        }

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.summary(), ensure_ascii=False, indent=2), encoding="utf-8"
        )


def load_config(path: str | Path) -> EarlyStoppingConfig:
    """从 experiments/configs/t233.yaml 读取早停段；缺字段用默认值。"""
    text = Path(path).read_text(encoding="utf-8")
    cfg = EarlyStoppingConfig()
    in_es = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if line.startswith("early_stopping:"):
            in_es = True
            continue
        if in_es and not line.startswith((" ", "\t")):
            break
        if in_es:
            key, _, val = line.strip().partition(":")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key == "metric":
                cfg.metric = val
            elif key == "mode":
                cfg.mode = val
            elif key == "patience":
                cfg.patience = int(val)
            elif key == "min_delta":
                cfg.min_delta = float(val)
            elif key == "eval_steps":
                cfg.eval_steps = int(val)
    return cfg
