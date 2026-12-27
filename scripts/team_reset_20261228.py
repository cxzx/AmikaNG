"""团队记忆与任务重置（2026-12-28）。

做的事只有三件，全部可回滚：
1. 把 team/memory/*.md 全量归档到 team/backups/memory-reset-20261228/，然后给每位成员写一份**干净起点**记忆
   （只放产品口径与训练口径这几条硬约束，不放旧流水账）。
2. 把 team/board.json 归档后重建为"0 任务"的干净看板，再种 4 条与当前指令对齐的起步任务。
3. 归档并重置 backlog.json / ideas_state.json / data/proactive_state.json / member_duty_state.json。

用法：python scripts/team_reset_20261228.py [--dry]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
STAMP = "20261228"
BAK = TEAM / "backups" / f"reset-{STAMP}"

BASELINE = """# {name}（{uid}）· 记忆起点（2026-12-28 重置）

> 旧记忆已整体归档，不在上下文里；以下是重置后必须遵守的硬约束，新记忆从本条往下追加。

## 产品口径（不可违反）
- 只有两个产品：**Amika＝自研超模**（模型本体，无人格，只做训练与测评），**龙女＝助手**（桌面应用）。
- Amika 不接第三方模型、不用云端/本地第三方兜底、不由第三方改写身份；落实方式是删代码，不是留开关。
- 参考外部项目（如 github.com/anthropics、开源框架、书目资料）**只取方法与思想，不引用、不复制任何代码**。

## 训练口径
- 主核架构已写死：GQA(2) + SwiGLU + 标签平滑 0.02 + z-loss 1e-3，不做可开关对照。
- 换权重只看 160 条冻结集（eval/suite/super_eval_v1.jsonl）数字，现役旧权重基线 10/160。
- 语料只用开放获取与公版来源，登记来源链接，不搬第三方源码。

## 工作方式
- 按岗位职责池自主找活，行使权限并留痕；拿不准就落任务卡，而不是沉默。
"""

SEED_TASKS = [
    dict(owner="yanwei", title="看管 800 步续训并出 160 条冻结集复测报告",
         detail="进程 PID 见 data/core_v2_books.log；跑完用 scripts/eval_super.py 对 5802 出报告，"
                "与 10/160 基线对照，结论写进 docs/team 第 22 节。", priority="P0", scope="core"),
    dict(owner="zhiwei", title="arch_v2 删除后的全链回归",
         detail="确认 amika_ng/selfmodel/arch_v2.py、scripts/train_arch_v2.py、tests/test_arch_v2.py 已移除，"
                "跑自核/文献/书库三组测试，把通过数写进汇报。", priority="P0", scope="core"),
    dict(owner="guanlan", title="anthropics 公开资料 clean-room 登记",
         detail="只登记方法与工程取舍（如技能按需加载、子代理隔离上下文、工具结果外置），"
                "注明来源链接，禁止复制任何代码。", priority="P1", scope="research"),
    dict(owner="suwen", title="文献语料增量回补（PMC + Unpaywall）",
         detail="用 data/corpus_lit/abstracts.jsonl 现有条目回补全文，PDF 抽字后清代理字符；"
                "新增条数写进 eval/reports/literature_backfill*.json。", priority="P1", scope="research"),
]


def archive(path: Path) -> None:
    if path.exists():
        BAK.mkdir(parents=True, exist_ok=True)
        dest = BAK / path.name
        if dest.exists():
            dest.unlink()
        shutil.move(str(path), str(dest))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    BAK.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 1) 记忆归档 + 干净起点
    mem = TEAM / "memory"
    archived = 0
    if mem.exists():
        dst = BAK / "memory"
        dst.mkdir(parents=True, exist_ok=True)
        for f in mem.glob("*.md"):
            shutil.copy2(f, dst / f.name)
            archived += 1
        for f in mem.glob("*.md"):
            f.write_text(BASELINE.format(name=f.stem, uid=f.stem), encoding="utf-8")
    print(f"[reset] 归档成员记忆 {archived} 份 → {BAK / 'memory'}")

    # 2) 看板重建
    board_p = TEAM / "board.json"
    old = json.loads(board_p.read_text(encoding="utf-8"))
    archive(board_p)
    usage = old.get("usage") or {}
    tasks = []
    for i, t in enumerate(SEED_TASKS, start=1):
        tasks.append({
            "id": i, "title": t["title"], "owner": t["owner"], "status": "pending",
            "priority": t["priority"], "detail": t["detail"], "created": now,
            "result": "", "scope": t["scope"], "attach": [], "mode": "auto",
            "tries": 0, "started": "", "finished": "",
        })
    new_board = {"next_id": len(tasks) + 1, "tasks": tasks, "usage": usage, "updated": now}
    if not a.dry:
        board_p.write_text(json.dumps(new_board, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[reset] 看板 {len(old.get('tasks') or [])} 条 → {len(tasks)} 条起步任务")

    # 3) 其余状态文件归档并重置
    for rel, payload in (
        ("backlog.json", {"items": [], "updated": now}),
        ("ideas_state.json", {"seen": [], "updated": now}),
        ("member_duty_state.json", {"members": {}, "updated": now}),
        ("data/proactive_state.json", {"updated": now}),
    ):
        p = TEAM / rel
        if p.exists():
            archive(p)
            if not a.dry:
                p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"[reset] 重置 {rel}")
    print("[reset] 完成" + ("（dry-run，未落盘看板）" if a.dry else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())