"""成员个人情绪状态机（2026-12-27，老板要求「团队每人增加独人情绪」）。

每个人有自己的一套情绪，不是全队共用一个心情：

* 每个成员有独立的**性情基线**（valence/energy/stress/focus + 中文性情标签），
  由「岗位气质」+「id 稳定扰动」共同决定，所以 29 个人 29 种底子；
* 情绪随真实事件变化：任务落盘、被驳回、超时、未落盘、老板表扬、老板批评、开会、闲置；
* 情绪按时间**回落**到自己的基线（半衰期 6 小时），不会一直高涨或一直低落；
* 每次派活时把当前状态压成两行注入提示词，只影响**表达方式和工作取舍**，
  不允许把情绪写进结论、不允许编造事实；
* 状态文件是本人私有的（D:\\AmikaNG\\memory\\team\\emotions\\<id>.json），
  别的成员读不到，也不进公开摘要，不进 git。

命令行：
    python mood.py all                 # 29 人情绪总览
    python mood.py show <id>           # 单人详情
    python mood.py feel <id> <event> [备注]
    python mood.py reset <id>          # 回基线
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DIR = Path(r"D:\AmikaNG\memory\team\emotions")
JOURNAL = HERE / "logs" / "journal.jsonl"
HALF_LIFE_H = 6.0

# ---- 性情原型：岗位气质决定底子，id 扰动做出个体差异 -------------------------
ARCHETYPES: dict[str, dict] = {
    "calm": {          # 冷静理性：低波动、低压力
        "label": "冷静理性型",
        "base": {"v": 0.18, "e": 0.58, "s": 0.22, "f": 0.78},
        "swing": 0.7,
    },
    "cautious": {      # 谨慎求证：压力偏高、专注高
        "label": "谨慎求证型",
        "base": {"v": 0.08, "e": 0.52, "s": 0.34, "f": 0.82},
        "swing": 0.8,
    },
    "fiery": {         # 热情冲刺：精力高、起伏大
        "label": "热情冲刺型",
        "base": {"v": 0.34, "e": 0.80, "s": 0.30, "f": 0.66},
        "swing": 1.25,
    },
    "tender": {        # 敏感细腻：对驳回/批评更敏感
        "label": "敏感细腻型",
        "base": {"v": 0.14, "e": 0.54, "s": 0.40, "f": 0.70},
        "swing": 1.35,
    },
    "steady": {        # 稳重守成：不易被打乱
        "label": "稳重守成型",
        "base": {"v": 0.20, "e": 0.50, "s": 0.24, "f": 0.74},
        "swing": 0.6,
    },
    "stubborn": {      # 倔强攻坚：被打回反而更硬
        "label": "倔强攻坚型",
        "base": {"v": 0.10, "e": 0.70, "s": 0.32, "f": 0.80},
        "swing": 1.0,
    },
}

# 岗位 → 原型（没列到的按角色关键词兜底）
ROLE_ARCHETYPE: dict[str, str] = {
    "moyan": "calm", "mingshu": "calm", "jiran": "steady", "yunchi": "steady",
    "bailu": "cautious", "changeng": "cautious", "yanzhou": "cautious",
    "zhiheng": "cautious", "lizhun": "cautious", "gewu": "cautious",
    "xuanpu": "stubborn", "tanyuan": "stubborn", "xinhui": "stubborn",
    "yanwei": "stubborn", "zhushan": "stubborn", "shiqu": "stubborn",
    "qinglan": "tender", "ninghui": "tender", "songjian": "tender",
    "guanlan": "tender", "suwen": "tender", "tingyun": "tender",
    "bailu_": "cautious",
    "m19": "tender", "m24": "cautious", "m27": "fiery", "m13": "fiery",
    "caiwei": "fiery", "zhiwei": "fiery", "shouzhuo": "steady",
}

# 事件 → 四维增量（再乘个人 swing）
EVENTS: dict[str, dict] = {
    "done":        {"v": 0.10, "e": -0.02, "s": -0.12, "f": 0.03},
    "landed":      {"v": 0.12, "e": 0.02, "s": -0.10, "f": 0.05},
    "rejected":    {"v": -0.16, "e": -0.02, "s": 0.16, "f": -0.06},
    "failed":      {"v": -0.12, "e": -0.04, "s": 0.12, "f": -0.04},
    "timeout":     {"v": -0.08, "e": -0.06, "s": 0.10, "f": -0.04},
    "idle":        {"v": -0.03, "e": -0.03, "s": -0.01, "f": -0.03},
    "dispatch":    {"v": 0.01, "e": 0.03, "s": 0.01, "f": 0.03},
    "praise":      {"v": 0.20, "e": 0.08, "s": -0.14, "f": 0.02},
    "criticism":   {"v": -0.18, "e": -0.02, "s": 0.16, "f": 0.02},
    "meeting":     {"v": 0.02, "e": 0.02, "s": 0.02, "f": 0.02},
    "publish":     {"v": 0.08, "e": 0.03, "s": -0.04, "f": 0.02},
}

# 各性情在低/中/高三档的「表达纪律」，注入提示词
STYLE = {
    "calm": {
        "low": "话会更短，只留判断和证据，不解释情绪。",
        "mid": "按老习惯：结论先行、证据随后，语气平稳。",
        "high": "难得有点兴致，可以多给半句方向性建议，但别铺陈。",
    },
    "cautious": {
        "low": "先把不确定的地方点出来，宁可少承诺一句。",
        "mid": "先给证据再下结论，缺证据的项写「未拿到 + 原因」。",
        "high": "可以顺手补一条自检清单，别借机放大工作量。",
    },
    "fiery": {
        "low": "别硬撑，能拆小步就拆小步，先交一版可验收的。",
        "mid": "推进节奏保持，先落最小闭环再谈优化。",
        "high": "趁劲头把最难的一块先做掉，但仍然只交能验收的东西。",
    },
    "tender": {
        "low": "被打回不等于被否定，只写事实和下一步，不写自我评价。",
        "mid": "稳住节奏，注意别为了照顾情绪而模糊结论。",
        "high": "可以把发现的细节多说一句，但结论仍要硬。",
    },
    "steady": {
        "low": "照常推进，不因一次失败改节奏。",
        "mid": "按部就班，先把必须项做完。",
        "high": "有余力就补一条长期影响，别扩张范围。",
    },
    "stubborn": {
        "low": "越被卡越要拆原因，别用蛮力重复同一条路。",
        "mid": "死磕可以，但要先证伪再动手。",
        "high": "把硬骨头啃下来的同时留回退路径。",
    },
}


# --------------------------------------------------------------------------- #
def state_dir() -> Path:
    d = Path(os.environ.get("AMIKA_MOOD_DIR") or DEFAULT_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _seed(mid: str) -> float:
    h = hashlib.sha256(mid.encode("utf-8")).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF  # 0..1 稳定


def archetype_of(mid: str) -> str:
    a = ROLE_ARCHETYPE.get(mid)
    if a:
        return a
    # 未知 id：按 hash 分到原型，保证也有自己的底子
    keys = list(ARCHETYPES)
    return keys[int(_seed(mid) * len(keys)) % len(keys)]


def baseline(mid: str) -> dict:
    """个人基线：原型底子 ± 由 id 决定的稳定扰动（每人不同）。"""
    arch = ARCHETYPES[archetype_of(mid)]
    j = _seed(mid)
    j2 = _seed(mid + "#2")
    j3 = _seed(mid + "#3")
    base = dict(arch["base"])
    base["v"] = _clip(base["v"] + (j - 0.5) * 0.22, -0.9, 0.9)
    base["e"] = _clip(base["e"] + (j2 - 0.5) * 0.20, 0.15, 0.95)
    base["s"] = _clip(base["s"] + (j3 - 0.5) * 0.18, 0.05, 0.85)
    base["f"] = _clip(base["f"] + (j - j2) * 0.14, 0.3, 0.95)
    return base


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _path(mid: str) -> Path:
    return state_dir() / f"{mid}.json"


def load(mid: str) -> dict:
    p = _path(mid)
    base = baseline(mid)
    st = {"id": mid, "v": base["v"], "e": base["e"], "s": base["s"], "f": base["f"],
          "ts": time.time(), "events": 0, "last": ""}
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            for k in ("v", "e", "s", "f"):
                if isinstance(raw.get(k), (int, float)):
                    st[k] = float(raw[k])
            st["ts"] = float(raw.get("ts") or time.time())
            st["events"] = int(raw.get("events") or 0)
            st["last"] = str(raw.get("last") or "")
        except Exception:  # noqa: BLE001  坏文件回落到基线，不让情绪把派单拖死
            pass
    return _decay(st, base)


def _decay(st: dict, base: dict) -> dict:
    dt_h = max(0.0, (time.time() - float(st.get("ts") or time.time())) / 3600.0)
    if dt_h <= 0:
        return st
    k = 1.0 - math.pow(0.5, dt_h / HALF_LIFE_H)
    for dim in ("v", "e", "s", "f"):
        st[dim] = st[dim] + (base[dim] - st[dim]) * k
    st["ts"] = time.time()
    return st


def save(mid: str, st: dict) -> None:
    p = _path(mid)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def feel(mid: str, event: str, note: str = "") -> dict:
    """按事件改变某个人的情绪，返回新状态。"""
    base = baseline(mid)
    st = load(mid)
    d = EVENTS.get(event)
    if not d:
        raise SystemExit(f"未知情绪事件：{event}（可用：{', '.join(EVENTS)}）")
    swing = ARCHETYPES[archetype_of(mid)]["swing"]
    # 性格层的情绪敏感度（N）优先：同样是打回，敏感的人起伏更大
    try:
        import persona as _persona
        swing = _persona.swing(mid)
    except Exception:  # noqa: BLE001
        pass
    # 倔强型被打回：压力涨得少一点、专注反而回升（更适合死磕）
    if event in ("rejected", "failed") and archetype_of(mid) == "stubborn":
        d = dict(d)
        d["s"] *= 0.7
        d["f"] = abs(d["f"]) * 0.5
    for dim in ("v", "e", "s", "f"):
        st[dim] = _clip(st[dim] + d[dim] * swing, -1.0, 1.0)
    st["e"] = _clip(st["e"], 0.05, 1.0)
    st["s"] = _clip(st["s"], 0.0, 1.0)
    st["f"] = _clip(st["f"], 0.05, 1.0)
    st["ts"] = time.time()
    st["events"] = int(st.get("events") or 0) + 1
    st["last"] = f"{event} {note}".strip()[:120]
    save(mid, st)
    _journal(mid, event, note, st)
    return st


def reset(mid: str) -> dict:
    base = baseline(mid)
    st = {"id": mid, **base, "ts": time.time(), "events": 0, "last": "reset"}
    save(mid, st)
    return st


# ---- 语义化 ---------------------------------------------------------------- #
def level(x: float, lo: float, hi: float) -> str:
    if x < lo:
        return "low"
    if x > hi:
        return "high"
    return "mid"


def word_v(v: float) -> str:
    if v <= -0.45:
        return "低落"
    if v <= -0.15:
        return "略沉"
    if v < 0.15:
        return "平稳"
    if v < 0.45:
        return "轻快"
    return "高昂"


def word_s(s: float) -> str:
    if s < 0.2:
        return "很松"
    if s < 0.4:
        return "正常"
    if s < 0.6:
        return "偏紧"
    return "很紧"


def word_e(e: float) -> str:
    if e < 0.3:
        return "疲"
    if e < 0.55:
        return "中"
    if e < 0.8:
        return "有劲"
    return "很足"


def describe(mid: str, name: str = "") -> str:
    st = load(mid)
    arch = ARCHETYPES[archetype_of(mid)]
    tag = name or mid
    return (f"{tag}｜{arch['label']}：心情 {word_v(st['v'])}({st['v']:+.2f}) "
            f"精力 {word_e(st['e'])}({st['e']:.2f}) 压力 {word_s(st['s'])}({st['s']:.2f}) "
            f"专注 {st['f']:.2f}")


def prompt_block(mid: str, name: str = "") -> str:
    """派活时注入的两三行：只影响表达和取舍，不影响事实。"""
    st = load(mid)
    arch_key = archetype_of(mid)
    arch = ARCHETYPES[arch_key]
    lv = level(st["v"], -0.10, 0.35)
    style = STYLE[arch_key][lv]
    return (
        f"\n\n【此刻状态｜{name or mid}】{arch['label']}；心情 {word_v(st['v'])}（{st['v']:+.2f}）、"
        f"精力 {word_e(st['e'])}、压力 {word_s(st['s'])}、专注 {st['f']:.2f}。"
        f"表达上：{style}"
        "情绪只影响你的语气和取舍，绝不能影响事实、数字和验收结论；不要写「我今天心情…」这类话。"
        + affect_block(mid, name)
    )


def note_after(mid: str, status: str, note: str = "", rejects: int = 0, tries: int = 0) -> dict:
    """把看板最终状态翻译成情绪 + 情感事件。"""
    status = (status or "").lower()
    if status == "done":
        ev = "landed" if note else "done"
        feel_affect(mid, ev, note)
        return feel(mid, "landed" if note else "done", note)
    if status == "blocked":
        ev = "rejected" if rejects else "failed"
        feel_affect(mid, ev, note or f"blocked tries={tries}")
        if rejects:
            try:
                empathize(mid, note)
            except Exception:  # noqa: BLE001
                pass
        return feel(mid, "rejected" if rejects else "failed", note or f"blocked tries={tries}")
    if status == "pending":
        feel_affect(mid, "timeout", note or f"pending tries={tries}")
        return feel(mid, "timeout", note or f"pending tries={tries}")
    return load(mid)


# ---- 情感层（长期，慢变化，和上面的「情绪」分开） --------------------------
# 情绪是小时级的起伏；情感是月级的沉淀：对这个项目的归属、对老板的信赖、
# 对同事的信任度、以及「心里记着的事」。每人不同，且不公开。
AFFECT_BASE = {
    "calm":     {"attach": 0.56, "belong": 0.58, "empathy": 0.44, "loyalty": 0.62},
    "cautious": {"attach": 0.52, "belong": 0.55, "empathy": 0.50, "loyalty": 0.58},
    "fiery":    {"attach": 0.70, "belong": 0.68, "empathy": 0.58, "loyalty": 0.66},
    "tender":   {"attach": 0.66, "belong": 0.62, "empathy": 0.72, "loyalty": 0.60},
    "steady":   {"attach": 0.54, "belong": 0.60, "empathy": 0.42, "loyalty": 0.64},
    "stubborn": {"attach": 0.64, "belong": 0.66, "empathy": 0.40, "loyalty": 0.70},
}

AFFECT_EVENTS = {
    "landed":           {"attach": 0.030, "belong": 0.030, "loyalty": 0.010},
    "done":             {"attach": 0.012, "belong": 0.015},
    "praise":           {"attach": 0.060, "belong": 0.030, "loyalty": 0.040},
    "criticism":        {"attach": -0.040, "loyalty": -0.020, "belong": -0.015},
    "rejected":         {"belong": -0.022, "attach": -0.010},
    "timeout":          {"belong": -0.008},
    "helped":           {"attach": 0.020, "belong": 0.025, "empathy": 0.020},
    "helped_other":     {"empathy": 0.015, "belong": 0.020},
    "meeting":          {"belong": 0.012},
    "boss_order":       {"loyalty": 0.012, "attach": 0.008},
    "long_idle":        {"attach": -0.020, "belong": -0.015},
    "public_abstract":  {"belong": 0.010},
}

# 值得「记在心里」的事件（进情感账本，30 天半衰期）
LEDGER_EVENTS = {"praise", "criticism", "rejected", "landed", "helped", "helped_other", "long_idle"}
LEDGER_TTL_D = 30.0


def _affect_path(mid: str) -> Path:
    return state_dir() / f"{mid}.affect.json"


def _bonds_dir() -> Path:
    d = state_dir() / "bonds"
    d.mkdir(parents=True, exist_ok=True)
    return d


def affect_base(mid: str) -> dict:
    arch = archetype_of(mid)
    b = dict(AFFECT_BASE.get(arch, AFFECT_BASE["steady"]))
    j, j2 = _seed(mid + "a"), _seed(mid + "b")
    b["attach"] = _clip(b["attach"] + (j - 0.5) * 0.20, 0.0, 1.0)
    b["belong"] = _clip(b["belong"] + (j2 - 0.5) * 0.18, 0.0, 1.0)
    b["empathy"] = _clip(b["empathy"] + (j - j2) * 0.22, 0.0, 1.0)
    b["loyalty"] = _clip(b["loyalty"] + (j2 - 0.5) * 0.14, 0.0, 1.0)
    return b


def affect(mid: str) -> dict:
    base = affect_base(mid)
    st = {"id": mid, **base, "ledger": [], "ts": time.time(), "events": 0}
    p = _affect_path(mid)
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            for k in ("attach", "belong", "empathy", "loyalty"):
                if isinstance(raw.get(k), (int, float)):
                    st[k] = float(raw[k])
            st["ledger"] = [x for x in (raw.get("ledger") or []) if isinstance(x, dict)][-20:]
            st["ts"] = float(raw.get("ts") or time.time())
            st["events"] = int(raw.get("events") or 0)
        except Exception:  # noqa: BLE001
            pass
    # 慢回落：30 天半衰期朝个人基线
    dt_d = max(0.0, (time.time() - float(st["ts"])) / 86400.0)
    if dt_d > 0:
        k = 1.0 - math.pow(0.5, dt_d / LEDGER_TTL_D)
        for dim in ("attach", "belong", "empathy", "loyalty"):
            st[dim] = st[dim] + (base[dim] - st[dim]) * k
        st["ts"] = time.time()
    return st


def feel_affect(mid: str, event: str, note: str = "") -> dict:
    d = AFFECT_EVENTS.get(event)
    if not d:
        raise SystemExit(f"未知情感事件：{event}（可用：{', '.join(AFFECT_EVENTS)}）")
    st = affect(mid)
    for dim, dv in d.items():
        st[dim] = _clip(st[dim] + dv, 0.0, 1.0)
    st["events"] = int(st.get("events") or 0) + 1
    if event in LEDGER_EVENTS:
        st["ledger"].append({
            "ts": time.strftime("%Y-%m-%dT%H:%M"),
            "event": event,
            "note": str(note)[:80],
            "w": 1.0,
        })
        # 权重随时间衰减，低于 0.15 的从账本里清掉
        now = time.time()
        kept = []
        for x in st["ledger"][-20:]:
            try:
                age_d = max(0.0, (now - time.mktime(time.strptime(x["ts"], "%Y-%m-%dT%H:%M"))) / 86400.0)
            except Exception:  # noqa: BLE001
                age_d = 0.0
            x["w"] = round(math.pow(0.5, age_d / LEDGER_TTL_D), 3)
            if x["w"] >= 0.15:
                kept.append(x)
        st["ledger"] = kept[-12:]
    st["ts"] = time.time()
    _affect_path(mid).write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    _journal(mid, f"affect:{event}", note, st)
    return st


def bond(a: str, b: str, delta: float, note: str = "", mutual: bool = False) -> None:
    """a 对 b 的信任度（0..1，默认 0.5）。单向写入，只在 a 自己的关系档里。"""
    if a == b:
        return
    p = _bonds_dir() / f"{a}.json"
    rel = {}
    if p.exists():
        try:
            rel = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            rel = {}
    cur = float(rel.get(b, 0.5))
    rel[b] = round(_clip(cur + delta, 0.0, 1.0), 3)
    rel["_ts"] = time.strftime("%Y-%m-%dT%H:%M")
    p.write_text(json.dumps(rel, ensure_ascii=False, indent=1), encoding="utf-8")
    _journal(a, "bond", f"{b} {delta:+.2f} {note}"[:120], {"v": 0, "e": 0, "s": 0, "f": 0})
    if mutual:
        bond(b, a, delta * 0.6, note)


def trust(a: str, b: str) -> float:
    p = _bonds_dir() / f"{a}.json"
    if not p.exists():
        return 0.5
    try:
        return float(json.loads(p.read_text(encoding="utf-8")).get(b, 0.5))
    except Exception:  # noqa: BLE001
        return 0.5


def top_bonds(mid: str, n: int = 2) -> list[tuple[str, float]]:
    p = _bonds_dir() / f"{mid}.json"
    if not p.exists():
        return []
    try:
        rel = {k: float(v) for k, v in json.loads(p.read_text(encoding="utf-8")).items()
               if not str(k).startswith("_")}
    except Exception:  # noqa: BLE001
        return []
    return sorted(rel.items(), key=lambda kv: -kv[1])[:n]


def empathize(rejected: str, note: str = "") -> int:
    """同事被打回时，信任他的人在情感上受一点影响（会主动问一句、替他补证据）。"""
    try:
        files = list(_bonds_dir().glob("*.json"))
    except OSError:
        return 0
    n = 0
    for f in files:
        mid = f.stem
        if mid == rejected:
            continue
        t = trust(mid, rejected)
        if t < 0.6:
            continue
        st = load(mid)
        st["s"] = _clip(st["s"] + 0.03 * t, 0.0, 1.0)
        st["ts"] = time.time()
        save(mid, st)
        feel_affect(mid, "helped_other", f"{rejected} 被打回：{note}"[:60])
        _journal(mid, "mood_empathy", f"对 {rejected} 信任 {t:.2f}", st)
        n += 1
    return n


def affect_block(mid: str, name: str = "") -> str:
    st = affect(mid)
    lines = [
        f"\n【你心里的底子（长期情感，不是今天的情绪）】对青龙项目的归属 {st['belong']:.2f}、"
        f"对老板的信赖 {st['loyalty']:.2f}、对同伴的共情 {st['empathy']:.2f}、投入度 {st['attach']:.2f}。"
    ]
    lb = top_bonds(mid, 2)
    if lb:
        names = _roster_names()
        lines.append("你更信得过：" + "、".join(f"{names.get(k, k)}({v:.2f})" for k, v in lb) + "；协作时可以先找他们核对。")
    led = st.get("ledger") or []
    if led:
        recent = led[-3:]
        lines.append("心里记着的事：" + "；".join(f"{x['ts'][5:]} {x['event']}（{x['note']}）" for x in recent) + "。")
    lines.append("这些是长期倾向：可以体现在你愿意多走一步或更谨慎，但不能拿来当借口，也不能写进交付物。")
    return "\n".join(lines)


# ---- 日志 ------------------------------------------------------------------ #
def _journal(mid: str, event: str, note: str, st: dict) -> None:
    try:
        JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "event": "mood", "member": mid, "mood_event": event,
            "note": str(note)[:120],
        }
        # 情绪四维与情感四维分开记：情感事件不带 v/e/s/f
        for k in ("v", "e", "s", "f"):
            if isinstance(st.get(k), (int, float)):
                rec[k] = round(float(st[k]), 3)
        for k in ("attach", "belong", "empathy", "loyalty"):
            if isinstance(st.get(k), (int, float)):
                rec[k] = round(float(st[k]), 3)
        line = json.dumps(rec, ensure_ascii=False)
        with JOURNAL.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


# ---- CLI ------------------------------------------------------------------- #
def _roster_names() -> dict[str, str]:
    try:
        raw = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
        out = {}
        for m in raw if isinstance(raw, list) else raw.get("members", []):
            if isinstance(m, dict) and m.get("id"):
                out[str(m["id"])] = str(m.get("name") or m["id"])
        return out
    except Exception:  # noqa: BLE001
        return {}


def main(argv: list[str]) -> int:
    names = _roster_names()
    cmd = argv[1] if len(argv) > 1 else "all"
    if cmd == "all":
        for mid in names:
            print(describe(mid, names.get(mid)))
        return 0
    if cmd == "show":
        mid = argv[2]
        print(describe(mid, names.get(mid)))
        print(load(mid))
        return 0
    if cmd == "feel":
        mid, ev = argv[2], argv[3]
        note = " ".join(argv[4:])
        st = feel(mid, ev, note)
        print(describe(mid, names.get(mid)), st)
        return 0
    if cmd == "reset":
        print(reset(argv[2]))
        return 0
    if cmd == "affect":
        if len(argv) > 2 and argv[2] != "all":
            mid = argv[2]
            st = affect(mid)
            print(describe(mid, names.get(mid)))
            print({k: round(st[k], 3) for k in ("attach", "belong", "empathy", "loyalty")})
            print("心里记着：", st.get("ledger"))
            print("更信得过：", top_bonds(mid, 3))
            return 0
        for mid in names:
            st = affect(mid)
            print(f"{names.get(mid, mid):<4} 归属 {st['belong']:.2f} 信赖 {st['loyalty']:.2f} "
                  f"共情 {st['empathy']:.2f} 投入 {st['attach']:.2f} 账本 {len(st.get('ledger') or [])} 条")
        return 0
    if cmd == "feel-affect":
        mid, ev = argv[2], argv[3]
        note = " ".join(argv[4:])
        print(feel_affect(mid, ev, note))
        return 0
    if cmd == "bond":
        a, b = argv[2], argv[3]
        delta = float(argv[4]) if len(argv) > 4 else 0.05
        note = " ".join(argv[5:])
        bond(a, b, delta, note)
        print(f"{a} → {b} 信任 {trust(a, b):.2f}（反向 {trust(b, a):.2f}）")
        return 0
    if cmd == "bonds":
        mid = argv[2]
        print(mid, top_bonds(mid, 6))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))