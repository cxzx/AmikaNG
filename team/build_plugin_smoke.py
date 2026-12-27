"""插件层接线冒烟：确认 orchestrator 真能把 [[find:]]/[[digest:]]/[[remember:]] 和
```patch: 交给本地插件执行，并验证坏补丁会被拒绝（不带病落盘）。"""

import sys
from pathlib import Path

sys.path.insert(0, r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
import orchestrator as o  # noqa: E402

repo = Path(o.CODE_ROOT)
print("repo =", repo)

smoke = ("[[find:测试 质量负责人]]\n"
         "[[digest:docs/legal_review.md]]\n"
         "[[remember:插件层已接入：find/digest/fetch/screen/patch 可用]]\n"
         "[[windows:]]\n"
         "[[ssize:]]\n")
obs = o.repo_observe(smoke, repo, tag="plugin-smoke", member="moyan")
print("---- repo_observe ----")
print(obs[:2600])
assert "find 测试 质量负责人" in obs, "find 没执行"
assert "本地摘要" in obs, "digest 没执行"
assert "已记入" in obs, "remember 没执行"
assert "windows" in obs.lower() and "screen_size" in obs, "GUI 只读工具没执行"

# ---- 补丁落盘 ----
target = repo / "scripts" / "_patch_smoke.txt"
target.write_text("a\nb\nc\n", encoding="utf-8")
good = ("```patch:scripts/_patch_smoke.txt\n"
        "@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n```\n")
changed = o.write_files(good, repo, {}, [])
print("---- patch 结果 ----", [str(p) for p in changed])
assert target.read_text(encoding="utf-8") == "a\nB\nc\n", target.read_text(encoding="utf-8")

bad = ("```patch:scripts/_patch_smoke.txt\n"
       "@@ -1,3 +1,3 @@\n zzz\n-b\n+X\n c\n```\n")
try:
    o.write_files(bad, repo, {}, [])
    raise SystemExit("坏补丁居然成功了")
except RuntimeError as exc:
    print("坏补丁被拒：", str(exc)[:120])
assert target.read_text(encoding="utf-8") == "a\nB\nc\n", "坏补丁改坏了文件"

target.unlink()
print("SMOKE OK")
