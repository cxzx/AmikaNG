"""人力与编制（HR）：负载盘点、招聘需求、录用落册、入职任务。

由「知微」（人力资源与编制负责人）代表团队使用；也可命令行直接跑：
  python hr.py status
  python hr.py demand
  python hr.py hire --name 名字 --post 岗位 [--model glm-5.3]
  python hr.py fire --id tingyun        # 只做离职归档，不删历史
规则化实现，不依赖模型输出，保证无人值守时也可用。
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROSTER = HERE / "roster.json"
BOARD = HERE / "board.json"
JOURNAL = HERE / "logs" / "journal.jsonl"
BACKUPS = HERE / "backups"

# 岗位池：先按“没人负责的职能”补，模型优先走便宜的 glm / deepseek 特惠档
POOL = [
    {"post": "客户端与打包工程负责人", "duties": ["客户端打包与签名", "安装器与自动更新", "端侧性能"],
     "keywords": ["打包", "安装器", "签名", "升级"], "model": "claude-sonnet-5.5"},
    {"post": "检索与记忆工程负责人", "duties": ["本地长期记忆检索", "向量/关键词混合检索", "上下文压缩"],
     "keywords": ["检索", "记忆", "上下文", "压缩"], "model": "deepseek-v4.1-flash-1214"},
    {"post": "评测与数据标注负责人", "duties": ["评测集维护", "人工/半自动标注", "结果复核"],
     "keywords": ["评测集", "标注", "复核"], "model": "glm-5.3"},
    {"post": "语音链路工程负责人", "duties": ["TTS/ASR 接入", "打断与低延迟", "音色一致性"],
     "keywords": ["语音", "tts", "asr", "音色"], "model": "claude-sonnet-5.5"},
    {"post": "安全与合规负责人", "duties": ["密钥与凭据管理", "依赖与许可审计", "红线检查"],
     "keywords": ["安全", "合规", "许可", "审计"], "model": "glm-5.3"},
    {"post": "社区与文档外发负责人", "duties": ["公开文档维护", "发布说明", "社区问答沉淀"],
     "keywords": ["发布说明", "外发", "社区"], "model": "glm-5.3"},
]

DEFAULT_DUTY = ["专项支援", "临时攻坚"]

# 员工全周期阶段
STAGE_PROBATION = "试用期"
STAGE_ACTIVE = "在岗"
STAGE_LEFT = "离职"
USAGE = HERE / "logs" / "usage.jsonl"


def _life(member: dict, stage: str, note: str = "") -> None:
    member.setdefault("lifecycle", []).append({
        "stage": stage, "at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "by": "知微（HR）", "note": note})


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def load_roster() -> dict:
    return json.loads(ROSTER.read_text(encoding="utf-8"))


def save_roster(r: dict) -> None:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(ROSTER, BACKUPS / f"roster-{stamp}.json")
    r["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ROSTER.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")


def load_board() -> dict:
    if BOARD.exists():
        return json.loads(BOARD.read_text(encoding="utf-8"))
    return {"next_id": 1, "tasks": []}


def save_board(b: dict) -> None:
    BOARD.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")


def gateway_models() -> list[str]:
    base = load_roster()["gateway"]["base"].rstrip("/")
    key = load_roster()["gateway"]["key"]
    req = urllib.request.Request(base + "/models", headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
        return [m.get("id") for m in data.get("data", []) if m.get("id")]
    except Exception as exc:  # noqa: BLE001
        print(f"× 读网关模型失败：{exc}")
        return []


def load_table(r: dict | None = None, b: dict | None = None) -> list[dict]:
    r = r or load_roster()
    b = b or load_board()
    rows = []
    for m in r["members"]:
        mine = [t for t in b["tasks"] if t.get("owner") == m["id"]]
        rows.append({
            "id": m["id"], "name": m["name"], "post": m["post"], "model": m["model"],
            "pending": sum(1 for t in mine if t["status"] == "pending"),
            "doing": sum(1 for t in mine if t["status"] == "doing"),
            "blocked": sum(1 for t in mine if t["status"] == "blocked"),
            "done": sum(1 for t in mine if t["status"] == "done"),
        })
    return rows


def status() -> str:
    rows = load_table()
    head = f"{'成员':<4}{'岗位':<12}{'引擎':<26}{'待办':>4}{'进行':>4}{'阻塞':>4}{'完成':>4}"
    body = [head, "-" * 84]
    for x in rows:
        body.append(f"{x['name']:<4}{x['post'][:10]:<12}{x['model']:<26}"
                    f"{x['pending']:>4}{x['doing']:>4}{x['blocked']:>4}{x['done']:>4}")
    return "\n".join(body)


def demand(threshold: int = 5, max_hire: int = 1) -> list[dict]:
    """谁手上待办堆到 threshold 条以上，就产出招聘需求。"""
    rows = load_table()
    needs = []
    for x in rows:
        load = x["pending"] + x["doing"]
        if load >= threshold:
            needs.append({"for": x["id"], "name": x["name"], "load": load,
                          "post": "增援工程师", "reason": f"{x['name']}手上{load}条在跑，已超阈值{threshold}"})
    return needs[:max_hire]


def pick_post(r: dict) -> dict:
    taken = " ".join(" ".join((m.get("duties") or []) + [m.get("post") or ""]) for m in r["members"])
    for item in POOL:
        if not any(k in taken for k in item["duties"][:1]):
            return item
    return {"post": "专项支援工程师", "duties": DEFAULT_DUTY, "model": "glm-5.3"}


def hire(name: str, post: str = "", model: str = "", duties: list[str] | None = None,
         code_model: str = "", silent: bool = False, mid: str = "") -> dict:
    r = load_roster()
    if any(m["name"] == name for m in r["members"]):
        raise SystemExit(f"× 已有同名成员：{name}")
    item = pick_post(r)
    post = post or item["post"]
    duties = duties or item["duties"]
    model = model or item["model"]
    models = gateway_models()
    if models and model not in models:
        raise SystemExit(f"× 网关里没有模型 {model}，可用：{models}")
    code_model = code_model or (model if model.startswith("glm") else "claude-sonnet-5.5")
    if not mid:
        mid = f"m{len(r['members']) + 1}"
    while any(m["id"] == mid for m in r["members"]):
        mid += "x"
    member = {
        "id": mid, "name": name, "model": model, "post": post, "concurrent": duties,
        "style": "先看清现有代码与约定再动手；交付要能被别人验收。",
        "model_primary": model, "model_fallbacks": [model, "deepseek-v4.1-flash-1214", "glm-5.3"],
        "code_model": code_model, "duties": duties, "hired_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "hired_by": "知微（HR）",
        "stage": STAGE_PROBATION,
        "probation_until": (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d"),
    }
    _life(member, "入职", f"录用岗位：{post}；引擎：{model}")
    r["members"].append(member)
    save_roster(r)
    # 记忆打底
    mem = HERE / "memory" / f"{mid}.md"
    mem.parent.mkdir(parents=True, exist_ok=True)
    if not mem.exists():
        mem.write_text(f"# {name}｜{post}\n\n入职：{member['hired_at']}，由知微（HR）录用。\n"
                       f"兼管：{'、'.join(duties)}\n引擎：{model}（代码轮 {code_model}）\n", encoding="utf-8")
    # 入职任务
    b = load_board()
    tid = f"T{b['next_id']}"
    b["next_id"] = b["next_id"] + 1
    b["tasks"].append({
        "id": tid, "title": f"入职：读 AUTONOMY.md 并自述分工（{post}）", "owner": mid,
        "status": "pending", "priority": 3, "mode": "text", "area": "infra", "track": "infra",
        "detail": f"读 team/AUTONOMY.md 与自己 memory/{mid}.md，用 5 行以内说明你将负责什么、第一步做什么、验收标准是什么。",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    save_board(b)
    journal("hire", name=name, id=mid, post=post, model=model, code_model=code_model, seed_task=tid)
    if not silent:
        print(f"√ 已录用 {name}（{mid}）→ {post}｜引擎 {model}｜入职任务 {tid}")
    return member


def auto_hire(threshold: int = 5, cooldown_hours: float = 6.0) -> dict | None:
    """给值守循环用：有人的在跑任务超过阈值就招一个增援，返回新成员或 None。

    冷却：距上一次录用不足 cooldown_hours 就不再招，防止每轮都招。
    """
    if JOURNAL.exists():
        last = ""
        for line in JOURNAL.read_text(encoding="utf-8").splitlines()[-300:]:
            try:
                rec = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if rec.get("event") == "hire":
                last = rec.get("ts", "")
        if last:
            try:
                dt = datetime.strptime(last, "%Y-%m-%d %H:%M:%S")
                if (datetime.now() - dt).total_seconds() < cooldown_hours * 3600:
                    return None
            except Exception:  # noqa: BLE001
                pass
    needs = demand(threshold=threshold, max_hire=1)
    if not needs:
        return None
    n = needs[0]
    pools = json.loads((HERE / "hr_names.json").read_text(encoding="utf-8")) if (HERE / "hr_names.json").exists() else {}
    candidates = pools.get("names") or ["知微", "拾光", "听澜", "问渠", "守拙", "抱朴", "衔枝", "观澜"]
    r = load_roster()
    used = {m["name"] for m in r["members"]}
    name = next((c for c in candidates if c not in used), "")
    if not name:
        return None
    journal("hire_demand", **{k: n[k] for k in ("for", "name", "load")})
    try:
        item = pick_post(load_roster())
        return hire(name, post=item["post"], duties=item["duties"], model=item["model"], silent=True)
    except Exception as exc:  # noqa: BLE001
        journal("hire_failed", name=name, error=str(exc))
        return None


def review(mid: str, ok: bool = True, note: str = "") -> None:
    """试用期评估：ok=True 转正（在岗），False 延长试用并记录原因。"""
    r = load_roster()
    hit = next((m for m in r["members"] if m["id"] == mid or m["name"] == mid), None)
    if not hit:
        raise SystemExit(f"× 没有这个成员：{mid}")
    if ok:
        hit["stage"] = STAGE_ACTIVE
        _life(hit, "转正", note or "试用期评估通过")
    else:
        hit["probation_until"] = (datetime.now() + timedelta(days=15)).strftime("%Y-%m-%d")
        _life(hit, "延长试用", note or "产出未达验收标准，延长 15 天")
    save_roster(r)
    journal("hr_review", id=hit["id"], ok=ok, stage=hit["stage"], note=note)
    print(f"√ {hit['name']} → {hit['stage']}（{note or '无备注'}）")


def transfer(mid: str, post: str = "", duties: list[str] | None = None,
             model: str = "") -> None:
    """调岗：换岗位/兼管职能，必要时换引擎。"""
    r = load_roster()
    hit = next((m for m in r["members"] if m["id"] == mid or m["name"] == mid), None)
    if not hit:
        raise SystemExit(f"× 没有这个成员：{mid}")
    old = hit["post"]
    if post:
        hit["post"] = post
    if duties:
        hit["duties"] = duties
        hit["concurrent"] = duties
    if model:
        hit["model"] = model
        hit["code_model"] = model if model.startswith("glm") else hit.get("code_model", "")
    _life(hit, "调岗", f"{old} → {hit['post']}")
    save_roster(r)
    journal("hr_transfer", id=hit["id"], old=old, new=hit["post"])
    print(f"√ {hit['name']} 调岗：{old} → {hit['post']}")


def cost(days: int = 7) -> str:
    """人力成本核算（“算”）：按成员汇总最近 N 天 token 与花费。"""
    if not USAGE.exists():
        return "还没有用量台账（logs/usage.jsonl）"
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    agg: dict[str, dict] = {}
    for line in USAGE.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if rec.get("day", "") < cutoff:
            continue
        k = rec.get("member") or "?"
        a = agg.setdefault(k, {"tok": 0, "yuan": 0.0, "calls": 0})
        a["tok"] += int(rec.get("total_tokens") or 0)
        a["yuan"] += float(rec.get("yuan") or 0.0)
        a["calls"] += 1
    names = {m["id"]: m["name"] for m in load_roster()["members"]}
    rows = [f"{'成员':<6}{'调用':>6}{'token':>10}{'花费(元)':>10}"]
    rows.append("-" * 34)
    total_tok = total_yuan = 0
    for k, a in sorted(agg.items(), key=lambda kv: -kv[1]["tok"]):
        total_tok += a["tok"]
        total_yuan += a["yuan"]
        rows.append(f"{names.get(k, k):<6}{a['calls']:>6}{a['tok']:>10}{a['yuan']:>10.4f}")
    rows.append("-" * 34)
    rows.append(f"{'合计':<6}{'':>6}{total_tok:>10}{total_yuan:>10.4f}")
    return "\n".join(rows)


def lifecycle(mid: str = "") -> str:
    """全周期时间线：入职 → 试用 → 转正/延长 → 调岗 → 离职。"""
    r = load_roster()
    out = []
    for m in r["members"]:
        if mid and m["id"] != mid and m["name"] != mid:
            continue
        stage = m.get("stage") or ("在岗" if not m.get("hired_at") else "在岗")
        out.append(f"{m['name']}（{m['post']}）｜当前：{stage}"
                   + (f"｜试用到期 {m['probation_until']}" if m.get("probation_until") else ""))
        for ev in m.get("lifecycle") or []:
            out.append(f"    {ev['at']}  {ev['stage']}：{ev.get('note', '')}")
        if not (m.get("lifecycle")):
            out.append(f"    （老成员，入职记录从 {m.get('hired_at') or '建组时'} 起算）")
    return "\n".join(out)


def fire(mid: str, reason: str = "") -> None:
    r = load_roster()
    hit = next((m for m in r["members"] if m["id"] == mid or m["name"] == mid), None)
    if not hit:
        raise SystemExit(f"× 没有这个成员：{mid}")
    b = load_board()
    left = [t for t in b["tasks"] if t.get("owner") == hit["id"] and t["status"] in ("pending", "doing")]
    for t in left:
        t["status"] = "pending"
        t["owner"] = "yunchi"
        t["result"] = f"原负责人 {hit['name']} 离职，退回待派" + (f"（{reason}）" if reason else "")
    save_board(b)
    hit["status"] = "left"
    hit["stage"] = STAGE_LEFT
    hit["left_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    _life(hit, "离职", reason or "未注明原因")
    save_roster(r)
    journal("fire", id=hit["id"], name=hit["name"], reason=reason, reassigned=len(left))
    print(f"√ {hit['name']} 已离职归档，{len(left)} 条在跑任务退回云迟重派")


def main() -> None:
    p = argparse.ArgumentParser(description="青龙研发组 HR")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    d = sub.add_parser("demand")
    d.add_argument("--threshold", type=int, default=5)
    h = sub.add_parser("hire")
    h.add_argument("--name", required=True)
    h.add_argument("--post", default="")
    h.add_argument("--model", default="")
    h.add_argument("--code-model", default="")
    f = sub.add_parser("fire")
    f.add_argument("--id", required=True)
    f.add_argument("--reason", default="")
    rv = sub.add_parser("review")
    rv.add_argument("--id", required=True)
    rv.add_argument("--pass", dest="ok", action="store_true", default=True)
    rv.add_argument("--extend", dest="ok", action="store_false")
    rv.add_argument("--note", default="")
    tr = sub.add_parser("transfer")
    tr.add_argument("--id", required=True)
    tr.add_argument("--post", default="")
    tr.add_argument("--model", default="")
    c = sub.add_parser("cost")
    c.add_argument("--days", type=int, default=7)
    lc = sub.add_parser("lifecycle")
    lc.add_argument("--id", default="")
    a = p.parse_args()
    if a.cmd == "status":
        print(status())
    elif a.cmd == "demand":
        needs = demand(threshold=a.threshold, max_hire=5)
        if not needs:
            print("暂无招聘需求（没有人的在跑任务超阈值）")
        for n in needs:
            print(f"需求：{n['name']} 负载 {n['load']} → {n['post']}（{n['reason']}）")
    elif a.cmd == "hire":
        hire(a.name, post=a.post, model=a.model, code_model=a.code_model)
    elif a.cmd == "fire":
        fire(a.id, a.reason)
    elif a.cmd == "review":
        review(a.id, ok=a.ok, note=a.note)
    elif a.cmd == "transfer":
        transfer(a.id, post=a.post, model=a.model)
    elif a.cmd == "cost":
        print(cost(a.days))
    elif a.cmd == "lifecycle":
        print(lifecycle(a.id))


if __name__ == "__main__":
    main()