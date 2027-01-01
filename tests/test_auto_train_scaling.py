"""青龙精神元多模态模型：自动调参、自动扩容编排器、开源数据清洗闸门测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.auto_adjust import AutoAdjustConfig, AutoAdjuster  # noqa: E402
from experiments.model_scaling import STAGE_PLAN, stage_by_name, upcycle_npz  # noqa: E402
import scripts.auto_train_to_3_5b as S  # noqa: E402
import scripts.clean_open_dataset_gate as C  # noqa: E402


def test_auto_adjuster_plateau_boosts_lr_kd_and_curriculum():
    cfg = AutoAdjustConfig(enabled=True, patience=2, curriculum_restart_steps=100)
    a = AutoAdjuster(cfg)
    v1 = {"val_loss": 2.8, "val_token_acc": 0.31, "mean_firing_rate": 0.4}
    e1 = a.on_eval(100, v1, train_loss=3.0, kd_enabled=True)
    assert e1["mode"] == "keep"
    assert a.state.lr_scale == 1.0
    # 两次没有提升 → 平台期提升学习率与蒸馏权重，并触发课程重启
    e2 = a.on_eval(200, v1, train_loss=3.0, kd_enabled=True)
    e3 = a.on_eval(300, v1, train_loss=3.0, kd_enabled=True)
    assert e3["mode"].startswith("plateau_boost")
    assert a.state.lr_scale > 1.0 and a.state.kd_scale > 1.0
    assert a.state.curriculum_restart_start == 300 and a.state.curriculum_restart_until == 400
    assert 0.35 <= a.curriculum_fraction(350) <= 1.0


def test_auto_adjuster_stabilizes_on_divergence_and_is_bounded():
    cfg = AutoAdjustConfig(enabled=True, patience=1, max_lr_scale=3.0, min_lr_scale=0.2)
    a = AutoAdjuster(cfg)
    a.on_eval(1, {"val_loss": 2.8, "val_token_acc": 0.31, "mean_firing_rate": 0.4}, 3.0)
    e = a.on_eval(2, {"val_loss": 4.0, "val_token_acc": 0.20, "mean_firing_rate": 0.4}, 3.0)
    assert e["mode"] == "stabilize"
    assert a.state.lr_scale < 1.0
    for i in range(30):
        a.on_eval(10 + i, {"val_loss": 9.0, "val_token_acc": 0.1, "mean_firing_rate": 0.0}, 9.0)
    assert a.state.lr_scale >= cfg.min_lr_scale - 1e-9
    assert a.state.lr_scale <= cfg.max_lr_scale + 1e-9


def test_auto_adjuster_overfit_regularizes():
    cfg = AutoAdjustConfig(enabled=True, patience=5)
    a = AutoAdjuster(cfg)
    a.on_eval(1, {"val_loss": 2.8, "val_token_acc": 0.31, "mean_firing_rate": 0.4}, 3.0)
    a.on_eval(2, {"val_loss": 2.95, "val_token_acc": 0.31, "mean_firing_rate": 0.4}, 2.5)
    assert a.state.lr_scale < 1.0
    assert a.state.kd_scale > 1.0
    assert a.state.wd_scale > 1.0


def test_upcycle_npz_shapes_and_forward(tmp_path):
    from experiments.spiking_transformer import SpikingLM
    small = dict(V=32, d=16, L=2, ff=32, heads=2, max_seq=32, attention_mode="dualgate",
                 local_context=True, homeostasis=True, learnable_lif=True)
    m = SpikingLM(**small)
    src = tmp_path / "small.npz"
    m.export_npz(src)
    target_cfg = {"vocab_size": 32, "d_model": 32, "n_layers": 3, "n_heads": 4,
                  "d_ff": 48, "max_seq": 32, "name": "test_small"}
    dst = tmp_path / "up.npz"
    info = upcycle_npz(src, dst, target_cfg, seed=7)
    assert dst.is_file() and info["new_layers"] == 3
    m2 = SpikingLM.from_npz(dst)
    assert m2.cfg["d_model"] == 32 and m2.cfg["n_layers"] == 3
    assert sum(p.numel() for p in m2.parameters()) > sum(p.numel() for p in m.parameters())
    ids = __import__("torch").randint(0, 32, (1, 8))
    out = m2(ids)
    assert out.shape == (1, 8, 32)
    assert bool(__import__("torch").isfinite(out).all())


def test_stage_plan_covers_3_5b_and_requires_hardware():
    names = [s["name"] for s in STAGE_PLAN]
    assert names[0] == "80m_lif" and names[-1] == "3_5b_lif"
    st = stage_by_name("3_5b_lif")
    assert 3.0e9 <= st["target_params"] <= 4.0e9
    assert st["requires_fsdp"] is True
    class A:
        force_backend = False
    ok, reason = S.hardware_available(st, A())
    assert ok is False and "FSDP" in reason
    ok2, _ = S.hardware_available(stage_by_name("80m_lif"), A())
    assert ok2 is True


def test_scheduler_build_notebook_and_dry_run(tmp_path):
    class A:
        state_dir = str(tmp_path)
        dry_run = True
        force_backend = False
        include_legacy = False
        kaggle_bin = "/bin/true"
    stage = stage_by_name("80m_lif")
    recipe = S.init_state(A())["recipe"]
    nb = S.build_notebook(stage, recipe, "start_checkpoint.npz", nproc=2)
    txt = json.dumps(nb, ensure_ascii=False)
    assert "train_spiking_80m_colab.py" in txt
    assert "start_checkpoint.npz" in txt
    assert "--auto-adjust" in txt
    # dry run one tick（禁用遗留 kernel，不联网）→ 生成计划但不提交
    st = S.init_state(A())
    st["legacy"] = []
    A.allow_network = False
    st["phase"] = "idle"
    S.tick(A(), st)
    assert st["phase"] == "submitted"
    assert st["active_kernel"]["status"] == "DRY_RUN"
    saved = json.loads((tmp_path / "state.json").read_text()) if (tmp_path / "state.json").exists() else None
    S.save_state(A(), st)
    saved = json.loads((tmp_path / "state.json").read_text())
    assert saved["recipe"]["auto_adjust"] == 1


def test_scheduler_adjust_recipe_cycles():
    stage = stage_by_name("80m_lif")
    r = S.init_state(type("A", (), {"state_dir": "/tmp"})())["recipe"]
    bad_report = {"val_token_acc": 0.30, "val_loss": 2.9, "ok": True}
    r1 = S.adjust_recipe(r, bad_report, 0.312, 1, stage)
    r2 = S.adjust_recipe(r1, bad_report, 0.312, 2, stage)
    r3 = S.adjust_recipe(r2, bad_report, 0.312, 3, stage)
    assert r1["lr"] != r["lr"] or r1["kd_alpha"] != r["kd_alpha"]
    assert r2["curriculum_steps"] == 0
    assert r3["auto_curriculum_restart"] == 900


def test_scheduler_finish_active_updates_best_and_promotes(monkeypatch, tmp_path):
    class A:
        state_dir = str(tmp_path)
        kaggle_bin = "/bin/true"
        allow_network = True
        dry_run = False
    st = S.init_state(A())
    st["legacy"] = []
    st["recipe"] = dict(st["recipe"])
    out_dir = tmp_path / "outputs" / "80m_lif_a1" / "out"
    out_dir.mkdir(parents=True)
    ckpt = out_dir / "best_ema_lif_80m.npz"
    ckpt.write_bytes(b"fake")
    report = {"ok": True, "selected_final": "ema", "gate_pass": True,
              "ema_val": {"val_loss": 1.9, "val_token_acc": 0.81, "mean_firing_rate": 0.4},
              "val": {"val_loss": 1.95, "val_token_acc": 0.80, "mean_firing_rate": 0.4}}
    (out_dir / "training_report.json").write_text(json.dumps(report), encoding="utf-8")
    called = {}
    monkeypatch.setattr(S, "promote_stage", lambda a, s, ckpt_hint=None: called.update(ckpt=ckpt_hint, s=s))
    st["active_kernel"] = {"slug": "x/y", "attempt": 1, "stage": "80m_lif", "out_dir": str(tmp_path / "outputs" / "80m_lif_a1"), "recipe": st["recipe"]}
    S.finish_active(A(), st, "KernelWorkerStatus.COMPLETE", 0, "")
    assert st["best_acc"] == pytest.approx(0.81)
    assert st["best_ckpt"] == str(ckpt)
    assert called.get("s") is st
    assert st["phase"] == "idle"


def test_clean_gate_filters_secrets_dup_lang_and_contamination(tmp_path):
    good = ("The quick brown fox jumps over the lazy dog while scientists study spiking neural networks "
            "and language models in 2026 with careful evaluation.")
    recs = [
        {"id": "1", "text": good, "lang": "en", "license": "CC-BY-4.0"},
        {"id": "2", "text": good, "lang": "en", "license": "CC-BY-4.0"},
        {"id": "3", "text": "<div>Contact me at a@b.com token sk-abcdefghijklmnopqrstuvwx</div>" + good, "lang": "en", "license": "CC-BY-4.0"},
        {"id": "4", "text": "short", "lang": "en", "license": "CC-BY-4.0"},
        {"id": "5", "text": "这是中文内容，长度足够长，用来测试语言脚本过滤，但是标注为英文就会被丢弃，因此应当触发语言不匹配过滤。" * 2, "lang": "en", "license": "CC-BY-4.0"},
    ]
    contam = C.ContaminationIndex([good])
    kept, stats, dropped = C.clean_records(recs, min_chars=50, max_chars=5000, contamination=contam)
    # good 命中评测污染，全部被过滤；验证统计键存在
    assert "drop_contamination" in stats
    assert stats["kept_docs"] == 0
    kept2, stats2, dropped2 = C.clean_records([recs[0]], min_chars=50, max_chars=5000)
    assert len(kept2) == 1
    cleaned_secret = C.clean_text(recs[2]["text"])
    assert "[EMAIL]" in cleaned_secret and "REDACTED_SECRET" in cleaned_secret and "<div>" not in cleaned_secret
    _, stats3, _ = C.clean_records([recs[0], recs[1]], min_chars=50, max_chars=5000)
    assert stats3["drop_exact_dup"] == 1
    _, stats4, _ = C.clean_records([recs[0], recs[4]], min_chars=50, max_chars=5000)
    assert stats4["drop_lang"] >= 1


def test_clean_gate_cli_writes_manifest(tmp_path):
    in_path = tmp_path / "raw.jsonl"
    good = ("Spiking neural models learn representations from text, images and audio through "
            "carefully cleaned open corpora and reproducible evaluation protocols.")
    lines = [json.dumps({"text": good, "lang": "en", "license": "CC0-1.0"}) for _ in range(2)]
    in_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_dir = tmp_path / "clean"
    rc = C.main(["--input", str(in_path), "--out-dir", str(out_dir), "--min-chars", "50"])
    assert (out_dir / "clean.jsonl.gz").is_file()
    man = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert man["stats"]["kept_docs"] == 1
    assert man["stats"]["drop_exact_dup"] == 1
    assert man["stats"]["passed"] is True


def test_fsdp_state_dict_export_roundtrip(tmp_path):
    from experiments.spiking_transformer import SpikingLM
    from scripts.train_spiking_scaled_fsdp import export_state_dict_to_npz
    m = SpikingLM(V=32, d=16, L=2, ff=32, heads=2, max_seq=32, attention_mode="dualgate",
                  local_context=True, homeostasis=True, learnable_lif=True)
    p = tmp_path / "roundtrip.npz"
    export_state_dict_to_npz(m.state_dict(), m.cfg, p, {"steps": 5})
    m2 = SpikingLM.from_npz(p)
    assert m2.cfg["d_model"] == 16 and m2.cfg["n_layers"] == 2 and m2.cfg.get("local_context")
    for (n1, p1), (n2, p2) in zip(m.named_parameters(), m2.named_parameters()):
        assert p1.shape == p2.shape, (n1, n2)
        assert bool(__import__("torch").allclose(p1.float(), p2.float(), atol=1e-5)), (n1, n2)


def test_clean_gate_license_variants():
    allow = C.LICENSE_OK_DEFAULT
    assert C.license_allowed("CC-BY-2.0-FR", allow)
    assert C.license_allowed("cc0-1.0", allow)
    assert not C.license_allowed("proprietary-all-rights-reserved", allow)
    assert not C.license_allowed("", allow)
