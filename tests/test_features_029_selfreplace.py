"""0.29.0 自研替代套件回归：nativeio、字符 n-gram LM/CTC 束搜索、自研 OCR、自研唤醒词、语音工作室自研优先。"""
from __future__ import annotations

import json
import math
import struct
import wave
import zipfile
from pathlib import Path

import pytest

from amika_ng import nativeio
from amika_ng.selfmodel.asr_decode import CharNgramLM, ctc_prefix_beam_search, train_lm_file, lm_status
from amika_ng.selfnative import SelfOcr, WakeWordDetector, status as native_status


def _wav(path: Path, samples: list[float], sr: int = 16000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, v)) * 32767)) for v in samples))
    return path


def test_nativeio_docx_pptx_xlsx(tmp_path):
    docx = tmp_path / "a.docx"
    with zipfile.ZipFile(docx, "w") as z:
        z.writestr("word/document.xml",
                   '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   '<w:body><w:p><w:r><w:t>你好 Amika</w:t></w:r></w:p>'
                   '<w:p><w:r><w:t>第二段</w:t></w:r></w:p></w:body></w:document>')
    assert nativeio.can_extract(docx)
    got = nativeio.extract_docx(docx)
    assert isinstance(got, str) and "你好 Amika" in got and "第二段" in got
    pptx = tmp_path / "b.pptx"
    with zipfile.ZipFile(pptx, "w") as z:
        z.writestr("ppt/slides/slide1.xml",
                   '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                   'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                   '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>幻灯片标题</a:t></a:r></a:p>'
                   '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    ppt = nativeio.extract_pptx(pptx)
    assert "幻灯片标题" in ppt and "幻灯片 1" in ppt
    xlsx = tmp_path / "c.xlsx"
    with zipfile.ZipFile(xlsx, "w") as z:
        z.writestr("xl/sharedStrings.xml",
                   '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<si><t>名称</t></si><si><t>数值</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml",
                   '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>42</v></c></row></sheetData></worksheet>')
    xl = nativeio.extract_xlsx(xlsx)
    assert "名称" in xl and "42" in xl
    with pytest.raises(nativeio.NativeIOError):
        nativeio.extract_docx(xlsx)


def test_nativeio_bad_zip(tmp_path):
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(nativeio.NativeIOError):
        nativeio.extract_docx(bad)
    assert nativeio.status()["version"] == nativeio.NATIVEIO_VERSION


def test_char_ngram_lm_train_save_and_score(tmp_path):
    corpus = tmp_path / "corpus.txt"
    corpus.write_text("你好世界\n你好朋友\n世界你好\n你好你好\n", encoding="utf-8")
    model_dir = tmp_path / "lm"
    info = train_lm_file(corpus, model_dir)
    assert info["ok"] and info["total_chars"] > 10 and Path(info["out"]).name == "asr_lm.json"
    lm = CharNgramLM.from_file(info["out"])
    s1 = lm.logp(None, "你")
    s2 = lm.logp("你", "好")
    s3 = lm.logp("好", "世")
    assert s1 < 0 and s2 < 0 and s3 < 0
    assert lm.logp("你", "好") > lm.logp("世", "好")  # 语料里“你好”更常见
    st = lm_status(model_dir)
    assert st["available"] and st["total_chars"] == info["total_chars"]


def test_ctc_prefix_beam_search_prefers_known_text():
    # 词表: 0=blank, 1='你', 2='好'
    # 时间步依次强烈倾向 你, 你(blank 后), 好
    frames = []
    for ch in (1, 0, 2):
        row = [-8.0, -8.0, -8.0]
        row[ch] = -0.05
        frames.append(row)
    text, conf = ctc_prefix_beam_search(frames, ["", "你", "好"], beam_size=4)
    assert text == "你好"
    assert conf > 0.5


def _decoded(text: str, scale: int = 4, pad: int = 8):
    from amika_ng.vision_engine import DecodedImage
    from amika_ng.selfnative import _GLYPHS
    glyphs = [_GLYPHS[c] for c in text]
    w = pad * 2 + len(glyphs) * (5 * scale + scale)
    h = pad * 2 + 7 * scale
    rows = [[0] * w for _ in range(h)]
    for gi, g in enumerate(glyphs):
        ox = pad + gi * (5 * scale + scale)
        oy = pad
        for gy, line in enumerate(g):
            for gx, c in enumerate(line):
                if c == "#":
                    for dy in range(scale):
                        for dx in range(scale):
                            rows[oy + gy * scale + dy][ox + gx * scale + dx] = 1
    rgb = bytes(0 if v else 255 for row in rows for v in row for _ in range(3))
    return DecodedImage(width=w, height=h, rgb=rgb, fmt="raw", source="test")


def test_self_ocr_reads_bitmap_glyphs():
    img = _decoded("A12")
    got = SelfOcr().recognize(img)
    assert got["ok"] and got["engine"] == "amika-self-ocr-bitmap"
    assert got["text"] == "A12", got
    assert got["confidence"] >= 0.9
    assert native_status()["ocr"]["external_dependencies"] == []


def _tone(parts: list[tuple[float, float]], sr: int = 16000) -> list[float]:
    out = []
    for freq, sec in parts:
        n = int(sr * sec)
        out += [0.4 * math.sin(2 * math.pi * freq * i / sr) for i in range(n)]
    return out


def test_wakeword_enroll_and_match(tmp_path):
    tdir = tmp_path / "wake"
    det = WakeWordDetector(tdir, threshold=0.35)
    word = _tone([(300, 0.12), (900, 0.15), (500, 0.12)])
    other = _tone([(1800, 0.12), (2500, 0.15), (1200, 0.12)])
    info = det.enroll_samples("amika", word)
    assert info["ok"] and Path(info["template"]).is_file()
    det2 = WakeWordDetector(tdir, threshold=0.35)
    hit = det2.match(word)
    miss = det2.match(other)
    assert hit["ok"] and hit["matched"], hit
    assert not miss["matched"], miss
    # 无模板目录：状态正常且不报错
    st = native_status(tmp_path / "empty")
    assert st["ok"] and st["wakeword"]["templates"] == 0


def test_self_voice_studio_prefers_self(tmp_path):
    from amika_ng import voice_studio as vs
    cfg = {"voicebank": {"dir": str(tmp_path / "voices")},
           "voice_studio": {"output_dir": str(tmp_path / "out")}}
    out = tmp_path / "out" / "demo.wav"
    res = vs._local_synthesize("自研语音测试。", "zh-CN", out, cfg, voice="longnv")
    assert res["ok"] and res["backend"] == "self" and Path(res["audio"]).is_file()
    assert "Self" in res["engine"] or "amika" in res["engine"].lower() or "voice" in res["engine"].lower()
    assert Path(res["audio"]).stat().st_size > 1000


def test_build_tts_auto_self_only():
    from amika_ng.interpret.live import build_tts
    tts = build_tts({"interpret": {"tts": {"enabled": True, "engine": "auto"}}})
    assert tts is not None
    name = type(tts).__name__.lower()
    assert any(k in name for k in ("self", "amika", "speech", "voice")), type(tts).__name__
    assert "piper" not in name and "windows" not in name


def test_vision_ocr_flags_self_engine(tmp_path):
    from amika_ng.vision_engine import analyze_image, make_test_image
    p = tmp_path / "text.png"
    p.write_bytes(make_test_image("text", 120, 60))
    res = analyze_image(str(p))
    assert res["ok"] and res["ocr_available"] is True and res["ocr_engine"] == "amika-self-ocr"