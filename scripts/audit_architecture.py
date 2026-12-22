"""AmikaNG 架构边界审计（NumPy 主核 / 主核工具箱）。

运行：python scripts/audit_architecture.py [--json]
检查项：
1. 统一工具箱归口覆盖率必须为 1.0；
2. selfmodel_core 不允许直接导入 torch / tensorflow / jax；
3. core 模块对 UI / CLI / gateway / settings / interpret / backends 的跨层导入
   必须落在显式白名单内，并作为边界例外报告；
4. 旧的 llama.cpp / GGUF 推理模块不得重新出现在 amika_ng 中；
5. 统计 core 中直接使用 NumPy/ndarray 的模块数量。
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXTERNAL_ML = {"torch", "tensorflow", "jax"}
BLOCKED_LAYER_PREFIXES = ("backends", "ui", "gateway", "cli", "settings_ui", "interpret")
# 已审查的集成边界：核心计算模块允许调用协议/平台适配，但不得反向承载业务逻辑。
LAYER_EXCEPTIONS = {
    "audio_vad.py": {"backends.winml"},
    "backend.py": {"backends.base"},
    "brain.py": {"backends.base"},
    "ears.py": {"interpret", "interpret.models"},
    "eye_capture.py": {"backends"},
    "sound.py": {"interpret.models"},
    "speech_capture.py": {"interpret.asr"},
    "teacher.py": {"backends"},
}
REMOVED_LEGACY = (
    "amika_ng/backends/local_llama.py", "amika_ng/backends/local_pool.py",
    "amika_ng/backends/llama_inproc.py", "amika_ng/backends/llama_server.py",
    "amika_ng/gguf.py", "amika_ng/planner.py", "amika_ng/gpu_policy.py",
)


def _module_refs(node: ast.AST):
    """返回 (顶层外部模块, 完整模块名) 列表。"""
    out = []
    if isinstance(node, ast.Import):
        for a in node.names:
            out.append((a.name.split(".")[0], a.name))
    elif isinstance(node, ast.ImportFrom):
        full = node.module or ""
        if node.level >= 2:
            out.append((full.split(".")[0], full))
        elif node.level == 1 and full:
            out.append((full.split(".")[0], full))
    return out


def audit() -> dict:
    from amika_ng.selfmodel.toolbox import discover_modules, verify_coverage

    cov = verify_coverage()
    core_dir = ROOT / "amika_ng" / "selfmodel"
    core_files = sorted(core_dir.glob("*.py"))
    external_violations = []
    layer_violations = []
    layer_exceptions = []
    direct_numpy = []
    core_without_numpy = []

    for path in core_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        uses_numpy = False
        refs = []
        for node in ast.walk(tree):
            for top, full in _module_refs(node):
                refs.append((top, full))
                if top in EXTERNAL_ML:
                    external_violations.append({"file": path.name, "import": full})
                if top == "numpy":
                    uses_numpy = True
            if isinstance(node, ast.Import) and any(a.name == "numpy" for a in node.names):
                uses_numpy = True
            if isinstance(node, ast.ImportFrom) and node.module == "numpy":
                uses_numpy = True
        if uses_numpy:
            direct_numpy.append(path.name)
        elif path.name != "__init__.py":
            core_without_numpy.append(path.name)
        allowed = LAYER_EXCEPTIONS.get(path.name, set())
        for top, full in refs:
            if top in BLOCKED_LAYER_PREFIXES and full not in allowed and not any(full.startswith(a + ".") for a in allowed):
                layer_violations.append({"file": path.name, "import": full})

    legacy_present = [p for p in REMOVED_LEGACY if (ROOT / p).exists()]
    reg = discover_modules()
    result = {
        "ok": not external_violations and not layer_violations and not legacy_present
              and cov["coverage"] == 1.0 and cov["unclassified"] == [],
        "coverage": cov,
        "core_files": len(core_files),
        "direct_numpy_core": len(direct_numpy),
        "core_without_numpy": core_without_numpy,
        "external_ml_violations": external_violations,
        "layer_violations": layer_violations,
        "layer_exceptions": {k: sorted(v) for k, v in LAYER_EXCEPTIONS.items()},
        "legacy_modules_present": legacy_present,
        "modules_total": len(reg),
    }
    result["primary_policy"] = "numpy_ndarray_primary"
    return result


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    result = audit()
    if "--json" in args:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        c = result["coverage"]
        print(f"AmikaNG 架构审计: {'OK' if result['ok'] else 'FAILED'}")
        print(f"  归口: {c['total_modules']} 模块 = {c['core_modules']} 主核 + {c['toolbox_modules']} 工具箱，覆盖率 {c['coverage']:.0%}")
        print(f"  主核文件: {result['core_files']}，直接使用 NumPy/ndarray: {result['direct_numpy_core']}")
        print(f"  外部 ML 框架违规: {len(result['external_ml_violations'])}")
        print(f"  跨层违规: {len(result['layer_violations'])}")
        print(f"  旧 llama/GGUF 模块残留: {len(result['legacy_modules_present'])}")
        if result["layer_exceptions"]:
            print("  已审查集成边界例外: " + "、".join(result["layer_exceptions"]))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())