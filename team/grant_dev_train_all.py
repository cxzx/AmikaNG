"""给整支队伍下放研发 / 开发 / 训练权限（全员一致，不再按岗位卡研发链路）。

用户指令：研发、开发权限、训练权限下放，所有的训练权限下放。
保留各岗原有的 dispatch / hire / meet / spend / ci / release 等，只做并集，不削权。
"""
import json
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROSTER = ROOT / "roster.json"
BAK = ROOT / f"roster.json.bak-devtrain-{time.strftime('%Y%m%d-%H%M%S')}"

# 研发链路：写代码、跑测试、提交、训练、部署、看界面、GitHub、云 GPU、Colab
DEV_TRAIN_PERMS = [
    "code",     # 改仓库 / 跑 pytest / mode=code
    "review",   # 参与代码评审
    "git",      # 写 git（status/log/diff 原本就免权限）
    "train",    # [[train:...]] 长任务训练 + 含 train/ppo/kaggle 的 python
    "deploy",   # 构建 / 发布
    "gui",      # 桌面与浏览器操作
    "github",   # gh issue/pr/ci/release（release 仍要 --confirm 且只建 draft）
    "issue",    # 建 issue
    "kaggle",   # [[gpu:...]] 云 GPU
    "colab",    # [[colab:...]] Colab Pro
]

ORDER = ["code", "review", "git", "train", "dispatch", "meet", "hire", "deploy",
         "gui", "spend", "report", "github", "issue", "ci", "release", "kaggle", "colab"]


def main():
    roster = json.loads(ROSTER.read_text(encoding="utf-8"))
    shutil.copy2(ROSTER, BAK)
    changed = []
    for m in roster["members"]:
        old = list(m.get("perms") or [])
        new = list(dict.fromkeys(old + DEV_TRAIN_PERMS))
        new.sort(key=lambda p: ORDER.index(p) if p in ORDER else 99)
        if new != old:
            changed.append((m["id"], old, new))
            m["perms"] = new
    roster["updated"] = time.strftime("%F %T")
    grants = roster.setdefault("perm_grants", [])
    grants.append({
        "ts": time.strftime("%F %T"),
        "by": "main",
        "action": "grant_dev_train_all",
        "scope": DEV_TRAIN_PERMS,
        "targets": [m["id"] for m in roster["members"]],
        "note": "用户指令：研发/开发/训练权限全部下放；写 git 仍走 review 闸门，release 仅 draft",
    })
    ROSTER.write_text(json.dumps(roster, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"备份: {BAK.name}")
    print(f"改动 {len(changed)} 人 / 共 {len(roster['members'])} 人\n")
    for mid, old, new in changed:
        print(f"{mid:10s} +{','.join(p for p in new if p not in old)}")
    print("\n=== 当前全员权限 ===")
    for m in roster["members"]:
        print(f"{m['id']:10s} {m['name']:4s} {','.join(m.get('perms') or []) or '(空)'}")


if __name__ == "__main__":
    main()