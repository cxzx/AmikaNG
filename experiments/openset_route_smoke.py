"""开放集路由冒烟自测（round-3 落版）。

目的
----
1. 验证 `OpenSetRouter` 能走默认无参路径（即 `load_capabilities()` 数据源真实存在、
   且字段覆盖 name/desc/category/module）——这是接入产品路径的前置条件。
2. 在拿得到闭集分类器的情况下，跑通 `HybridRouter` 全链路，输出分流统计。

不改任何产品代码；确认通过后再做装配接线。

用法：
    python -m experiments.openset_route_smoke
"""
from __future__ import annotations

import sys
from collections import Counter

# capability_router 的真实包路径未确认（本轮 grep 输出路径脱敏），逐候选尝试导入
_closed_mod = None
for _path in (
    "amika_ng.selfmodel.capability_router",
    "amika_ng.capability.capability_router",
    "capability.capability_router",
):
    try:
        _closed_mod = __import__(_path, fromlist=["*"])
        _CLOSED_PATH = _path
        break
    except ImportError:
        continue

from amika_ng.selfmodel.openset_router import OpenSetRouter, HybridRouter  # 若路径不符，改这里


def main() -> int:
    # 1) 默认无参路径 + 注册表字段核查
    open_router = OpenSetRouter()
    missing = [k for k in ("name", "desc", "category", "module")
               if not all(str(c.get(k) or "") for c in open_router.caps)]
    n_caps = len(open_router.caps)
    print(f"[1] OpenSetRouter 默认构造 OK：{n_caps} 项能力")
    if missing:
        print(f"    !! 字段缺失/为空：{missing}（会影响检索质量，需补注册表）")
    else:
        print("    字段 name/desc/category/module 均非空")

    # 2) 检索冒烟：抽 10 条能力名直接问路由
    hits = 0
    for cap in open_router.caps[:10]:
        name = str(cap.get("name") or "")
        if not name:
            continue
        r = open_router.route(name)
        if r["capability"] == name:
            hits += 1
    print(f"[2] 能力名直查自命中：{hits}/10")

    # 3) HybridRouter（闭集模块拿得到才跑）
    if _closed_mod is None:
        print("[3] 未找到闭集分类器模块，跳过 HybridRouter（不判失败）")
        return 0
    try:
        closed = _closed_mod.CapabilityRouter()  # 构造签名待核实；失败则降级
    except TypeError:
        print("[3] CapabilityRouter 构造签名不匹配，跳过 HybridRouter")
        return 0
    hybrid = HybridRouter(closed, open_router)
    sources: Counter[str] = Counter()
    evals = getattr(_closed_mod, "EVAL_TEMPLATES", None) or []
    for text, _label in (evals[:50] if evals and isinstance(evals[0], (list, tuple)) else []):
        r = hybrid.route(text)
        sources[r.get("source", "?")] += 1
    print(f"[3] HybridRouter 分流（{sum(sources.values())} 条评估样例）：{dict(sources)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
