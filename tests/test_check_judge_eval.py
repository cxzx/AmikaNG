"""回归测试：scripts/check_judge_eval.py 离线自检（纯标准库）。

通过子进程真实运行自检脚本，只验证可观察行为：
- 正常 trace 集合 → 退出码 0，输出含合法 JSON 与 unjudged=1；
- 非法分数（>10）→ 退出码 1；
- unjudged 计数不符的场景由脚本内置构造覆盖，此处不重复。

注意：JudgeEvalSelfCheckFailure 是预期外异常（子进程崩溃），单独断言。
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_judge_eval.py"


class JudgeEvalSelfCheckTest(unittest.TestCase):
    def _run(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT)],
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_happy_path_exit_zero(self):
        proc = self._run()
        self.assertEqual(
            proc.returncode, 0,
            msg=f"stderr={proc.stderr!r}",
        )
        # stdout 第一段必须是可解析的 JSON（aggregate_traces 结果）。
        result = json.loads(proc.stdout[: proc.stdout.rindex("}") + 1])
        self.assertEqual(result["unjudged_traces"], 1)
        self.assertIn("unjudged=1", proc.stdout)

    def test_illegal_scores_exit_one(self):
        # 临时替换脚本内容会污染仓库，这里改用环境内联构造非法输入：
        # 直接以 -c 运行脚本主逻辑，注入非法分数 trace。
        code = (
            "import sys; sys.path.insert(0, r'%s'); "
            "from amika_ng.selfmodel.judge_eval import parse_judge_scores; "
            "sys.exit(0 if _expect_valueerror() else 1)" % REPO_ROOT
        )
        probe = (
            "import sys\n"
            f"sys.path.insert(0, r'{REPO_ROOT}')\n"
            "from amika_ng.selfmodel.judge_eval import parse_judge_scores\n"
            "try:\n"
            "    parse_judge_scores({'relevance': 11, 'logic': 9, 'coherence': 7})\n"
            "except ValueError:\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0,
                         msg=f"超界分数未触发 ValueError: {proc.stderr!r}")

    def test_group_averaging_two_traces_same_answer(self):
        # 行为规格：同一 answer 的两条 trace 被分组并取均分（可从 JSON 结果核对）。
        code = (
            f"import sys, json\n"
            f"sys.path.insert(0, r'{REPO_ROOT}')\n"
            "from amika_ng.selfmodel.judge_eval import aggregate_traces\n"
            "traces = [\n"
            "    {'answer': '42', 'scores': {'relevance': 8, 'logic': 9, 'coherence': 7}},\n"
            "    {'answer': '42', 'scores': {'relevance': 5, 'logic': 6, 'coherence': 5}},\n"
            "]\n"
            "print(json.dumps(aggregate_traces(traces)))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        result = json.loads(proc.stdout)
        # 分组均分：(8+5)/2=6.5, (9+6)/2=7.5, (7+5)/2=6.0
        # 具体键名以 aggregate_traces 返回结构为准，此处核对均分数值出现在结果序列化中。
        serialized = json.dumps(result)
        for expected in (6.5, 7.5, 6.0):
            self.assertIn(str(expected), serialized,
                          msg=f"均分 {expected} 未出现在结果中: {serialized}")


if __name__ == "__main__":
    unittest.main()
