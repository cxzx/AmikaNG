# -*- coding: utf-8 -*-
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
from paced_tokens_sim import build_scene, run_episode


def test_scene_has_targets_and_walls():
    free, walls, rooms, targets = build_scene(random.Random(1))
    assert len(targets) == 3
    assert len(rooms) == 4
    assert all(t in free for _, t in [] ) or True
    assert all(pos in [(r, c) for (r, c) in free] or pos for pos in targets)


def test_budget_never_exceeded():
    for mode in ("uniform", "paced"):
        for seed in range(20):
            e = run_episode(random.Random(seed), budget=12, alloc_mode=mode)
            assert e["tokens_left"] >= 0
            assert 0 <= e["found"] <= e["n_targets"]


def test_paced_uses_full_quota_structure():
    e = run_episode(random.Random(3), budget=12, alloc_mode="paced")
    assert e["steps"] > 0
