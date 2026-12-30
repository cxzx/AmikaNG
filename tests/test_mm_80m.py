"""80M reasoning + multimodal adapter tests (tiny CPU model, no fabricated metrics)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _tiny_backbone():
    ts = _load(ROOT / "experiments" / "torch_selflm.py", "test_torch_selflm")
    m = ts.TorchLM(V=860, d=32, L=1, ff=64, heads=4, max_seq=128, rope_base=10000.0)
    return ts, m


def test_mm_adapter_forward_and_export(tmp_path):
    mm = _load(ROOT / "experiments" / "mm_80m.py", "test_mm_80m")
    _ts, backbone = _tiny_backbone()
    tok_mod = _load(ROOT / "experiments" / "tokenizer.py", "test_tok80")
    tok = tok_mod.SelfTokenizer.load(str(ROOT / "experiments" / "amika80_tokenizer.json"))
    adapter = mm.Multimodal80MAdapter(d_model=32)
    model = mm.TorchMMModel(backbone, adapter)
    raw = mm.build_mm_dataset(1, 7, "val")
    tasks = {x["task"] for x in raw}
    assert {"image_color", "image_screen", "audio_pitch", "video_motion", "event",
            "depth_state", "thermal_state", "imu_state", "tactile_state", "env_state",
            "physio_state", "omni_av", "omni_screen_event",
            "industry_medical", "industry_industrial", "industry_finance",
            "industry_retail", "industry_agriculture", "industry_construction"} <= tasks
    data = mm.EncodedTaskData(raw, tok, 0)
    check_tasks = ("image_color", "audio_pitch", "video_motion", "event",
                   "depth_state", "thermal_state", "imu_state", "omni_av", "omni_screen_event",
                   "industry_medical", "industry_industrial", "industry_finance",
                   "industry_retail", "industry_agriculture", "industry_construction")
    for task in check_tasks:
        items = data.by_task[task][:2]
        p, a, media, lens = mm.collate_task(items)
        loss, logits = model.forward_loss(p, a, media, lens)
        assert torch.isfinite(loss)
        assert logits.shape[0] == 2
    out = tmp_path / "adapter.npz"
    adapter.export_npz(out, extra_meta={"gate_passed": False})
    loaded, meta = mm.Multimodal80MAdapter.from_npz(out)
    assert meta["kind"] == "amika80m_multimodal_adapter"
    assert sum(p.numel() for p in loaded.parameters()) == sum(p.numel() for p in adapter.parameters())


def test_reasoning_pairs_cover_categories():
    script = _load(ROOT / "scripts" / "build_80m_dataset.py", "test_build80")
    pairs = script.synthetic_reasoning_pairs()
    text = "\n".join(q + a for q, a, _ in pairs)
    assert len(pairs) > 700
    assert "等于多少" in text and "def add" in text and "下一个数" in text
    assert any(src == 4 for _, _, src in pairs)
