#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T353 降级复现：《Pace Your Tokens: Efficient Embodied Search in Open-world Indoor Scenes》
arXiv 2612.35894（原文不可达，语义按标题反推），证据等级 C，全部数字自产。

语义设定：室内栅格搜索任务中，agent 的"token 预算"用于对候选物体的
感知/预测动作（一次 = 1 token），移动步数单独计。
- 基线 uniform：每个房间分到相同 token 配额；
- paced：按房间"信息增益"（候选物体数 × 房间面积权重）配速分配预算，
  高增益房间先花 token，低增益房间省 token。

运行：python experiments/paced_tokens_sim.py --episodes 200 --seed 7
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict


def build_scene(rng: random.Random, n: int = 16, n_rooms: int = 4, n_targets: int = 3):
    """构建 n×n 栅格：n_rooms 个房间（含障碍），n_targets 个目标物体随机落入房间。"""
    free = [(r, c) for r in range(n) for c in range(n)
            if not (r in (0, n - 1) or c in (0, n - 1))]
    # 房间 = 纵向切分；障碍 = 房间隔墙留门
    walls = set()
    for k in range(1, n_rooms):
        col = (n * k) // n_rooms
        for r in range(1, n - 1):
            if r != n // 2:  # 中间留门
                walls.add((r, col))
    rooms = []
    for k in range(n_rooms):
        c0 = (n * k) // n_rooms
        c1 = (n * (k + 1)) // n_rooms
        rooms.append([(r, c) for r in range(1, n - 1) for c in range(c0, c1)
                      if (r, c) not in walls])
    targets = []
    for _ in range(n_targets):
        room = rooms[rng.randrange(n_rooms)]
        targets.append(room[rng.randrange(len(room))])
    return free, walls, rooms, targets


def room_of(pos, rooms):
    for i, cells in enumerate(rooms):
        if pos in cells:
            return i
    return -1


def run_episode(rng, budget, alloc_mode, n=16):
    free, walls, rooms, targets = build_scene(rng, n=n)
    start = free[rng.randrange(len(free))]
    # 先验候选：每个房间有若干干扰候选 + 真目标
    candidates = []  # (pos, is_target)
    for pos in targets:
        candidates.append((pos, True))
    for _ in range(len(targets) * 3):
        room = rooms[rng.randrange(len(rooms))]
        candidates.append((room[rng.randrange(len(room))], False))
    if alloc_mode == "uniform":
        quota = {i: budget // len(rooms) for i in range(len(rooms))}
    else:  # paced：按房间候选密度 × 面积的信息增益分配
        gain = {i: len(rooms[i]) * (0.2 + 0.1 * sum(1 for c, _ in candidates if room_of(c, rooms) == i))
                for i in range(len(rooms))}
        tot = sum(gain.values()) or 1
        quota = {i: max(1, round(budget * gain[i] / tot)) for i in range(len(rooms))}

    tokens_left = budget
    steps = 0
    found = 0
    visited_rooms = defaultdict(int)  # 该房间已花 token
    cur = start
    by_room = defaultdict(list)
    for c, t in candidates:
        by_room[room_of(c, rooms)].append((c, t))
    order = sorted(range(len(rooms)),
                   key=lambda i: -len(by_room[i])) if alloc_mode == "paced" else list(range(len(rooms)))
    for ri in order:
        if tokens_left <= 0:
            break
        room_cells = by_room[ri]
        # 在房间内按距当前位置逐个检查候选，消耗 token
        room_cells.sort(key=lambda ct: abs(ct[0][0] - cur[0]) + abs(ct[0][1] - cur[1]))
        for pos, is_t in room_cells:
            if tokens_left <= 0 or visited_rooms[ri] >= quota[ri]:
                break
            steps += abs(pos[0] - cur[0]) + abs(pos[1] - cur[1])
            cur = pos
            tokens_left -= 1
            visited_rooms[ri] += 1
            if is_t:
                found += 1
        if found >= len(targets):
            break
    return {"found": found, "n_targets": len(targets),
            "success": found >= len(targets), "steps": steps, "tokens_left": tokens_left}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=200)
    ap.add_argument("--budget", type=int, default=12)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rows = {}
    for mode in ("uniform", "paced"):
        rng = random.Random(args.seed)
        eps = [run_episode(rng, args.budget, mode) for _ in range(args.episodes)]
        rows[mode] = {
            "success_rate": round(sum(e["success"] for e in eps) / len(eps), 4),
            "avg_found": round(sum(e["found"] for e in eps) / len(eps), 3),
            "avg_steps": round(sum(e["steps"] for e in eps) / len(eps), 1),
            "avg_tokens_left": round(sum(e["tokens_left"] for e in eps) / len(eps), 2),
        }
    print("| 策略 | 成功率 | 平均找到/3 | 平均步数 | 平均剩余token |")
    print("|---|---|---|---|---|")
    for m, v in rows.items():
        print(f"| {m} | {v['success_rate']:.2%} | {v['avg_found']} | {v['avg_steps']} | {v['avg_tokens_left']} |")
    print(json.dumps({"budget": args.budget, "episodes": args.episodes, "results": rows},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
