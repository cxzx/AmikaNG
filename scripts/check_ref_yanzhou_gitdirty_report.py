# -*- coding: utf-8 -*-
"""T319 自检：docs/DUTY-20261231-yanzhou_diagnose.md 引用的
team/reports/duty-20261231-yanzhou-git_dirty.json 是否存在。

只读校验 + 缺失时重跑探针补出（探针本身只读 git，不伪造数据）。
用法（仓库根 D:\\AmikaNG）：
  python scripts/check_ref_yanzhou_gitdirty_report.py            # 只检查，打印结果
  python scripts/check_ref_yanzhou_gitdirty_report.py --regen    # 缺失时重跑探针补出
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "DUTY-20261231-yanzhou_diagnose.md"
REPORT = ROOT / "team" / "reports" / "duty-20261231-yanzhou-git_dirty.json"
PROBE = ROOT / "scripts" / "duty_probe_git_dirty.py"
LOG = ROOT / "team" / "reports" / "t319_check_log.jsonl"


def check_exists(p: Path) -> bool:
    # PowerShell Test-Path 的 Python 等价实现
    return p.is_file()


def main() -> int:
    result = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "doc": str(DOC.relative_to(ROOT)),
        "report": str(REPORT.relative_to(ROOT)),
        "report_exists": check_exists(REPORT),
        "probe_exists": check_exists(PROBE),
        "regen_attempted": False,
        "regen_ok": None,
    }

    if not result["report_exists"] and "--regen" in sys.argv:
        result["regen_attempted"] = True
        if not check_exists(PROBE):
            print(f"[T319] 探针脚本不存在：{PROBE}", file=sys.stderr)
        else:
            # 探针自身负责写 JSON 报告；这里只负责调用并回读验证
            r = subprocess.run(
                [sys.executable, str(PROBE)],
                cwd=str(ROOT), capture_output=True, text=True,
            )
            result["regen_ok"] = check_exists(REPORT)
            result["probe_returncode"] = r.returncode
            if not result["regen_ok"]:
                print(r.stderr, file=sys.stderr)

    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(result, ensure_ascii=False) + "\n")

    print(json.dumps(result, ensure_ascii=False, indent=2))
    # 退出码：0=报告存在；2=仍缺失
    return 0 if result["report_exists"] or result.get("regen_ok") else 2


if __name__ == "__main__":
    sys.exit(main())
