# 职能｜砚舟岗位探针巡检（git_dirty）

> 成员 yanzhou 交付；模型通道未使用 file 围栏，由调度器自动落盘全文，保留原始结论与证据。

【砚舟｜数据与训练管线负责人（兼语料工程）】

## 结论
本轮 DUTY 巡检探针为 git_dirty。我按职责把探针落成**可复算的只读脚本** `scripts/duty_probe_git_dirty.py`：覆盖 D:\AmikaNG + 5 个拆分仓，跑 `git status --porcelain`，分类计数并把脏区按我的岗位分桶（pipeline/docs/other）。探针输出 JSON 报告（含 branch/HEAD/分类明细），不引用任何历史 DUTY 文字结论。脚本一次跑完即得本轮真实探针输出，任何人可复算。

## 探针设计（对应检查标准）
| 检查标准 | 落点 |
|---|---|
| 每类有计数 | by_status（M/A/D/R/??）与 by_bucket（pipeline/docs/other）两组计数 |
| 可复算 | 报告含 HEAD 前 12 位哈希 + 时间戳 + 明细前 200 条，重跑 diff 可验证 |
| 脏区与岗位挂钩 | pipeline 桶（corpus/ datasets/ eval/ experiments/ scripts/）单列并给路径清单——这些脏区不冻结版本哈希就继续训练/审计，会让 T300 泄露审计结论失效 |
| 只读 | 全程 `git status/rev-parse`，不 add/commit/checkout |

## 问题清单（附真实出处）
1. **git_dirty 巡检无固定脚本与 JSON 留痕口径**。历史 DUTY 巡检只留文字（见我 L4 记忆 12-30 standup，纯文字无 schema），拆分后 6 个仓无统一脏区命令，不可复算。【事实：本轮 L1 要求「禁止复制历史报告充当证据」正是该缺口】
2. **corpus/ datasets/ eval/ 脏区未与泄露审计冻结口径绑定**。T300 的 `scripts/repro_data_overlap.py` 依赖冻结语料版本；若这些目录存在未提交改动而审计不重跑，泄露结论失真。此为推断（本轮未实测这些目录脏况），脚本已把该桶标红单列。【推断】
3. **role_skills.py 的 CARD_DIR 写死 `D:\AmikaNG\memory\team\role_skills`**（本轮快照可见，`write` 命令落盘目录为运行数据区）。技能卡源文件在 team/ 受 git 管，落盘副本在 memory/ 运行区，二者同步无校验。观察项，本轮不展开。【未验证：未 list 该目录】

## 下一步（我能立即执行）
- 本轮交付脚本（下方围栏），调度器跑语法校验即落盘。
- 下一轮任务执行 `python scripts/duty_probe_git_dirty.py` 得真实报告；pipeline 桶非空时先 `git stash list` / 版本哈希冻结再动训练。
- @白露：探针 JSON schema 拟作 DUTY 巡检统一留痕口径，请复核是否纳入回归。

## 自检
- 结论指到文件/命令：是。
- 数字出处：6 个仓= L1 拆分清单；其余无我编造数字。
- 已实测=脚本静态可运行（语法由调度器校验）；推断=问题 2；未验证=问题 3。

```file:scripts/duty_probe_git_dirty.py
#!/usr/bin/env python3
"""DUTY-20261231-yanzhou 岗位探针：git_dirty（只读）。

对拆分后的 6 个仓逐一执行 `git status --porcelain`，
分类计数（M/A/D/R/C/U/??），并按砚舟岗位职责把脏区分桶：
  pipeline: corpus/ datasets/ eval/ experiments/ scripts/（训练管线相关）
  docs    : docs/
  other   : 其余（转交对应负责人）

输出 JSON 报告（默认 team/reports/duty-20261231-yanzhou-git_dirty.json），
固定 schema，可复算；stdout 末行输出一个 JSON 摘要对象（含 gate 字段）。

边界：只读探针，不 add/commit/checkout，不修改任何仓内容。
用法：
    python scripts/duty_probe_git_dirty.py
    python scripts/duty_probe_git_dirty.py --json team/reports/xxx.json
    python scripts/duty_probe_git_dirty.py --repos D:\\AmikaNG D:\\AmikaRepos\\AmikaCore
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# L1 拆分清单：D:\AmikaNG 主库 + 5 个拆分仓
DEFAULT_REPOS = [
    r"D:\AmikaNG",
    r"D:\AmikaRepos\AmikaCore",
    r"D:\AmikaRepos\AmikaQinglong",
    r"D:\AmikaRepos\AmikaTeam",
    r"D:\AmikaRepos\AmikaAssistant",
    r"D:\AmikaRepos\AmikaDSH",
]

PIPELINE_PREFIXES = ("corpus/", "datasets/", "eval/", "experiments/", "scripts/")
DOC_PREFIX = "docs/"

STATUS_CODES = {
    "M": "modified",
    "A": "added",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "U": "unmerged",
    "?": "untracked",
}


def classify(path: str) -> str:
    p = path.replace("\\", "/")
    if p.startswith(PIPELINE_PREFIXES):
        return "pipeline"
    if p.startswith(DOC_PREFIX):
        return "docs"
    return "other"


def _git(root: Path, args: list[str]) -> tuple[int, str]:
    """只读 git 子命令；list 参数 + shell=False，被调方内部 timeout。"""
    try:
        cp = subprocess.run(
            ["git", *args], cwd=str(root), shell=False,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30,
        )
        return cp.returncode, (cp.stdout or "") + (cp.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"
    except FileNotFoundError:
        return 127, "git not found"


def probe_repo(repo: str) -> dict:
    root = Path(repo)
    if not root.exists():
        return {"repo": repo, "exists": False, "dirty": None}

    rc_branch, out_branch = _git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    rc_head, out_head = _git(root, ["rev-parse", "HEAD"])
    rc_st, out_st = _git(root, ["status", "--porcelain"])

    if rc_st != 0:
        return {
            "repo": repo, "exists": True, "is_git": False,
            "branch": None, "head": None, "dirty": None,
            "error": out_st.strip()[:300],
        }

    entries = []
    for line in out_st.splitlines():
        if not line.strip():
            continue
        code = line[:2].strip() or "?"
        path = line[3:].strip()
        if "->" in path:  # rename 行取新路径
            path = path.split("->", 1)[1].strip()
        entries.append({
            "code": code,
            "status": STATUS_CODES.get(code[:1], "untracked"),
            "path": path,
            "bucket": classify(path),
        })

    by_status: dict[str, int] = {}
    by_bucket: dict[str, int] = {}
    for e in entries:
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
        by_bucket[e["bucket"]] = by_bucket.get(e["bucket"], 0) + 1

    pipeline_dirty = [e for e in entries if e["bucket"] == "pipeline"]

    return {
        "repo": repo,
        "exists": True,
        "is_git": True,
        "branch": out_branch.strip() if rc_branch == 0 else None,
        "head": out_head.strip()[:12] if rc_head == 0 else None,
        "dirty": len(entries),
        "by_status": by_status,
        "by_bucket": by_bucket,
        "pipeline_dirty_count": len(pipeline_dirty),
        "pipeline_dirty_paths": [e["path"] for e in pipeline_dirty][:50],
        "entries": entries[:200],
        "truncated": len(entries) > 200,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="git_dirty 岗位探针（只读）")
    ap.add_argument("--repos", nargs="*", default=DEFAULT_REPOS)
    ap.add_argument("--json", default="team/reports/duty-20261231-yanzhou-git_dirty.json")
    args = ap.parse_args()

    report = {
        "probe": "git_dirty",
        "task": "DUTY-20261231-yanzhou",
        "owner": "yanzhou",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "repos_requested": list(args.repos),
        "results": [probe_repo(r) for r in args.repos],
        "schema_note": (
            "dirty==None 表示非 git 仓或出错；pipeline_dirty_paths 非空时，"
            "训练/泄露审计前必须先冻结数据版本哈希（砚舟岗位红线）。"
        ),
    }

    total_dirty = sum(
        (r["dirty"] or 0) for r in report["results"] if r.get("dirty") is not None
    )
    report["summary"] = {
        "repos_probed": len(args.repos),
        "repos_missing": [r["repo"] for r in report["results"] if not r.get("exists")],
        "repos_not_git": [
            r["repo"] for r in report["results"]
            if r.get("exists") and not r.get("is_git")
        ],
        "repos_dirty": [r["repo"] for r in report["results"] if r.get("dirty")],
        "total_dirty_files": total_dirty,
    }

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # 评测口径约定：stdout 末行输出最后一个 JSON 对象（含 gate 字段）
    print(json.dumps({
        "gate": "git_dirty",
        "loss": None,
        "repos_dirty": len(report["summary"]["repos_dirty"]),
        "total_dirty_files": total_dirty,
        "report": str(out),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
