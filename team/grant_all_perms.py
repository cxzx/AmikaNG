"""全职能权限下放：13 人拿到同一套完整权限（研发 + 开发 + 训练 + 职能）。

用户指令：研发、开发权限、训练权限下放 → 所有相关的职能权限下放。

保留的两道闸门（不是权限，是流程，下放不影响）：
- 写 git 提交仍要过 review（执衡/白露/墨岩）才入库；
- release 必须显式 --confirm 且只建 draft。
"""
import json
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROSTER = ROOT / "roster.json"
BAK = ROOT / f"roster.json.bak-allperm-{time.strftime('%Y%m%d-%H%M%S')}"

FULL_PERMS = [
    # 研发 / 开发
    "code", "review", "git", "train", "deploy", "gui",
    # 组织职能
    "dispatch", "meet", "hire", "spend", "report",
    # 平台与云资源
    "github", "issue", "ci", "release", "kaggle", "colab",
]

ORDER = FULL_PERMS


def main():
    roster = json.loads(ROSTER.read_text(encoding="utf-8"))
    shutil.copy2(ROSTER, BAK)
    for m in roster["members"]:
        old = list(m.get("perms") or [])
        new = sorted(set(old) | set(FULL_PERMS), key=lambda p: ORDER.index(p) if p in ORDER else 99)
        m["perms"] = new
    roster["updated"] = time.strftime("%F %T")
    roster.setdefault("perm_grants", []).append({
        "ts": time.strftime("%F %T"),
        "by": "main",
        "action": "grant_all_perms",
        "scope": FULL_PERMS,
        "targets": [m["id"] for m in roster["members"]],
        "note": "全职能下放；入库仍走 review 闸门，release 仍须 --confirm 且只建 draft",
    })
    ROSTER.write_text(json.dumps(roster, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"备份: {BAK.name}")
    print(f"全量权限 {len(FULL_PERMS)} 项：{','.join(FULL_PERMS)}\n")
    for m in roster["members"]:
        n = len([p for p in m["perms"] if p in FULL_PERMS])
        flag = "OK " if n == len(FULL_PERMS) else "缺 "
        print(f"{flag}{m['id']:10s} {m['name']:4s} {n}/{len(FULL_PERMS)}  {','.join(m['perms'])}")


if __name__ == "__main__":
    main()