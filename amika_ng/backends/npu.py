"""NPU 推理后端（Intel / AMD / Qualcomm / 华为昇腾）检测与 ONNX Runtime 接入。

AmikaNG 的自研 NPU 路径不引入额外 Python 包：
  * 用 hardware.detect_hardware() 识别本机 NPU 硬件；
  * 用 onnxruntime 的 Execution Provider 清单判断本机是否有可用的 NPU EP
    （OpenVINO / VitisAI / QNN / CANN）；
  * 自动生成本机 NPU 所需的 provider_options（如 OpenVINO device_type=NPU、QNN HTP backend）；
  * 探测运行时组件（DLL / 环境变量 / runtime/npu 目录），给出可操作的状态与建议；
  * 没有 NPU 时明确回退到 DirectML GPU / CPU，不静默假装成功。
"""
from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path
from typing import Optional

RUNTIME_PROVIDERS = {
    "openvino": "OpenVINOExecutionProvider",
    "ryzenai": "VitisAIExecutionProvider",
    "qnn": "QNNExecutionProvider",
    "cann": "CANNExecutionProvider",
}
PROVIDER_RUNTIMES = {v: k for k, v in RUNTIME_PROVIDERS.items()}
NPU_RUNTIMES = ("auto", "openvino", "ryzenai", "qnn", "cann", "onnxruntime", "cpu")
NPC_RUNTIME_NAMES = {  # 兼容别名
    "vitisai": "ryzenai", "amd": "ryzenai", "intel": "openvino", "qualcomm": "qnn", "huawei": "cann",
}


def _winml():
    from . import winml
    return winml


def _hardware():
    from .. import hardware
    return hardware


def normalize_runtime(value: str | None) -> str:
    raw = str(value or "auto").strip().lower()
    return NPC_RUNTIME_NAMES.get(raw, raw if raw in NPU_RUNTIMES else "auto")


def _runtime_dirs() -> list[Path]:
    try:
        import amika_ng
        root = Path(amika_ng.__file__).resolve().parents[1]
    except Exception:
        root = Path.cwd()
    return [root / "runtime" / "npu", root / "runtime" / "pydeps"]


def runtime_installed(runtime: str) -> bool:
    """检查某 NPU 运行时是否有可找到的本地组件（目录 / 环境变量 / 系统 DLL）。"""
    if runtime in ("cpu", "onnxruntime", "auto"):
        return True
    env_names = {
        "openvino": ("OPENVINO_DIR", "INTEL_OPENVINO_DIR", "OPENVINO_LIB_PATH"),
        "ryzenai": ("RYZEN_AI_INSTALLATION_PATH", "RYZENAI_HOME", "VITISAI_HOME"),
        "qnn": ("QNN_SDK_ROOT", "SNPE_ROOT", "QNN_HOME"),
        "cann": ("ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "CANN_HOME"),
    }.get(runtime, ())
    for name in env_names:
        val = os.environ.get(name)
        if val and Path(val).exists():
            return True
    for base in _runtime_dirs():
        if (base / runtime).exists():
            return True
    dll_keys = {
        "openvino": ("openvino.dll", "openvino_intel_npu_plugin.dll"),
        "ryzenai": ("vitisai_ep.dll", "vaip.dll", "ryzenai.dll"),
        "qnn": ("qnnhtp.dll", "qnncpu.dll", "qnn_ep.dll"),
        "cann": ("libascendcl.dll", "ascendcl.dll"),
    }.get(runtime, ())
    if os.name == "nt" and dll_keys:
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            try:
                p = Path(folder)
                if not p.is_dir():
                    continue
                for dll in dll_keys:
                    if (p / dll).is_file():
                        return True
            except Exception:
                continue
    return False


def hardware_npus() -> list[dict]:
    try:
        profile = _hardware().detect_hardware()
        return [asdict(n) for n in (profile.npus or [])]
    except Exception:
        return []


def provider_options_for(provider: str, runtime: str | None = None) -> dict:
    """为本机 NPU EP 生成保守且可用的 provider_options。"""
    rt = normalize_runtime(runtime)
    if provider == "OpenVINOExecutionProvider":
        return {"device_type": "NPU" if rt in ("auto", "openvino") else rt.upper()}
    if provider == "QNNExecutionProvider":
        opts: dict = {"backend_path": "QnnHtp.dll", "htp_graph_finalization_optimization_mode": "3"}
        for env in ("AMIKA_QNN_BACKEND_PATH", "QNN_BACKEND_PATH"):
            val = os.environ.get(env)
            if val:
                opts["backend_path"] = val
                break
        return opts
    if provider == "VitisAIExecutionProvider":
        opts = {"config_file": "vaip_config.json"}
        for env in ("AMIKA_VITISAI_CONFIG", "VITISAI_CONFIG_FILE"):
            val = os.environ.get(env)
            if val:
                opts["config_file"] = val
                break
        return opts
    if provider == "CANNExecutionProvider":
        return {"device": "npu:0"}
    return {}


def provider_options_for_names(names: list[str], runtime: str | None = None) -> Optional[list[dict]]:
    """按 providers 顺序生成 provider_options；没有 NPU EP 时返回 None，避免影响 CPU/DirectML 路径。"""
    if not any(n in PROVIDER_RUNTIMES for n in names):
        return None
    return [provider_options_for(n, runtime) for n in names]


def resolve_runtime(config: Optional[dict] = None, *, npus: Optional[list[dict]] = None) -> str:
    """按配置/硬件/可用 EP 选出最终运行时（返回 auto 表示交回自动选择）。"""
    cfg_rt = normalize_runtime(((config or {}).get("npu") or {}).get("runtime"))
    if cfg_rt != "auto":
        return cfg_rt
    npus = npus if npus is not None else hardware_npus()
    for n in npus:
        rt = str(n.get("runtime") or "").lower()
        if rt in RUNTIME_PROVIDERS:
            return rt
    avail = _winml().available_providers()
    for prov in avail:
        if prov in PROVIDER_RUNTIMES:
            return PROVIDER_RUNTIMES[prov]
    return "auto"


def status(config: Optional[dict] = None) -> dict:
    """完整 NPU 状态：硬件、可用的 EP、运行时组件、最终建议与回退说明。"""
    npus = hardware_npus()
    win = _winml()
    available = win.onnxruntime_available()
    providers = win.available_providers() if available else []
    npu_providers = [p for p in providers if p in PROVIDER_RUNTIMES]
    enabled = bool(((config or {}).get("npu") or {}).get("enabled", True))
    runtime = resolve_runtime(config, npus=npus)
    runtimes = []
    for rt in ("openvino", "ryzenai", "qnn", "cann"):
        runtimes.append({
            "runtime": rt,
            "provider": RUNTIME_PROVIDERS[rt],
            "installed": runtime_installed(rt),
            "provider_available": RUNTIME_PROVIDERS[rt] in providers,
        })
    if not enabled:
        state, reason = "disabled", "配置 npu.enabled=false，已禁用 NPU"
    elif npus and npu_providers:
        state, reason = "ready", "检测到 NPU 与可用的 NPU 执行提供器"
    elif npus and not npu_providers:
        state, reason = "missing_ep", (
            f"检测到 NPU（{npus[0].get('name')}），但 onnxruntime 没有 NPU EP；"
            f"请安装 {RUNTIME_PROVIDERS.get(str(npus[0].get('runtime') or ''), '对应运行时')}"
        )
    elif not npus and npu_providers:
        state, reason = "no_hardware", "onnxruntime 带 NPU EP，但本机未检测到 NPU 硬件"
    else:
        state, reason = "no_npu", "本机没有 NPU，自动回退 DirectML GPU / CPU"
    fallback = [p for p in providers if p in (win.GPU_PROVIDERS if hasattr(win, "GPU_PROVIDERS") else ())]
    return {
        "ok": state == "ready",
        "enabled": enabled,
        "state": state,
        "reason": reason,
        "runtime": runtime,
        "npus": npus,
        "onnxruntime": {"available": available, "version": win.onnxruntime_version() if available else "",
                        "source": win.onnxruntime_source() if available else "none",
                        "providers": providers},
        "npu_providers": npu_providers,
        "runtimes": runtimes,
        "fallback_providers": fallback + ([win.CPU_PROVIDER] if win.CPU_PROVIDER in providers else []),
    }


def probe_session(model_path: str | os.PathLike, *, runtime: str | None = None,
                  config: Optional[dict] = None) -> dict:
    """用指定 ONNX 模型实际创建一次 NPU 会话，报告最终 EP（失败时自动 CPU 兜底）。"""
    path = Path(model_path)
    if not path.is_file():
        raise FileNotFoundError(f"ONNX 模型不存在：{path}")
    win = _winml()
    st = status(config)
    rt = normalize_runtime(runtime or st.get("runtime"))
    names = [RUNTIME_PROVIDERS[rt]] if rt in RUNTIME_PROVIDERS else []
    if not names or names[0] not in st["npu_providers"]:
        names = list(st["npu_providers"])
    if not names:
        names = [win.CPU_PROVIDER]
    if win.CPU_PROVIDER not in names:
        names.append(win.CPU_PROVIDER)
    opts = provider_options_for_names(names, rt)
    session = win.create_onnx_session(path, providers=names, provider_options=opts)
    info = win.session_info(session)
    used = info.get("providers") or []
    return {
        "ok": True,
        "model": str(path),
        "requested_runtime": rt,
        "requested_providers": names,
        "used_providers": used,
        "npu_used": any(p in PROVIDER_RUNTIMES for p in used),
        "inputs": info.get("inputs") or [],
        "outputs": info.get("outputs") or [],
    }


def apply_to_winml() -> None:
    """把 NPU provider_options 注入 winml.create_onnx_session（幂等）。"""
    win = _winml()
    if getattr(win.create_onnx_session, "_npu_patched", False):
        return
    original = win.create_onnx_session

    def create(model_path, *, pref=None, providers=None, intra_op_threads=0,
               inter_op_threads=0, provider_options=None):
        names = list(providers) if providers else win.preferred_providers(pref)
        if provider_options is None:
            try:
                cfg_note = provider_options_for_names(names)
            except Exception:
                cfg_note = None
            provider_options = cfg_note
        return original(model_path, pref=pref, providers=names,
                        intra_op_threads=intra_op_threads, inter_op_threads=inter_op_threads,
                        provider_options=provider_options)

    create._npu_patched = True  # type: ignore[attr-defined]
    win.create_onnx_session = create