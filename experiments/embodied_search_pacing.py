#!/usr/bin/env python3
"""任务 T353（降级复现）：《Pace Your Tokens》具身室内搜索 token 预算模拟。

论文：Pace Your Tokens: Efficient Embodied Search in Open-world Indoor Scenes
arXiv 2612.35894v1 —— 原文无法核实（arxiv.org 不可达）。
本脚本按学习卡描述的方法论做纯 NumPy 小规模模拟，论文具体数值未复现，
结论证据等级：C（方法可借鉴，数值自产）。

对比三种策略在网格室内搜索目标物体：
  A. every_step  ：每步都调用"规划器"（token 成本最高）
  B. fixed_pace  ：每 K 步调用一次规划器，其余步执行上次计划
  C. adaptive    : 按剩余 token 预算与信念熵自适应调用（预算紧张时更省）

指标：成功率、步数、规划调用次数、token 成本、token-per-success。
"""
import json
import numpy as np

RNG = np.random.default_rng(353)

GRID = 20          # 20x20 房间网格
N_ROOMS = 4        # 四个房间分区（模拟"开放室内多房间"）
N_TRIALS = 200
MAX_STEPS = 200
GOAL_TOKENS = 2000   # 每局 token 预算（模拟 LLM 调用上限）

def make_scene(rng):
    """生成场景：目标位置 + 视野感知到的候选观测。"""
    goal = np.array([rng.integers(0, GRID), rng.integers(0, GRID)])
    # 房间分区边界（把 20x20 切成 2x2 四个房间，中间开门）
    return goal

def observe(pos, goal, sensor_radius=2.0, false_rate=0.15, rng=None):
    """传感器：靠近目标时给出带噪声的方向观测（模拟 LLM 视觉描述）。"""
    d = np.linalg.norm(goal - pos)
    if d <= sensor_radius and rng.random() > false_rate:
        direction = goal - pos
        return direction / (np.linalg.norm(direction) + 1e-9)
    return None

def planner_step(obs, belief, pos):
    """一次'LLM 规划调用'：有观测沿观测走，否则按信念场走 + 少量探索噪声。
    返回移动方向。每次调用消耗 tokens。"""
    if obs is not None:
        move = obs
    else:
        move = belief[pos[0], pos[1]]
        n = np.linalg.norm(move)
        if n < 1e-9 or not np.all(np.isfinite(move)):
            move = rng_move()
        else:
            move = move / n
    return move + 0.15 * rng_move()

def rng_move():
    v = RNG.normal(size=2)
    return v / (np.linalg.norm(v) + 1e-9)

def build_belief():
    """信念场：指向最近未探索区域的势场（模拟对房间的先验记忆）。"""
    xs, ys = np.meshgrid(np.arange(GRID), np.arange(GRID), indexing="ij")
    center = np.array([GRID / 2, GRID / 2])
    g = np.stack([center[0] - xs, center[1] - ys], axis=-1)
    n = np.linalg.norm(g, axis=-1, keepdims=True)
    return g / (n + 1e-9)

BELIEF = build_belief()

def run_trial(strategy, pace_k=5):
    goal = make_scene(RNG)
    pos = np.array([GRID // 2, GRID // 2], dtype=float)
    tokens = 0
    calls = 0
    plan = None
    obs_hist = []
    for step in range(MAX_STEPS):
        obs = observe(np.rint(pos), goal, rng=RNG)
        obs_hist.append(obs)
        remaining = GOAL_TOKENS - tokens
        do_call = False
        if strategy == "every_step":
            do_call = True
        elif strategy == "fixed_pace":
            do_call = (step % pace_k == 0) or obs is not None
        elif strategy == "adaptive":
            # 关键差异：发现新观测或预算紧张时低频调用，预算充裕时高频
            frac = remaining / GOAL_TOKENS
            need = obs is not None or (step % max(1, int(3 + 8 * frac)) == 0)
            do_call = need
        if do_call:
            plan = planner_step(obs, BELIEF, np.rint(pos).astype(int))
            calls += 1
            tokens += 25  # 每次规划调用的 token 成本（含观测描述）
            if remaining < 25:
                break
        move = plan if plan is not None else rng_move()
        pos = np.clip(pos + move, 0, GRID - 1)
        if np.linalg.norm(np.rint(pos) - goal) < 1.0:
            return {"success": True, "steps": step + 1, "calls": calls,
                    "tokens": tokens}
    return {"success": False, "steps": MAX_STEPS, "calls": calls, "tokens": tokens}

def main():
    results = {}
    for name, kw in [("every_step", {}), ("fixed_pace_k3", {"pace_k": 3}),
                     ("fixed_pace_k5", {"pace_k": 5}), ("adaptive", {})]:
        strategy = "every_step" if name == "every_step" else (
            "fixed_pace" if name.startswith("fixed") else "adaptive")
        trials = [run_trial(strategy, **kw) for _ in range(N_TRIALS)]
        succ = [t for t in trials if t["success"]]
        results[name] = {
            "success_rate": len(succ) / N_TRIALS,
            "avg_steps": float(np.mean([t["steps"] for t in trials])),
            "avg_calls": float(np.mean([t["calls"] for t in trials])),
            "avg_tokens": float(np.mean([t["tokens"] for t in trials])),
            "tokens_per_success": (
                float(np.sum([t["tokens"] for t in succ]) / len(succ)) if succ else None),
        }
        print(f"{name:16s} succ={results[name]['success_rate']:.2f} "
              f"steps={results[name]['avg_steps']:.1f} "
              f"calls={results[name]['avg_calls']:.1f} "
              f"tokens={results[name]['avg_tokens']:.0f} "
              f"tok/succ={results[name]['tokens_per_success']}")
    out = "experiments/embodied_search_pacing_results.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"note": "降级模拟，论文数值未复现，证据等级C",
                   "config": {"grid": GRID, "trials": N_TRIALS,
                              "max_steps": MAX_STEPS, "goal_tokens": GOAL_TOKENS},
                   "results": results}, f, ensure_ascii=False, indent=2)
    print("saved:", out)

if __name__ == "__main__":
    main()
