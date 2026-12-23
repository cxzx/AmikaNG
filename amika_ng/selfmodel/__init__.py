"""Amika 自研 AI 模型（0.11.0）：原创实现的小型语言模型 + 互补大脑 + 自进化。

  * tokenizer  — 原创字节级 BPE 分词器（JSON 存取）
  * model      — 原创 NumPy decoder-only Transformer（RMSNorm/RoPE/因果注意力/GELU/权重共享，
                  手写反向传播 + AdamW + KV Cache 采样），不含任何开源模型代码
  * corpus     — 原创种子对话语料 + 运行时对话收集
  * train      — 从零训练 / 续训 / 固定验证集评估 / 早停
  * backend    — SelfModelBackend：接入 ProviderRouter 的自研模型后端（amika-tiny-1）
  * brain      — AmikaBrain：自研模型 ↔ 本地大模型互补（complement / own / remote）
  * evolve     — 自进化：数据续训转正/回滚、代码改进提案沙盒测试、自科研驱动
  * distill    — 教师蒸馏（0.13.0）：教师数据导入/清洗/主题合成 → 写入语料 → 续训 → 验证/回滚
"""
from .tokenizer import SelfTokenizer, SPECIALS, END_ID, USER_ID, ASSISTANT_ID, SYS_ID, BASE_VOCAB
from .model import SelfLM, AdamW, DEFAULT_MODEL_CONFIG, IGNORE_INDEX
from .backend import SelfModelBackend, MODEL_ID, clean_answer
from .brain import AmikaBrain, looks_coherent, should_try_self
from . import corpus, train, evolve, distill, speech, speech_corpus, nn, hybrid, compat, multimodal_core
from . import tokenizer, model, backend, brain
from . import asr_decode, corpus_ext, multimodal, speech_asr, speech_capture, speech_eval
from . import audio_enhance, audio_vad, speech_harmonic, speech_pro, stats_core, stats_meta, teacher, training_data, vision_ops, memory_store, toolbox
from . import humanize_toolbox, design_taste_toolbox, industry_experts
from .memory_store import HashingEmbedder, MemoryStore, utcnow
from .toolbox import summary as toolbox_summary, load as toolbox_load, list_modules as toolbox_list_modules
from . import ears, sound, eyes, eye_capture
from .ears import (AudioDevice, CaptureError, CaptureUnavailable, list_input_devices,
                   list_loopback_devices, select_device, device_summary, capture_blocks)
from .sound import PiperTts, TtsError, TtsUnavailable, normalize_lang, clean_text, wav_levels, play_wav
from .eyes import (VisionEngineError, DecodedImage, decode_bytes as decode_image_bytes,
                   load_image as load_vision_image, analyze_image, describe_image,
                   format_analysis, make_test_image)
from .eye_capture import (VisionError, VisionUnavailable, ImageFrame, capture_screen,
                          list_cameras, CameraGrabber, analyze_frame, motion_score,
                          VisionModule as EyeVisionModule)
from .hybrid_training import HybridTrainer, make_text_batches, split_text_pairs
from . import media, generative_decoders, clip_encoder, generative_pipeline, deformable, video, webp_lossless, webp_alpha
from . import multimodal_alignment, multimodal_training, multimodal_io
from .deformable import (DeformableConvND, DeformableConv1D, DeformableConv2D,
                         DeformableConv3D, DeformableConv4D, DeformableConv5D,
                         DeformableConv6D)
from .roi_align import RoIAlign2D, DeformableRoIAlign2D
from .roi_align3d import RoIAlign3D, DeformableRoIAlign3D
from .roi_align_nd import (RoIAlignND, DeformableRoIAlignND,
                           RoIAlign4D, RoIAlign5D, RoIAlign6D,
                           DeformableRoIAlign4D, DeformableRoIAlign5D,
                           DeformableRoIAlign6D)
from .blocks import ResidualBlockND, ConvNeXtBlockND
from .vision_backbone import VisionBackboneND, VisionClassifierND
from .vision_training import (train_vision_classifier, evaluate_vision_classifier,
                              save_vision_classifier_checkpoint,
                              load_vision_classifier_checkpoint)
from .cleanroom_layers import ManifoldHyperConnection, GatedDeltaNet, EngramMemory
from .nn import (Tensor, as_tensor, TransformerLM, TransformerBlock, LSTM, SiTUGLU, DepthAttention,
                 ConvND, Conv3D, Conv4D, Conv5D, Conv6D, MaxPoolND, AvgPoolND,
                 ConvTransposeND, ConvTranspose1D, ConvTranspose2D, ConvTranspose3D,
                 ConvTranspose4D, ConvTranspose5D, ConvTranspose6D, UpsampleND,
                 GroupNorm, InstanceNorm, AdaptiveAvgPoolND, AdaptiveMaxPoolND,
                 save_checkpoint, load_checkpoint)
from .hybrid import HybridEngine, NumpyBackend, probe_backends, resolve_backend
from .compat import (TorchCompatBackend, JaxCompatBackend, to_torch_state_dict,
                     from_torch_state_dict, to_jax_pytree, from_jax_pytree)
from .multimodal_core import (VisionEncoder, AudioEncoder, MultimodalTransformerLM,
                              save_multimodal_checkpoint, load_multimodal_checkpoint)
from .multimodal_alignment import (TextEncoderForAlignment, ContrastiveAligner,
                                   ImageTextAligner, AudioTextAligner,
                                   train_contrastive_aligner,
                                   save_aligner_checkpoint, load_aligner_checkpoint)
from .multimodal_training import (train_multimodal, evaluate_multimodal,
                                  generate_multimodal)
from .multimodal_io import (resize_image_bilinear, prepare_image, prepare_audio,
                            MultimodalRawPipeline)
from .multimodal_bridge import MultimodalBridge, load_bridge_from_config
from .p1_runtime import P1RuntimeLM, DEFAULT_P1_CONFIG
from .generative_decoders import (Upsample2D, Sigmoid, ImageDecoder, VideoDecoder,
                                  AudioUpsample1D, AudioDecoder)
from .generative_pipeline import (ImageEncoder, ImageAutoencoder,
                                  save_image_autoencoder_checkpoint,
                                  load_image_autoencoder_checkpoint,
                                  AudioAutoencoder, save_audio_autoencoder_checkpoint,
                                  load_audio_autoencoder_checkpoint,
                                  train_audio_decoder, decode_audio_tokens_to_wav,
                                  TextToImageModel, save_text_to_image_checkpoint,
                                  load_text_to_image_checkpoint, train_decoder,
                                  decode_tokens_to_png, decode_video_tokens_to_gif)
from .clip_encoder import CLIPVisionEncoder, clip_status, load_safetensors
from .media import (load_image, load_audio, save_png, save_gif, load_gif,
                    log_mel_spectrogram, decode_jpeg_bytes, decode_webp_bytes,
                    decode_webp_frames, probe_webp_bytes, webp_backend_status,
                    save_wav, mel_to_waveform)
from .webp_lossless import (
    decode_vp8l_payload,
    encode_vp8l_payload,
    encode_webp_lossless_bytes,
    save_webp_lossless,
    encode_webp_animation_bytes,
    save_webp_animation,
)
from .webp_alpha import decode_webp_alpha, parse_alph_header, inspect_vp8_bytes
from .video import (demux_mp4_bytes, inspect_mp4_bytes, decode_mp4_frames,
                    decode_mp4_first_frame, ffmpeg_backend_status,
                    video_backend_status)
from .speech import AmikaSpeech, SelfSpeechTts, speech_status, train_speech_model
from .speech_corpus import AmikaSpeechMel, SelfSpeechTtsV3, mel_speech_status, train_mel_speech, build_demo_corpus
from .audio_enhance import AudioEnhancer, build_enhancer, analyze_pcm, float_frames_to_pcm16, DEFAULT_ENHANCE
from .audio_vad import EnergyVad, SileroOnnxVad, VadError, read_wav_pcm16
from .stats_core import (describe, one_sample_ttest, welch_ttest, paired_ttest, anova_oneway,
                         chi_square, pearson, spearman, ols, bootstrap_ci, cohen_d, auto_test,
                         norm_ppf, t_cdf, f_sf)
from .stats_meta import (pool_effects, format_meta, forest_text, multiple_comparisons,
                         format_multiple, mann_whitney_u, wilcoxon_signed_rank,
                         kruskal_wallis, simulate_two_means, simulate_correlation,
                         format_sim, chi2_sf)
from .training_data import (TRAINING_DATA_SCHEMA, collect_text_pairs, encode_text_pairs,
                            iter_text_batches, collect_speech_records,
                            all_training_data_summary, text_data_summary, speech_data_summary)
from .vision_ops import (COLOR_NAMES, nearest_color, analyze_rgb_array,
                         analyze_frame_rgb, motion_score_arrays,
                         motion_score_rgb, describe_stats,
                         IMAGE_COLOR_NAMES, nearest_image_color, hex_color, quant_key,
                         sample_pixels, dominant_colors, detect_scripts,
                         analyze_image_arrays)

__all__ = [
    "SelfTokenizer", "SPECIALS", "END_ID", "USER_ID", "ASSISTANT_ID", "SYS_ID", "BASE_VOCAB",
    "SelfLM", "AdamW", "DEFAULT_MODEL_CONFIG", "IGNORE_INDEX",
    "SelfModelBackend", "MODEL_ID", "clean_answer", "AmikaBrain", "looks_coherent", "should_try_self",
    "corpus", "train", "evolve", "distill", "speech", "speech_corpus", "nn", "Tensor", "as_tensor",
    "TransformerLM", "TransformerBlock", "LSTM", "SiTUGLU", "DepthAttention", "ManifoldHyperConnection",
    "GatedDeltaNet", "EngramMemory", "ConvND", "Conv3D", "Conv4D",
    "Conv5D", "Conv6D", "MaxPoolND", "AvgPoolND",
    "ConvTransposeND", "ConvTranspose1D", "ConvTranspose2D", "ConvTranspose3D",
    "ConvTranspose4D", "ConvTranspose5D", "ConvTranspose6D", "UpsampleND",
    "GroupNorm", "InstanceNorm", "AdaptiveAvgPoolND", "AdaptiveMaxPoolND",
    "save_checkpoint", "load_checkpoint",
    "hybrid", "HybridEngine", "NumpyBackend", "probe_backends", "resolve_backend",
    "compat", "TorchCompatBackend", "JaxCompatBackend", "to_torch_state_dict",
    "from_torch_state_dict", "to_jax_pytree", "from_jax_pytree",
    "multimodal_core", "VisionEncoder", "AudioEncoder", "MultimodalTransformerLM",
    "save_multimodal_checkpoint", "load_multimodal_checkpoint",
    "multimodal_alignment", "TextEncoderForAlignment", "ContrastiveAligner",
    "ImageTextAligner", "AudioTextAligner", "train_contrastive_aligner",
    "save_aligner_checkpoint", "load_aligner_checkpoint",
    "multimodal_training", "train_multimodal", "evaluate_multimodal",
    "generate_multimodal",
    "multimodal_io", "resize_image_bilinear", "prepare_image", "prepare_audio",
    "MultimodalRawPipeline",
    "media", "webp_lossless", "webp_alpha", "generative_decoders", "clip_encoder", "generative_pipeline",
    "deformable", "DeformableConvND", "DeformableConv1D", "DeformableConv2D",
    "DeformableConv3D", "DeformableConv4D", "DeformableConv5D", "DeformableConv6D",
    "roi_align", "RoIAlign2D", "DeformableRoIAlign2D",
    "roi_align3d", "RoIAlign3D", "DeformableRoIAlign3D",
    "roi_align_nd", "RoIAlignND", "DeformableRoIAlignND",
    "RoIAlign4D", "RoIAlign5D", "RoIAlign6D",
    "DeformableRoIAlign4D", "DeformableRoIAlign5D", "DeformableRoIAlign6D",
    "blocks", "ResidualBlockND", "ConvNeXtBlockND",
    "vision_backbone", "VisionBackboneND", "VisionClassifierND",
    "vision_training", "train_vision_classifier", "evaluate_vision_classifier",
    "save_vision_classifier_checkpoint", "load_vision_classifier_checkpoint",
    "Upsample2D", "Sigmoid", "ImageDecoder", "VideoDecoder",
    "ImageEncoder", "ImageAutoencoder", "save_image_autoencoder_checkpoint",
    "load_image_autoencoder_checkpoint",
    "AudioUpsample1D", "AudioDecoder", "AudioAutoencoder",
    "save_audio_autoencoder_checkpoint", "load_audio_autoencoder_checkpoint",
    "train_audio_decoder", "decode_audio_tokens_to_wav",
    "TextToImageModel", "save_text_to_image_checkpoint", "load_text_to_image_checkpoint",
    "train_decoder", "decode_tokens_to_png", "decode_video_tokens_to_gif",
    "CLIPVisionEncoder", "clip_status", "load_safetensors", "decode_jpeg_bytes",
    "decode_webp_bytes", "decode_webp_frames", "probe_webp_bytes", "webp_backend_status",
    "decode_vp8l_payload", "encode_vp8l_payload", "encode_webp_lossless_bytes", "save_webp_lossless", "encode_webp_animation_bytes", "save_webp_animation", "decode_webp_alpha", "parse_alph_header", "inspect_vp8_bytes",
    "video", "demux_mp4_bytes", "inspect_mp4_bytes", "decode_mp4_frames",
    "decode_mp4_first_frame", "ffmpeg_backend_status", "video_backend_status",
    "load_image", "load_audio", "save_png", "save_gif", "load_gif", "log_mel_spectrogram",
    "mel_to_waveform", "save_wav",
    "AmikaSpeech", "SelfSpeechTts", "speech_status", "train_speech_model",
    "AmikaSpeechMel", "SelfSpeechTtsV3", "mel_speech_status", "train_mel_speech", "build_demo_corpus",
    "tokenizer", "model", "backend", "brain", "asr_decode", "corpus_ext", "multimodal",
    "speech_asr", "speech_capture", "speech_eval", "speech_harmonic", "speech_pro", "teacher",
    "vision_ops", "COLOR_NAMES", "nearest_color", "analyze_rgb_array", "analyze_frame_rgb",
    "motion_score_arrays", "motion_score_rgb", "describe_stats",
    "IMAGE_COLOR_NAMES", "nearest_image_color", "hex_color", "quant_key",
    "sample_pixels", "dominant_colors", "detect_scripts", "analyze_image_arrays",
    "audio_enhance", "audio_vad", "stats_core", "stats_meta", "AudioEnhancer", "build_enhancer", "analyze_pcm",
    "float_frames_to_pcm16", "pool_effects", "format_meta", "forest_text", "multiple_comparisons",
    "format_multiple", "mann_whitney_u", "wilcoxon_signed_rank", "kruskal_wallis",
    "simulate_two_means", "simulate_correlation", "format_sim", "chi2_sf",
    "hybrid_training", "HybridTrainer", "make_text_batches", "split_text_pairs",
    "DEFAULT_ENHANCE", "EnergyVad", "SileroOnnxVad", "VadError", "read_wav_pcm16",
    "describe", "one_sample_ttest", "welch_ttest", "paired_ttest", "anova_oneway",
    "chi_square", "pearson", "spearman", "ols", "bootstrap_ci", "cohen_d", "auto_test",
    "norm_ppf", "t_cdf", "f_sf",
    "training_data", "TRAINING_DATA_SCHEMA", "collect_text_pairs", "encode_text_pairs",
    "iter_text_batches", "collect_speech_records", "all_training_data_summary",
    "text_data_summary", "speech_data_summary",
    "memory_store", "HashingEmbedder", "MemoryStore", "utcnow",
    "ears", "sound", "eyes", "eye_capture",
    "AudioDevice", "CaptureError", "CaptureUnavailable", "list_input_devices",
    "list_loopback_devices", "select_device", "device_summary", "capture_blocks",
    "PiperTts", "TtsError", "TtsUnavailable", "normalize_lang", "clean_text",
    "wav_levels", "play_wav",
    "VisionEngineError", "DecodedImage", "decode_image_bytes", "load_vision_image",
    "analyze_image", "describe_image", "format_analysis", "make_test_image",
    "VisionError", "VisionUnavailable", "ImageFrame", "capture_screen", "list_cameras",
    "CameraGrabber", "analyze_frame", "motion_score", "EyeVisionModule",
    "toolbox", "toolbox_summary", "toolbox_load", "toolbox_list_modules",
]
