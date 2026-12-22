"""功能/模块自动归口放置机制测试（0.42.0）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from amika_ng.selfmodel import autoplacement as ap
from amika_ng.selfmodel import toolbox as tb

CORE_SRC = '''"""数值算子示例。"""
import numpy as np


def kernel(x):
    return np.dot(np.asarray(x), np.eye(4))


def forward(x):
    h = np.tanh(kernel(x))
    return np.exp(h) / np.exp(h).sum()


def loss(pred, target):
    return float(np.mean((pred - target) ** 2))


def grad(pred, target):
    return 2 * (pred - target) / pred.size


def train_step(w, x, y, lr=0.01):
    g = grad(forward(np.dot(x, w)), y)
    return w - lr * g
'''

UI_SRC = '''"""桌宠窗口示例。"""
import tkinter as tk


def show_pet():
    root = tk.Tk()
    label = tk.Label(root, text="pet")
    label.pack()
    root.mainloop()


def render_window():
    return "window"
'''

TORCH_SRC = '''"""外部后端适配示例。"""
import torch


def backend_forward(x):
    return torch.relu(x)
'''


def test_classify_core_numpy():
    cls = ap.classify_source("demo_ops", CORE_SRC)
    assert cls["lane"] == tb.CORE_LANE
    assert cls["category"].startswith("selfmodel_core")
    assert cls["score"] > 0


def test_classify_ui_toolbox():
    cls = ap.classify_source("demo_pet_ui", UI_SRC)
    assert cls["lane"] == tb.TOOLBOX_LANE
    assert cls["category"] == "ui_companion"


def test_classify_external_ml_forced_toolbox():
    cls = ap.classify_source("demo_backend", TORCH_SRC)
    assert cls["lane"] == tb.TOOLBOX_LANE
    assert cls["category"] == "backends"


def test_place_preview_no_write(tmp_path):
    res = ap.place_module("demo_ops", CORE_SRC, root=tmp_path)
    assert res["ok"] and res["preview"] and not res["placed"]
    assert not (tmp_path / "selfmodel" / "demo_ops.py").exists()


def test_place_core_and_toolbox(tmp_path):
    r1 = ap.place_module("demo_ops", CORE_SRC, root=tmp_path, apply=True, confirm=True)
    assert r1["ok"] and r1["placed"]
    assert (tmp_path / "selfmodel" / "demo_ops.py").is_file()
    r2 = ap.place_module("demo_pet_ui", UI_SRC, root=tmp_path, apply=True, confirm=True)
    assert r2["ok"] and r2["placed"]
    assert (tmp_path / "demo_pet_ui.py").is_file()


def test_place_syntax_gate(tmp_path):
    res = ap.place_module("bad_mod", "def broken(:\n", root=tmp_path, apply=True, confirm=True)
    assert not res["ok"] and not res["placed"]
    assert not (tmp_path / "bad_mod.py").exists()


def test_place_backup_and_rollback_on_write_fail(tmp_path, monkeypatch):
    cfg = {"state_dir": str(tmp_path / "state")}
    ap.place_module("demo_ops", CORE_SRC, config=cfg, root=tmp_path, apply=True, confirm=True)
    target = tmp_path / "selfmodel" / "demo_ops.py"
    old = target.read_text(encoding="utf-8")

    import os as _os
    real_replace = _os.replace

    def fail_replace(src, dst):
        if str(dst).endswith("demo_ops.py"):
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(_os, "replace", fail_replace)
    res = ap.place_module("demo_ops", CORE_SRC + "\n# v2\n", config=cfg, root=tmp_path,
                          apply=True, confirm=True)
    assert not res["ok"]
    assert target.read_text(encoding="utf-8") == old  # 已回滚到旧版本


def test_auto_place_pending_inbox(tmp_path, monkeypatch):
    cfg = {"state_dir": str(tmp_path / "state")}
    inbox = ap.inbox_dir(cfg)
    (inbox / "auto_ops.py").write_text(CORE_SRC, encoding="utf-8")
    (inbox / "auto_ui.py").write_text(UI_SRC, encoding="utf-8")
    (inbox / "auto_bad.py").write_text("def x(:\n", encoding="utf-8")
    real = ap.place_module
    sandbox = tmp_path / "pkg"

    def fake(name, source, **kw):
        kw["root"] = sandbox
        return real(name, source, **kw)

    monkeypatch.setattr(ap, "place_module", fake)
    res = ap.auto_place_pending(cfg, apply=True)
    assert res["processed"] == 3
    placed = {r["name"]: r for r in res["results"]}
    assert placed["auto_ops"]["placed"] and placed["auto_ops"]["lane"] == tb.CORE_LANE
    assert placed["auto_ui"]["placed"] and placed["auto_ui"]["lane"] == tb.TOOLBOX_LANE
    assert not placed["auto_bad"]["placed"]
    assert (inbox / "placed" / "auto_ops.py").is_file()
    assert (inbox / "failed" / "auto_bad.py").is_file()


def test_history_records(tmp_path):
    cfg = {"state_dir": str(tmp_path / "state")}
    ap.place_module("hist_ops", CORE_SRC, config=cfg, root=tmp_path / "pkg", apply=True, confirm=True)
    rows = ap.history(cfg)
    assert rows and rows[-1]["name"] == "hist_ops"
    assert rows[-1]["lane"] == tb.CORE_LANE