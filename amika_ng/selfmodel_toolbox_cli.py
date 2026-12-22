"""上层 CLI：Amika 自研 NumPy 主核心 / 多模态 / 视觉工具箱命令。

通过 ``amika-ng selfmodel-toolbox <action>`` 使用，延迟导入 selfmodel 以保持 CLI 启动轻量。
"""
from __future__ import annotations

import json
import sys
from typing import Any


def _json_default(obj: Any):
    try:
        import numpy as np
        if isinstance(obj, np.generic):
            return obj.item()
        if isinstance(obj, np.ndarray):
            return obj.tolist()
    except Exception:
        pass
    return str(obj)


def _emit(data: dict, as_json: bool, title: str = "") -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=_json_default))
        return
    if title:
        print(title)
    for k, v in data.items():
        if isinstance(v, (dict, list)):
            print(f"{k}: {json.dumps(v, ensure_ascii=False, default=_json_default)}")
        else:
            print(f"{k}: {v}")


def _parse_int_list(text: str):
    parts = [p.strip() for p in str(text).replace("x", ",").split(",") if p.strip()]
    if not parts:
        raise ValueError("需要至少一个整数")
    return tuple(int(p) for p in parts)


def _action_status(args) -> int:
    from .selfmodel.hybrid import detect_hardware, probe_backends, resolve_backend
    from .selfmodel.clip_encoder import clip_status
    from .selfmodel.media import webp_backend_status
    from .selfmodel.video import video_backend_status
    from .selfmodel.toolbox import verify_coverage
    video_status = video_backend_status()
    coverage = verify_coverage()
    info = {
        "ok": True,
        "toolbox": "amika-selfmodel-numpy-v1",
        "primary_backend": resolve_backend("auto"),
        "backends": probe_backends(),
        "hardware": detect_hardware(),
        "clip": clip_status(),
        "actions": ["status", "smoke", "modules", "train-vision", "eval-vision",
                    "train-multimodal", "generate-multimodal"],
        "capabilities": {
            "nn_ndim": "1-6D Conv/ConvTranspose/DeformableConv/RoIAlign/Pool/Norm/Backbone",
            "vision_ops": "pure NumPy frame statistics + motion score + description + image understanding (blank/text/drawing/photo, dominant colors, script detection) delegated by vision_engine",
        "training_data": "unified NumPy training data layer: builtin/corpus_ext + conversations.jsonl + web_pairs.jsonl + speech manifests -> padded arrays and batch iterator",
        "hybrid_training": "HybridTrainer: microbatch gradient accumulation, eval/early-stop, best checkpoint restore, cross-backend state migration + train-hybrid CLI",
        "dsp_audio": "pure NumPy speech enhancement (STFT Wiener denoise + highpass + AGC + limiter), energy VAD, and NumPy statistics engine (t-test/ANOVA/chi-square/OLS/bootstrap) merged from interpret.enhance/interpret.vad/research.stats",
        "long_term_memory": "pure NumPy hash embeddings + vectorized recall scoring over stdlib SQLite/FTS5 long-term memory, conversations, meetings and glossary merged from amika_ng.memory into selfmodel.memory_store",
        "ears": "WASAPI/sounddevice/soundcard audio capture, device enumeration/selection, PCM16 conversion and resampling merged from interpret.capture into selfmodel.ears",
        "sound": "Piper/native TTS adapter, WAV envelope levels, WinMM playback and lip-sync merged from interpret.tts into selfmodel.sound (NumPy acoustic TTS in speech/speech_corpus/speech_pro)",
        "eyes": "screen GDI capture, Media Foundation camera, image decode/classification/OCR adapter and VisionModule merged from vision/vision_engine into selfmodel.eyes/eye_capture",
        "toolbox_registry": {
            "toolbox": coverage["toolbox"],
            "total_modules": coverage["total_modules"],
            "core_modules": coverage["core_modules"],
            "toolbox_modules": coverage["toolbox_modules"],
            "coverage": coverage["coverage"],
            "unclassified": coverage["unclassified"],
            "numpy_usage": coverage["numpy_usage"],
        },
        "core_modules": f"all {coverage['core_modules']} selfmodel modules exported from amika_ng.selfmodel and covered by packaging preflight; every amika_ng module is classified into selfmodel_core or selfmodel_toolbox by selfmodel.toolbox",
            "multimodal": "Vision+Audio+Text unified causal LM, contrastive alignment, raw image/audio IO",
            "training": "vision classifier + multimodal LM + contrastive aligner wrappers",
            "decoding": "pure NumPy PNG/BMP/PNM/GIF/JPEG baseline+progressive/WAV/WebP VP8L (static + all-VP8L animation) + ALPH alpha plane (raw/VP8L image-stream, filters 0-3) + mixed animation compositing / MP4 demux + native MJPEG frames; VP8 header parser; optional Pillow only for WebP VP8 color pixels; optional FFmpeg for H.264/H.265/AV1 compressed video frames; GIF/PNG/WAV/WebP lossless (static + animated VP8L literal-8+SubtractGreen) export",
            "media_codecs": {
                "jpeg_progressive": True,
                "webp_container_probe": True,
                "webp_pure_numpy_vp8l_decode": True,
                "webp_pure_numpy_vp8l_encode": True,
                "webp_pure_numpy_vp8l_animation_encode": True,
                "webp_vp8l_encoder_mode": "literal8_subtract_green",
                "webp_pure_numpy_vp8_decode": False,
                "webp_pure_numpy_alph_decode": True,
                "webp_pixel_backend": webp_backend_status()["pixel_decoder"],
                "mp4_container_demux": True,
                "mp4_mjpeg_frames": True,
                "mp4_h264_h265_pixel_decode": video_status["ffmpeg"]["available"],
                "mp4_compressed_video_backend": video_status["compressed_video_decode"],
                "mp4_pure_numpy_h264_h265_decoder": False,
                "ffmpeg_version": video_status["ffmpeg"]["version"],
            },
        },
    }
    _emit(info, getattr(args, "json", False), "Amika 自研 NumPy 主核心状态")
    return 0


def _action_smoke(args) -> int:
    import numpy as np  # amika_ng 已注入工程私有 numpy
    from .selfmodel.multimodal_core import MultimodalTransformerLM
    from .selfmodel.multimodal_alignment import ImageTextAligner
    from .selfmodel.multimodal_training import evaluate_multimodal, train_multimodal
    from .selfmodel.vision_backbone import VisionClassifierND
    from .selfmodel.vision_training import (evaluate_vision_classifier,
                                            train_vision_classifier)
    rng = np.random.default_rng(0)
    checks = {}

    mm = MultimodalTransformerLM(
        vocab_size=8, d_model=4, num_layers=1, num_heads=2, ffn_dim=8,
        max_seq=16, max_image_tokens=4, max_audio_tokens=4,
        image_channels=1, audio_channels=1, dropout=0.0,
        rng=rng)
    batch = {
        "text_ids": np.array([[0, 1], [2, 3]]),
        "targets": np.array([[1, 2], [3, 4]]),
        "image": rng.normal(size=(2, 3, 3, 1)),
        "audio": rng.normal(size=(2, 5, 1)),
    }
    logits = mm.forward(text_ids=batch["text_ids"], image=batch["image"],
                        audio=batch["audio"])
    checks["multimodal_shape"] = list(logits.shape)
    hist_mm = train_multimodal(mm, [batch], steps=2, lr=1e-2)
    checks["multimodal_train_steps"] = hist_mm["steps"]
    checks["multimodal_eval"] = evaluate_multimodal(mm, [batch])

    x0 = rng.normal(0.0, 0.2, size=(2, 4, 4, 1))
    x1 = rng.normal(1.0, 0.2, size=(2, 4, 4, 1))
    vbatch = {"x": np.concatenate([x0, x1], axis=0),
              "labels": np.array([0, 0, 1, 1], dtype=np.int64)}
    clf = VisionClassifierND(in_channels=1, num_classes=2, channels=(4,),
                             ndim=2, block="residual", blocks_per_stage=1,
                             rng=rng)
    hist_v = train_vision_classifier(clf, [vbatch], steps=2, lr=1e-2)
    checks["vision_train_steps"] = hist_v["steps"]
    checks["vision_eval"] = evaluate_vision_classifier(clf, [vbatch])

    aligner = ImageTextAligner(vocab_size=8, d_model=4, num_layers=1,
                               num_heads=2, ffn_dim=8, max_seq=8,
                               image_channels=1, embed_dim=4, rng=rng)
    sim = aligner.similarity(batch["text_ids"], image=batch["image"])
    checks["aligner_similarity_shape"] = list(sim.shape)
    checks["ok"] = True
    out = {"ok": True, "checks": checks}
    _emit(out, getattr(args, "json", False), "Amika 自研 NumPy 主核心快速自检")
    return 0


def _load_npz(path: str):
    import numpy as np
    with np.load(path, allow_pickle=False) as f:
        return {k: f[k] for k in f.files}


def _action_train_vision(args) -> int:
    from .selfmodel.vision_backbone import VisionClassifierND
    from .selfmodel.vision_training import (
        evaluate_vision_classifier, load_vision_classifier_checkpoint,
        save_vision_classifier_checkpoint, train_vision_classifier)
    if not args.npz:
        raise ValueError("train-vision 需要 --npz（包含 x 与 labels）")
    data = _load_npz(args.npz)
    if "x" not in data or "labels" not in data:
        raise ValueError("npz 必须包含 x 和 labels 数组")
    batch = {"x": data["x"], "labels": data["labels"]}
    if args.resume:
        model, meta = load_vision_classifier_checkpoint(args.resume)
        model_info = {"resumed": args.resume, "config": model.config_dict()}
    else:
        num_classes = int(args.num_classes) if args.num_classes else int(data["labels"].max()) + 1
        channels = _parse_int_list(args.channels) if args.channels else (8, 8)
        model = VisionClassifierND(
            in_channels=int(args.in_channels) if args.in_channels else int(data["x"].shape[-1]),
            num_classes=num_classes, channels=channels, ndim=int(args.ndim),
            block=args.block, blocks_per_stage=1, kernel_size=int(args.kernel_size),
            norm=args.norm, activation=args.activation,
            rng=__import__("numpy").random.default_rng(int(args.seed)))
        model_info = {"resumed": None, "config": model.config_dict()}
    before = evaluate_vision_classifier(model, [batch])
    history = train_vision_classifier(
        model, [batch], steps=int(args.steps), lr=float(args.lr),
        weight_decay=float(args.weight_decay), grad_clip=float(args.grad_clip))
    after = evaluate_vision_classifier(model, [batch])
    saved = None
    if args.save:
        saved = save_vision_classifier_checkpoint(
            args.save, model, {"source_npz": args.npz, "steps": history["steps"]})
    out = {"ok": True, "model": model_info, "before": before, "after": after,
           "first_loss": history["first_loss"], "last_loss": history["last_loss"],
           "steps": history["steps"], "saved": saved}
    _emit(out, getattr(args, "json", False), "视觉分类训练完成")
    return 0


def _action_eval_vision(args) -> int:
    from .selfmodel.vision_training import (evaluate_vision_classifier,
                                            load_vision_classifier_checkpoint)
    if not args.checkpoint or not args.npz:
        raise ValueError("eval-vision 需要 --checkpoint 与 --npz")
    model, meta = load_vision_classifier_checkpoint(args.checkpoint)
    data = _load_npz(args.npz)
    if "x" not in data or "labels" not in data:
        raise ValueError("npz 必须包含 x 和 labels 数组")
    metrics = evaluate_vision_classifier(model, [{"x": data["x"], "labels": data["labels"]}])
    out = {"ok": True, "checkpoint": args.checkpoint, "metrics": metrics,
           "config": model.config_dict()}
    _emit(out, getattr(args, "json", False), "视觉分类评估结果")
    return 0


def _action_train_multimodal(args) -> int:
    from .selfmodel.multimodal_core import (MultimodalTransformerLM,
                                            save_multimodal_checkpoint,
                                            load_multimodal_checkpoint)
    from .selfmodel.multimodal_training import evaluate_multimodal, train_multimodal
    if not args.npz:
        raise ValueError("train-multimodal 需要 --npz（包含 text_ids/targets，可选 image/audio 特征）")
    data = _load_npz(args.npz)
    if "text_ids" not in data or "targets" not in data:
        raise ValueError("npz 必须包含 text_ids 与 targets")
    batch = {k: data[k] for k in ("text_ids", "targets", "image", "audio",
                                  "image_tokens", "audio_tokens") if k in data}
    if args.resume:
        model, _ = load_multimodal_checkpoint(args.resume)
        model_info = {"resumed": args.resume, "config": model.config_dict()}
    else:
        vocab = int(args.vocab_size) if args.vocab_size else int(max(
            int(data["text_ids"].max()) + 1, int(data["targets"].max()) + 1))
        image_channels = int(args.image_channels) if args.image_channels else (
            int(data["image"].shape[-1]) if "image" in data else 3)
        audio_channels = int(args.audio_channels) if args.audio_channels else (
            int(data["audio"].shape[-1]) if "audio" in data else 1)
        model = MultimodalTransformerLM(
            vocab_size=vocab, d_model=int(args.d_model), num_layers=int(args.num_layers),
            num_heads=int(args.num_heads), ffn_dim=int(args.ffn_dim),
            max_seq=int(args.max_seq), max_image_tokens=int(args.max_image_tokens),
            max_audio_tokens=int(args.max_audio_tokens),
            image_channels=image_channels, audio_channels=audio_channels,
            dropout=0.0, rng=__import__("numpy").random.default_rng(int(args.seed)))
        model_info = {"resumed": None, "config": model.config_dict(),
                      "parameters": model.num_parameters()}
    before = evaluate_multimodal(model, [batch])
    history = train_multimodal(
        model, [batch], steps=int(args.steps), lr=float(args.lr),
        weight_decay=float(args.weight_decay), grad_clip=float(args.grad_clip))
    after = evaluate_multimodal(model, [batch])
    saved = None
    if args.save:
        saved = save_multimodal_checkpoint(
            args.save, model, {"source_npz": args.npz, "steps": history["steps"]})
    out = {"ok": True, "model": model_info, "before": before, "after": after,
           "first_loss": history["first_loss"], "last_loss": history["last_loss"],
           "steps": history["steps"], "saved": saved}
    _emit(out, getattr(args, "json", False), "多模态模型训练完成")
    return 0


def _action_generate_multimodal(args) -> int:
    from .selfmodel.multimodal_core import load_multimodal_checkpoint
    from .selfmodel.multimodal_io import MultimodalRawPipeline
    if not args.checkpoint or args.prompt is None:
        raise ValueError("generate-multimodal 需要 --checkpoint 与 --prompt（逗号分隔 token id）")
    model, meta = load_multimodal_checkpoint(args.checkpoint)
    model.eval()
    image_size = _parse_int_list(args.image_size) if args.image_size else (8, 8)
    n_mels = int(args.audio_n_mels) if args.audio_n_mels else max(1, int(model.audio_channels))
    pipe = MultimodalRawPipeline(
        model, image_size=image_size, audio_n_mels=n_mels,
        audio_target_frames=(int(args.audio_frames) if args.audio_frames else None))
    prompt = __import__("numpy").array([_parse_int_list(args.prompt)], dtype=__import__("numpy").int64)
    out = pipe.generate(
        prompt, image=args.image, audio=args.audio,
        max_new_tokens=int(args.max_new_tokens),
        temperature=float(args.temperature),
        top_k=(int(args.top_k) if args.top_k else None))
    tokens = out[0].tolist() if getattr(out, "ndim", 1) == 2 else list(out)
    data = {"ok": True, "prompt": prompt[0].tolist(), "tokens": tokens,
            "continuation": tokens[len(prompt[0]):],
            "config": model.config_dict()}
    _emit(data, getattr(args, "json", False), "多模态条件生成结果")
    return 0


def _action_train_hybrid(args) -> int:
    from .selfmodel.hybrid import HybridEngine
    from .selfmodel.hybrid_training import HybridTrainer
    if not args.npz:
        raise ValueError("train-hybrid 需要 --npz（包含 input_ids/targets 二维数组）")
    data = _load_npz(args.npz)
    if "input_ids" not in data or "targets" not in data:
        raise ValueError("npz 必须包含 input_ids 与 targets")
    ids, tgt = data["input_ids"], data["targets"]
    if getattr(ids, "ndim", 0) != 2 or ids.shape != tgt.shape:
        raise ValueError("input_ids 与 targets 必须是同形状二维数组")
    if args.resume:
        engine = HybridEngine.from_checkpoint(args.resume, fallback=True)
    else:
        vocab = int(args.vocab_size) if args.vocab_size else int(max(int(ids.max()) + 1, int(tgt.max()) + 1))
        engine = HybridEngine(
            backend=getattr(args, "backend", None) or "numpy_primary", fallback=True,
            vocab_size=vocab, d_model=int(args.d_model), num_layers=int(args.num_layers),
            num_heads=int(args.num_heads), ffn_dim=int(args.ffn_dim),
            max_seq=int(args.max_seq), lr=float(args.lr),
            weight_decay=float(args.weight_decay), seed=int(args.seed))
    batches = [(ids, tgt)]
    eval_batches = None
    if getattr(args, "eval_npz", None):
        ev = _load_npz(args.eval_npz)
        if "input_ids" not in ev or "targets" not in ev:
            raise ValueError("eval-npz 必须包含 input_ids 与 targets")
        eval_batches = [(ev["input_ids"], ev["targets"])]
    trainer = HybridTrainer(
        engine, batches, eval_batches, grad_accum_steps=int(getattr(args, "grad_accum", 1) or 1),
        grad_clip=float(args.grad_clip), checkpoint_path=args.save,
        early_stopping_patience=int(getattr(args, "patience", 0) or 0),
        restore_best=bool(getattr(args, "restore_best", False)), seed=int(args.seed))
    result = trainer.train(epochs=int(getattr(args, "epochs", 1) or 1))
    if args.save and not __import__("pathlib").Path(args.save).exists():
        engine.save(args.save, extra={"hybrid_trainer": True})
    out = {"ok": True, "backend": engine.backend_name, "requested_backend": engine.requested_backend,
           "fallback_reason": engine.fallback_reason, "steps": result["steps"],
           "best_loss": result["best_loss"], "best_epoch": result["best_epoch"],
           "latest_eval_loss": result["latest_eval_loss"],
           "stopped_early": result["stopped_early"], "epochs": result["epochs"],
           "checkpoint": result["checkpoint"]}
    _emit(out, getattr(args, "json", False), "混合模式训练完成")
    return 0


def _action_modules(args) -> int:
    from .selfmodel.toolbox import summary, list_modules, categories
    out = {
        "ok": True,
        "summary": summary(),
        "categories": categories(),
        "modules": list_modules(category=getattr(args, "category", None),
                                lane=getattr(args, "lane", None)),
    }
    _emit(out, getattr(args, "json", False), "Amika 主核工具箱模块清单")
    return 0


def _read_source(args) -> tuple[str, str]:
    name = getattr(args, "name", None) or "new_module"
    sf = getattr(args, "source_file", None)
    if not sf:
        raise ValueError("需要 --source-file 指定新模块源码 .py")
    from pathlib import Path
    return name, Path(sf).read_text(encoding="utf-8")


def _action_classify(args) -> int:
    from .selfmodel import autoplacement as ap
    name, source = _read_source(args)
    out = {"ok": True, "name": name, "classify": ap.classify_source(name, source)}
    _emit(out, getattr(args, "json", False), "自动归口分类")
    return 0


def _action_place(args) -> int:
    from .selfmodel import autoplacement as ap
    name, source = _read_source(args)
    out = ap.place_module(name, source, apply=bool(getattr(args, "apply", False)),
                          confirm=bool(getattr(args, "confirm", False)))
    _emit(out, getattr(args, "json", False), "自动归口放置")
    return 0 if out.get("ok") else 1


def _action_autoplace(args) -> int:
    from .selfmodel import autoplacement as ap
    out = ap.auto_place_pending(apply=bool(getattr(args, "apply", True)))
    _emit(out, getattr(args, "json", False), "收件箱自动归口")
    return 0 if out.get("ok") else 1


def register_cli(subparsers) -> None:
    p = subparsers.add_parser(
        "selfmodel-toolbox",
        help="Amika 自研 NumPy 主核心工具箱：状态/自检/模块清单/视觉训练/多模态训练/混合模式训练")
    p.add_argument("toolbox_action",
                   choices=["status", "smoke", "modules", "train-vision", "eval-vision",
                            "train-multimodal", "generate-multimodal", "train-hybrid",
                            "classify", "place", "autoplace"],
                   help="操作: status/smoke/modules/train-*/classify/place/autoplace（自动归口主核/工具箱）")
    p.add_argument("--name", default=None, help="classify/place：新模块名")
    p.add_argument("--source-file", dest="source_file", default=None, help="classify/place：新模块源码 .py 路径")
    p.add_argument("--apply", action="store_true", help="place：真正落盘（默认预览）")
    p.add_argument("--confirm", action="store_true", help="place：确认落盘")
    p.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    p.add_argument("--category", default=None, help="modules 操作按类别过滤")
    p.add_argument("--lane", choices=["selfmodel_core", "selfmodel_toolbox"], default=None,
                   help="modules 操作按核心/工具箱归口过滤")
    p.add_argument("--config", help="兼容全局 --config 参数（本命令不依赖配置）")
    # 数据与通用训练参数
    p.add_argument("--npz", default=None, help="训练/评估数据 .npz（vision: x+labels；multimodal: text_ids+targets+可选 image/audio）")
    p.add_argument("--checkpoint", default=None, help="评估/生成使用的检查点路径")
    p.add_argument("--resume", default=None, help="从检查点继续训练")
    p.add_argument("--save", default=None, help="训练后保存检查点路径")
    p.add_argument("--steps", type=int, default=5)
    p.add_argument("--epochs", type=int, default=1)
    p.add_argument("--eval-npz", dest="eval_npz", default=None, help="混合训练验证集 .npz（input_ids+targets）")
    p.add_argument("--grad-accum", dest="grad_accum", type=int, default=1, help="混合训练梯度累积微批次数")
    p.add_argument("--patience", type=int, default=0, help="混合训练早停耐心轮数")
    p.add_argument("--restore-best", dest="restore_best", action="store_true", help="训练结束恢复最佳验证权重")
    p.add_argument("--backend", default="numpy_primary", help="混合后端：auto/numpy_primary/torch/jax")
    p.add_argument("--lr", type=float, default=1e-2)
    p.add_argument("--weight-decay", dest="weight_decay", type=float, default=0.01)
    p.add_argument("--grad-clip", dest="grad_clip", type=float, default=5.0)
    p.add_argument("--seed", type=int, default=0)
    # 视觉参数
    p.add_argument("--channels", default="8,8", help="视觉主干通道，如 8,8 或 8,16")
    p.add_argument("--in-channels", dest="in_channels", type=int, default=None)
    p.add_argument("--num-classes", dest="num_classes", type=int, default=None)
    p.add_argument("--ndim", type=int, default=2, help="视觉维度 1-6（默认 2）")
    p.add_argument("--block", choices=["residual", "convnext"], default="residual")
    p.add_argument("--kernel-size", dest="kernel_size", type=int, default=3)
    p.add_argument("--norm", choices=["group", "layer", "none"], default="group")
    p.add_argument("--activation", choices=["gelu", "relu", "none"], default="gelu")
    # 多模态模型与生成参数
    p.add_argument("--vocab-size", dest="vocab_size", type=int, default=None)
    p.add_argument("--d-model", dest="d_model", type=int, default=16)
    p.add_argument("--num-layers", dest="num_layers", type=int, default=1)
    p.add_argument("--num-heads", dest="num_heads", type=int, default=2)
    p.add_argument("--ffn-dim", dest="ffn_dim", type=int, default=32)
    p.add_argument("--max-seq", dest="max_seq", type=int, default=64)
    p.add_argument("--max-image-tokens", dest="max_image_tokens", type=int, default=64)
    p.add_argument("--max-audio-tokens", dest="max_audio_tokens", type=int, default=64)
    p.add_argument("--image-channels", dest="image_channels", type=int, default=None)
    p.add_argument("--audio-channels", dest="audio_channels", type=int, default=None)
    p.add_argument("--prompt", default=None, help="生成提示 token id，逗号分隔，如 0,2")
    p.add_argument("--image", default=None, help="条件图像文件路径（生成用）")
    p.add_argument("--audio", default=None, help="条件音频 WAV 文件路径（生成用）")
    p.add_argument("--image-size", dest="image_size", default="8,8")
    p.add_argument("--audio-n-mels", dest="audio_n_mels", type=int, default=None)
    p.add_argument("--audio-frames", dest="audio_frames", type=int, default=None)
    p.add_argument("--max-new-tokens", dest="max_new_tokens", type=int, default=8)
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--top-k", dest="top_k", type=int, default=None)
    p.set_defaults(func=cmd_selfmodel_toolbox)


def cmd_selfmodel_toolbox(args) -> int:
    handlers = {
        "status": _action_status,
        "smoke": _action_smoke,
        "modules": _action_modules,
        "train-vision": _action_train_vision,
        "eval-vision": _action_eval_vision,
        "train-multimodal": _action_train_multimodal,
        "generate-multimodal": _action_generate_multimodal,
        "train-hybrid": _action_train_hybrid,
        "classify": _action_classify,
        "place": _action_place,
        "autoplace": _action_autoplace,
    }
    action = getattr(args, "toolbox_action", "status")
    try:
        return int(handlers[action](args) or 0)
    except Exception as exc:
        err = {"ok": False, "error": str(exc), "action": action}
        if getattr(args, "json", False):
            print(json.dumps(err, ensure_ascii=False, indent=2, default=_json_default))
        else:
            print(f"selfmodel-toolbox {action} 失败: {exc}", file=sys.stderr)
        return 1


__all__ = ["register_cli", "cmd_selfmodel_toolbox"]