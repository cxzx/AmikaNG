"""团队多模态能力与老板直聊台回归（2026-12-28）。

覆盖：29 人花名册多模态字段、每人独立嗓音卡、识图/识屏本地视觉格式化、
直聊历史持久化、编排器直聊标签与识图工具接线、voice CLI 的 formant_dev 兼容。
不跑真实模型调用，不写生产目录。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEAM = ROOT / "team"
if str(TEAM) not in sys.path:
    sys.path.insert(0, str(TEAM))


def test_roster_29_members_have_multimodal_fields():
    raw = json.loads((TEAM / "roster.json").read_text(encoding="utf-8"))
    members = raw.get("members") if isinstance(raw, dict) else raw
    assert len(members) == 29
    for m in members:
        mm = m.get("multimodal") or {}
        assert m.get("voice_card"), m.get("id")
        assert m.get("multimodal_card"), m.get("id")
        assert mm.get("voice_out") and mm.get("voice_in")
        assert mm.get("vision_ocr") and mm.get("vision_structure")
        assert mm.get("vision_faces") and mm.get("vision_qr")
        assert mm.get("file_input") is True
        assert "PDF" in (mm.get("file_kinds") or []) and "Excel" in (mm.get("file_kinds") or [])
        assert int(mm.get("languages") or 0) >= 19
        assert mm.get("direct_chat") is True


def test_multimodal_text_helpers_and_capability_brief(monkeypatch):
    import multimodal as MM

    monkeypatch.setattr(MM, "voice_card", lambda mid: {
        "base": "Microsoft Kangkang", "semi": -3.2, "formant_dev": 0.992,
        "tilt": -0.01, "rate": 0,
    })
    assert MM.extract_speak("你好 [[speak:老板好]] 再见") == "老板好"
    assert "[[screen:" not in MM.clean_reply("正文 [[screen:找登录按钮]] 结尾")
    spoken = MM.clean_for_speech("【墨岩】第一句。第二句。", limit=20)
    assert spoken and "【" not in spoken
    brief = MM.capability_brief("moyan")
    assert "固定嗓音" in brief and "离线转写" in brief and "OCR" in brief
    assert "文件" in brief and "PDF" in brief
    assert "19" in brief
    block = MM.chat_system_block("moyan")
    assert "直接对话模式" in block and "互不" not in block
    assert "文件" in block


def test_local_vision_analysis_and_format(tmp_path):
    pytest.importorskip("PIL")
    pytest.importorskip("cv2")
    from PIL import Image, ImageDraw

    import multimodal as MM

    p = tmp_path / "sample.png"
    im = Image.new("RGB", (240, 120), (245, 248, 252))
    d = ImageDraw.Draw(im)
    d.rectangle([10, 10, 230, 110], outline=(20, 120, 140), width=3)
    d.text((24, 48), "HELLO 2026", fill=(20, 60, 80))
    im.save(p)

    info = MM._analyze_image(p, ocr_text="HELLO 2026\nSECOND LINE")
    assert info["ok"] and info["width"] == 240 and info["height"] == 120
    assert info["ocr_chars"] > 0 and info["colors"]
    assert isinstance(info["faces"], list) and isinstance(info["qr_codes"], list)
    text = MM.format_image(info, "找文字")
    assert "HELLO 2026" in text and "240×120" in text
    summary = MM.image_summary(info)
    assert "240×120" in summary and "OCR" in summary


def test_chat_hub_history_roundtrip(tmp_path, monkeypatch):
    import chat_hub as H
    import multimodal as MM

    monkeypatch.setattr(MM, "CHAT_DIR", tmp_path)
    monkeypatch.setattr(H, "_members", lambda: [
        {"id": "moyan", "name": "墨岩", "post": "CTO", "gender": "男", "persona": "", "voice": {}}
    ])
    mid = "moyan"
    assert H.load_history(mid) == []
    H.append_history(mid, {"role": "user", "text": "老板好"})
    H.append_history(mid, {"role": "assistant", "text": "老板好，我在"})
    rows = H.load_history(mid)
    assert len(rows) == 2 and rows[0]["role"] == "user"
    ctx = H._context_block(mid, rows)
    assert "老板：老板好" in ctx and "墨岩：老板好，我在" in ctx
    assert (tmp_path / "moyan.jsonl").exists()


def test_orchestrator_wires_chat_and_look_tools():
    src = (TEAM / "orchestrator.py").read_text(encoding="utf-8")
    assert '"chat"' in src and "INTERACTIVE_TAGS" in src
    assert "[[look:" in src or "look|image" in src
    assert "see_screen" in src and "see_image" in src
    assert "multimodal" in src


def test_voice_cli_all_uses_formant_dev(tmp_path, monkeypatch):
    import voice as V

    monkeypatch.setattr(V, "VOICE_DIR", tmp_path)
    monkeypatch.setattr(V, "_roster", lambda: ["moyan"])
    assert V.main(["voice.py", "all"]) == 0
    prof = V.profile("moyan")
    assert "formant_dev" in prof and "formant" not in prof


def test_file_extract_common_formats(tmp_path):
    """直聊台文件上传：文本/CSV/JSON/PDF/Word/Excel/PPT/ZIP/图片/二进制解析。"""
    import zipfile

    import multimodal as MM

    txt = tmp_path / "note.txt"
    txt.write_text("项目代号：青龙-2026\n本周目标：完成多模态文件上传。", encoding="utf-8")
    r = MM.extract_file(txt)
    assert r["ok"] and r["kind"] == "文本/代码" and "青龙-2026" in r["detail"]

    csvp = tmp_path / "data.csv"
    csvp.write_text("姓名,分数\n墨岩,98\n青岚,95\n", encoding="utf-8")
    r = MM.extract_file(csvp)
    assert r["ok"] and r["kind"] == "CSV/表格" and "3 行 × 2 列" in r["summary"] and "墨岩" in r["detail"]

    js = tmp_path / "info.json"
    js.write_text(json.dumps({"项目": "AmikaNG", "成员": 29}, ensure_ascii=False), encoding="utf-8")
    r = MM.extract_file(js)
    assert r["ok"] and r["kind"] == "JSON" and "AmikaNG" in r["detail"]

    try:
        import docx
        doc = docx.Document()
        doc.add_paragraph("DOCX 测试：青龙研发组 29 人")
        doc.save(tmp_path / "doc.docx")
        r = MM.extract_file(tmp_path / "doc.docx")
        assert r["ok"] and r["kind"] == "Word" and "青龙研发组" in r["detail"]
    except ImportError:
        pass

    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "预算"
        ws.append(["项目", "金额"])
        ws.append(["GPU", 100])
        wb.save(tmp_path / "tab.xlsx")
        r = MM.extract_file(tmp_path / "tab.xlsx")
        assert r["ok"] and r["kind"] == "Excel" and "工作表：预算" in r["detail"] and "GPU" in r["detail"]
    except ImportError:
        pass

    try:
        from pptx import Presentation
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = "PPT 测试：多模态升级"
        prs.save(tmp_path / "deck.pptx")
        r = MM.extract_file(tmp_path / "deck.pptx")
        assert r["ok"] and r["kind"] == "PPT" and "多模态升级" in r["detail"]
    except ImportError:
        pass

    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((72, 72), "PDF TEST: AmikaNG file upload 2026")
        pdf.save(tmp_path / "doc.pdf")
        r = MM.extract_file(tmp_path / "doc.pdf")
        assert r["ok"] and r["kind"] == "PDF" and "AmikaNG file upload" in r["detail"]
    except ImportError:
        pass

    zp = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("readme.txt", "hello")
        z.writestr("src/a.py", "print(1)")
    r = MM.extract_file(zp)
    assert r["ok"] and r["kind"] == "ZIP 压缩包" and "readme.txt" in r["detail"]

    try:
        from PIL import Image
        Image.new("RGB", (120, 80), (240, 248, 252)).save(tmp_path / "pic.png")
        r = MM.extract_file(tmp_path / "pic.png")
        assert r["ok"] and r["kind"] == "图片" and "120×80" in r["summary"]
    except ImportError:
        pass

    blob = tmp_path / "blob.bin"
    blob.write_bytes(bytes(range(256)) * 4)
    r = MM.extract_file(blob)
    assert r["kind"] == "二进制" and "无法直接读取正文" in r["summary"]
    assert r["ok"] is False


def test_chat_hub_upload_name_and_endpoint_guard(tmp_path, monkeypatch):
    import chat_hub as H
    import multimodal as MM

    assert H._safe_upload_name("../../秘密/报告.pdf") == "报告.pdf"
    assert "/" not in H._safe_upload_name("a\\b/c.txt") and "\\" not in H._safe_upload_name("a\\b/c.txt")
    assert H._safe_upload_name("") == "file.bin"
    monkeypatch.setattr(MM, "ATTACH_DIR", tmp_path)
    p = H._save_attachment_named("moyan", b"hello file", "../../测试 报告.txt")
    assert p.exists() and p.parent == tmp_path and p.name.endswith("测试 报告.txt")
    assert H._decode_data_url("data:text/plain;base64,aGVsbG8=")[0] == b"hello"
    assert H.MAX_FILES_PER_MSG == 4 and H.MAX_FILE_BYTES == 12 * 1024 * 1024