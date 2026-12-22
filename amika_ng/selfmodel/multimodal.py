"""Amika 自研多模态接口（0.22.0）：视觉编码特征 → 文本条件 token → 自研语言模型。

纯 NumPy / 标准库实现：
  * 视觉编码器：vision_engine.analyze_image() 输出类别、尺寸、文字行数、文字系统、OCR、颜色等特征；
  * 投影器（projector）：把视觉特征压成紧凑、稳定的条件序列 `[图像:...]`（字节级 BPE 可直接编码）；
  * 融合器（fuse）：把图像条件 token 与用户文本拼成语言模型输入，实现「看图回答」；
  * 训练语料 corpus_ext 与本模块共享同一格式，保证训练/推理一致。

这是自研的「轻量视觉-语言融合」：不是百亿参数 VLM，但模型确实消费视觉条件 token 并据此生成回答。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

# 图像条件 token 前缀（纯文本标记，用字节级 BPE 编码，不改变词表 specials，兼容旧分词器）
IMAGE_PREFIX = "[图像:"
IMAGE_END = "]"

_KIND_ZH = {
    "blank": "空白图",
    "text": "文字图",
    "drawing": "绘画线稿",
    "photo": "照片",
    "chart": "图表",
    "error": "读取失败",
}

_KIND_EN = {
    "blank": "blank image",
    "text": "text image",
    "drawing": "drawing or line art",
    "photo": "photo",
    "chart": "chart",
    "error": "unreadable image",
}

_KIND_RU = {
    "blank": "пустое изображение",
    "text": "изображение с текстом",
    "drawing": "рисунок или скетч",
    "photo": "фотография",
    "chart": "диаграмма",
    "error": "ошибка чтения",
}


def _safe_int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except Exception:
        return default


def kind_of(res: Optional[dict]) -> str:
    if not isinstance(res, dict):
        return "unknown"
    k = str(res.get("classification") or res.get("kind") or "").strip().lower()
    if k:
        return k
    label = str(res.get("label") or "")
    if "空白" in label:
        return "blank"
    if "文字" in label or "文档" in label:
        return "text"
    if "线稿" in label or "绘画" in label or "简笔" in label:
        return "drawing"
    if "照片" in label:
        return "photo"
    if "图表" in label:
        return "chart"
    return "unknown"


def analysis_to_condition(res: Optional[dict]) -> str:
    """视觉特征 → 紧凑条件 token（训练与推理共用）。"""
    if not isinstance(res, dict) or not res.get("ok", True):
        err = str((res or {}).get("error") or "unknown")[:40]
        return f"{IMAGE_PREFIX}error|err:{err}{IMAGE_END}"
    kind = kind_of(res)
    w = _safe_int(res.get("width"), 0)
    h = _safe_int(res.get("height"), 0)
    lines = _safe_int(res.get("text_lines"), 0)
    scripts = res.get("text_scripts") or []
    if isinstance(scripts, dict):
        scripts = list(scripts.keys())
    scripts = [str(s.get("name") or s.get("script") or "") if isinstance(s, dict) else str(s)
               for s in scripts[:4]]
    scripts = [s for s in scripts if s]
    scripts_txt = ",".join(scripts) or "无"
    conf = res.get("confidence")
    try:
        conf_txt = f"{float(conf):.2f}"
    except Exception:
        conf_txt = "?"
    colors = res.get("dominant_colors") or []
    if isinstance(colors, dict):
        colors = list(colors.keys())
    color_tokens = []
    for c in colors[:3]:
        if isinstance(c, dict):
            color_tokens.append(str(c.get("name") or c.get("hex") or c.get("rgb") or ""))
        else:
            color_tokens.append(str(c))
    colors_txt = ",".join(x for x in color_tokens if x) or "无"
    ocr_txt = str(res.get("ocr_text") or "").strip().replace("\n", " ").replace("[", "（").replace("]", "）")[:80] or "无"
    return (f"{IMAGE_PREFIX}{kind}|{w}x{h}|行:{lines}|文:{scripts_txt}|色:{colors_txt}|"
            f"信:{conf_txt}|OCR:{ocr_txt}{IMAGE_END}")


def build_image_condition(results: Iterable[dict], *, max_images: int = 3) -> str:
    conds = [analysis_to_condition(r) for r in list(results or [])[:max_images]]
    return " ".join(conds)


def fuse_prompt(user_text: str, results: Optional[Iterable[dict]] = None) -> str:
    """把图像条件 token 与用户文本拼成语言模型输入。"""
    text = str(user_text or "").strip()
    cond = build_image_condition(results or [])
    if cond and text:
        return f"{cond} 用户:{text}"
    if cond:
        return f"{cond} 用户:请识别这张图片"
    return text


def image_kind_text(kind: str, lang: str = "zh") -> str:
    table = {"zh": _KIND_ZH, "en": _KIND_EN, "ru": _KIND_RU}.get(lang, _KIND_ZH)
    return table.get(kind, _KIND_ZH.get("blank", "图片"))


def describe_condition(kind: str, *, lang: str = "zh", lines: int = 0, width: int = 0, height: int = 0,
                       scripts: Optional[list] = None, ocr_text: str = "", colors: Optional[list] = None) -> str:
    """按条件生成训练目标回答（多语言）。"""
    scripts = list(scripts or [])
    colors = list(colors or [])
    lang = lang if lang in ("zh", "en", "ru") else "zh"
    if lang == "en":
        if kind == "blank":
            return "This is a blank image: solid white or solid color, no recognizable content."
        if kind == "text":
            s = f"This is a text image or document screenshot, about {lines} text line(s)."
            if scripts:
                s += " Detected scripts: " + ", ".join(scripts) + "."
            return s + " I can locate text regions; enable OCR for exact transcription."
        if kind == "drawing":
            return "This is a drawing or line art: simple color blocks and clear edges; I can see the main shapes."
        if kind == "photo":
            return "This is a photo or complex color image with rich color transitions; main colors: " + (", ".join(colors) or "varied") + "."
        return "I analyzed the image and extracted its visual features."
    if lang == "ru":
        if kind == "blank":
            return "Это пустое изображение: однотонный белый или цветной фон, распознаваемого содержимого нет."
        if kind == "text":
            s = f"Это изображение с текстом или скриншот документа, около {lines} строк текста."
            if scripts:
                s += " Обнаруженные письменности: " + ", ".join(scripts) + "."
            return s + " Могу выделить области текста; для точной расшифровки включите OCR."
        if kind == "drawing":
            return "Это рисунок или скетч: простые цветовые блоки и чёткие края, основные формы видны."
        if kind == "photo":
            return "Это фотография или сложное цветное изображение с богатыми переходами цветов; основные цвета: " + (", ".join(colors) or "разные") + "."
        return "Я проанализировал изображение и извлёк его визуальные признаки."
    # 中文
    if kind == "blank":
        return "这是一张空白图片，画面是纯白或纯色，没有可识别内容。"
    if kind == "text":
        s = f"这是一张文字图片/文档截图，约 {lines} 行文字区域。"
        if scripts:
            s += " 检测到文字系统：" + "、".join(scripts) + "。"
        if ocr_text and ocr_text != "无":
            s += f" OCR 识别到：{ocr_text[:60]}。"
        else:
            s += " 我可以定位文字区域；安装 Tesseract 后可做多语言 OCR 转写。"
        return s
    if kind == "drawing":
        return "这是一张绘画/线稿/示意图，色块较简洁、边缘清晰，能看到主要图形轮廓。"
    if kind == "photo":
        return "这是一张照片/复杂彩色图像，色彩过渡丰富，主色为" + ("、".join(colors) or "多种颜色") + "。"
    return "我已经分析完图片，并提取了图像类型、文字区域和颜色等特征。"


def extract_user_text_and_images(messages: list) -> tuple[str, list[str]]:
    """从 OpenAI 风格消息中提取最后一条用户文本与图片源。"""
    text = ""
    images: list[str] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        if str(m.get("role") or "").lower() not in ("user", "human"):
            continue
        c = m.get("content")
        if isinstance(c, str):
            text = c
        elif isinstance(c, list):
            texts = []
            for part in c:
                if isinstance(part, str):
                    texts.append(part)
                    continue
                if not isinstance(part, dict):
                    continue
                typ = str(part.get("type") or "").lower()
                if typ in ("text", "input_text") or (not typ and part.get("text")):
                    texts.append(str(part.get("text") or ""))
                elif typ in ("image_url", "image", "input_image", "image_path"):
                    val = part.get("image_url") or part.get("image") or part.get("url") or part.get("path") or part.get("image_path") or part.get("data")
                    if isinstance(val, dict):
                        val = val.get("url") or val.get("path") or val.get("data")
                    if val:
                        images.append(str(val))
            text = "\n".join(t for t in texts if t)
        for key in ("images", "image_paths"):
            val = m.get(key)
            if isinstance(val, (list, tuple)):
                images.extend(str(x) for x in val if x)
            elif val:
                images.append(str(val))
        if m.get("image_path"):
            images.append(str(m.get("image_path")))
    return text.strip(), images


def analyze_sources(sources: Iterable[str], *, base_dir: Optional[str] = None,
                    ocr_langs=None, max_images: int = 3) -> list[dict]:
    from . import eyes as ve
    out = []
    for src in list(sources or [])[:max_images]:
        try:
            out.append(ve.analyze_image(src, base_dir=base_dir, ocr_langs=ocr_langs))
        except Exception as exc:
            out.append({"ok": False, "error": f"{type(exc).__name__}: {exc}", "classification": "error"})
    return out