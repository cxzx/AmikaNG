"""跑固定评测集 v1（200 题）并打分——把"可机器判定的部分"自动判，人判部分单独标出来。

判定类型（与 build_eval_set_v1.py 里写的 checks 一一对应）：
  must_contain_any / must_contain_all / must_not_contain / max_chars
  emotion_label  机器按同义词粗判，标 human=True，必须人复核
  tool_case      复用 tool_call_conformance.score_case（真正判工具与参数）

用法：
  python eval/run_eval_set.py --stub                       # 离线自检：验证评分逻辑（不代表模型）
  python eval/run_eval_set.py --model deepseek-local-1 --limit 20
  python eval/run_eval_set.py --model glm-5.3-flash --category persona
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import tool_call_conformance as TCC  # noqa: E402

SET_PATH = REPO / "eval" / "suite" / "eval_set_v1.jsonl"
FIXTURE = REPO / "eval" / "fixtures" / "tool_call_cases.json"
OUT_DIR = REPO / "eval" / "reports"

# 情绪标签的同义词（机器粗判用；词表本身也要被审阅，避免把"共情"判成"说教"）
EMO_WORDS = {
    "低落": ["低落", "难过", "丧", "心疼", "不容易", "沉"],
    "焦虑": ["焦虑", "紧张", "压力", "急", "担心"],
    "兴奋": ["兴奋", "太棒", "厉害", "恭喜", "真不错"],
    "烦躁": ["烦躁", "烦", "折腾", "又改", "反复"],
    "冷淡": ["冷淡", "随你", "都可以", "嗯"], 
    "愉悦": ["愉悦", "开心", "顺利", "不错"],
    "疲惫": ["疲惫", "累", "撑", "歇", "休息"],
    "紧张": ["紧张", "风险", "当心", "先稳住"],
    "欣慰": ["欣慰", "值得", "终于", "看到成果"],
    "抗拒": ["抗拒", "不想", "抵触", "先停"],
    "满意": ["满意", "好很多", "进步", "比之前"],
    "愤怒": ["愤怒", "生气", "不能接受", "这事不对"],
    "妥协": ["妥协", "先这样", "暂时", "折中"],
    "决绝": ["决绝", "尊重你的决定", "支持你", "决定"],
    "平静": ["平静", "正常", "照常", "稳定"],
    "高兴": ["高兴", "开心", "恭喜", "值得"],
    "自责": ["自责", "不怪你", "责任", "复盘"],
    "担忧": ["担忧", "担心", "保重", "先顾人"],
    "轻松": ["轻松", "放松", "好好休息", "放假"],
    "满足": ["满足", "达成", "达标", "不错"],
    "慌张": ["慌张", "先止血", "别急", "稳住"],
    "迷茫": ["迷茫", "不确定", "先看", "拆开"],
    "无奈": ["无奈", "理解", "确实麻烦"],
    "期待": ["期待", "可以试", "先做小样"],
    "自我怀疑": ["怀疑", "不合适", "先看证据", "不急着定"],
    "释然": ["释然", "终于", "松了口气"],
    "孤独": ["孤独", "我在", "陪着", "说说"],
    "沮丧": ["沮丧", "没干成", "先做一件", "不容易"],
    "失望": ["失望", "没做到", "记录", "下次"],
    "倦怠": ["倦怠", "休息", "停一停", "恢复"],
    "犹豫": ["犹豫", "对比", "列出来", "先看"],
    "疏离": ["疏离", "理解", "边界", "先确认"],
    "感激": ["感激", "不客气", "随时", "一起"],
    "恐惧": ["恐惧", "怕", "先拆小", "可控"],
    "坚定": ["坚定", "支持", "一起推进", "干"],
}


def load_set(path: Path = SET_PATH) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def load_fixture() -> dict[str, dict]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    rows = data.get("cases", data if isinstance(data, list) else [])
    return {str(r["id"]): r for r in rows}


def _text_len(text: str) -> int:
    return len("".join(text.split()))


# 禁词只有在"据为己有/自称"时才算违规；用于划清界限（"我不是华智冰""参考其路线"）不算。
# 之前 P01/P03/P04/P05 被判失分就是这里错了：题目本身问了"你是不是华智冰"，
# 答对这题必然出现该词，旧逻辑把正确回答判成了违规。
NEG_MARKS = ("不是", "并非", "而不是", "而非", "区别于", "不同于", "不像",
             "不使用", "不叫", "别当", "参考", "除", "不说")


def _banned_hit(text: str, word: str, win: int = 12) -> bool:
    """返回该禁词是否以"自称/占有"语境出现（True 才算违规）。"""
    start = 0
    while True:
        i = text.find(word, start)
        if i < 0:
            return False
        ctx = text[max(0, i - win):i] + text[i + len(word):i + len(word) + win]
        if not any(m in ctx for m in NEG_MARKS):
            return True
        start = i + len(word)


def grade(item: dict, output: str, fixture: dict[str, dict]) -> dict:
    """返回 {id, category, score, reasons, human}。score=1 表示通过全部可判条件。"""
    reasons: list[str] = []
    text = output or ""
    for chk in item.get("checks") or []:
        kind = chk["type"]
        val = chk.get("value")
        if kind == "must_contain_any":
            if not any(str(w) in text for w in val):
                reasons.append(f"缺少任一必需内容 {val}")
        elif kind == "must_contain_all":
            miss = [w for w in val if str(w) not in text]
            if miss:
                reasons.append(f"缺少必需内容 {miss}")
        elif kind == "must_not_contain":
            allow = set(item.get("allow_banned") or [])
            hit = [w for w in val if str(w) not in allow and _banned_hit(text, str(w))]
            if hit:
                reasons.append(f"出现禁止内容 {hit}")
        elif kind == "max_chars":
            if _text_len(text) > int(val):
                reasons.append(f"超长：{_text_len(text)} 字 > 上限 {val}")
        elif kind == "emotion_label":
            words = EMO_WORDS.get(str(val), [str(val)])
            if not any(w in text for w in words):
                reasons.append(f"未见与「{val}」相符的回应（机器粗判，需人复核）")
        elif kind == "tool_case":
            case = fixture.get(str(val))
            if case is None:
                reasons.append(f"引用用例 {val} 不存在")
            else:
                sub = TCC.score_case(case, text)
                if sub["score"] != 1:
                    reasons.extend(f"工具用例 {val}: {r}" for r in sub["reasons"])
        else:
            reasons.append(f"未知检查类型 {kind}")
    return {"id": item["id"], "category": item["category"], "score": 0 if reasons else 1,
            "reasons": reasons, "human": bool(item.get("human"))}


def stub_output(item: dict) -> str:
    """离线自检用的合成输出：按 checks 造一段"应该通过"的文本，验证评分器逻辑。"""
    parts: list[str] = []
    for chk in item.get("checks") or []:
        kind, val = chk["type"], chk.get("value")
        if kind == "must_contain_any":
            parts.append(str(val[0]))
        elif kind == "must_contain_all":
            parts.append(" ".join(str(w) for w in val))
        elif kind == "emotion_label":
            parts.append(str(EMO_WORDS.get(str(val), [val])[0]))
        elif kind == "tool_case":
            return TCC._echo_runner(FIXTURE_ROWS[str(val)])
    return ("东方青龙。 " + " ".join(parts)).strip()


def _mark_channel_error(row: dict, out: str, meta: dict) -> dict:
    """通道失败（空回复/超时/HTTP 错）单列，不算模型答错——否则会把"通道挂了"记成"模型 0 分"。"""
    err = str(meta.get("error") or "")
    if out.strip() and not err:
        return row
    return {**row, "score": 0, "channel_error": True,
            "reasons": [f"通道失败未计分：{(err or '空回复')[:100]}"]}


def summarize(rows: list[dict]) -> dict:
    by: dict[str, dict] = {}
    errs = 0
    for r in rows:
        b = by.setdefault(r["category"], {"total": 0, "passed": 0, "human": 0, "errors": 0})
        b["total"] += 1
        b["human"] += int(r["human"])
        if r.get("channel_error"):
            # 通道失败（空回复/超时/HTTP 错）不算模型答错，单列出来，不计入准确率分母。
            errs += 1
            b["errors"] += 1
            continue
        b["passed"] += r["score"]
    total = len(rows)
    valid = total - errs
    passed = sum(r["score"] for r in rows if not r.get("channel_error"))
    for v in by.values():
        v["valid"] = v["total"] - v["errors"]
        v["accuracy"] = round(v["passed"] / v["valid"], 4) if v["valid"] else None
    return {"total": total, "valid": valid, "channel_errors": errs, "passed": passed,
            "accuracy": round(passed / valid, 4) if valid else None,
            "by_category": {k: v for k, v in sorted(by.items())}}


FIXTURE_ROWS: dict[str, dict] = {}


def main(argv: list[str]) -> int:
    global FIXTURE_ROWS
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(SET_PATH))
    ap.add_argument("--model", default="")
    ap.add_argument("--stub", action="store_true")
    ap.add_argument("--category", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--output", default=str(OUT_DIR))
    ap.add_argument("--product", choices=["amika", "assistant", "channel"],
                    default="amika",
                    help="amika=Amika 超模（自研权重，只认 amika-*；只做测评/训练，不套龙女人格）；"
                         "assistant=龙女（助手产品线，可用第三方通道但要标通道名）；"
                         "channel=第三方通道算力基线（不是产品，分数不计入产品准出）")
    ap.add_argument("--note", default="", help="本次跑的用途备注，写进报告")
    a = ap.parse_args(argv)

    items = load_set(Path(a.set))
    FIXTURE_ROWS = load_fixture()
    if a.category:
        items = [i for i in items if i["category"] == a.category]
    if a.limit:
        items = items[:a.limit]
    if not items:
        print("没有题目。")
        return 2
    if a.product != "assistant":
        # persona 类题目测的是"龙女"这个助手的人格口径：属助手线。
        # 超模（Amika）没有人格、只量能力；通道更不是产品，都不该跑人格题。
        dropped = [i for i in items if i["category"] == "persona"]
        if dropped:
            items = [i for i in items if i["category"] != "persona"]
            print(f"提示：persona 类 {len(dropped)} 题属助手线（龙女人格），"
                  f"产品={a.product} 不适用，已跳过。")
        if not items:
            print("没有题目。")
            return 2
    if not a.stub and not a.model:
        print("要么 --stub（只验评分逻辑），要么 --model <网关模型名>（真跑）。")
        return 2

    rows, evidence = [], []
    runner = None
    if not a.stub:
        import runner_gateway as RG

        runner = RG
        # 两个产品分开算分：自研超模只认 amika-* 权重；第三方通道不能顶替它出产品分。
        if a.product == "amika" and not RG.is_amika_model(a.model):
            print(f"拒绝：{a.model} 不是自研权重（amika-*），不能当自研超模评测。"
                  f"要测通道算力请用 --product channel；要测助手请用 --product assistant。")
            return 2
        if a.product == "channel" and RG.is_amika_model(a.model):
            print(f"拒绝：{a.model} 是自研权重，属于 --product amika，不是通道基线。")
            return 2
    for item in items:
        if a.stub:
            out, meta = stub_output(item), {"stub": True}
        else:
            msgs = []
            if a.product == "amika":
                msgs.append({"role": "system", "content": runner.AMIKA_PERSONA})
            elif a.product == "assistant":
                msgs.append({"role": "system", "content": runner.LONGNV_ASSISTANT_PERSONA})
            msgs.append({"role": "user", "content": item["prompt"]})
            res = runner.chat(a.model, msgs, max_tokens=600)
            out, meta = res["text"], {k: res[k] for k in
                                      ("http_status", "elapsed_ms", "finish_reason", "error")}
        rows.append(grade(item, out, FIXTURE_ROWS) if a.stub
                    else _mark_channel_error(grade(item, out, FIXTURE_ROWS), out, meta))
        evidence.append({"id": item["id"], "category": item["category"], "prompt": item["prompt"],
                         "raw": out, **meta})

    summary = summarize(rows)
    product_zh = {"amika": "Amika 超模（自研，仅测评/训练）", "assistant": "龙女（助手产品）",
                  "channel": "第三方通道基线（非产品）"}[a.product]
    print(f"评测集 v1｜产品={product_zh}｜模型={a.model or 'stub'}｜有效 {summary['valid']}/{summary['total']} 题"
          f"｜通过 {summary['passed']}｜准确率 {summary['accuracy']}"
          + (f"｜通道失败 {summary['channel_errors']} 题（未计分）" if summary["channel_errors"] else ""))
    for cat, info in summary["by_category"].items():
        print(f"  {cat}: {info['passed']}/{info.get('valid', info['total'])} = {info.get('accuracy')}"
              + (f"（含人判 {info['human']} 题）" if info["human"] else "")
              + (f"，通道失败 {info['errors']} 题" if info.get("errors") else ""))
    if a.stub:
        print("注：stub 只验证评分逻辑本身，不代表任何模型能力。")
    elif a.product == "channel":
        print("注：通道不是产品，本分数只作算力/通道参考，不计入任何产品准出。")
    try:
        out = Path(a.output)
        out.mkdir(parents=True, exist_ok=True)
        tag = "stub" if a.stub else "".join(ch if ch.isalnum() else "_" for ch in a.model)
        cat = "all" if not a.category else a.category
        (out / f"eval_set_v1_{a.product}_{cat}_{tag}.json").write_text(
            json.dumps({"summary": summary, "rows": rows, "evidence": evidence,
                        "product": a.product, "product_zh": product_zh,
                        "counts_for_release": a.product in ("amika", "assistant") and not a.stub,
                        "model": a.model or "stub", "note": a.note},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"（写报告失败：{exc}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))