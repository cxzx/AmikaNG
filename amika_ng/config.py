"""配置加载：JSON 文件 + 内置默认值，字段缺失时用默认值补齐。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULT_CONFIG = {
    "server": {
        "host": "127.0.0.1",
        "port": 5800,
    },
    "local": {
        "enabled": True,
        "model_dir": "models",            # 自动扫描该目录下所有 .gguf，可自由选择
        "model_path": "",                 # 可选：额外指定一个 GGUF 文件（可留空）
        "model_id": "",                   # 可选：显式指定文件的模型 id
        "active_model": "",               # 可选：默认激活的模型 id（留空用目录中第一个）
        "n_ctx": 4096,
        "n_threads": 0,          # 0 = 自动（CPU 核数 - 1）
        "n_batch": 512,
        "kv_cache_type": "f16",  # f16 / q8_0 / q4_0（q8_0 / q4_0 更省显存，需要较新的 llama.cpp）
        "vram_reserve_mb": 600,  # 留给系统、桌面合成、驱动的显存
        "compute_overhead_mb": 256,  # 推理计算缓冲区预留
    },
    "providers": [
        {"name": "amika-super", "type": "amika_super"},
    ],
    "memory": {
        "enabled": True,
        "db_path": "data/amika_ng.db",
        "embedding": {"engine": "hashing", "dim": 256},
        # 网关侧长期记忆：每轮对话自动落库，下轮按相关度召回注入（见 amika_ng/chat_memory.py）
        "chat": {
            "enabled": True,        # 关掉即完全不注入、不写入
            "top_k": 5,             # 每轮最多注入几条记忆
            "max_chars": 900,       # 注入文本的字符上限
            "write_turns": True,    # 是否把对话写进记忆库
            "min_user_chars": 4,    # 用户消息短于这个长度不检索也不写入
            "min_score": 0.22,      # 召回分数下限，低于它的不注入
            "max_content_chars": 800,  # 单轮对话入库时的截断长度
        },
    },
    "longdoc": {
        "enabled": True,
        "store_dir": "data/longdoc",       # 文档索引目录（每篇文档独立 chunk/meta）
        "chunk_size": 900,                 # 每块约字符数
        "chunk_overlap": 150,              # 相邻块重叠字符数
        "top_k": 5,                        # 检索返回块数
        "max_context_chars": 6000,         # 注入问答/写作的上下文上限
        "context_switch_tokens": 6000,     # 估算 token 超过阈值时切换长上下文模型
        "long_context_model": "",          # 可选：远端大上下文模型名（例如 gpt-4.1 / gemini-2.5-pro / qwen-long）
        "max_summary_chars": 3000,
        "retrieval_mode": "hybrid",        # hybrid（BM25 + 本地向量）/ bm25 / vector
        "vector_weight": 0.35,             # 混合检索中向量分数权重
        "embedding_dim": 384,              # 本地哈希向量维度
    },
    "books": {
        "enabled": True,                   # 5000 本书级本地书库（SQLite 磁盘索引）
        "index_path": "data/books/index.sqlite3",  # 单文件索引（书表/块表/书级画像倒排）
        "chunk_size": 900,                 # 每块约字符数
        "chunk_overlap": 150,              # 相邻块重叠字符数
        "profile_terms": 400,              # 每本书进入书级倒排的高频画像词数（总行数≈书数×该值）
        "candidates": 8,                   # 阶段1粗筛后进入阶段2块级精排的候选书数
        "top_k": 5,                        # 检索返回块数
        "max_context_chars": 6000,         # 注入问答的上下文上限
        "capacity_target_books": 5000,     # 容量设计目标（统计里给出按当前均值推算的倒排行数/体积）
    },
    "storage": {
        "enabled": True,                   # 磁盘探测 + 目标盘空间不足时自动换盘保存
        "min_free_gb": 2.0,                # 目标路径所在盘剩余空间低于该值(GB)即触发换盘
        "reserve_gb": 0.5,                 # 候选盘至少保留的余量(GB)
        "fallback_root": "AmikaNGData",    # 换盘后在其它盘根目录创建的目录名（其下按用途建子目录）
        "search_roots": [],                # 可选：优先尝试的根目录列表，例如 ["D:\\", "E:\\"]；空=按剩余空间自动选
    },
    "attachments": {
        "enabled": True,                   # 文件上传：本地文件/目录/图片/文档/音视频/网络直链/data URL
        "store_dir": "data/attachments",   # 附件库目录（经磁盘守卫，空间不足自动换盘）
        "max_file_mb": 200,                # 单个本地文件大小上限
        "max_download_mb": 300,            # 单个网络下载大小上限
        "max_text_chars": 6000,            # 注入对话的附件上下文总字符预算
        "max_store_text_chars": 2000000,   # 文档正文最多保存字符数（超出截断）
        "max_files_kept": 500,             # 附件库最多保留文件数（超出淘汰最旧）
        "allow_network": True,             # 允许下载 http(s) 直链
        "timeout_s": 30,
    },
    "localapps": {
        "enabled": True,                   # 本机软件探测/启动/打开；缺软件时经 winget/choco 自动安装
        "cache_ttl_s": 86400,              # 软件探测结果缓存秒数
        "allow_install": True,             # 允许自动安装缺失软件（False 时只提示不安装）
        "install_timeout_s": 1800,         # 单次自动安装超时
    },
    "maker": {
        "enabled": True,                   # 自研内容生成器：DOCX/XLSX/PPTX/PDF/SVG/MD/HTML 零依赖直写
        "output_dir": "output/maker",      # 生成文件默认输出目录（经磁盘守卫，空间不足自动换盘）
        "open_after": False,               # 生成后是否用本机软件打开
        "pdf_auto_install": True,          # 生成 PDF 缺 reportlab 时自动 pip 安装
    },
    "business": {
        "enabled": True,                   # 商业能力：盈亏平衡/定价/现金流/预测/BP/经营台账/主动经营
        "ledger_path": "data/business/ledger.sqlite3",  # 经营台账 SQLite（经磁盘守卫）
        "currency": "¥",
        "proactive": {
            "enabled": True,               # 0.21.0：主动做生意（扫描机会/风险 → 行动清单/话术草稿/经营日报）
            "auto_restock": False,         # 默认只出计划与草稿；true 时仍需 CLI --execute --confirm 或工具 execute+confirm
            "low_stock_threshold": 5.0,    # 低库存阈值（stock ≤ 该值触发补货提醒）
            "stale_customer_days": 21,     # 客户超过该天数未下单触发回访提醒
            "restock_cover_days": 14,      # 补货建议覆盖天数（结合近 30 天日均销量）
            "plan_dir": "data/business/proactive",   # 日报/草稿/journal.jsonl 输出目录
        },
    },
    "plugin_hub": {
        "enabled": True,                   # DSH 插件市场镜像（api.dsh-plugin.org 公开目录）与技能吸收
        "api_base": "https://api.dsh-plugin.org",
        "lang": "zh",
        "cache_ttl_s": 86400,              # 目录缓存秒数（离线时回退旧缓存）
        "timeout_s": 90,
    },
    "coding_skills": {
        "enabled": True,                  # 启用随程序收编的技能库（Matt Pocock + 设计/故事/语音/图像/技能发现）
        "auto_inject": True,              # 识别到编程/创作任务时自动把匹配技能注入系统提示词
        "max_inject_chars": 9000,         # 自动注入预算（字符），显式 /技能 调用可到 24000
        "max_skills": 2,                  # 一次自动注入最多带几个技能
        "custom_dir": "data/custom_skills",  # 通过 skills find/install 安装的自定义技能目录
        "extra_dirs": [],                 # 额外技能目录（子目录内放 SKILL.md 即可）
    },
    "voice_studio": {
        "enabled": True,
        "base_url": "http://127.0.0.1:3900",  # VoiceStudio 本地后端（OpenAI 兼容 + MCP）
        "api_key": "",
        "api_key_env": "VOICESTUDIO_API_KEY",
        "timeout_s": 120,
        "default_voice": "alloy",
        "default_model": "tts-1",
        "output_dir": "data/voice_studio",
    },
    "image_gen": {
        "enabled": True,
        "provider": "auto",               # auto / openai（OpenAI 兼容、Seedream、Grok、GLM）/ gemini / comfyui / mock
        "base_url": "",                   # OpenAI 兼容服务地址，例如 https://api.openai.com/v1
        "api_key": "",
        "api_key_env": "AMIKA_IMAGE_API_KEY",
        "model": "",                      # 例如 gpt-image-1 / gemini-2.5-flash-image / doubao-seedream-3-0-t2i
        "size": "1024x1024",
        "quality": "",
        "style": "",
        "timeout_s": 180,
        "max_images": 4,
        "output_dir": "data/image_gen",
        "comfyui_url": "http://127.0.0.1:8188",
        "comfyui_workflow": "",           # ComfyUI API 格式工作流 JSON 路径（含 {{prompt}} 占位符）
    },
    "design_studio": {
        "enabled": True,
        "output_dir": "data/design_studio",
        "default_kind": "web",
        "default_width": 1440,
        "default_height": 900,
    },
    "story": {
        "enabled": True,
        "workspace": "data/story_projects",
        "language": "zh",
        "target_chars": 2200,
        "max_context_chars": 12000,
        "max_tokens": 4096,
    },
    "cad_viewer": {
        "enabled": True,
        "base_url": "http://127.0.0.1:3717",   # 本机 CADViewer 服务（可选，仅监听 127.0.0.1）
        "repo_path": "",                        # 可选：CADViewer 上游仓库路径（配 Node 20+ 后可读 DWG/导出 PNG/PDF/精确对比）
        "output_dir": "data/cad_viewer",
        "timeout_s": 120,
        "max_entities": 200000,
    },
    "interpret": {
        "enabled": True,
        "mode": "standard",                 # standard / high_precision / hybrid
        "source_lang": "auto",
        "target_lang": "zh-CN",
        "back_check": True,                 # 高精度/混合模式下的回译复核
        "verify": True,                     # 高精度/混合模式：漏关键信息时自动重译并择优
        "verify_retries": 1,                # 自动重译次数
        "domain_memory": True,              # 高精度/混合模式：检索长期记忆作为术语上下文
        "hotwords": [],                     # 热词 / 术语（逗号分隔或列表），自动注入 ASR 提示词
        "asr": {
            "engine": "whisper_cpp",
            "binary": "runtime/asr/whisper-cli.exe",
            "model": "runtime/asr/models/ggml-base-q5_1.bin",
            "model_high": "runtime/asr/models/ggml-large-v3-turbo-q5_0.bin",
            "language": "auto",
            "threads": 0,
            "timeout_s": 900,
            "prompt": "",                  # 可选初始提示词，例如 "以下是普通话的句子。" 可偏向简体中文
            "auto_download_high": False,   # 高精度模式缺大模型时是否自动联网下载（约 0.6GB）
            "hotwords": [],                # 仅注入 ASR 的额外热词（会与 interpret.hotwords / 术语表合并）
        },
        "vad": {
            "engine": "auto",               # auto（有 Silero 模型 + Windows ML 运行时就用 silero）/ silero / energy（零依赖兜底）
            "model": "runtime/asr/models/silero_vad.onnx",
            "threshold": 0.015,             # 能量 VAD 阈值（RMS）
            "threshold_silero": 0.5,        # Silero 语音概率阈值
            "min_silence_ms": 450,
            "min_speech_ms": 250,
            "max_segment_s": 15.0,
            "pad_ms": 120,                  # 句尾保留的静音留白
            "pre_roll_ms": 300,             # 句首预卷（避免吞掉第一个字）
        },
        "audio": {
            "mic": "auto",                  # 麦克风：auto / 设备名或关键字 / off
            "loopback": "auto",             # 系统内录（WASAPI 回环）：auto / 扬声器关键字 / off
            "block_ms": 100,                # 每次采集的音频块长度（毫秒）
            "sample_rate": 16000,           # 采集/识别采样率
            "backend": "auto",              # auto（优先自研 WASAPI）/ wasapi / sounddevice / soundcard
            "enhance": {                    # 自研麦克风增强（DSP，仅增强麦克风，不改动系统回环）
                "enabled": True,
                "highpass_hz": 80.0,
                "noise_reduction": True,
                "nr_strength": 0.9,
                "nr_floor_db": -16.0,
                "agc": True,
                "target_rms": 0.12,
                "max_gain_db": 24.0,
                "min_gain_db": -12.0,
                "input_gain_db": 0.0,
                "limiter": 0.94,
                "presence_db": 1.5,
            },
        },
        "subtitle": {
            "enabled": True,                # 实时同传时显示置顶双语字幕窗
            "width": 980,
            "height": 150,
            "alpha": 0.85,
            "font_size": 22,
            "duration_ms": 8000,            # 最后一句停留多久后清空（0 = 不清空）
            "topmost": True,
        },
        "tts": {
            "enabled": True,
            "engine": "auto",               # 自动启用自研 NumPy 主核 TTS（V3→声学→声库/共振峰），不依赖 Piper/Windows 原生
            "binary": "runtime/tts/piper.exe",
            "cache_dir": "data/tts_cache",
            "rate": 0,                      # 自研 Windows TTS 语速 -10..10
            "native_voices": {},            # 例如 {"zh-CN": "Microsoft Huihui Desktop"}
            "voices": {
                "zh-CN": "runtime/tts/voices/zh_CN-huayan-medium.onnx",
                "en-US": "runtime/tts/voices/en_US-amy-medium.onnx",
                "ru-RU": "runtime/tts/voices/ru_RU-irina-medium.onnx",
            },
        },
        "meeting": {
            "export_dir": "output/meetings",
            "write_memory": True,
            "minutes_max_tokens": 1500,
        },
        "hybrid": {
            "online_enhance": False,          # 端云混合：默认关闭，纯离线可用
            "low_confidence": 0.75,
        },
    },
    "vision": {
        "enabled": False,                     # 眼睛（摄像头视觉）默认关闭，不占独显显存
        "device": "integrated",               # 开启后自动跑集显
        "backend": "auto",                    # auto / openvino / directml / vulkan / cpu
        "model": "smolvlm2-500m",
        "camera": 0,                          # 摄像头序号（OpenCV 私有运行时优先，MF 兜底）
        "camera_flip": True,                  # 摄像头画面水平翻转（镜像）
        "model_path": "runtime/vision/model.onnx",   # 可选本地视觉 ONNX 模型
        "ocr_langs": [],                      # 0.21.0：可选 OCR 语言列表（留空=自动使用已安装的全部 tesseract 语言包；也可用环境变量 AMIKA_OCR_LANGS）
        "multimodal": True,                   # Amika-Super 超模型自动识别消息中的图片（空白/文字/绘画/照片）
    },
    "npu": {
        "enabled": True,
        "runtime": "auto",                    # auto / openvino / ryzenai / qnn / cann / onnxruntime
    },
    "ui": {
        "locale": "auto",                     # auto / zh-CN / en-US / ru-RU
        "winml_provider": "auto",             # Windows ML / ONNX 执行设备偏好：auto / npu / gpu / cpu
    },
    "live2d": {
        "enabled": True,                      # 3D 龙女桌宠（OpenGL GPU 渲染优先 / 软件 3D / GDI 2D 兜底，零外部引擎）
        "style": "auto",                      # auto / 3d / 2d
        "renderer": "auto",                   # auto（OpenGL GPU 优先→软件 3D→2D）/ gl / soft / 2d
        "detail": "high",                     # high（10800+ 顶点）/ medium
        "supersample": 2,                     # GL 超采样倍数（抗锯齿）
        "outline": True,                      # 1px 深色描边
        "width": 330,
        "height": 460,
        "fps": 30,
        "opacity": 1.0,
        "topmost": True,
        "click_through": False,
        "roam": True,                         # 桌面漫游（在工作区底部慢慢散步）
        "roam_speed": 42,                     # 漫游速度（像素/秒）
        "auto_actions": True,                 # 自动待机小动作（歪头/摆尾/点头/害羞/伸懒腰/坐下）
        "voice_seconds": 5.0,                 # 语音输入默认录音秒数
        "max_history": 12,                    # 助手对话上下文保留轮数
    },
    "pet": {
        "auto_speak": True,                   # AI 回复自动 TTS 播报 + 口型同步
    },
    "system_control": {
        "enabled": True,                      # Amika 系统控制中心（0.21.0）：信息/进程/打开/音量/亮度/剪贴板/电源/服务
        "allow_shell": False,                 # 任意系统命令默认关闭；设为 true 后仍需 confirm=true
        "allow_power": True,                  # 电源操作允许，但关机/重启/睡眠/休眠/注销必须 confirm=true
        "allow_process_kill": True,           # 结束进程允许，但必须 confirm=true
        "command_timeout_s": 30.0,
        "max_output_chars": 6000,
    },
    "supermode": {
        "enabled": False,                     # Amika-Super 自研超模型（0.21.0；`amika-ng super install` 或示例配置启用）
        "model_id": "amika-super-1",
        "tier": "",                           # 空 = 自动探测硬件后选择（lite/nano/micro/standard/pro/ultra）
        "engine": "",                         # 空 = 自动（neural 或 lite）；"lite" 强制纯 Python 后备
        "auto_detect": True,                  # 每次启动按当前配置自动适配
        "store_dir": "data/supermodel",       # 经磁盘守卫，空间不足自动换盘
        "max_seq": 0,
        "max_new_tokens": 96,
        "temperature": 0.75,
    },
    "superbody": {
        "enabled": True,                      # 0.26.0 超级多模态统一层：超模型大脑 + Live2D 身体 + 摄像头 + 记忆 + 自研语音
        "brain": "self",                      # 自研 Amika-Super 唯一大脑（不再回退本地大模型/路由）
        "asr_backend": "self",                # 自研 ASR 唯一后端（不再回退 Whisper）
        "asr_model_dir": "data/speech_multi/pro_asr",
        "tts_backend": "self",                # 自研 TTS 唯一后端（不再回退本地 TTS）
        "audio_dir": "data/superbody/audio",
        "frame_dir": "data/superbody/frames",
        "camera_enabled": True,               # 允许超模型通过摄像头看外面（无设备时优雅失败）
        "memory_enabled": True,
        "memory_top_k": 4,
        "remember_messages": True,
        "body_enabled": True,                 # 超模型统一驱动 Live2D/3D 龙女身体
        "auto_emotion": True,
        "realtime_seconds": 5.0,              # 连续语音互动每轮录音秒数
        "auto_tools": True,                   # 超模型输出 JSON 工具调用时自动调度全模块能力中枢
        "tool_rounds": 1,
        "allow_dangerous_auto": False,
        "control_tokens": True,
        "inject_protocol": True,
        "vad_enabled": True,                  # 实时语音端点检测/静音过滤（EnergyVad）
        "vad_threshold": 0.012,
        "vad_min_speech_ms": 250,
        "vad_min_silence_ms": 350,
        "wakeword_enabled": True,             # 0.29.0 自研唤醒词模板门控（无模板时自动放行）
        "wakeword_dir": "data/superbody/wakeword",
        "wakeword_threshold": 0.22,
        "human_chat": True,                   # 0.30.0 日常聊天口吻提示（像熟人一样自然回复）
        "anthropomorphic": True,              # 0.39.0 拟人化：人格设定 + 情绪状态 + 关系温度
        "persona": "amika",                   # amika（龙女）/ professional（职业）/ genki（元气精灵）
        "emotion_decay": 0.82,                # 情绪衰减系数，越大情绪惯性越强
        "persona_state_file": "",             # 可选：人格/情绪状态 JSON 路径，留空则仅内存保存
        "subtitle_lang": "zh-CN",             # 视频字幕同传默认目标语言
        "meeting_dir": "data/meetings",       # 自研会议纪要输出目录
        # 0.28.0 自研超级压缩 AMSC1（无损 LZSS + 分块 + SHA-256）与低配模式
        "low_spec": "auto",                   # auto（<4GB 内存自动开启）/ on / off
        "low_spec_ram_gb": 4.0,
        "compress_artifacts": False,          # 生成画面落盘后自动压成 .amsc（低配模式自动开启）
        "artifact_min_bytes": 2048,
        "compact_on_close": False,            # 退出时自动整理缓存/产物
    },
    "latex": {
        "enabled": True,                      # 自研 LaTeX 排版引擎（0.21.0，纯标准库，无需 TeX Live）
        "out_dir": "data/latex",              # 公式 SVG / 文档 HTML 输出目录
        "font_size": 20.0,
    },
    "selfmodel": {
        "enabled": True,                      # Amika 自研小语言模型（原创手写 NumPy Transformer，进程内）
        # 没有 mode / upgrade_logprob / log_escalations：自研模型只由自己作答，不升级给第三方，
        # 判「答得不好」的门槛是 amika_ng/selfmodel/brain.py 里的写死常数 _DEGRADED_LOGPROB。
        "provider_name": "amika",
        "model_id": "amika-tiny-1",
        "store_dir": "data/selfmodel",        # 权重 model.npz / 分词器 / 收集到的对话 / 进化历史
        "collect_data": True,                 # 自动收集真实对话用于自进化
        "auto_evolve": True,                  # 对话攒够 auto_evolve_every 条后后台自动续训（变差自动回滚）
        "auto_evolve_every": 10,
        "auto_evolve_steps": 30,
        "evolve_steps": 40,                   # `/selfmodel evolve` 每次续训步数
        "distill_steps": 60,                  # `selfmodel distill` 教师蒸馏续训步数
        "rollback_tolerance": 0.001,          # 新验证损失比旧值差超过该值就回滚
        "max_new_tokens": 96,
        "temperature": 0.75,
        "top_k": 40,
        "top_p": 0.92,
        "repetition_penalty": 1.08,
        "model": {"d_model": 64, "n_layers": 2, "n_heads": 4, "d_ff": 160, "max_seq": 128},
        "train": {"steps": 900, "batch": 8, "lr": 0.004, "warmup": 30, "min_lr_ratio": 0.1, "seed": 20261220,
                  "log_every": 50, "val_every": 50, "grad_clip": 1.0, "merges": 420},
    },
    "research": {
        "enabled": True,                      # 独立学术 + 独立科研模块
        "store_dir": "data/research",         # 科研项目台账 projects/ 与报告 reports/
        "max_sources": 5,                     # 每轮自动检索并入库的文献数
        "online_search": True,                # 允许访问 arXiv / Semantic Scholar 公开 API（离线自动降级）
        "default_alpha": 0.05,
        "default_power": 0.8,
    },
    "sciverse": {
        "enabled": True,                    # Sciverse 科研证据检索工具层（非模型、不生成答案）
        "api_token": "",                    # 建议留空：用 SCIVERSE_API_TOKEN 环境变量或 ~/.amika/sciverse.json
        "timeout_s": 30,                    # 单次请求超时秒
        "default_limit": 5,                 # 工具默认返回条数（1-20）
    },
    "agent": {
        "max_steps": 6,
        "workspace": "data/agent_workspace",
        "allow_shell": False,
        "max_file_bytes": 200000,
        "max_output_chars": 6000,
        "temperature": 0.1,
        "max_tokens": 1024,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def default_config_path() -> Path:
    env = os.environ.get("AMIKA_NG_CONFIG")
    if env:
        return Path(env)
    local = Path.cwd() / "config.json"
    if local.is_file():
        return local
    return Path.cwd() / "config.example.json"


def load_config(path: str | os.PathLike | None = None, *, must_exist: bool | None = None) -> dict:
    """读取配置。未指定 path 时按 AMIKA_NG_CONFIG -> ./config.json -> ./config.example.json 查找。

    如果指定的文件不存在：must_exist=True 时抛错，否则回退到内置默认值。
    """
    explicit = path is not None
    cfg_path = Path(path) if explicit else default_config_path()
    if not cfg_path.is_file():
        if must_exist if must_exist is not None else explicit:
            raise FileNotFoundError(f"配置文件不存在: {cfg_path}")
        return copy.deepcopy(DEFAULT_CONFIG)
    with open(cfg_path, "r", encoding="utf-8-sig") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"配置文件格式错误（应为 JSON 对象）: {cfg_path}")
    cfg = _deep_merge(DEFAULT_CONFIG, raw)
    cfg["_config_path"] = str(cfg_path.resolve())
    return cfg


def config_base_dir(cfg: dict) -> Path:
    cfg_path = cfg.get("_config_path")
    return Path(cfg_path).resolve().parent if cfg_path else Path.cwd()


def resolve_config_path(cfg: dict, value: str | os.PathLike | None) -> Path:
    """把配置里的相对路径解析为相对配置文件所在目录的绝对路径。"""
    p = Path(str(value or "")).expanduser()
    if p.is_absolute():
        return p
    return (config_base_dir(cfg) / p).resolve()


def resolve_model_path(cfg: dict, base_dir: Path | None = None) -> Path:
    """把 local.model_path 解析成绝对路径；相对路径相对配置文件所在目录。"""
    raw = str(cfg.get("local", {}).get("model_path") or "").strip()
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p
    if base_dir is None:
        cfg_path = cfg.get("_config_path")
        base_dir = Path(cfg_path).resolve().parent if cfg_path else Path.cwd()
    return (Path(base_dir) / p).resolve()
