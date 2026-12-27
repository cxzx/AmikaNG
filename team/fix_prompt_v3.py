"""第二次修正：
  1. PREFIX 增加「必须先用 read 工具读文件」的硬条款
     —— 前两次失败不是因为没源码，而是模型不去 read，直接以「缺少源码」为由 blocked
  2. T182 直接把三处失败断言所在函数源码内嵌进 detail，让它无需检索即可动手
"""
import json
import shutil
import time

P = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
shutil.copy(P, P + ".bak-v3-" + time.strftime("%Y%m%d-%H%M%S"))
b = json.load(open(P, encoding="utf-8"))

PREFIX = (
    "【工作区】AutoDriveOS 源码在本仓库根 `os/AutoDriveOS/`（实体文件），VillaOS 在 `os/VillaOS/`。\n"
    "【开工第一步，强制】先调用 read 工具读取本次要改的文件（一次可读多个路径）。"
    "**在 read 返回失败之前，禁止以「缺少源码」为由 blocked**；上一轮就是没读文件直接 blocked，属于无效交付。\n"
    "【交付硬要求】用 ```file:os/AutoDriveOS/src/<相对路径> 代码块给出**改动后完整文件内容**，"
    "路径必须以 `os/` 开头；单次最多 4 个文件；禁止只给 diff 片段、只给 shell 命令或只说思路；"
    "新增行为必须同时给对应测试文件。禁止猜行号、禁止编造接口。\n"
    "【平台边界·已更正】本机有 WSL2（Ubuntu-22.04），POSIX 依赖测试必须在本机 WSL 里跑"
    "（wsl.exe -d Ubuntu-22.04 --cd /mnt/c/... -- bash -lc \"<命令>\"，并贴实测命令与原始输出）；"
    "不得再以 Windows 跑不了为由跳过；静态检查（ast.parse / bash -n）继续保留。\n"
    "【禁止】未贴命令与原始输出就声称「测试通过」。\n\n"
)

SNIPPET = """--- 附：T182 三处失败断言的实际源码（已由主控读出，直接据此改）---

文件1 `os/AutoDriveOS/src/bridge/test_auto_e2e_runner.py`（第 18-36 行）：
```python
class TestAutoE2EStatus(unittest.TestCase):
    def test_status_reports_license_and_checkpoint(self):
        st = status()
        self.assertEqual(st["model"], "auto_e2e")
        self.assertIn("CC-BY-NC-SA-4.0", st["weights_license"])
        self.assertIn("non-commercial", st["weights_license"])
        self.assertEqual(st["expected_sha256"], EXPECTED_SHA256)
        self.assertTrue(st["source_present"])          # ← 失败点：快照排除了 third_party，source_present 为 False
        if os.path.isfile(DEFAULT_CHECKPOINT):
            ...
        else:
            self.assertFalse(st["weights_present"])
            self.assertFalse(st["inference_ready"])
```

文件2 `os/AutoDriveOS/src/bridge/test_e2e_adapter.py`（第 286-299 行）：
```python
    def test_runtime_status_reports_sources_and_no_inference(self):
        st = runtime_status()
        self.assertTrue(st["models"]["auto_e2e"]["source_present"])   # ← 失败点（同因）
        self.assertTrue(st["models"]["meteor"]["source_present"])
        self.assertTrue(st["models"]["auto_e2e"]["commit_matches_pin"])
        self.assertTrue(st["models"]["meteor"]["commit_matches_pin"])
        self.assertFalse(st["direct_control"])
        self.assertIn("optional_runtime", st)
        for m in st["models"].values():
            if not m["weights_present"]:
                self.assertFalse(m["inference_ready"])
```

文件3 `os/AutoDriveOS/src/kernel/test_adipc_kernel.py` 第 218 行附近（缺 arm64 镜像，同文件其它用例都 skip 独它漏判）：
```python
# 需 read 该文件确认上下文；改法同前：缺产物则 self.skipTest("缺 os/out/arm64/autodrive-7.4-arm64.img.gz")
```

【正确改法】不要删断言。源码/产物缺失时应 skip，而不是 fail：
在断言前加条件：
```python
if not st["source_present"]:
    self.skipTest("third_party/auto_e2e 源码未随快照提供（快照排除 third_party），源码存在时本用例仍然有效")
```
这样「源码在」= 断言生效，「源码不在」= 记 SKIP，测试基线才可复现。

"""

for t in b["tasks"]:
    d = t.get("detail") or ""
    if d.startswith("【工作区】"):
        d = d.split("\n\n", 1)[1] if "\n\n" in d else ""
    t["detail"] = PREFIX + d
    if t["id"] == "T182":
        t["detail"] = PREFIX + SNIPPET + d
        t["status"] = "pending"
        t["result"] = ""
        t.pop("claimed_by", None)

json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

b = json.load(open(P, encoding="utf-8"))
SCOPES = {"autodrive-os", "villa-os", "amika-ng"}
sub = [t for t in b["tasks"] if t.get("scope") in SCOPES]
run = sorted(t["id"] for t in sub if t["status"] == "pending")
t182 = next(t for t in b["tasks"] if t["id"] == "T182")
print("PREFIX 已更新，可跑任务:", len(run), run)
print("T182 detail 长度:", len(t182["detail"]), "含源码片段:", "附：T182 三处失败断言" in t182["detail"])