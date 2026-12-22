"""Windows ML 统一推理接入（自研核心的 ONNX 后端）。

AmikaNG 的推理内核由四类本地后端组成：llama.cpp（GGUF 对话/翻译）、whisper.cpp（语音识别）、
Windows ML / ONNX Runtime（VAD、嵌入式小模型等 ONNX 模型）与 Piper（语音播报）。本模块负责 ONNX 这一路：

  * 运行时探测：onnxruntime 是否安装及版本、可用 Execution Provider（NPU / GPU-DirectML / CPU）、
    Windows 版本与系统 Windows ML 组件状态；
  * 设备选择：按 ``auto`` → NPU（QNN / VitisAI / OpenVINO）→ GPU（DirectML）→ CPU 的顺序自动挑选，
    可用环境变量 ``AMIKA_WINML_PROVIDER``（auto / npu / gpu / cpu）强制；
  * ``create_onnx_session``：统一创建推理会话，加速 EP 初始化失败时自动回退 CPU 并记录原因；
  * ``status()``：供 doctor / setup / 设置界面展示的完整状态字典。

只依赖公开的 onnxruntime / onnxruntime-directml 包与开源 ONNX 模型。
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

PREFERENCE_ENV = "AMIKA_WINML_PROVIDER"
NPU_PROVIDERS = ("QNNExecutionProvider", "VitisAIExecutionProvider", "OpenVINOExecutionProvider", "CANNExecutionProvider")
GPU_PROVIDERS = ("DmlExecutionProvider",)
CPU_PROVIDER = "CPUExecutionProvider"
WINML_MIN_BUILD = 26100          # Windows 11 24H2（系统自带 Windows ML 运行时的版本门槛）
PREFERENCES = ("auto", "npu", "gpu", "cpu")

_LOCK = threading.Lock()


def windows_build() -> int:
    """Windows 内部版本号（非 Windows 返回 0）。"""
    try:
        return int(sys.getwindowsversion().build)  # type: ignore[attr-defined]
    except Exception:
        pass
    try:
        import platform
        parts = platform.version().split(".")
        return int(parts[2]) if len(parts) >= 3 else 0
    except Exception:
        return 0


def winml_system_runtime() -> dict:
    """系统层面的 Windows ML 状态：DLL 是否存在、系统版本是否达到自带 Windows ML 的门槛。"""
    dll = False
    if os.name == "nt":
        root = os.environ.get("SystemRoot", r"C:\Windows")
        for name in ("Windows.AI.MachineLearning.dll", "Microsoft.Windows.AI.MachineLearning.dll"):
            if (Path(root) / "System32" / name).is_file():
                dll = True
                break
    build = windows_build()
    return {"windows_build": build, "windows_ml_os": os.name == "nt" and build >= WINML_MIN_BUILD,
            "winml_dll": dll}


def onnxruntime_available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        return False


def onnxruntime_private_dir() -> str:
    """随程序收编并已挂载进 AmikaNG 进程的私有运行时目录 runtime/pydeps（onnxruntime 在其中时返回路径，否则空串）。"""
    try:
        import amika_ng
        st = amika_ng.private_runtime_status()
        p = str(st.get("pydeps") or "")
        if p and (Path(p) / "onnxruntime").is_dir():
            return p
        deps = Path(amika_ng.__file__).resolve().parents[1] / "runtime" / "pydeps"
        return str(deps) if (deps / "onnxruntime").is_dir() else ""
    except Exception:
        return ""


def onnxruntime_origin() -> str:
    """当前进程实际加载的 onnxruntime 包文件路径（未安装返回空串）。"""
    try:
        import importlib.util
        spec = importlib.util.find_spec("onnxruntime")
        return str(spec.origin) if spec is not None and spec.origin else ""
    except Exception:
        return ""


def onnxruntime_source() -> str:
    """当前加载的 onnxruntime 来源：private（程序私有 runtime/pydeps，进程内直载）/ system（系统 site-packages）/ none。"""
    origin = onnxruntime_origin()
    if not origin:
        return "none"
    o = Path(origin).resolve().as_posix().lower()
    priv = onnxruntime_private_dir()
    if priv:
        try:
            p = Path(priv).resolve().as_posix().lower().rstrip("/") + "/"
            if o.startswith(p):
                return "private"
        except Exception:
            pass
    return "private" if "/runtime/pydeps/" in o or "/pydeps/" in o else "system"


def onnxruntime_version() -> str:
    import importlib.metadata
    for dist in ("onnxruntime-directml", "onnxruntime", "onnxruntime-gpu", "onnxruntime-qnn"):
        try:
            ver = importlib.metadata.version(dist)
            if ver:
                return f"{ver} ({dist})"
        except Exception:
            continue
    return ""


def available_providers() -> list[str]:
    if not onnxruntime_available():
        return []
    try:
        import onnxruntime as ort
        return list(ort.get_available_providers())
    except Exception:
        return []


def _config_preference() -> str:
    """从 config.json（AMIKA_NG_CONFIG 或当前目录）读取 ui.winml_provider。"""
    try:
        import json
        p = Path(os.environ.get("AMIKA_NG_CONFIG") or "config.json")
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            return str(((raw.get("ui") or {}).get("winml_provider")) or "").strip().lower()
    except Exception:
        pass
    return ""


def preference() -> str:
    raw = str(os.environ.get(PREFERENCE_ENV) or "").strip().lower()
    if not raw:
        raw = _config_preference()
    return raw if raw in PREFERENCES else "auto"


def provider_plan(pref: str | None = None) -> list[dict]:
    """按偏好和可用 EP 生成有序计划：[{provider, device, chosen, reason}]。"""
    pref = (pref or preference()).lower()
    if pref not in PREFERENCES:
        pref = "auto"
    avail = available_providers()
    if not avail:
        return []
    npu = [p for p in avail if p in NPU_PROVIDERS]
    gpu = [p for p in avail if p in GPU_PROVIDERS]
    cpu = [CPU_PROVIDER] if CPU_PROVIDER in avail else []

    def row(provider: str, device: str, reason: str):
        return {"provider": provider, "device": device, "reason": reason}

    if pref == "cpu":
        order = [row(p, "cpu", "forced by " + PREFERENCE_ENV + "=cpu") for p in cpu]
    elif pref == "npu":
        order = ([row(p, "npu", "NPU execution provider") for p in npu]
                 + [row(p, "cpu", "CPU fallback") for p in cpu])
        if not npu:
            order = [row(p, "cpu", "no NPU provider available; CPU fallback") for p in cpu]
    elif pref == "gpu":
        order = ([row(p, "gpu", "GPU execution provider (DirectML)") for p in gpu]
                 + [row(p, "cpu", "CPU fallback") for p in cpu])
        if not gpu:
            order = [row(p, "cpu", "no GPU execution provider available; CPU fallback") for p in cpu]
    else:  # auto
        order = ([row(p, "npu", "auto: NPU first") for p in npu]
                 + [row(p, "gpu", "auto: DirectML GPU next") for p in gpu]
                 + [row(p, "cpu", "auto: CPU always available") for p in cpu])
    return order


def preferred_providers(pref: str | None = None) -> list[str]:
    """InferenceSession 使用的 EP 名称列表（含 CPU 兜底）。"""
    plan = provider_plan(pref)
    names = [row["provider"] for row in plan]
    if available_providers() and CPU_PROVIDER not in names:
        names.append(CPU_PROVIDER)
    return names


def create_onnx_session(model_path: str | os.PathLike, *, pref: str | None = None,
                        providers: list[str] | None = None, intra_op_threads: int = 0,
                        inter_op_threads: int = 0, provider_options: list[dict] | None = None):
    """创建 ONNX Runtime 推理会话：自动选 EP，加速 EP 失败时回退 CPU。"""
    if not onnxruntime_available():
        raise RuntimeError("Windows ML / onnxruntime 未安装：请运行 amika_ng setup 自动安装 onnxruntime-directml")
    import onnxruntime as ort
    names = list(providers) if providers else preferred_providers(pref)
    if CPU_PROVIDER not in names:
        names.append(CPU_PROVIDER)
    so = ort.SessionOptions()
    if intra_op_threads and int(intra_op_threads) > 0:
        so.intra_op_num_threads = int(intra_op_threads)
    if inter_op_threads and int(inter_op_threads) > 0:
        so.inter_op_num_threads = int(inter_op_threads)
    path = str(model_path)
    if provider_options is None:
        try:
            from . import npu as _npu
            provider_options = _npu.provider_options_for_names(names)
        except Exception:
            provider_options = None
    kwargs = {"sess_options": so, "providers": names}
    if provider_options is not None:
        kwargs["provider_options"] = provider_options
    try:
        return ort.InferenceSession(path, **kwargs)
    except Exception:
        if names == [CPU_PROVIDER]:
            raise
        # 加速 EP（NPU / DirectML）初始化失败（驱动缺失、设备被占用等）：退回 CPU，保证功能可用
        return ort.InferenceSession(path, sess_options=so, providers=[CPU_PROVIDER])


def session_info(session) -> dict:
    """会话实际使用的 EP 与模型输入输出概要。"""
    try:
        used = list(session.get_providers())
    except Exception:
        used = []
    inputs, outputs = [], []
    try:
        inputs = [{"name": i.name, "shape": list(getattr(i, "shape", []) or [])} for i in session.get_inputs()]
        outputs = [{"name": o.name, "shape": list(getattr(o, "shape", []) or [])} for o in session.get_outputs()]
    except Exception:
        pass
    return {"providers": used, "inputs": inputs, "outputs": outputs}


def status(pref: str | None = None) -> dict:
    """完整状态（doctor / 设置界面 / setup 使用）。"""
    pref = (pref or preference()).lower()
    available = onnxruntime_available()
    providers = available_providers() if available else []
    win = winml_system_runtime()
    plan = provider_plan(pref) if available else []
    out = {
        "ok": available,
        "available": available,
        "version": onnxruntime_version(),
        "source": onnxruntime_source(),
        "private_dir": onnxruntime_private_dir(),
        "loaded_file": onnxruntime_origin(),
        "in_process": True,
        "providers": providers,
        "npu_providers": [p for p in providers if p in NPU_PROVIDERS],
        "gpu_providers": [p for p in providers if p in GPU_PROVIDERS],
        "preference": pref,
        "plan": plan,
        "windows": win,
        "error": None,
    }
    if not available:
        out["error"] = "未安装 onnxruntime（Windows GPU 加速请安装 onnxruntime-directml）；运行 amika_ng setup 自动安装"
    elif not providers:
        out["error"] = "onnxruntime 已安装但无法读取执行提供器（安装可能损坏，请重新安装）"
    return out