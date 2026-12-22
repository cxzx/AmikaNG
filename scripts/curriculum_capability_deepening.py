# -*- coding: utf-8 -*-
"""为能力中枢中训练覆盖较薄的功能补充第二轮实战语料。

来源：curriculum:capability-deepening
内容：36 条工具调用 JSON（tool + args）和 42 条自然语言使用/边界说明。
写入 conversations.jsonl 与 web_pairs.jsonl（供蒸馏队列消费）。
脚本可重复运行，但通过 source 去重，避免重复追加。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONV = ROOT / "data" / "supermodel" / "conversations.jsonl"
WEB = ROOT / "data" / "supermodel" / "web_corpus" / "web_pairs.jsonl"
REPORT = ROOT / "data" / "supermodel" / "capability_deepening_031.json"
SOURCE = "curriculum:capability-deepening"

TOOL_CALLS = [
    ("调用工具看系统信息", "sys.info", {}),
    ("查正在运行的进程", "sys.processes", {"limit": 15, "sort": "cpu"}),
    ("列出已安装的本地应用", "apps.list", {}),
    ("发现电脑上的软件", "apps.discover", {"refresh": False}),
    ("查看存储状态", "storage.status", {}),
    ("开启低配省空间状态", "storage.lowspec", {}),
    ("用AMSC1压缩文件", "storage.compress", {"src": "data/demo.bin", "dst": "data/demo.amsc1"}),
    ("用AMSC1解压文件", "storage.decompress", {"src": "data/demo.amsc1", "dst": "data/demo.bin"}),
    ("检查原生Office解析", "native.ooxml_status", {}),
    ("检查唤醒词状态", "native.wakeword_status", {}),
    ("用原生解析读Word", "native.document", {"path": "report.docx"}),
    ("看界面有哪些交互面", "ui.surfaces", {}),
    ("列出声音库", "voice.voicebank_list", {}),
    ("看看自研语音状态", "voice.selfvoice_status", {}),
    ("规划一句融合语音", "voice.fusion_plan", {"text": "你好，欢迎回来"}),
    ("合成一句自研语音", "voice.synthesize", {"text": "你好", "out_wav": "out.wav"}),
    ("让数字人挥手", "body.avatar_command", {"text": "挥手"}),
    ("分析这句话的情绪", "body.emotion", {"text": "今天拿到结果真开心"}),
    ("生成这句的口型", "body.visemes", {"text": "你好"}),
    ("列出数字人角色", "body.characters", {}),
    ("列出故事项目", "story.list", {}),
    ("看文档附件列表", "doc.attach_list", {}),
    ("查看书库统计", "book.stats", {}),
    ("列出局域网设备", "home.devices", {}),
    ("看自我修复状态", "repair.status", {}),
    ("诊断自身健康", "repair.diagnose", {}),
    ("看深度思考状态", "think.status", {}),
    ("列出已注册能力", "agent.registry", {}),
    ("看商业每日计划", "business.daily_plan", {}),
    ("看设计与开发规范", "design.guide", {"kind": "web"}),
    ("拆解一段长文档", "doc.long_split", {"text": "第一段。第二段。", "chunk_size": 200}),
    ("算一下样本量", "research.power", {"effect_size": 0.5, "alpha": 0.05, "power": 0.8}),
    ("做两组统计检验", "research.stats", {"a": [1, 2, 3, 4], "b": [2, 3, 4, 5]}),
    ("生成商业画布", "business.canvas", {"name": "示例项目"}),
    ("整理这段会议纪要", "media.meeting_minutes", {"text": "会议讨论了训练计划", "title": "训练会议"}),
    ("像人一样陪我聊聊", "chat.human", {"text": "今天有点累", "local_only": True}),
]

SCENARIOS = [
    ("摄像头能看画面吗？", "vision.camera 会调用摄像头抓帧再交给自研视觉引擎理解画面；涉及隐私时会先明示，只读取当前所需帧。"),
    ("能看我屏幕上的内容吗？", "vision.screen 截取当前屏幕交给视觉引擎，能读窗口文字、控件和图表；默认不上传云端，敏感区域先遮挡。"),
    ("能读CAD图纸摘要吗？", "vision.cad_summary 解析 DXF/DWG 的图层、实体和包围盒，输出图纸摘要；未验证的尺寸不能直接当施工依据。"),
    ("CAD图层怎么列出来？", "vision.cad_layers 列出图纸全部图层及实体类型，include_all=true 才包含空图层，结果带图层名和数量。"),
    ("实时语音怎么分轮次？", "voice.listen 配合 VAD 做语音活动检测和轮次切分，听到完整句子再转写，可以连续多轮对话。"),
    ("音色库怎么查和选？", "voice.voicebank_status 查看内置与自编译音色数量，voice.voicebank_list 列出可用音色后指定 voice 合成。"),
    ("融合TTS怎么更自然？", "voice.fusion_plan 先生成停顿、重音和语气计划，voice.fusion_synth 再用融合 TTS 合成更自然的语音。"),
    ("没有第三方依赖能说话吗？", "voice.selfvoice_status 显示自研纯标准库语音引擎状态，零第三方依赖也能合成基础语音。"),
    ("数字人身体能做什么动作？", "body.perform 接收 action、state、expression，驱动数字人挥手、点头等动作；失败时退回安全姿态。"),
    ("数字人会跟着情绪反应吗？", "body.react 根据文本推断情绪，联动表情、动作和语气回应，让数字人的反应和说话内容一致。"),
    ("怎么识别一句话的情绪？", "body.emotion 用关键词和情感词典给文本打分，输出 emotion、label、intensity 和各类别分数。"),
    ("数字人口型怎么对齐？", "body.visemes 把文本转成 viseme 序列，供数字人按音素驱动嘴型，并与语音时间轴对齐。"),
    ("数字人角色能切换吗？", "body.characters 列出数字人角色预设，可切换外观、声线和动作风格，配置里指定当前角色。"),
    ("能按提示词生成图片吗？", "image.generate 根据提示词生成图片，可设 count、size、seed 和输出目录，默认保留元数据便于追溯。"),
    ("能按文字改一张图吗？", "image.edit 接收 prompt 和 image_path，在保留主体的前提下修改风格、元素或局部内容。"),
    ("设计规范怎么获取？", "design.guide 输出网页、海报等设计规范和检查清单，可用 include_skill 和 max_chars 控制内容长度。"),
    ("能自动搭项目脚手架吗？", "design.scaffold 创建项目骨架，支持 kind、宽高、标题和输出目录；不覆盖已有文件，除非显式 force。"),
    ("能创建长篇小说项目吗？", "story.create 根据标题、题材、设定创建长篇小说项目，自动建章节和角色；story.list 查看已有项目。"),
    ("Office文档能自研生成吗？", "doc.make 用自研 maker 生成 Word、PPT、表格等文档，doc.make_spec 接收结构化规格，输出到指定目录。"),
    ("LaTeX和公式怎么处理？", "doc.latex 把 LaTeX 源码编译为文档，doc.latex_svg 把公式渲染成 SVG，纯自研排版不依赖外部 TeX。"),
    ("长文怎么分块不丢上下文？", "doc.long_split 按 chunk_size 和 overlap 切分长文，保留字符区间与 doc_id，便于检索和摘要。"),
    ("附件怎么导入和引用？", "doc.attach_ingest 导入附件并建立索引，doc.attach_context 按 att_ids 取回上下文，可限制总字符数。"),
    ("书库能做什么？", "book.answer 基于本地书库检索并作答，引用命中的书名和段落；book.stats 查看书库书籍与分块统计。"),
    ("代码学习会直接执行吗？", "code.learn 从来源提取代码模式并登记为学习样本，不直接执行外部代码，学到的片段要经检查才能应用。"),
    ("代码沙箱怎么保证安全？", "code.sandbox_run 在受限沙箱中运行代码，设置超时和资源上限，禁止网络与越权文件访问，返回 stdout 和退出码。"),
    ("自检能查出哪些问题？", "repair.diagnose 检查模块导入、配置、存储和关键依赖，生成健康报告；repair.status 查看修复策略和历史。"),
    ("补丁会自己应用吗？", "repair.propose 根据诊断生成补丁提案，默认只提案不落盘，需确认后才应用，并保留回滚记录。"),
    ("统计检验会自动选方法吗？", "research.stats 自动判断并执行 t 检验、Mann-Whitney 等，返回统计量、p 值和效应量，不给因果结论。"),
    ("样本量怎么估算？", "research.power 用效应量、alpha 和 power 估算每组所需样本量，默认效应量 0.5、alpha 0.05、power 0.8。"),
    ("能搜学术文献吗？", "research.lit_search 检索 arXiv 和 Semantic Scholar，返回标题、作者、年份和摘要；没有网络时明确说失败。"),
    ("能写论文初稿吗？", "research.draft 按论文章节结构生成 LaTeX 初稿，引用来自已有文献库，未检索到的引用会标记待补。"),
    ("商业画布和SWOT能做吗？", "business.canvas 生成九宫格商业模式画布，business.swot 根据优势、劣势、机会、威胁生成 SWOT 文本。"),
    ("经营扫描和每日计划呢？", "business.scan 读取经营台账，找出收入、成本和现金流机会；business.daily_plan 生成每日经营计划。"),
    ("软件管理和安装安全吗？", "apps.list 看软件目录与安装状态，apps.discover 扫描本机已装软件；启动和安装需确认，高风险安装默认拒绝。"),
    ("能调音量亮度和开目标吗？", "sys.volume 和 sys.brightness 调节音量亮度，sys.open 打开安全目标；sys.perform 高风险操作需确认并审计。"),
    ("键鼠和剪贴板能操作吗？", "input.type 输入文本、input.key 按键、input.click 点击、input.clipboard 读写剪贴板，全部走自研输入层并记录审计。"),
    ("局域网智能设备怎么控？", "home.scan 扫描局域网，home.discover 发现设备，home.devices 列出已知设备，home.control 控制前需确认目标。"),
    ("多端交互面怎么查？", "ui.surfaces 返回桌宠、WebUI、跨端平台等交互面状态，配置决定启用哪些端，消息会按端适配。"),
    ("低配模式会砍功能吗？", "storage.lowspec 根据设备自动切换低配模式，只节省空间和缓存占用，不减少能力清单；AMSC1 无损压缩，需要时解压恢复。"),
    ("原生文档和OCR怎么用？", "native.document 用自研 OOXML 解析读取 docx、xlsx、pptx；native.ocr_image 用自研 OCR 识别图片文字。"),
    ("会议纪要和视频字幕怎么做？", "media.meeting_minutes 把会议文本或分段转成含议题、结论和行动项的纪要；字幕同传支持 SRT 和 WAV 输入。"),
    ("平时能像人一样聊天吗？", "chat.human 用本地人格、情绪回应和多轮记忆自然聊天，像人一样接话，但不假装拥有真实人类情感或经历。"),
]


def build_pairs() -> list[dict]:
    pairs = []
    for q, tool, args in TOOL_CALLS:
        answer = json.dumps({"tool": tool, "args": args}, ensure_ascii=False)
        pairs.append({"user": q, "assistant": answer})
    for q, a in SCENARIOS:
        pairs.append({"user": q, "assistant": a})
    return pairs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from amika_ng.selfmodel.distill import clean_pairs

    pairs = [(p["user"], p["assistant"]) for p in build_pairs()]
    cleaned, dropped = clean_pairs(pairs, max_q=120, max_a=300)
    out = []
    for q_raw, a_raw in cleaned:
        q = str(q_raw or "").strip()
        a = str(a_raw or "").strip()
        if not q or not a:
            continue
        out.append({"ts": time.time(), "user": q, "assistant": a, "source": SOURCE})

    existing_sources = set()
    if CONV.exists():
        for line in CONV.read_text(encoding="utf-8").splitlines():
            try:
                if json.loads(line).get("source") == SOURCE:
                    existing_sources.add(SOURCE)
            except Exception:
                continue
    report = {
        "version": "0.31.0",
        "source": SOURCE,
        "generated_pairs": len(pairs),
        "cleaned_pairs": len(cleaned),
        "dropped": dropped,
        "tool_call_pairs": len(TOOL_CALLS),
        "scenario_pairs": len(SCENARIOS),
        "already_present": bool(existing_sources),
        "appended_conversations": 0,
        "appended_web_pairs": 0,
    }

    if not args.dry_run and not existing_sources:
        with CONV.open("a", encoding="utf-8") as f:
            for row in out:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        report["appended_conversations"] = len(out)

        WEB.parent.mkdir(parents=True, exist_ok=True)
        web_added = 0
        with WEB.open("a", encoding="utf-8") as f:
            for row in out:
                if len(row["user"]) <= 60:
                    f.write(json.dumps({
                        "user": row["user"], "assistant": row["assistant"],
                        "topic": "Amika capability deepening", "lang": "zh",
                        "source": f"self:{SOURCE}", "collected_at": row["ts"],
                    }, ensure_ascii=False) + "\n")
                    web_added += 1
        report["appended_web_pairs"] = web_added

    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()