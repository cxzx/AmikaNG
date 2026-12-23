"""Amika core capability dispatcher (NumPy/ndarray primary).

Replaces the legacy standalone 0.27.0 hub; capability specs, control/tool protocol
parsing and risk confirmation live in the selfmodel core and are registered by the
selfmodel toolbox. Ranking is vectorized with ndarray; no third-party framework.
"""
from __future__ import annotations

import importlib
import inspect
import json
import re
import numpy as np
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Optional

DISPATCHER_VERSION = "0.40.0-selfmodel-core"
HUB_VERSION = DISPATCHER_VERSION  # 仅状态字段兼容名

# name: module:function  | builtin:<name> | special:<name>
CAPABILITY_SPECS: list[dict[str, Any]] = [
    # ---------------- 推理 / 规划 / 工具调用 ----------------
    {"name": "agent.run", "module": "agent", "category": "推理与规划", "handler": "agent:run_agent",
     "desc": "任务型工具 Agent（自动多步调用工具）", "risk": "medium"},
    {"name": "agent.registry", "module": "agent", "category": "推理与规划", "handler": "agent:build_registry",
     "desc": "列出 Agent 可用工具注册表", "risk": "low"},
    {"name": "think.deep", "module": "deepthink", "category": "推理与规划", "handler": "deepthink:run_deep_think",
     "desc": "多阶段深度思考（计划→求解→核查→定稿）", "risk": "low"},
    {"name": "think.status", "module": "deepthink", "category": "推理与规划", "handler": "deepthink:deep_think_status",
     "desc": "深度思考配置状态", "risk": "low"},
    # ---------------- 记忆 ----------------
    {"name": "memory.recall", "module": "selfmodel/memory_store", "category": "长期记忆", "handler": "builtin:memory.recall",
     "desc": "从长期记忆检索相关内容", "risk": "low"},
    {"name": "memory.remember", "module": "selfmodel/memory_store", "category": "长期记忆", "handler": "builtin:memory.remember",
     "desc": "写入长期记忆", "risk": "low"},
    {"name": "memory.list", "module": "selfmodel/memory_store", "category": "长期记忆", "handler": "builtin:memory.list",
     "desc": "列出长期记忆条目", "risk": "low"},
    # ---------------- 拟人化：人格 / 情绪 ----------------
    {"name": "persona.status", "module": "selfmodel/persona", "category": "拟人化", "handler": "builtin:persona.status",
     "desc": "查看当前人格、情绪、心境与关系温度", "risk": "low"},
    {"name": "persona.switch", "module": "selfmodel/persona", "category": "拟人化", "handler": "builtin:persona.switch",
     "desc": "切换人格（amika 龙女 / professional 职业 / genki 元气精灵）", "risk": "low"},
    # ---------------- 成长闭环：学期 / 课程 / 能力门禁 ----------------
    {"name": "growth.status", "module": "selfmodel/growth", "category": "成长与课程",
     "handler": "selfmodel.growth:growth_status",
     "desc": "查看东方青龙（龙女）当前学期、能力评分与成长门禁", "risk": "low"},
    {"name": "growth.record", "module": "selfmodel/growth", "category": "成长与课程",
     "handler": "selfmodel.growth:growth_record",
     "desc": "记录一次能力评测并判定是否晋级下一学期", "risk": "low"},
    {"name": "growth.plan", "module": "selfmodel/growth", "category": "成长与课程",
     "handler": "selfmodel.growth:growth_plan",
     "desc": "根据当前学期缺口生成下一步自研训练与评测计划", "risk": "low"},
    {"name": "eval.prompt_reliability", "module": "selfmodel/prompt_eval", "category": "评测与红线",
     "handler": "selfmodel.prompt_eval:evaluate_responses",
     "desc": "汇总同一问题多种提示写法下的正确率、恢复率、一致性与提示敏感性", "risk": "low"},
    {"name": "eval.knowledge_factuality", "module": "selfmodel/knowledge_eval", "category": "评测与红线",
     "handler": "selfmodel.knowledge_eval:summarize_records",
     "desc": "知识事实性三态评测（correct/incorrect/not_attempted）与 abstention_rate", "risk": "low"},
    {"name": "eval.coding_micro", "module": "selfmodel/coding_eval", "category": "评测与红线",
     "handler": "selfmodel.coding_eval:evaluate_predictions",
     "desc": "编程微评测：固定 Python 小题沙箱单测，统计 pass@1/语法率/执行率", "risk": "low"},
    # ---------------- 视觉 / CAD ----------------
    {"name": "vision.camera", "module": "vision", "category": "视觉", "handler": "builtin:vision.camera",
     "desc": "摄像头看外面并理解画面", "risk": "medium"},
    {"name": "vision.screen", "module": "vision", "category": "视觉", "handler": "builtin:vision.screen",
     "desc": "查看屏幕画面并理解", "risk": "medium"},
    {"name": "vision.image", "module": "vision_engine", "category": "视觉", "handler": "builtin:vision.image",
     "desc": "分析指定图片（分类/文字/颜色/OCR）", "risk": "low"},
    {"name": "vision.analyze", "module": "vision_engine", "category": "视觉", "handler": "vision_engine:analyze_image",
     "desc": "自研视觉引擎分析图片", "risk": "low"},
    {"name": "vision.cad_summary", "module": "cad_viewer", "category": "视觉", "handler": "cad_viewer:summary",
     "desc": "读取 DXF/CAD 图纸摘要", "risk": "low"},
    {"name": "vision.cad_layers", "module": "cad_viewer", "category": "视觉", "handler": "cad_viewer:layers",
     "desc": "读取 CAD 图层信息", "risk": "low"},
    # ---------------- 语音 / 音色 ----------------
    {"name": "voice.transcribe", "module": "selfmodel/speech_asr", "category": "语音", "handler": "builtin:voice.transcribe",
     "desc": "自研 ASR 优先转写音频（可回退）", "risk": "low"},
    {"name": "voice.speak", "module": "selfmodel/speech_pro", "category": "语音", "handler": "builtin:voice.speak",
     "desc": "自研 TTS 优先合成并播报", "risk": "low"},
    {"name": "voice.synthesize", "module": "selfmodel/speech_pro", "category": "语音",
     "handler": "builtin:voice.synthesize", "desc": "自研 TTS 优先合成（不播放）", "risk": "low"},
    {"name": "voice.listen", "module": "interpret/capture", "category": "语音", "handler": "builtin:voice.listen",
     "desc": "实时语音一轮：录音→ASR→超模型→TTS", "risk": "medium"},
    {"name": "voice.voicebank_status", "module": "voicebank", "category": "语音",
     "handler": "voicebank:voicebank_status", "desc": "音色库状态", "risk": "low"},
    {"name": "voice.voicebank_list", "module": "voicebank", "category": "语音",
     "handler": "voicebank:list_voices", "desc": "列出可用音色", "risk": "low"},
    {"name": "voice.fusion_plan", "module": "tts_fusion", "category": "语音",
     "handler": "tts_fusion:plan_speech", "desc": "融合 TTS 语义/风格规划", "risk": "low"},
    {"name": "voice.fusion_synth", "module": "tts_fusion", "category": "语音",
     "handler": "tts_fusion:synthesize_fusion", "desc": "融合 TTS 合成", "risk": "low"},
    {"name": "voice.selfvoice_status", "module": "selfvoice", "category": "语音",
     "handler": "selfvoice:selfvoice_status", "desc": "纯标准库自研共振峰 TTS 状态", "risk": "low"},
    # ---------------- 身体 / 数字人 ----------------
    {"name": "body.perform", "module": "live2d", "category": "身体与数字人", "handler": "builtin:body.perform",
     "desc": "驱动 Live2D/3D 龙女状态/表情/动作/视线/口型", "risk": "low"},
    {"name": "body.react", "module": "live2d", "category": "身体与数字人", "handler": "builtin:body.react",
     "desc": "按情绪驱动表情与动作", "risk": "low"},
    {"name": "body.avatar_command", "module": "dh_fusion", "category": "身体与数字人",
     "handler": "dh_fusion:parse_natural_avatar_command", "desc": "解析自然语言数字人指令", "risk": "low"},
    {"name": "body.characters", "module": "digitalhuman", "category": "身体与数字人",
     "handler": "digitalhuman:list_characters", "desc": "列出数字人角色", "risk": "low"},
    {"name": "body.emotion", "module": "digitalhuman", "category": "身体与数字人",
     "handler": "digitalhuman:infer_emotion", "desc": "从文本推断情绪", "risk": "low"},
    {"name": "body.visemes", "module": "digitalhuman", "category": "身体与数字人",
     "handler": "digitalhuman:viseme_sequence", "desc": "生成口型序列", "risk": "low"},
    # ---------------- 生成 / 设计 / 创作 / 文档 ----------------
    {"name": "image.generate", "module": "image_gen", "category": "生成与创作",
     "handler": "image_gen:generate_images", "desc": "生成图片", "risk": "low"},
    {"name": "image.edit", "module": "image_gen", "category": "生成与创作",
     "handler": "image_gen:edit_image", "desc": "编辑图片", "risk": "low"},
    {"name": "design.guide", "module": "design_studio", "category": "生成与创作",
     "handler": "design_studio:design_guide", "desc": "设计规范/风格指南", "risk": "low"},
    {"name": "design.scaffold", "module": "design_studio", "category": "生成与创作",
     "handler": "design_studio:scaffold_project", "desc": "搭建设计/网页项目脚手架", "risk": "medium"},
    {"name": "design.lint", "module": "design_studio", "category": "生成与创作",
     "handler": "design_studio:lint_project", "desc": "检查设计项目", "risk": "low"},
    {"name": "story.create", "module": "inkos_story", "category": "生成与创作",
     "handler": "inkos_story:create_project", "desc": "创建故事/小说项目", "risk": "medium"},
    {"name": "story.list", "module": "inkos_story", "category": "生成与创作",
     "handler": "inkos_story:list_projects", "desc": "列出故事项目", "risk": "low"},
    {"name": "doc.make", "module": "maker", "category": "文档与知识",
     "handler": "maker:make_from_prompt", "desc": "按需求生成 DOCX/XLSX/PPTX/PDF/Markdown", "risk": "medium"},
    {"name": "doc.make_spec", "module": "maker", "category": "文档与知识",
     "handler": "maker:make_from_spec", "desc": "按结构化规格生成文档", "risk": "medium"},
    {"name": "doc.latex", "module": "latex_engine", "category": "文档与知识",
     "handler": "latex_engine:compile_document", "desc": "自研 LaTeX/Markdown+公式排版", "risk": "low"},
    {"name": "doc.latex_svg", "module": "latex_engine", "category": "文档与知识",
     "handler": "latex_engine:render_math_svg", "desc": "公式渲染为矢量 SVG", "risk": "low"},
    {"name": "doc.long_split", "module": "longdoc", "category": "文档与知识",
     "handler": "longdoc:split_text", "desc": "长文档分块", "risk": "low"},
    {"name": "doc.attach_ingest", "module": "attachments", "category": "文档与知识",
     "handler": "attachments:ingest", "desc": "导入附件到附件库", "risk": "medium"},
    {"name": "doc.attach_list", "module": "attachments", "category": "文档与知识",
     "handler": "attachments:list_attachments", "desc": "列出附件", "risk": "low"},
    {"name": "doc.attach_context", "module": "attachments", "category": "文档与知识",
     "handler": "attachments:build_context", "desc": "构建附件正文上下文", "risk": "low"},
    {"name": "book.answer", "module": "booklib", "category": "文档与知识",
     "handler": "special:book.answer", "desc": "本地书库检索问答（带引用，可离线抽取）", "risk": "low"},
    {"name": "book.stats", "module": "booklib", "category": "文档与知识",
     "handler": "special:book.stats", "desc": "本地书库统计", "risk": "low"},
    # ---------------- 编程 / 自修复 ----------------
    {"name": "code.learn", "module": "selfcode", "category": "编程与自修复",
     "handler": "selfcode:learn_from_web", "desc": "上网学习并沉淀经验", "risk": "medium"},
    {"name": "code.generate", "module": "selfcode", "category": "编程与自修复",
     "handler": "selfcode:write_code", "desc": "生成并测试代码到沙箱", "risk": "medium"},
    {"name": "code.sandbox_run", "module": "selfcode", "category": "编程与自修复",
     "handler": "selfcode:run_sandbox", "desc": "在沙箱运行生成代码", "risk": "medium"},
    {"name": "repair.diagnose", "module": "autorepair", "category": "编程与自修复",
     "handler": "autorepair:diagnose_self", "desc": "自检源码/状态/金副本", "risk": "low"},
    {"name": "repair.status", "module": "autorepair", "category": "编程与自修复",
     "handler": "autorepair:repair_status", "desc": "自修复状态/策略", "risk": "low"},
    {"name": "repair.propose", "module": "autorepair", "category": "编程与自修复",
     "handler": "autorepair:propose_patch", "desc": "生成补丁提案（不写入）", "risk": "medium"},
    # ---------------- 科研 / 商业 ----------------
    {"name": "research.stats", "module": "selfmodel.stats_core", "category": "科研与商业",
     "handler": "selfmodel.stats_core:auto_test", "desc": "自动统计检验", "risk": "low"},
    {"name": "research.power", "module": "research.design", "category": "科研与商业",
     "handler": "research.design:power_analysis", "desc": "功效/样本量分析", "risk": "low"},
    {"name": "research.lit_search", "module": "research.literature", "category": "科研与商业",
     "handler": "research.literature:search_literature", "desc": "学术文献检索", "risk": "low"},
    {"name": "research.draft", "module": "research.draft", "category": "科研与商业",
     "handler": "research.draft:draft_paper", "desc": "IMRaD 论文初稿", "risk": "low"},
    {"name": "research.agenda", "module": "research.appraisal", "category": "科研与商业",
     "handler": "research.appraisal:agenda_markdown", "desc": "研究议程", "risk": "low"},
    {"name": "research.paper_analyze", "module": "research.paper", "category": "科研与商业",
     "handler": "research.paper:analyze_paper", "desc": "论文精读分析", "risk": "low"},
    {"name": "business.calc", "module": "business", "category": "科研与商业",
     "handler": "special:business.calc", "desc": "盈亏平衡/单位经济/定价/现金流/市场测算", "risk": "low"},
    {"name": "business.canvas", "module": "business", "category": "科研与商业",
     "handler": "business:business_model_canvas", "desc": "商业模式画布", "risk": "low"},
    {"name": "business.swot", "module": "business", "category": "科研与商业",
     "handler": "business:swot_text", "desc": "SWOT 分析", "risk": "low"},
    {"name": "business.plan", "module": "business", "category": "科研与商业",
     "handler": "business:business_plan_markdown", "desc": "商业计划书", "risk": "low"},
    {"name": "business.scan", "module": "business_proactive", "category": "科研与商业",
     "handler": "business_proactive:scan", "desc": "经营主动扫描", "risk": "low"},
    {"name": "business.daily_plan", "module": "business_proactive", "category": "科研与商业",
     "handler": "business_proactive:build_daily_plan", "desc": "经营日报/行动计划", "risk": "low"},
    # ---------------- 电脑 / 智能家居 / 多端 ----------------
    {"name": "apps.list", "module": "localapps", "category": "电脑与智能家居",
     "handler": "localapps:list_catalog", "desc": "列出软件目录", "risk": "low"},
    {"name": "apps.discover", "module": "localapps", "category": "电脑与智能家居",
     "handler": "localapps:discover_apps", "desc": "探测本机已安装软件", "risk": "low"},
    {"name": "apps.launch", "module": "localapps", "category": "电脑与智能家居",
     "handler": "localapps:launch_app", "desc": "启动本机软件", "risk": "medium"},
    {"name": "apps.install", "module": "localapps", "category": "电脑与智能家居",
     "handler": "localapps:install_app", "desc": "安装本机软件", "risk": "high", "confirm": True},
    {"name": "sys.info", "module": "syscontrol", "category": "电脑与智能家居",
     "handler": "syscontrol:system_info", "desc": "系统信息", "risk": "low"},
    {"name": "sys.processes", "module": "syscontrol", "category": "电脑与智能家居",
     "handler": "syscontrol:list_processes", "desc": "进程列表", "risk": "low"},
    {"name": "sys.volume", "module": "syscontrol", "category": "电脑与智能家居",
     "handler": "syscontrol:volume", "desc": "音量查询/调节", "risk": "medium"},
    {"name": "sys.brightness", "module": "syscontrol", "category": "电脑与智能家居",
     "handler": "syscontrol:brightness", "desc": "亮度查询/调节", "risk": "medium"},
    {"name": "sys.open", "module": "syscontrol", "category": "电脑与智能家居",
     "handler": "syscontrol:open_target", "desc": "打开文件/目录/网址", "risk": "medium"},
    {"name": "sys.perform", "module": "syscontrol", "category": "电脑与智能家居",
     "handler": "syscontrol:perform", "desc": "受限系统操作（高危需确认）", "risk": "high", "confirm": True},
    # ---------------- 自研电脑输入（0.30.0） ----------------
    {"name": "input.type", "module": "selfinput", "category": "电脑与智能家居", "handler": "builtin:input.type",
     "desc": "向当前前台窗口输入文字（中文默认剪贴板粘贴，可恢复剪贴板）", "risk": "medium", "confirm": True},
    {"name": "input.key", "module": "selfinput", "category": "电脑与智能家居", "handler": "builtin:input.key",
     "desc": "发送按键/快捷键，如 ctrl+c、enter、alt+f4", "risk": "medium", "confirm": True},
    {"name": "input.click", "module": "selfinput", "category": "电脑与智能家居", "handler": "builtin:input.click",
     "desc": "鼠标点击/双击（可指定坐标）", "risk": "medium", "confirm": True},
    {"name": "input.clipboard", "module": "selfinput", "category": "电脑与智能家居", "handler": "builtin:input.clipboard",
     "desc": "读取或写入系统剪贴板文本", "risk": "medium"},
    {"name": "home.scan", "module": "smarthome", "category": "电脑与智能家居",
     "handler": "smarthome:scan_subnet", "desc": "局域网设备扫描", "risk": "medium"},
    {"name": "home.discover", "module": "smarthome", "category": "电脑与智能家居",
     "handler": "smarthome:discover_all", "desc": "SSDP/mDNS/Hue/HA 设备发现", "risk": "medium"},
    {"name": "home.devices", "module": "smarthome", "category": "电脑与智能家居",
     "handler": "smarthome:list_devices", "desc": "列出已登记智能家居设备", "risk": "low"},
    {"name": "home.control", "module": "smarthome", "category": "电脑与智能家居",
     "handler": "smarthome:control_device", "desc": "控制智能家居设备", "risk": "medium"},
    {"name": "ui.surfaces", "module": "crossui", "category": "多端交互", "handler": "builtin:ui.surfaces",
     "desc": "统一桌面/网页/移动端/桌宠交互面状态", "risk": "low"},
    # 0.28.0 自研超级压缩 AMSC1：统一由超模型/主核能力调度器调度
    {"name": "storage.lowspec", "module": "supercompress", "category": "存储与压缩", "handler": "builtin:storage.lowspec",
     "desc": "低配模式画像（自动检测内存，压缩产物/减少缓存，全部能力仍可用）", "risk": "low"},
    {"name": "storage.status", "module": "supercompress", "category": "存储与压缩", "handler": "builtin:storage.status",
     "desc": "统计帧/音频缓存占用与 .amsc 数量", "risk": "low"},
    {"name": "storage.compact", "module": "supercompress", "category": "存储与压缩", "handler": "builtin:storage.compact",
     "desc": "把缓存/帧/音频/日志无损压成 AMSC1（校验后可选删原文件）", "risk": "medium"},
    {"name": "storage.compress", "module": "supercompress", "category": "存储与压缩", "handler": "builtin:storage.compress",
     "desc": "把单个文件无损压缩为 .amsc", "risk": "low"},
    {"name": "storage.decompress", "module": "supercompress", "category": "存储与压缩", "handler": "builtin:storage.decompress",
     "desc": "解压 .amsc 并校验 SHA-256", "risk": "low"},
    {"name": "storage.inspect", "module": "supercompress", "category": "存储与压缩", "handler": "builtin:storage.inspect",
     "desc": "查看 .amsc 容器头、压缩率、分块与校验值", "risk": "low"},
    # ---------------- 自研替代（0.29.0） ----------------
    {"name": "native.document", "module": "nativeio", "category": "自研替代", "handler": "builtin:native.document",
     "desc": "自研 OOXML 解析器读取 DOCX/PPTX/XLSX 文本（替代 python-docx/pptx/openpyxl）", "risk": "low"},
    {"name": "native.ooxml_status", "module": "nativeio", "category": "自研替代", "handler": "builtin:native.ooxml_status",
     "desc": "查看自研文档解析器引擎与支持格式", "risk": "low"},
    {"name": "native.ocr_image", "module": "selfnative", "category": "自研替代", "handler": "builtin:native.ocr_image",
     "desc": "自研点阵 OCR 识别规则印刷体 0-9/A-Z", "risk": "low"},
    {"name": "native.wakeword_status", "module": "selfnative", "category": "自研替代", "handler": "builtin:native.wakeword_status",
     "desc": "查看自研唤醒词模板匹配器状态与模板数", "risk": "low"},
    # ---------------- 自研媒体与拟人聊天（0.30.0） ----------------
    {"name": "media.meeting_minutes", "module": "selfmedia", "category": "自研媒体与聊天", "handler": "builtin:media.meeting_minutes",
     "desc": "自研会议纪要：文本/分段/WAV → 摘要、决策、待办、风险、Markdown", "risk": "low"},
    {"name": "media.subtitles_translate", "module": "selfmedia", "category": "自研媒体与聊天", "handler": "builtin:media.subtitles_translate",
     "desc": "已有 SRT 字幕 → 自研短语翻译导出 SRT/VTT/ASS", "risk": "low"},
    {"name": "media.subtitles_wav", "module": "selfmedia", "category": "自研媒体与聊天", "handler": "builtin:media.subtitles_wav",
     "desc": "WAV → 自研 VAD+ASR+短语翻译 → 带时间轴 SRT", "risk": "low"},
    {"name": "chat.human", "module": "selfchat", "category": "自研媒体与聊天", "handler": "builtin:chat.human",
     "desc": "拟人日常聊天（本地人格 + 情绪回应 + 多轮记忆）", "risk": "low"},
    # ---------------- 0.33.0 前沿自研能力（参考开源项目独立实现） ----------------
    {"name": "agent.screen_plan", "module": "frontier_agents", "category": "前沿Agent", "handler": "frontier_agents:screen_agent_plan",
     "desc": "Freefall 式语音/屏幕指令规划（点击输入按键拖拽滚动，默认 dry-run）", "risk": "low"},
    {"name": "agent.screen_run", "module": "frontier_agents", "category": "前沿Agent", "handler": "frontier_agents:run_screen_agent",
     "desc": "执行屏幕操作代理（真实注入需 execute=True；高风险需 approved=True）", "risk": "high", "confirm": True},
    {"name": "lan.discover", "module": "frontier_agents", "category": "前沿Agent", "handler": "frontier_agents:lan_discover",
     "desc": "局域网发现可显示 Amika 面板的设备", "risk": "low"},
    {"name": "lan.panel", "module": "frontier_api", "category": "前沿Agent", "handler": "frontier_api:lan_panel",
     "desc": "启动/查看局域网有屏设备面板（PhoneBox/HoloCubic 思路）", "risk": "medium"},
    {"name": "phone.classify", "module": "frontier_api", "category": "前沿Agent", "handler": "frontier_api:phone_classify",
     "desc": "Pinky 式手机操作风险评估（支付/删除/密码）", "risk": "low"},
    {"name": "phone.propose", "module": "frontier_api", "category": "前沿Agent", "handler": "frontier_api:phone_propose",
     "desc": "生成手机操作审批提案（不执行）", "risk": "low"},
    {"name": "agent.openfuse", "module": "frontier_api", "category": "前沿Agent", "handler": "frontier_api:openfuse_run",
     "desc": "OpenFuse 式个人 Agent 任务队列/断点续跑/用户接管", "risk": "low"},
    {"name": "self.migrate.plan", "module": "selfmigrate", "category": "自我搬家", "handler": "selfmigrate:build_manifest",
     "desc": "生成换电脑迁移清单（AmikaNG/资料/软件清单）", "risk": "low"},
    {"name": "self.migrate.bundle", "module": "selfmigrate", "category": "自我搬家", "handler": "selfmigrate:create_bundle",
     "desc": "打包迁移包 zip（含 SHA-256 校验，不上传）", "risk": "medium"},
    {"name": "self.migrate.restore", "module": "selfmigrate", "category": "自我搬家", "handler": "selfmigrate:restore",
     "desc": "在新电脑恢复迁移包并校验哈希/生成软件安装计划", "risk": "medium"},
    {"name": "self.migrate.software", "module": "selfmigrate", "category": "自我搬家", "handler": "selfmigrate:install_software",
     "desc": "生成/执行 winget 软件迁移安装计划（execute 才安装）", "risk": "high", "confirm": True},
    {"name": "reverse.profile", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:reverse_profile",
     "desc": "Craft Anything 式网站/文件/目录逆向证据档案", "risk": "low"},
    {"name": "reverse.compare", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:reverse_compare",
     "desc": "两个目标的结构/行为差异对比", "risk": "low"},
    {"name": "studio.voice", "module": "frontier_agents", "category": "工作室", "handler": "frontier_agents:voice_lab_status",
     "desc": "VoiceStudio 语音工作室状态与现有模块接口", "risk": "low"},
    {"name": "task.kanban", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:build_kanban",
     "desc": "会话整理为任务看板（目标/阻塞/交付/验收/草稿）", "risk": "low"},
    {"name": "creator.pipeline", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:creator_pipeline",
     "desc": "一站式创作流水线：分镜/旁白/质量门/审计", "risk": "low"},
    {"name": "media.autoclip", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:autoclip",
     "desc": "长视频文字稿高光自动切片方案（9:16/字幕/标题）", "risk": "low"},
    {"name": "video.plan", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:video_plan",
     "desc": "LongCat-Video 式文/图/续写/数字人视频生成规划", "risk": "low"},
    {"name": "lowcode.app", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:lowcode_app",
     "desc": "ToolJet 式 schema → 单文件低代码 CRUD 应用", "risk": "low"},
    {"name": "research.studio", "module": "frontier_studio", "category": "工作室", "handler": "frontier_studio:research_studio",
     "desc": "ResearchStudio：论文→海报/博客/讲解/Idea Card", "risk": "low"},
    {"name": "model3d.demo", "module": "sand3d", "category": "三维与设计", "handler": "sand3d:render_demo",
     "desc": "sand3d-lite 洗衣机示例（OBJ/STL/GLB/URDF/USDA/IFC）", "risk": "low"},
    {"name": "model3d.build", "module": "sand3d", "category": "三维与设计", "handler": "sand3d:build_from_spec",
     "desc": "JSON 规格按名字建模并导出多格式", "risk": "low"},
    {"name": "cad.parametric", "module": "frontier_office", "category": "三维与设计", "handler": "frontier_office:solidcraft_cad",
     "desc": "SolidCraft 式参数化 CAD：盒体/安装孔/BOM/STL/SVG", "risk": "low"},
    {"name": "uiux.design", "module": "frontier_office", "category": "三维与设计", "handler": "frontier_office:uiux_design",
     "desc": "UI/UX Pro Max 式设计系统/预览/无障碍规则", "risk": "low"},
    {"name": "floorplan.design", "module": "frontier_office", "category": "三维与设计", "handler": "frontier_office:floorplan_design",
     "desc": "户型 2D/3D 等轴测、面积与材料造价", "risk": "low"},
    {"name": "desktop.widgets", "module": "frontier_office", "category": "三维与设计", "handler": "frontier_office:deskbox_widgets",
     "desc": "DeskBox 式桌面整理/组件面板 HTML", "risk": "low"},
    {"name": "convert.file", "module": "frontier_office", "category": "办公与转换", "handler": "frontier_office:convert_files",
     "desc": "Filee 式离线文件转换（文本/图片/Office/音视频）", "risk": "low"},
    {"name": "doc.gongwen", "module": "frontier_office", "category": "办公与转换", "handler": "frontier_office:gongwen_docx",
     "desc": "GB/T 9704-2012 公文 DOCX 排版", "risk": "low"},
    {"name": "slide.image_ppt", "module": "frontier_office", "category": "办公与转换", "handler": "frontier_office:codex_ppt",
     "desc": "Codex PPT Skill 式整页图片演示文稿", "risk": "low"},
    {"name": "office.genoffice", "module": "frontier_office", "category": "办公与转换", "handler": "frontier_office:genoffice_build",
     "desc": "GenOffice 式 docx/xlsx/pptx/md/html 本地生成", "risk": "low"},
    {"name": "trade.research", "module": "frontier_office", "category": "办公与转换", "handler": "frontier_office:trade_research",
     "desc": "Vibe-Trading 式离线量化回测研究（仅模拟）", "risk": "low"},
    {"name": "job.search", "module": "frontier_office", "category": "办公与转换", "handler": "frontier_office:job_search",
     "desc": "求职匹配排序/定制简历/求职信/面试准备", "risk": "low"},
    {"name": "game.studio", "module": "frontier_office", "category": "工作室", "handler": "frontier_office:game_studio",
     "desc": "ohmygame 式 AI 游戏工作室：可玩 HTML5 + 设计文档 + 试玩", "risk": "low"},
    {"name": "edge.video", "module": "frontier_office", "category": "前沿Agent", "handler": "frontier_office:cosmo_edge_analytics",
     "desc": "CosmoEdge 式视频事件规则/OSD/告警与平台部署计划", "risk": "low"},
    {"name": "rescue.status", "module": "superrescue", "category": "安全与自维护", "handler": "superrescue:rescue_kernel_status",
     "desc": "超模型内置救援内核状态", "risk": "low"},
    {"name": "rescue.plan", "module": "superrescue", "category": "安全与自维护", "handler": "superrescue:rescue_kernel_plan",
     "desc": "超模型救援流程计划", "risk": "low"},
    {"name": "rescue.action", "module": "superrescue", "category": "安全与自维护", "handler": "superrescue:rescue_kernel_action",
     "desc": "超模型受控救援动作（高风险管理动作需显式确认）", "risk": "high", "confirm": True},
    {"name": "drama.studio", "module": "frontier_office", "category": "工作室", "handler": "frontier_office:drama_studio",
     "desc": "DramaClaw 式短剧生产线：分集剧本/分镜/3D 调度/互动分支/画布", "risk": "low"},
    {"name": "cast.status", "module": "presence_cast", "category": "身体投屏", "handler": "presence_cast:presence_status",
     "desc": "随叫随到身体投屏状态：有线/无线网卡、协议与唤醒词", "risk": "low"},
    {"name": "cast.discover", "module": "presence_cast", "category": "身体投屏", "handler": "presence_cast:presence_targets",
     "desc": "发现 DLNA/UPnP、Chromecast、AirPlay、Miracast 屏幕（以太网+Wi‑Fi）", "risk": "low"},
    {"name": "cast.summon", "module": "presence_cast", "category": "身体投屏", "handler": "presence_cast:summon_now",
     "desc": "把 Amika 3D 身体画面投到最近/指定屏幕", "risk": "low"},
    {"name": "cast.dismiss", "module": "presence_cast", "category": "身体投屏", "handler": "presence_cast:dismiss_now",
     "desc": "停止投屏并收回身体画面", "risk": "low"},
    {"name": "cast.voice", "module": "presence_cast", "category": "身体投屏", "handler": "presence_cast:parse_voice_intent",
     "desc": "唤醒词识别「阿米卡过来 / 回去」并触发随叫随到投屏", "risk": "low"},
    # ---------------- 0.41.0 写作自然度/设计审美/全球行业专家（NumPy 主核工具箱，不增加主核） ----------------
    {"name": "write.scan", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:scan_patterns",
     "desc": "扫描中英文模板化/套话/翻译腔表达并给修改建议", "risk": "low"},
    {"name": "write.score", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:ai_flavor_score",
     "desc": "ndarray 特征加权计算 0-100 模板味分数与句长节奏", "risk": "low"},
    {"name": "write.rewrite", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:rewrite_natural",
     "desc": "保守去模板味改写，保留数字/引用/公式/链接与术语", "risk": "low"},
    {"name": "write.plain", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:plain_language",
     "desc": "生硬书面改口语直白并输出逐项改动清单", "risk": "low"},
    {"name": "write.academic", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:polish_academic",
     "desc": "中英文学术润色，保护数据、引用与公式", "risk": "low"},
    {"name": "write.style_distill", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:distill_style_profile",
     "desc": "从参考文本蒸馏句长/标点/语气/常用短语文风画像", "risk": "low"},
    {"name": "write.style_audit", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:style_audit",
     "desc": "待写文本与文风画像相似度比对与修改建议", "risk": "low"},
    {"name": "write.prompt_enhance", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:enhance_prompt",
     "desc": "生成前补充反模板/具体化/保留事实约束", "risk": "low"},
    {"name": "write.workflow", "module": "selfmodel/humanize_toolbox", "category": "写作与设计",
     "handler": "selfmodel.humanize_toolbox:writing_workflow",
     "desc": "规划→初稿→审稿→修订多角色非虚构写作流程", "risk": "low"},
    {"name": "design.brief", "module": "selfmodel/design_taste_toolbox", "category": "写作与设计",
     "handler": "selfmodel.design_taste_toolbox:aesthetic_brief",
     "desc": "按界面类型/情绪/品牌词生成审美方向与验收清单", "risk": "low"},
    {"name": "design.tokens", "module": "selfmodel/design_taste_toolbox", "category": "写作与设计",
     "handler": "selfmodel.design_taste_toolbox:design_tokens_css",
     "desc": "生成配色/字号/间距/圆角 CSS 变量", "risk": "low"},
    {"name": "design.palette", "module": "selfmodel/design_taste_toolbox", "category": "写作与设计",
     "handler": "selfmodel.design_taste_toolbox:palette_from_seed",
     "desc": "单种子色推导配色并校验 WCAG 对比度", "risk": "low"},
    {"name": "design.smell", "module": "selfmodel/design_taste_toolbox", "category": "写作与设计",
     "handler": "selfmodel.design_taste_toolbox:detect_template_smell",
     "desc": "检测紫蓝渐变/等大卡片/大圆角/玻璃拟态/空洞大词等模板味", "risk": "low"},
    {"name": "design.audit", "module": "selfmodel/design_taste_toolbox", "category": "写作与设计",
     "handler": "selfmodel.design_taste_toolbox:audit_design",
     "desc": "页面模板味评分 + 审美任务书一致性审计", "risk": "low"},
    {"name": "expert.route", "module": "selfmodel/industry_experts", "category": "全球行业专家",
     "handler": "selfmodel.industry_experts:rank_industries",
     "desc": "ndarray 向量路由问题到最匹配的全球行业专家", "risk": "low"},
    {"name": "expert.brief", "module": "selfmodel/industry_experts", "category": "全球行业专家",
     "handler": "selfmodel.industry_experts:expert_brief",
     "desc": "行业专家分析任务书：价值链/KPI/框架/风险/区域差异/证据清单", "risk": "low"},
    {"name": "expert.panel", "module": "selfmodel/industry_experts", "category": "全球行业专家",
     "handler": "selfmodel.industry_experts:expert_panel",
     "desc": "复合问题组建跨行业专家小组并分工", "risk": "low"},
    {"name": "expert.list", "module": "selfmodel/industry_experts", "category": "全球行业专家",
     "handler": "selfmodel.industry_experts:list_industries",
     "desc": "列出覆盖的全球行业专家目录", "risk": "low"},
]


def _jsonable(obj: Any, depth: int = 0) -> Any:
    if depth > 6:
        return str(obj)
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _jsonable(v, depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v, depth + 1) for v in obj]
    if is_dataclass(obj):
        try:
            return _jsonable(asdict(obj), depth + 1)
        except Exception:
            pass
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            pass
    return str(obj)


class CapabilityDispatcher:
    """全模块能力注册表 + 安全调用器。"""

    def __init__(self, config: Optional[dict], *, superbody=None, auto_bind: bool = True):
        self.config = config or {}
        self.superbody = superbody
        self._external_superbody = superbody is not None
        self._auto_bind_error = ""
        self.last_error = ""
        self._by_name = {s["name"]: s for s in CAPABILITY_SPECS}
        if self.superbody is None and auto_bind:
            self.bind_superbody()

    def _build_superbody(self):
        """惰性创建并绑定 SuperMultimodal，使独立使用的主核能力调度器也能直接调用内建能力。"""
        try:
            from ..superbody import SuperMultimodal
            return SuperMultimodal(self.config)
        except Exception as exc:  # 保留错误信息，调用时再明确报告
            self._auto_bind_error = f"{type(exc).__name__}: {exc}"
            return None

    def bind_superbody(self, superbody=None):
        """绑定超模；不传参数时自动创建并绑定一个 SuperMultimodal。"""
        provided = superbody is not None
        if superbody is None:
            superbody = self._build_superbody()
        self.superbody = superbody
        self._external_superbody = provided
        return self.superbody

    def ensure_superbody(self):
        if self.superbody is None:
            self.bind_superbody()
        return self.superbody

    @property
    def cfg(self) -> dict:
        raw = self.config.get("superbody") if isinstance(self.config, dict) else None
        return raw if isinstance(raw, dict) else {}

    @property
    def router(self):
        if self.superbody is not None:
            return self.superbody.router
        return None

    # ------------------------------------------------------------------ 注册表
    def specs(self) -> list[dict[str, Any]]:
        out = []
        for s in CAPABILITY_SPECS:
            item = dict(s)
            item["available"] = self.module_available(str(s.get("module") or ""))
            item["native_stage"] = "unified_dispatch"
            out.append(item)
        return out

    def module_available(self, module: str) -> bool:
        if not module:
            return False
        rel = module.replace(".", "/")
        base = Path(__file__).resolve().parents[1]
        for cand in (base / f"{rel}.py", base / rel / "__init__.py"):
            if cand.is_file():
                return True
        return False

    def get(self, name: str) -> Optional[dict]:
        n = str(name or "").strip().lower()
        if n in self._by_name:
            return self._by_name[n]
        for alias, real in {"think": "think.deep", "memory": "memory.recall", "camera": "vision.camera",
                            "screen": "vision.screen", "speak": "voice.speak", "look": "vision.camera"}.items():
            if n == alias:
                return self._by_name.get(real)
        return None

    def categories(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for s in CAPABILITY_SPECS:
            out.setdefault(str(s["category"]), []).append(str(s["name"]))
        return out

    def status(self) -> dict:
        specs = self.specs()
        by_cat = self.categories()
        return {
            "ok": True, "version": HUB_VERSION, "total": len(specs),
            "available": sum(1 for s in specs if s["available"]),
            "categories": {k: len(v) for k, v in by_cat.items()},
            "names": [s["name"] for s in specs],
            "native_stage": "unified_dispatch（已并入统一调度与协议；权重内化需后续训练）",
            "superbody_bound": self.superbody is not None,
            "superbody_source": ("external" if self.superbody is not None and getattr(self, "_external_superbody", False) else "auto" if self.superbody is not None else "none"),
            "superbody_bind_error": self._auto_bind_error,
            "auto_tools": bool(self.cfg.get("auto_tools", True)),
            "allow_dangerous_auto": bool(self.cfg.get("allow_dangerous_auto", False)),
        }

    def list(self, category: Optional[str] = None) -> list[dict]:
        specs = self.specs()
        if category:
            specs = [s for s in specs if s.get("category") == category]
        return specs

    # ------------------------------------------------------------------ 调用
    def invoke(self, name: str, args: Optional[dict] = None, *, confirm: bool = False,
               allow_dangerous: bool = False) -> dict:
        spec = self.get(name)
        if spec is None:
            return {"ok": False, "error": f"未知能力：{name}", "available": False}
        if not self.module_available(str(spec.get("module") or "")):
            return {"ok": False, "error": f"模块不存在：{spec.get('module')}", "capability": spec["name"]}
        if spec.get("confirm") or spec.get("risk") == "high":
            if not (confirm and allow_dangerous):
                return {"ok": False, "needs_confirm": True, "capability": spec["name"],
                        "error": "该能力属于高风险操作，需要宿主显式 confirm + allow_dangerous 才能执行"}
        data = dict(args or {}) if isinstance(args, dict) else {}
        handler = str(spec.get("handler") or "")
        try:
            if handler.startswith("builtin:"):
                res = self._invoke_builtin(handler.split(":", 1)[1], data)
            elif handler.startswith("special:"):
                res = self._invoke_special(handler.split(":", 1)[1], data)
            else:
                res = self._invoke_generic(handler, data)
            return {"ok": True, "capability": spec["name"], "module": spec.get("module"),
                    "risk": spec.get("risk"), "result": _jsonable(res)}
        except Exception as exc:
            self.last_error = f"{spec['name']}: {type(exc).__name__}: {exc}"
            return {"ok": False, "capability": spec["name"], "error": self.last_error}

    def _invoke_generic(self, handler: str, args: dict) -> Any:
        if ":" not in handler:
            raise ValueError(f"无效 handler：{handler}")
        mod_name, fn_name = handler.split(":", 1)
        mod = importlib.import_module(f"amika_ng.{mod_name}")
        fn = getattr(mod, fn_name)
        if not callable(fn):
            raise TypeError(f"{handler} 不可调用")
        sig = inspect.signature(fn)
        params = sig.parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kw = dict(args)
        if "config" in params and "config" not in kw:
            kw["config"] = self.config
        if "router" in params and "router" not in kw:
            r = self.router
            if r is not None:
                kw["router"] = r
        if not has_varkw:
            kw = {k: v for k, v in kw.items() if k in params}
        return fn(**kw)

    # ------------------------------------------------------------------ 内建能力
    def _invoke_builtin(self, name: str, args: dict) -> Any:
        sb = self.ensure_superbody()
        if sb is None:
            detail = f"：{self._auto_bind_error}" if self._auto_bind_error else ""
            raise RuntimeError(f"主核能力调度器未绑定 SuperMultimodal，且自动绑定失败{detail}")
        if name == "persona.status":
            return sb.persona_status()
        if name == "persona.switch":
            pid = str(args.get("persona") or args.get("name") or args.get("id") or "amika")
            return sb.set_persona(pid)
        if name == "memory.recall":
            return sb.recall(str(args.get("query") or args.get("text") or ""), k=args.get("k"))
        if name == "memory.remember":
            return sb.remember(str(args.get("content") or args.get("text") or ""),
                               title=str(args.get("title") or ""), kind=str(args.get("kind") or "note"),
                               source=str(args.get("source") or "supermodel"))
        if name == "memory.list":
            mem = sb.memory
            if mem is None or not hasattr(mem, "list_memories"):
                return []
            return mem.list_memories(limit=int(args.get("limit") or 50))
        if name == "vision.camera":
            return sb.look(args.get("question"), source="camera", speak=False)
        if name == "vision.screen":
            return sb.look(args.get("question"), source="screen", speak=False)
        if name == "vision.image":
            p = args.get("image_path") or args.get("path")
            if not p:
                raise ValueError("vision.image 需要 image_path")
            return sb.perceive(image_path=p)
        if name == "voice.transcribe":
            wav = args.get("wav") or args.get("wav_path")
            if not wav:
                raise ValueError("voice.transcribe 需要 wav")
            return sb.transcribe(wav, language=args.get("language"))
        if name == "voice.speak":
            return sb.say(str(args.get("text") or ""), lang=args.get("lang"), voice=args.get("voice"))
        if name == "voice.synthesize":
            return sb.synthesize(str(args.get("text") or ""), lang=args.get("lang"),
                                 out_wav=args.get("out_wav"), voice=args.get("voice"))
        if name == "voice.listen":
            return sb.listen_once(args.get("seconds"), speak=bool(args.get("speak", False)),
                                  camera=bool(args.get("camera", False)), screen=bool(args.get("screen", False)),
                                  lang=args.get("lang"))
        if name == "body.perform":
            return sb.perform(state=args.get("state"), expression=args.get("expression"),
                              action=args.get("action"), say=args.get("say"), level=args.get("level"),
                              gaze=args.get("gaze"), duration=args.get("duration"))
        if name == "body.react":
            return sb.react(str(args.get("text") or ""))
        if name == "ui.surfaces":
            cfg = self.config if isinstance(self.config, dict) else {}
            return {"pet": bool((cfg.get("pet") or {}).get("enabled", True)),
                    "webui": bool((cfg.get("webui") or {}).get("enabled", False)),
                    "crossui": (cfg.get("crossui") or {}),
                    "platforms": sorted([p.name for p in (Path(__file__).resolve().parent / "platforms").glob("*.py")
                                         if p.name != "__init__.py"])}
        if name == "storage.lowspec":
            return sb.low_spec_profile()
        if name == "storage.status":
            return sb.storage_status()
        if name == "storage.compact":
            return sb.compact_storage(dry_run=bool(args.get("dry_run", False)),
                                      older_than_s=float(args.get("older_than_s") or 0.0),
                                      min_bytes=args.get("min_bytes"),
                                      remove_original=bool(args.get("remove_original", False)))
        if name in ("storage.compress", "storage.decompress", "storage.inspect"):
            from .. import supercompress as sc
            src = args.get("src") or args.get("path")
            if not src:
                raise ValueError(f"{name} 需要 src")
            dst = args.get("dst")
            if name == "storage.compress":
                return sc.compress_file(src, dst, remove_original=bool(args.get("remove_original", False)),
                                        verify=bool(args.get("verify", True)))
            if name == "storage.decompress":
                return sc.decompress_file(src, dst, remove_original=bool(args.get("remove_original", False)),
                                          verify=bool(args.get("verify", True)))
            return sc.inspect(src)
        if name == "native.document":
            from .. import nativeio
            p = args.get("path") or args.get("src")
            if not p:
                raise ValueError("native.document 需要 path")
            return {"ok": True, "engine": "amika-native-ooxml", "path": str(p),
                    "text": nativeio.extract_document(p)}
        if name == "native.ooxml_status":
            from .. import nativeio
            return nativeio.status()
        if name == "native.ocr_image":
            from ..selfnative import SelfOcr
            from ..vision_engine import load_image
            p = args.get("path") or args.get("image_path")
            if not p:
                raise ValueError("native.ocr_image 需要 path")
            return SelfOcr().recognize(load_image(p))
        if name == "native.wakeword_status":
            from ..selfnative import status as nstatus
            tdir = args.get("dir") or args.get("template_dir")
            if not tdir and sb is not None:
                try:
                    from ..config import resolve_config_path
                    tdir = resolve_config_path(sb.config, sb.cfg.get("wakeword_dir") or "data/superbody/wakeword")
                except Exception:
                    tdir = sb.cfg.get("wakeword_dir")
            return nstatus(tdir)
        if name == "media.meeting_minutes":
            return sb.meeting_minutes(str(args.get("text") or ""), title=str(args.get("title") or "会议纪要"),
                                      segments=args.get("segments"), wav=args.get("wav"))
        if name == "media.subtitles_translate":
            from .. import selfmedia as sm
            src = args.get("path") or args.get("input")
            if not src:
                raise ValueError("media.subtitles_translate 需要 path")
            tgt = args.get("target_lang") or args.get("target") or sb.cfg.get("subtitle_lang") or "zh-CN"
            return sm.translate_srt_file(src, args.get("out"), tgt, args.get("source_lang"))
        if name == "media.subtitles_wav":
            wav = args.get("wav") or args.get("audio")
            if not wav:
                raise ValueError("media.subtitles_wav 需要 wav")
            return sb.video_subtitles(wav_path=wav, out_path=args.get("out"),
                                      target_lang=args.get("target_lang") or args.get("target"),
                                      source_lang=args.get("source_lang"))
        if name == "chat.human":
            return sb.small_talk(str(args.get("text") or ""), history=args.get("history"),
                                 lang=args.get("lang"), local_only=bool(args.get("local_only", True)))
        if name.startswith("input."):
            from .. import selfinput as si
            if name == "input.type":
                return si.type_text(str(args.get("text") or ""), method=str(args.get("method") or "auto"),
                                    interval_ms=int(args.get("interval_ms") or 0),
                                    restore_clipboard=bool(args.get("restore_clipboard", True)))
            if name == "input.key":
                return si.press_key(str(args.get("key") or args.get("combo") or ""),
                                    repeat=int(args.get("repeat") or 1),
                                    interval_ms=int(args.get("interval_ms") or 0))
            if name == "input.click":
                return si.click(args.get("x"), args.get("y"), button=str(args.get("button") or "left"),
                                clicks=int(args.get("clicks") or 1),
                                interval_ms=int(args.get("interval_ms") or 60))
            if name == "input.clipboard":
                if "text" in args and args.get("text") is not None:
                    ok = si.set_clipboard(str(args["text"]))
                    return {"ok": ok, "engine": "amika-self-input", "action": "set", "chars": len(str(args["text"]))}
                return {"ok": True, "engine": "amika-self-input", "action": "get", "text": si.get_clipboard()}
        raise ValueError(f"未知内建能力：{name}")

    # ------------------------------------------------------------------ 特殊能力
    def _invoke_special(self, name: str, args: dict) -> Any:
        if name == "business.calc":
            from .. import business as biz
            action = str(args.get("action") or "breakeven").lower()
            params = {k: v for k, v in args.items() if k != "action"}
            fn = {"breakeven": biz.breakeven, "unit_economics": biz.unit_economics,
                  "pricing": biz.pricing, "cashflow": biz.cashflow_forecast,
                  "cashflow_forecast": biz.cashflow_forecast,
                  "projection": biz.financial_projection,
                  "financial_projection": biz.financial_projection,
                  "market": biz.market_sizing, "market_sizing": biz.market_sizing}.get(action)
            if fn is None:
                raise ValueError("business.calc action 支持 breakeven/unit_economics/pricing/cashflow/projection/market")
            sig = inspect.signature(fn)
            kw = {k: v for k, v in params.items() if k in sig.parameters}
            return fn(**kw)
        if name == "book.answer":
            from .. import booklib as bl
            q = str(args.get("question") or args.get("query") or "").strip()
            if not q:
                raise ValueError("book.answer 需要 question")
            index = bl.books_from_config(self.config)
            return bl.answer(q, index, llm=None, top_k=args.get("top_k"),
                             max_context_chars=args.get("max_context_chars"))
        if name == "book.stats":
            from .. import booklib as bl
            return bl.books_from_config(self.config).stats()
        raise ValueError(f"未知特殊能力：{name}")


# ---------------------------------------------------------------------- 模型输出协议解析
_CTRL_RE = re.compile(r"[\[【]\s*(情绪|表情|动作|视线|emotion|expression|action|gaze)\s*[:：]\s*([^\]】]+?)\s*[\]】]")
_CTRL_ALIAS = {"情绪": "emotion", "表情": "expression", "动作": "action", "视线": "gaze"}


def parse_control_tokens(text: str) -> tuple[str, dict]:
    """从超模型输出中解析 `[情绪:happy][动作:nod][视线:left]` 等身体控制 token。"""
    controls: dict[str, Any] = {}
    actions: list[str] = []

    def _sub(m: re.Match) -> str:
        key = m.group(1)
        val = m.group(2).strip()
        key = _CTRL_ALIAS.get(key, key.lower())
        if key == "action":
            if val:
                actions.append(val)
        else:
            controls[key] = val
        return ""

    cleaned = _CTRL_RE.sub(_sub, str(text or ""))
    if actions:
        controls["action"] = actions[0] if len(actions) == 1 else actions
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    return cleaned, controls


def parse_tool_calls(text: str) -> tuple[str, list[dict]]:
    """解析超模型输出中的 JSON 工具调用，兼容 ```json 代码块、裸 JSON 与 tool_calls 数组。"""
    s = str(text or "")
    calls: list[dict] = []
    spans: list[tuple[int, int]] = []
    dec = json.JSONDecoder()

    def _collect(obj: Any) -> None:
        if isinstance(obj, dict):
            if isinstance(obj.get("tool_calls"), list):
                for c in obj["tool_calls"]:
                    _collect(c)
                return
            if isinstance(obj.get("tool"), str):
                calls.append({"tool": obj["tool"], "args": obj.get("args") if isinstance(obj.get("args"), dict) else {}})
            elif isinstance(obj.get("name"), str) and ("args" in obj or "arguments" in obj):
                a = obj.get("args", obj.get("arguments"))
                calls.append({"tool": obj["name"], "args": a if isinstance(a, dict) else {}})

    # 1) fenced code blocks
    for m in re.finditer(r"```(?:json)?\s*(?:\{\s*.*?\}|\[.*?\])\s*```", s, re.S):
        block = m.group(0)
        inner = re.sub(r"^```(?:json)?\s*", "", block)
        inner = re.sub(r"\s*```$", "", inner)
        try:
            _collect(json.loads(inner))
            spans.append(m.span())
        except Exception:
            pass
    # 2) raw JSON objects containing "tool" or "tool_calls"
    i = 0
    while i < len(s):
        if any(a <= i < b for a, b in spans):
            i += 1
            continue
        if s[i] == "{":
            try:
                obj, end = dec.raw_decode(s, i)
                before = len(calls)
                _collect(obj)
                if len(calls) > before:
                    spans.append((i, end))
                i = end
                continue
            except Exception:
                pass
        i += 1
    cleaned = s
    for a, b in sorted(spans, reverse=True):
        cleaned = cleaned[:a] + " " + cleaned[b:]
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, calls
# 兼容名称：外部只应使用新的主核调度器名称。
CapabilityHub = CapabilityDispatcher


def rank_capabilities(query: str, top_k: int = 5, *, specs: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """用 ndarray 词项重合向量对能力做 Top-K 路由（纯 NumPy，无第三方依赖）。"""
    rows = list(CAPABILITY_SPECS if specs is None else specs)
    q = str(query or "").lower()
    tokens = {t for t in re.findall(r"[a-z0-9_.]+|[\u4e00-\u9fff]", q) if t}
    if not rows or not tokens:
        return []
    scores = np.zeros((len(rows),), dtype=np.float32)
    for i, spec in enumerate(rows):
        text = (str(spec.get("name", "")) + " " + str(spec.get("desc", "")) + " " +
                str(spec.get("category", "")) + " " + str(spec.get("handler", ""))).lower()
        hit = sum(1 for t in tokens if t in text)
        exact = 1.0 if str(spec.get("name", "")).lower() in q else 0.0
        scores[i] = float(hit) + 3.0 * exact
    order = np.argsort(-scores, kind="stable")
    out: list[dict[str, Any]] = []
    for idx in order[:max(0, int(top_k))]:
        if scores[int(idx)] <= 0:
            break
        out.append({"spec": rows[int(idx)], "score": float(scores[int(idx)])})
    return out


def capability_matrix(*, specs: Optional[list[dict[str, Any]]] = None) -> np.ndarray:
    """把能力规格编码为 ndarray（类别 one-hot + 风险等级），供主核检索与批处理。"""
    rows = list(CAPABILITY_SPECS if specs is None else specs)
    cats = sorted({str(s.get("category", "")) for s in rows})
    cat_idx = {c: i for i, c in enumerate(cats)}
    risk_map = {"low": 0.0, "medium": 1.0, "high": 2.0}
    mat = np.zeros((len(rows), len(cats) + 1), dtype=np.float32)
    for i, spec in enumerate(rows):
        mat[i, cat_idx[str(spec.get("category", ""))]] = 1.0
        mat[i, -1] = risk_map.get(str(spec.get("risk", "low")), 0.0)
    return mat
