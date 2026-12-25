"""T253 增量训练权重更新限幅（experiments/p1/update_clip.py）。

为什么需要：
  增量训练（新语料/新任务继续训练）时，一次 optimizer.step 可能把权重推离
  原有分布太远，导致既有能力被冲掉（灾难性遗忘）。本模块在每次 optimizer.step
  之后做一次「逐参数等比投影」：把该参数的更新向量整体缩放，使更新幅度的 L2
  范数不超过该参数更新前自身范数的一个比例上限；比例上限由参数重要度决定。

重要度来源（硬约束，T253 原始要求）：
  只使用真实训练梯度——optimizer.step 之前的 p.grad 的 |g| 均值，做指数滑动
  平均（EMA）。不使用随机数、不构造假梯度、不读取外部统计。

方向：
  重要度越高（跨参数 min-max 归一化到 0..1 后越接近 1），允许的更新比例越小
  （保护既有能力）；重要度越低，允许比例越大（鼓励新任务学习）。

实现说明：
  - 限幅发生在 optimizer.step 之后、下一次 zero_grad 之前；
  - 只缩放参数数值，不回写优化器内部状态（Adam 的 m/v、SGD 的 momentum），
    这是有意的：这是权重投影而不是梯度裁剪，避免破坏二阶/动量估计；
  - 兼容 GradScaler（AMP）：observe 前若梯度已 scale，会先 unscale_，
    之后 scaler.step 会识别并跳过重复 unscale；
  - scaler.update() 仍由调用方在 step_with_clip 之后负责调用。

示例：
    tracker = GradientImportanceTracker(model, beta=0.9)
    for batch in loader:
        loss = criterion(model(batch.x), batch.y)
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        stats = step_with_clip(optimizer, model, tracker,
                               max_ratio=0.05, min_ratio=0.01)
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import torch


def _named_params(model: torch.nn.Module) -> List[Tuple[str, torch.nn.Parameter]]:
    """只取可训练参数，named_parameters 默认对共享参数去重。"""
    return [(n, p) for n, p in model.named_parameters() if p.requires_grad]


class GradientImportanceTracker:
    """用真实梯度维护逐参数重要度（EMA 的 |g| 均值）。

    重要度是「该参数最近梯度幅度有多大」的运行估计：梯度大的参数通常对当前
    任务更关键，也更容易被新任务推走，因此需要更紧的更新限幅。
    """

    def __init__(self, model: torch.nn.Module, beta: float = 0.9, eps: float = 1e-8) -> None:
        if not 0.0 <= beta < 1.0:
            raise ValueError(f"beta 必须在 [0, 1) 内，收到 {beta}")
        if eps <= 0.0:
            raise ValueError(f"eps 必须为正，收到 {eps}")
        self.beta = float(beta)
        self.eps = float(eps)
        self._ema: Dict[str, float] = {n: 0.0 for n, _ in _named_params(model)}
        self._steps = 0

    @torch.no_grad()
    def observe(
        self,
        model: torch.nn.Module,
        scaler: Optional["torch.cuda.amp.GradScaler"] = None,
        optimizer: Optional[torch.optim.Optimizer] = None,
    ) -> None:
        """在 optimizer.step 之前调用：读取真实梯度，更新重要度 EMA。

        若传入 AMP 的 GradScaler 且其已启用，会先 unscale_ 再读梯度，
        保证读到的是真实梯度而非被放大过的梯度。
        """
        if scaler is not None and optimizer is not None:
            is_enabled = getattr(scaler, "is_enabled", None)
            if callable(is_enabled) and is_enabled():
                scaler.unscale_(optimizer)
        seen = 0
        for name, p in _named_params(model):
            if p.grad is None:
                continue
            stat = float(p.grad.detach().abs().mean().item())
            prev = self._ema.get(name, 0.0)
            self._ema[name] = self.beta * prev + (1.0 - self.beta) * stat
            seen += 1
        if seen:
            self._steps += 1

    @property
    def steps(self) -> int:
        """已记录过有效梯度的步数。"""
        return self._steps

    def raw(self, name: str) -> float:
        """参数 name 的原始重要度（EMA 的 |g| 均值）。"""
        return float(self._ema.get(name, 0.0))

    def normalized(self) -> Dict[str, float]:
        """跨参数 min-max 归一化到 0..1；全部相等时返回 0.5（居中，不偏袒）。"""
        if not self._ema:
            return {}
        vals = list(self._ema.values())
        lo = min(vals)
        hi = max(vals)
        if hi - lo <= self.eps:
            return {k: 0.5 for k in self._ema}
        span = hi - lo
        return {k: (v - lo) / span for k, v in self._ema.items()}

    def state_dict(self) -> Dict[str, object]:
        return {
            "beta": self.beta,
            "eps": self.eps,
            "steps": self._steps,
            "ema": dict(self._ema),
        }

    def load_state_dict(self, state: Dict[str, object]) -> None:
        self.beta = float(state.get("beta", self.beta))
        self.eps = float(state.get("eps", self.eps))
        self._steps = int(state.get("steps", 0))
        ema = state.get("ema", {})
        if isinstance(ema, dict):
            self._ema = {str(k): float(v) for k, v in ema.items()}


def _snapshot(model: torch.nn.Module) -> Dict[str, torch.Tensor]:
    return {n: p.detach().clone() for n, p in _named_params(model)}


def step_with_clip(
    optimizer: torch.optim.Optimizer,
    model: torch.nn.Module,
    tracker: GradientImportanceTracker,
    *,
    max_ratio: float = 0.05,
    min_ratio: float = 0.01,
    scaler: Optional["torch.cuda.amp.GradScaler"] = None,
    eps: float = 1e-12,
) -> Dict[str, float]:
    """做一次优化器步，并按参数重要度对更新量做逐参数等比限幅。

    参数：
      optimizer : 已 backward、尚未 step 的优化器；
      model     : 参数所属模型（必须包含 optimizer 要更新的参数）；
      tracker   : 重要度跟踪器（本函数会先用当前真实梯度 observe 一次）；
      max_ratio : 最不重要参数允许的最大更新比例（更新范数 / 参数原范数）；
      min_ratio : 最重要参数允许的最小更新比例；
      scaler    : 可选 AMP GradScaler；给了就用 scaler.step，否则 optimizer.step；
      eps       : 参数原范数下界，防止零范数参数除零。

    返回：
      {参数名: 实际缩放系数}，1.0 表示未触发限幅，<1.0 表示被等比压缩；
      被 scaler 跳过（inf/nan）而未实际更新的参数不出现在键里或为 1.0。
    """
    if not (0.0 < min_ratio <= max_ratio <= 1.0):
        raise ValueError(
            f"需要 0 < min_ratio <= max_ratio <= 1，收到 min={min_ratio}, max={max_ratio}"
        )
    params = _named_params(model)
    if not params:
        raise ValueError("模型没有可训练参数")

    # 1) 用 optimizer.step 之前的真实梯度更新重要度（硬约束）。
    tracker.observe(model, scaler=scaler, optimizer=optimizer)
    before = _snapshot(model)

    # 2) 正常优化器步（AMP 下由 scaler 决定是否跳过本步）。
    if scaler is not None:
        scaler.step(optimizer)
    else:
        optimizer.step()

    # 3) 逐参数等比限幅：更新范数 <= allowed_ratio * max(||before||, eps)。
    norm = tracker.normalized()
    applied: Dict[str, float] = {}
    with torch.no_grad():
        for name, p in params:
            b = before.get(name)
            if b is None:
                continue
            delta = p.detach() - b
            d_norm = float(delta.norm().item())
            if d_norm == 0.0:
                applied[name] = 1.0
                continue
            importance = float(norm.get(name, 0.5))
            allowed_ratio = max_ratio * (1.0 - importance) + min_ratio * importance
            p_norm = float(b.norm().item())
            limit = allowed_ratio * max(p_norm, eps)
            if d_norm > limit:
                scale = limit / d_norm
                p.copy_(b + delta * scale)
                applied[name] = float(scale)
            else:
                applied[name] = 1.0
    return applied
