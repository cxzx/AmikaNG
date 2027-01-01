"""自适应训练控制器（AmikaNG 青龙精神元多模态模型，clean-room 自研）。

作用：训练过程中每个验证点读取 val_loss / val_token_acc / 平均发放率，自动调整
学习率倍率、知识蒸馏权重倍率、权重衰减倍率，并在平台期触发课程重启。控制器只
依赖标准库，便于在 Colab/Kaggle、单元测试和自动编排器之间复用。

设计依据（SciVerse 检索到的公开研究方向，非引用源码）：
- 直接训练脉冲网络的代理梯度对梯度尺度敏感，学习率/阈值需要自适应；
- 自适应阈值与稳态控制可避免发放率坍缩或饱和；
- 语言模型知识蒸馏中软目标权重需要随学生-教师差距调节；
- 长度/难度课程重启有助于跳出平台期。
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass
class AutoAdjustConfig:
    enabled: bool = False
    patience: int = 2
    lr_up: float = 1.15
    lr_down: float = 0.70
    max_lr_scale: float = 3.0
    min_lr_scale: float = 0.20
    kd_up: float = 1.10
    kd_down: float = 0.85
    max_kd_scale: float = 1.60
    min_kd_scale: float = 0.25
    wd_up: float = 1.20
    min_wd_scale: float = 1.0
    max_wd_scale: float = 3.0
    overfit_val_ratio: float = 1.05
    overfit_train_ratio: float = 0.98
    divergence_loss_ratio: float = 1.25
    spike_min_rate: float = 0.01
    spike_max_rate: float = 0.95
    acc_eps: float = 5e-4
    loss_eps: float = 0.002
    curriculum_restart_steps: int = 0
    curriculum_restart_start_frac: float = 0.35


@dataclass
class AutoAdjustState:
    lr_scale: float = 1.0
    kd_scale: float = 1.0
    wd_scale: float = 1.0
    best_acc: float = 0.0
    best_loss: float = float("inf")
    best_train_loss: float = float("inf")
    no_improve: int = 0
    evals: int = 0
    last_step: int = 0
    curriculum_restart_start: int = 0
    curriculum_restart_until: int = 0
    events: List[Dict[str, Any]] = field(default_factory=list)


class AutoAdjuster:
    """轻量级自适应控制器；所有调整都有上下界并记录事件。"""

    def __init__(self, cfg: AutoAdjustConfig | None = None, state: AutoAdjustState | None = None):
        self.cfg = cfg or AutoAdjustConfig()
        self.state = state or AutoAdjustState()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "config": asdict(self.cfg),
            "state": {
                **asdict(self.state),
                "best_loss": (None if not math.isfinite(self.state.best_loss) else self.state.best_loss),
                "best_train_loss": (None if not math.isfinite(self.state.best_train_loss) else self.state.best_train_loss),
            },
        }

    def state_dict(self) -> Dict[str, Any]:
        return asdict(self.state)

    def load_state_dict(self, d: Dict[str, Any]) -> None:
        if not isinstance(d, dict):
            return
        allowed = set(AutoAdjustState.__dataclass_fields__.keys())
        for k, v in d.items():
            if k in allowed:
                setattr(self.state, k, v)

    def clamp_scales(self) -> None:
        c, s = self.cfg, self.state
        s.lr_scale = float(min(c.max_lr_scale, max(c.min_lr_scale, s.lr_scale)))
        s.kd_scale = float(min(c.max_kd_scale, max(c.min_kd_scale, s.kd_scale)))
        s.wd_scale = float(min(c.max_wd_scale, max(c.min_wd_scale, s.wd_scale)))

    def _push_event(self, step: int, mode: str, reason: str, val: Dict[str, Any], train_loss: float | None) -> None:
        s = self.state
        s.events.append({
            "step": int(step), "mode": mode, "reason": reason,
            "val_loss": val.get("val_loss"), "val_token_acc": val.get("val_token_acc"),
            "mean_firing_rate": val.get("mean_firing_rate"),
            "train_loss": (None if train_loss is None or not math.isfinite(float(train_loss)) else round(float(train_loss), 5)),
            "lr_scale": round(s.lr_scale, 5), "kd_scale": round(s.kd_scale, 5),
            "wd_scale": round(s.wd_scale, 5),
            "curriculum_restart_until": int(s.curriculum_restart_until),
        })
        # 避免无限增长；保留最近 200 条事件，状态文件仍可读。
        if len(s.events) > 200:
            s.events = s.events[-200:]

    def on_eval(self, step: int, val: Dict[str, Any], train_loss: float | None = None,
                kd_enabled: bool = True) -> Dict[str, Any]:
        """在验证点调用；返回本次调整摘要（无调整时 mode=keep）。"""
        c, s = self.cfg, self.state
        step = int(step)
        s.evals += 1
        s.last_step = step
        try:
            acc = float(val.get("val_token_acc", 0.0) or 0.0)
            loss = float(val.get("val_loss", float("inf")))
            spike = float(val.get("mean_firing_rate", 0.0) or 0.0)
        except (TypeError, ValueError):
            acc, loss, spike = 0.0, float("inf"), 0.0
        tloss = None
        if train_loss is not None:
            try:
                tloss = float(train_loss)
                if not math.isfinite(tloss):
                    tloss = None
            except (TypeError, ValueError):
                tloss = None
        if not math.isfinite(loss):
            loss = float("inf")
        if not math.isfinite(acc):
            acc = 0.0

        prev_best_train = float(s.best_train_loss)
        improved = False
        if s.evals == 1:
            improved = True
            if math.isfinite(loss):
                s.best_loss = loss
            s.best_acc = acc
        else:
            if acc > s.best_acc + c.acc_eps or (math.isfinite(loss) and loss < s.best_loss * (1.0 - c.loss_eps)):
                improved = True
            if acc > s.best_acc:
                s.best_acc = acc
            if math.isfinite(loss) and loss < s.best_loss:
                s.best_loss = loss
        if tloss is not None and tloss < s.best_train_loss:
            s.best_train_loss = tloss

        if improved:
            s.no_improve = 0
        else:
            s.no_improve += 1
        if not c.enabled:
            return {"mode": "disabled", "lr_scale": s.lr_scale, "kd_scale": s.kd_scale, "wd_scale": s.wd_scale}

        mode, reason = "keep", ""
        # 1) 发散或发放率异常：优先保稳定。
        diverged = (not math.isfinite(loss)) or (math.isfinite(s.best_loss) and loss > s.best_loss * c.divergence_loss_ratio)
        spike_bad = (spike <= c.spike_min_rate) or (spike >= c.spike_max_rate)
        overfit = False
        if (tloss is not None and math.isfinite(s.best_loss) and s.best_loss > 0
                and prev_best_train < float("inf")):
            overfit = (loss > s.best_loss * c.overfit_val_ratio
                       and tloss <= prev_best_train * c.overfit_train_ratio)

        if diverged or spike_bad:
            s.lr_scale *= c.lr_down
            s.wd_scale *= c.wd_up if c.wd_up > 0 else 1.0
            mode = "stabilize"
            reason = ("val_loss_diverged" if diverged else "firing_rate_out_of_range")
        elif overfit:
            s.lr_scale *= c.lr_down
            if kd_enabled:
                s.kd_scale *= c.kd_up
            s.wd_scale *= c.wd_up
            mode = "regularize"
            reason = "train_val_gap_overfit"
        elif s.no_improve >= max(1, int(c.patience)):
            s.lr_scale *= c.lr_up
            if kd_enabled:
                s.kd_scale *= c.kd_up
            mode = "plateau_boost"
            reason = f"no_improve_{s.no_improve}_evals"
            s.no_improve = 0
            if c.curriculum_restart_steps > 0:
                s.curriculum_restart_start = step
                s.curriculum_restart_until = step + int(c.curriculum_restart_steps)
                mode = "plateau_boost_curriculum_restart"
        else:
            reason = "waiting"
        self.clamp_scales()
        if mode != "keep":
            self._push_event(step, mode, reason, val, tloss)
        return {
            "mode": mode, "reason": reason,
            "lr_scale": round(s.lr_scale, 5),
            "kd_scale": round(s.kd_scale, 5),
            "wd_scale": round(s.wd_scale, 5),
            "no_improve": int(s.no_improve),
            "best_acc": round(float(s.best_acc), 6),
            "curriculum_restart_start": int(s.curriculum_restart_start),
            "curriculum_restart_until": int(s.curriculum_restart_until),
        }

    def curriculum_fraction(self, step: int) -> float | None:
        """若处于课程重启窗口，返回应使用的好样本池比例，否则 None。"""
        s, c = self.state, self.cfg
        if c.curriculum_restart_steps <= 0:
            return None
        if s.curriculum_restart_start < 0 or not (s.curriculum_restart_start < step <= s.curriculum_restart_until):
            return None
        span = max(1, s.curriculum_restart_until - s.curriculum_restart_start)
        rel = (step - s.curriculum_restart_start) / float(span)
        start = min(1.0, max(0.01, float(c.curriculum_restart_start_frac)))
        return start + (1.0 - start) * min(1.0, max(0.0, rel))
