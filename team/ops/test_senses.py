"""感官与语言层自检：语言、学术、嗓音卡、识屏标签。

不合成音频（慢），只校验参数与文本层；合成/识屏另有实跑记录在 journal。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import academic  # noqa: E402
import lang  # noqa: E402
import voice  # noqa: E402


def test_lang_detect_scripts():
    assert lang.detect("请把语料跑一遍") == "zh"
    assert lang.detect("Please rerun the corpus") == "en"
    assert lang.detect("Перезапусти корпус, пожалуйста") == "ru"
    assert lang.detect("コーパスを再実行してください") == "ja"
    assert lang.detect("한국어로 답해 주세요") == "ko"


def test_lang_instruction_only_for_foreign():
    assert lang.instruction("今天天气不错") == ""
    ins = lang.instruction("Bitte antworte auf Deutsch")
    assert "德" in ins or "de" in ins.lower()


def test_lang_ability_covers_trio():
    for mid in ("moyan", "bailu", "ninghui"):
        got = lang.ability(mid)
        assert "zh" in got and "en" in got and "ru" in got


def test_academic_gate():
    assert academic.detect("今天把看板同步一下")["academic"] is False
    d = academic.detect("写一段综述，给出样本量和 p 值，并引 arXiv:2410.01234")
    assert d["academic"] is True
    assert "学术模式" in academic.instruction("综述 方法与样本量 p 值")


def test_academic_fix_and_read():
    assert "softmax" in academic.fix_transcript("用 软最大 输出")
    assert "Transformer" in academic.fix_transcript("变换器 结构")
    # 「变压器」在电气语境是真词，不能一律改写
    assert academic.fix_transcript("变压器 结构") == "变压器 结构"
    spoken = academic.read_aloud("O(n log n)，α = 0.05，p < 0.01")
    assert "大O" in spoken and "阿尔法" in spoken and "小于" in spoken
    assert "下标" in academic.read_aloud("x_i 表示第 i 个")


def test_academic_citations_and_audit():
    c = academic.citations("见 doi:10.1000/xyz.123 与 arXiv:2410.01234v2")
    assert c["doi"] == ["10.1000/xyz.123"]
    assert c["arxiv"] == ["2410.01234v2"]
    issues = academic.audit("结果显示显著，[1] 有支持")
    assert issues, "有角标无 DOI/无 p 值时应报可疑"


def test_voice_profiles_distinct_and_in_range():
    import life

    semis = {"男": [], "女": []}
    for mid in life.SEEDS:
        p = voice.profile(mid)
        g = life.gender(mid)
        assert p["gender"] == g
        assert "semi" in p, "嗓音卡改用确定性半音偏移，不再依赖实测校准"
        assert abs(float(p["formant_dev"]) - 1.0) <= 0.031
        semis[g].append(float(p["semi"]))
    # 男声偏移 -3.2~0.2 半音、女声 -3.4~2.2 半音，且同性别内互不重复
    assert -4.0 <= min(semis["男"]) and max(semis["男"]) <= 0.5, semis["男"]
    assert -4.0 <= min(semis["女"]) and max(semis["女"]) <= 2.5, semis["女"]
    assert len(set(round(v, 2) for v in semis["男"])) == len(semis["男"])
    assert len(set(round(v, 2) for v in semis["女"])) == len(semis["女"])


def test_screen_tag_and_path():
    import screen

    assert hasattr(screen, "look") and hasattr(screen, "grab")
    out = Path(r"D:\AmikaNG\artifacts\screen")
    assert str(screen.OUT) == str(out), "识屏图必须落 D 盘"


def test_journal_records_senses():
    import orchestrator as O

    j = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\logs\journal.jsonl")
    assert j.exists()
    kinds = set()
    for line in j.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            kinds.add(json.loads(line).get("event"))
        except Exception:  # noqa: BLE001
            continue
    assert "screen_ocr" in kinds or "screen_look" in kinds, "识屏还没被真实调用过"
    assert "speak" in kinds, "语音动作还没被真实触发过"