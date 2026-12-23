#!/usr/bin/env python3
"""打包前预检：确认自研 NumPy 主核心 / 多模态 / 视觉工具箱在打包环境中可导入并可运行。"""
from __future__ import annotations

import argparse
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED_FILES = [
    "amika_ng/selfmodel/__init__.py",
    "amika_ng/selfmodel/tokenizer.py",
    "amika_ng/selfmodel/model.py",
    "amika_ng/selfmodel/backend.py",
    "amika_ng/selfmodel/brain.py",
    "amika_ng/selfmodel/corpus.py",
    "amika_ng/selfmodel/corpus_ext.py",
    "amika_ng/selfmodel/train.py",
    "amika_ng/selfmodel/evolve.py",
    "amika_ng/selfmodel/distill.py",
    "amika_ng/selfmodel/teacher.py",
    "amika_ng/selfmodel/speech.py",
    "amika_ng/selfmodel/speech_corpus.py",
    "amika_ng/selfmodel/speech_asr.py",
    "amika_ng/selfmodel/asr_decode.py",
    "amika_ng/selfmodel/speech_capture.py",
    "amika_ng/selfmodel/speech_eval.py",
    "amika_ng/selfmodel/speech_harmonic.py",
    "amika_ng/selfmodel/speech_pro.py",
    "amika_ng/selfmodel/nn.py",
    "amika_ng/selfmodel/hybrid.py",
    "amika_ng/selfmodel/native_ops.py",
    "amika_ng/selfmodel/ndcore.py",
    "amika_ng/selfmodel/persona.py",
    "amika_ng/selfmodel/hybrid_training.py",
    "amika_ng/selfmodel/compat.py",
    "amika_ng/selfmodel/blocks.py",
    "amika_ng/selfmodel/deformable.py",
    "amika_ng/selfmodel/roi_align.py",
    "amika_ng/selfmodel/roi_align3d.py",
    "amika_ng/selfmodel/roi_align_nd.py",
    "amika_ng/selfmodel/vision_backbone.py",
    "amika_ng/selfmodel/vision_training.py",
    "amika_ng/selfmodel/vision_ops.py",
    "amika_ng/selfmodel/audio_enhance.py",
    "amika_ng/selfmodel/audio_vad.py",
    "amika_ng/selfmodel/stats_core.py",
    "amika_ng/selfmodel/stats_meta.py",
    "amika_ng/selfmodel/training_data.py",
    "amika_ng/selfmodel/memory_store.py",
    "amika_ng/selfmodel/ears.py",
    "amika_ng/selfmodel/sound.py",
    "amika_ng/selfmodel/eyes.py",
    "amika_ng/selfmodel/eye_capture.py",
    "amika_ng/selfmodel/toolbox.py",
    "amika_ng/selfmodel/multimodal.py",
    "amika_ng/selfmodel/multimodal_core.py",
    "amika_ng/selfmodel/multimodal_alignment.py",
    "amika_ng/selfmodel/multimodal_training.py",
    "amika_ng/selfmodel/multimodal_io.py",
    "amika_ng/selfmodel/generative_decoders.py",
    "amika_ng/selfmodel/generative_pipeline.py",
    "amika_ng/selfmodel/clip_encoder.py",
    "amika_ng/selfmodel/media.py",
    "amika_ng/selfmodel/webp_lossless.py",
    "amika_ng/selfmodel/webp_alpha.py",
    "amika_ng/selfmodel/video.py",
    "amika_ng/selfmodel/capabilities.py",
    "amika_ng/selfmodel/scaling.py",
    "amika_ng/selfmodel/inference_runtime.py",
    "amika_ng/selfmodel/humanize_toolbox.py",
    "amika_ng/selfmodel/design_taste_toolbox.py",
    "amika_ng/selfmodel/industry_experts.py",
    "amika_ng/selfmodel_toolbox_cli.py",
]

REQUIRED_MODULES = [
    "amika_ng.selfmodel",
    "amika_ng.selfmodel.tokenizer",
    "amika_ng.selfmodel.model",
    "amika_ng.selfmodel.backend",
    "amika_ng.selfmodel.brain",
    "amika_ng.selfmodel.corpus",
    "amika_ng.selfmodel.corpus_ext",
    "amika_ng.selfmodel.train",
    "amika_ng.selfmodel.evolve",
    "amika_ng.selfmodel.distill",
    "amika_ng.selfmodel.teacher",
    "amika_ng.selfmodel.speech",
    "amika_ng.selfmodel.speech_corpus",
    "amika_ng.selfmodel.speech_asr",
    "amika_ng.selfmodel.asr_decode",
    "amika_ng.selfmodel.speech_capture",
    "amika_ng.selfmodel.speech_eval",
    "amika_ng.selfmodel.speech_harmonic",
    "amika_ng.selfmodel.speech_pro",
    "amika_ng.selfmodel.nn",
    "amika_ng.selfmodel.hybrid",
    "amika_ng.selfmodel.hybrid_training",
    "amika_ng.selfmodel.compat",
    "amika_ng.selfmodel.blocks",
    "amika_ng.selfmodel.deformable",
    "amika_ng.selfmodel.roi_align",
    "amika_ng.selfmodel.roi_align3d",
    "amika_ng.selfmodel.roi_align_nd",
    "amika_ng.selfmodel.vision_backbone",
    "amika_ng.selfmodel.vision_training",
    "amika_ng.selfmodel.vision_ops",
    "amika_ng.selfmodel.audio_enhance",
    "amika_ng.selfmodel.audio_vad",
    "amika_ng.selfmodel.stats_core",
    "amika_ng.selfmodel.stats_meta",
    "amika_ng.selfmodel.training_data",
    "amika_ng.selfmodel.memory_store",
    "amika_ng.selfmodel.ears",
    "amika_ng.selfmodel.sound",
    "amika_ng.selfmodel.eyes",
    "amika_ng.selfmodel.eye_capture",
    "amika_ng.selfmodel.toolbox",
    "amika_ng.selfmodel.multimodal",
    "amika_ng.selfmodel.multimodal_core",
    "amika_ng.selfmodel.multimodal_alignment",
    "amika_ng.selfmodel.multimodal_training",
    "amika_ng.selfmodel.multimodal_io",
    "amika_ng.selfmodel.generative_decoders",
    "amika_ng.selfmodel.generative_pipeline",
    "amika_ng.selfmodel.clip_encoder",
    "amika_ng.selfmodel.media",
    "amika_ng.selfmodel.webp_lossless",
    "amika_ng.selfmodel.webp_alpha",
    "amika_ng.selfmodel.video",
    "amika_ng.selfmodel.capabilities",
    "amika_ng.selfmodel.scaling",
    "amika_ng.selfmodel.inference_runtime",
    "amika_ng.selfmodel.humanize_toolbox",
    "amika_ng.selfmodel.design_taste_toolbox",
    "amika_ng.selfmodel.industry_experts",
    "amika_ng.selfmodel_toolbox_cli",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true", help="同时运行小型烟雾自检")
    args = parser.parse_args()

    missing = [p for p in REQUIRED_FILES if not (ROOT / p).is_file()]
    if missing:
        print("缺少自研主核心文件: " + ", ".join(missing), file=sys.stderr)
        return 1
    import amika_ng  # noqa: F401
    for mod in REQUIRED_MODULES:
        __import__(mod)

    import amika_ng.selfmodel_toolbox_cli as tb
    parser2 = argparse.ArgumentParser()
    sub = parser2.add_subparsers(dest="command")
    tb.register_cli(sub)

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = tb.cmd_selfmodel_toolbox(parser2.parse_args(
            ["selfmodel-toolbox", "status", "--json"]))
    status = json.loads(buf.getvalue())
    if rc != 0 or not status.get("ok"):
        print("selfmodel-toolbox status 失败", file=sys.stderr)
        return 1
    from amika_ng.selfmodel.toolbox import verify_coverage
    coverage = verify_coverage()
    if not coverage.get("ok"):
        print("主核工具箱模块归口覆盖失败: " + json.dumps(coverage, ensure_ascii=False),
              file=sys.stderr)
        return 1
    if args.smoke:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = tb.cmd_selfmodel_toolbox(parser2.parse_args(
                ["selfmodel-toolbox", "smoke", "--json"]))
        smoke = json.loads(buf.getvalue())
        if rc != 0 or not smoke.get("ok"):
            print("selfmodel-toolbox smoke 失败", file=sys.stderr)
            return 1
    print(f"selfmodel packaging preflight OK: {len(REQUIRED_FILES)} files, "
          f"primary={status.get('primary_backend')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

