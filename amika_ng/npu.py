"""Amika 自研全平台 NPU 支持层（0.20.0）—— 面向 Windows / macOS / iOS / Linux / Android 手机的“所有 NPU”统一接入。

目标：不挑厂商、不挑系统、不挑架构（x86_64 / ARM64 / ARMv7 / RISC-V / 手机 SoC）。
本模块纯 Python 标准库自研，零第三方硬依赖，由四层组成：

  1) 硬件探测 detect_npus()
       * Windows：PnP / 设备管理器 NPU 名称（复用 hardware.detect_hardware 的探测结果，可注入测试）
       * iOS / iPadOS：A 系列 / M 系列芯片 → Apple Neural Engine（Core ML；原生 Xcode 宿主可调用，a-Shell/PWA 自动回退 purepy）
       * Android：getprop（ro.soc.manufacturer / ro.board.platform / ro.hardware …）、/proc/cpuinfo、
                 device-tree、/dev 节点（fastrpc、kgsl、mtk、rknn、davinci…）→ 高通/联发科/三星/谷歌/华为/紫光展锐…
       * macOS：Apple Silicon（M 系列）→ Apple Neural Engine（Core ML）
       * Linux：/sys/class/accel、PCI 加速器（class 0x12 / 已知 NPU vendor:device）、
                /proc/device-tree/compatible、/dev 节点（davinci/rknpu/hailo/accel…）
       * 覆盖 20+ 厂商：Intel、AMD、Qualcomm、Apple、Huawei、MediaTek、Samsung、Google、Unisoc、
         Rockchip、Horizon、Cambricon、Biren、Enflame、Hailo、Arm、Imagination、VeriSilicon、NXP、
         STMicro、NVIDIA，以及 Android NNAPI 通用入口（任意手机 NPU 都由系统 NNAPI 调度）

  2) 运行时清单 runtime_status() / list_runtimes()
       检测 20+ 厂商运行时（OpenVINO / RyzenAI VitisAI / QNN / CANN / Core ML / NNAPI / LiteRT /
       NeuroPilot / ENN / RKNN / BPU / CNRT / SUPA / TopsRider / HailoRT / Ethos-U / ArmNN /
       PowerVR / VIP / eIQ / ST Edge AI / TensorRT / DirectML / ONNX Runtime）是否可用；
       任何平台最终都有内置兜底：Amika 自研纯 Python INT8 微内核（runtime="purepy"）。

  3) 自研 NPU-IR 执行器（NpuIR / linear_int8 / matmul_int8 / benchmark_purepy）
       一个极简图 IR（linear / relu / add / softmax），全部用整数 INT8 对称量化矩阵乘实现，
       纯 Python 即可在任意 CPU/架构/手机 Termux 上执行，无需任何驱动或第三方库，
       给没有厂商运行时的设备一条真正可运行的“NPU 风格”加速/推理路径。

  4) 统一规划 plan_npu_inference()
       先选厂商专用原生运行时（qnn / openvino / coreml / cann …）→ 通用 NNAPI/DirectML → 自研 purepy；
       返回可直接喂给现有 backends/npu.py（ONNX Runtime Execution Provider）的选项。

CLI：amika-ng npu [detect|list|matrix|runtimes|plan|run|bench] [--json] [--size N] [--rounds K]
助手：/npu 或 /npu matrix
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------- 厂商目录
# runtimes 顺序即优先级：厂商专用运行时在前，通用运行时（nnapi/litert/onnxruntime）在后，purepy 永远兜底
VENDORS: list[dict] = [
    {"id": "qualcomm", "label": "Qualcomm Hexagon NPU", "mobile": True, "platforms": ["windows", "linux", "android"],
     "runtimes": ["qnn", "nnapi", "litert", "onnxruntime"],
     "keywords": [r"qualcomm", r"snapdragon", r"hexagon", r"qcom", r"sm8\d{2}", r"sm7\d{2}", r"sdm\d+", r"msm\d+", r"kalama", r"taro", r"pineapple"],
     "note": "骁龙 8cx/8 Elite/X Elite（Windows）、骁龙 8 Gen 1-3（Android）等 Hexagon NPU；QNN HTP 原生，Android 可经 NNAPI"},
    {"id": "mediatek", "label": "MediaTek APU (NeuroPilot)", "mobile": True, "platforms": ["android", "linux"],
     "runtimes": ["neuropilot", "nnapi", "litert"],
     "keywords": [r"mediatek", r"mt\d{4}", r"dimensity", r"helio", r"kompanio", r"mt8\d{2}"],
     "note": "天玑 9000/9200/9300/9400 等 APU 650/790/890；NeuroPilot SDK，Android 经 NNAPI"},
    {"id": "samsung", "label": "Samsung Exynos NPU (ENN)", "mobile": True, "platforms": ["android"],
     "runtimes": ["enn", "nnapi", "litert"],
     "keywords": [r"samsung", r"exynos", r"universal\d{4}", r"erd\d{4}", r"s5e\d+"],
     "note": "Exynos 2200/2400/2500 等 NPU；ENN（Exynos Neural Network）SDK，Android 经 NNAPI"},
    {"id": "google", "label": "Google Tensor / Edge TPU NPU", "mobile": True, "platforms": ["android", "linux"],
     "runtimes": ["litert", "nnapi"],
     "keywords": [r"google", r"tensor", r"gs101", r"zuma", r"cheetah", r"panther", r"husky", r"shiba", r"coral", r"edgetpu"],
     "note": "Pixel Tensor G1-G5 TPU（NNAPI/LiteRT），Coral Edge TPU（LiteRT / pycoral）"},
    {"id": "huawei", "label": "Huawei Ascend / Kirin NPU (Da Vinci)", "mobile": True, "platforms": ["windows", "linux", "android"],
     "runtimes": ["cann", "nnapi", "onnxruntime"],
     "keywords": [r"huawei", r"hisilicon", r"kirin", r"ascend", r"davinci", r"hi\d{4}", r"hisi", r"910", r"310"],
     "note": "Kirin 958/9010 等手机 NPU（HiAI/NNAPI）、昇腾 310/910（CANN / AscendCL）"},
    {"id": "apple", "label": "Apple Neural Engine (ANE)", "mobile": True, "platforms": ["macos", "ios"],
     "runtimes": ["coreml"],
     "keywords": [r"apple", r"m1", r"m2", r"m3", r"m4", r"ane", r"neural engine", r"iphone", r"ipad"],
     "note": "Apple Silicon M1-M4 与 iPhone/iPad A 系列 Bionic 的 16 核 Neural Engine；Core ML 原生调度"},
    {"id": "intel", "label": "Intel NPU (AI Boost / Movidius / GNA)", "mobile": False, "platforms": ["windows", "linux"],
     "runtimes": ["openvino", "onnxruntime", "directml"],
     "keywords": [r"intel", r"ai boost", r"npu", r"movidius", r"vpu", r"gaussian", r"gna", r"meteor lake", r"lunar lake", r"arrow lake", r"core ultra"],
     "note": "Core Ultra（Meteor Lake+）内置 NPU；OpenVINO device_type=NPU（也支持 NPU/GPU/CPU 自动分配）"},
    {"id": "amd", "label": "AMD XDNA / Ryzen AI NPU", "mobile": False, "platforms": ["windows", "linux"],
     "runtimes": ["ryzenai", "onnxruntime", "directml"],
     "keywords": [r"amd", r"ryzen ai", r"xdna", r"ipu", r"vitis", r"phoenix", r"strix", r"hawk point", r"krackan"],
     "note": "Ryzen AI 300/200 与 Z1（XDNA/XDNA2）NPU；VitisAI Execution Provider（vaip_config.json）"},
    {"id": "rockchip", "label": "Rockchip RKNPU", "mobile": False, "platforms": ["linux", "android"],
     "runtimes": ["rknn", "nnapi"],
     "keywords": [r"rockchip", r"rk35\d\d", r"rk35\d", r"rknpu", r"rv1126", r"rv1106"],
     "note": "RK3588/3576/3568/3566 等 6 TOPS NPU；RKNN-Toolkit-Lite2 / librknnrt.so"},
    {"id": "unisoc", "label": "UNISOC / Spreadtrum NPU", "mobile": True, "platforms": ["android"],
     "runtimes": ["nnapi", "litert"],
     "keywords": [r"unisoc", r"spreadtrum", r"ums\d+", r"t606", r"t616", r"t618", r"t760", r"t765", r"t820"],
     "note": "展锐唐古拉 T760/T820 等；经 Android NNAPI 统一调度"},
    {"id": "horizon", "label": "Horizon Sunrise BPU", "mobile": False, "platforms": ["linux"],
     "runtimes": ["bpu"],
     "keywords": [r"horizon", r"sunrise", r"bpu", r"xj3", r"x3", r"rdk"],
     "note": "地平线征程/旭日 BPU；hobot-dnn（libdnn.so）"},
    {"id": "cambricon", "label": "Cambricon MLU", "mobile": False, "platforms": ["linux", "windows"],
     "runtimes": ["cnrt"],
     "keywords": [r"cambricon", r"mlu", r"neuware", r"cnrt"],
     "note": "寒武纪思元 MLU；Neuware / CNRT"},
    {"id": "biren", "label": "Biren GPU/NPU (BR100)", "mobile": False, "platforms": ["linux"],
     "runtimes": ["supa"],
     "keywords": [r"biren", r"br100", r"br104", r"suopa"],
     "note": "壁仞科技通用 GPU/NPU；SUPA 软件栈"},
    {"id": "enflame", "label": "Enflame TopsRider", "mobile": False, "platforms": ["linux"],
     "runtimes": ["tops"],
     "keywords": [r"enflame", r"topsrider", r"dtu", r"燧原"],
     "note": "燧原科技云燧 DTU；TopsRider 软件栈"},
    {"id": "hailo", "label": "Hailo-8 / Hailo-10 NPU", "mobile": False, "platforms": ["linux", "windows"],
     "runtimes": ["hailo"],
     "keywords": [r"hailo"],
     "note": "Hailo-8/8L/10H；HailoRT（hailortcli / hailo_platform）"},
    {"id": "arm", "label": "Arm Ethos-U / Arm NN NPU", "mobile": True, "platforms": ["linux", "android"],
     "runtimes": ["ethosu", "armnn", "nnapi"],
     "keywords": [r"ethos", r"arm,?ethos", r"armnn", r"corstone", r"alif"],
     "note": "Ethos-U55/U65/U85 微控制器 NPU（Vela 编译）；Arm NN"},
    {"id": "imagination", "label": "Imagination PowerVR NNA", "mobile": True, "platforms": ["android", "linux"],
     "runtimes": ["img", "nnapi"],
     "keywords": [r"imagination", r"powervr", r"rogue", r"img\d"],
     "note": "PowerVR 神经加速器（NNA/DPU）；Android 经 NNAPI"},
    {"id": "verisilicon", "label": "VeriSilicon VIP / Vivante NPU", "mobile": True, "platforms": ["android", "linux"],
     "runtimes": ["vip", "nnapi"],
     "keywords": [r"verisilicon", r"vivante", r"vip\d", r"tim-vx", r"npu"],
     "note": "芯原 VIP9000/VIP8000 NPU；Android 经 NNAPI"},
    {"id": "nxp", "label": "NXP eIQ Neutron NPU", "mobile": False, "platforms": ["linux", "android"],
     "runtimes": ["eiq"],
     "keywords": [r"nxp", r"imx9", r"i\.mx", r"neutron", r"eiq"],
     "note": "i.MX 93/95 与 MCX 系列 eIQ Neutron NPU"},
    {"id": "stmicro", "label": "ST Edge AI / STM32 NPU", "mobile": False, "platforms": ["linux"],
     "runtimes": ["stm32ai"],
     "keywords": [r"stmicro", r"stm32", r"st edge", r"n6", r"mp2"],
     "note": "STM32N6 Neural-ART NPU；ST Edge AI Suite"},
    {"id": "nvidia", "label": "NVIDIA DLA / PVA (Jetson)", "mobile": False, "platforms": ["linux"],
     "runtimes": ["tensorrt"],
     "keywords": [r"nvidia", r"jetson", r"tegra", r"dla", r"orin", r"xavier"],
     "note": "Jetson Orin/Xavier 的 DLA 深度学习加速器与 PVA；TensorRT / Orin DLA"},
    {"id": "generic", "label": "通用 NPU / Android NNAPI", "mobile": True, "platforms": ["android", "linux", "windows", "macos", "ios"],
     "runtimes": ["nnapi", "directml", "coreml", "onnxruntime"],
     "keywords": [r"\bnpu\b", r"neural", r"neuralEngine", r"accelerator"],
     "note": "通用加速器：Android NNAPI 统一调度所有手机 NPU/GPU/CPU；Windows DirectML / Linux accel 子系统"},
]
VENDOR_BY_ID = {v["id"]: v for v in VENDORS}

# PCI vendor id → 厂商
PCI_VENDOR_MAP = {
    "0x8086": "intel", "0x1022": "amd", "0x17cb": "qualcomm", "0x106b": "apple", "0x19e5": "huawei",
    "0x1d17": "mediatek", "0x144d": "samsung", "0x1ae0": "google", "0x1bbf": "unisoc",
    "0x1d87": "rockchip", "0x1e24": "horizon", "0x1f4c": "cambricon", "0x1ed5": "biren",
    "0x1f3f": "enflame", "0x1e60": "hailo", "0x13b5": "arm", "0x1010": "imagination",
    "0x1a08": "verisilicon", "0x1137": "nxp", "0x10de": "nvidia",
}

# 运行时清单：modules / bins / env / libs / win_dll / special
RUNTIMES: dict[str, dict] = {
    "openvino": {"label": "Intel OpenVINO（NPU 插件）", "modules": ["openvino"], "bins": ["benchmark_app"],
                 "env": ["OPENVINO_DIR", "INTEL_OPENVINO_DIR", "OPENVINO_LIB_PATH"],
                 "libs": ["libopenvino.so", "libopenvino.dylib", "openvino.dll", "openvino_intel_npu_plugin.dll"],
                 "ep": "OpenVINOExecutionProvider"},
    "ryzenai": {"label": "AMD Ryzen AI / VitisAI", "modules": ["vitisai", "ryzenai"],
                "bins": ["vaip-cli", "ryzen-ai"],
                "env": ["RYZEN_AI_INSTALLATION_PATH", "RYZENAI_HOME", "VITISAI_HOME"],
                "libs": ["libvaip.so", "vaip.dll", "vitisai_ep.dll", "libryzenai.so"],
                "ep": "VitisAIExecutionProvider"},
    "qnn": {"label": "Qualcomm QNN / SNPE (HTP)", "modules": ["qnn", "qai_appbuilder"],
            "bins": ["qnn-net-run", "snpe-net-run", "qairt-run"],
            "env": ["QNN_SDK_ROOT", "SNPE_ROOT", "QNN_HOME", "AMIKA_QNN_BACKEND_PATH"],
            "libs": ["libQnnHtp.so", "libQnnSystem.so", "QnnHtp.dll", "QnnSystem.dll", "qnnhtp.dll"],
            "ep": "QNNExecutionProvider"},
    "cann": {"label": "Huawei Ascend CANN / AscendCL", "modules": ["acl", "torch_npu"],
             "bins": ["atc", "npu-smi"],
             "env": ["ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "CANN_HOME"],
             "libs": ["libascendcl.so", "libascendcl.dylib", "ascendcl.dll", "libacl.so"],
             "ep": "CANNExecutionProvider"},
    "coreml": {"label": "Apple Core ML（Neural Engine）", "modules": ["coremltools"],
               "bins": ["coremlcompiler"], "macos_framework": "CoreML", "special": "coreml", "ep": "CoreMLExecutionProvider"},
    "nnapi": {"label": "Android NNAPI（统一调度手机 NPU）", "android_lib": "libneuralnetworks.so",
              "libs": ["libneuralnetworks.so"], "special": "nnapi"},
    "litert": {"label": "Google LiteRT / TensorFlow Lite（NNAPI/XNNPACK/Edge TPU）",
               "modules": ["tflite_runtime", "litert", "tensorflow", "pycoral"], "bins": ["tflite_benchmark"],
               "libs": ["libtensorflowlite_c.so"]},
    "neuropilot": {"label": "MediaTek NeuroPilot APU", "modules": ["neuropilot", "mtk_nrop"],
                   "bins": ["neuropilot_cli", "nrop_cli"], "env": ["NEUROPILOT_SDK", "MTK_NEUROPILOT"],
                   "libs": ["libneuropilot.so", "libapu.so"]},
    "enn": {"label": "Samsung Exynos NN (ENN)", "modules": ["enn"], "env": ["ENN_INSTALL_PATH"],
            "libs": ["libenn.so", "libenn_soc.so"]},
    "rknn": {"label": "Rockchip RKNN (RKNPU)", "modules": ["rknnlite", "rknn"],
             "bins": ["rknn_benchmark", "rknn_server"], "env": ["RKNN_HOME"],
             "libs": ["librknnrt.so", "librknn_api.so", "rknnrt.dll"], "devs": ["/dev/rknpu", "/dev/rknpu0"]},
    "bpu": {"label": "Horizon Sunrise BPU (hobot-dnn)", "bins": ["hb_dnn_cli"], "env": ["HOBOT_DNN_PATH"],
            "libs": ["libdnn.so", "libhb_dnn.so"]},
    "cnrt": {"label": "Cambricon Neuware / CNRT", "modules": ["torch_mlu"], "bins": ["cncc", "cnmon"],
             "env": ["NEUWARE_HOME"], "libs": ["libcnrt.so", "libcnrt.dylib"]},
    "supa": {"label": "Biren SUPA", "bins": ["supa"], "env": ["BIREN_SUPA_HOME"], "libs": ["libsupa.so"]},
    "tops": {"label": "Enflame TopsRider", "bins": ["efsmi"], "env": ["TOPS_HOME"],
             "libs": ["libtopsrt.so"]},
    "hailo": {"label": "HailoRT", "modules": ["hailo_platform"], "bins": ["hailortcli"],
              "libs": ["libhailort.so", "libhailort.dll"]},
    "ethosu": {"label": "Arm Ethos-U (Vela)", "modules": ["ethosu.vela"], "bins": ["vela"],
               "libs": ["libethosu.so"]},
    "armnn": {"label": "Arm NN", "modules": ["armnn"], "bins": ["armnnBenchmark"],
              "libs": ["libarmnn.so", "libarmnnDelegate.so"]},
    "img": {"label": "Imagination PowerVR NNA (IMG)", "libs": ["libimg.so", "libpvrsrvkm.so"]},
    "vip": {"label": "VeriSilicon VIP", "libs": ["libvip.so", "libtim-vx.so"]},
    "eiq": {"label": "NXP eIQ Neutron", "bins": ["neutron-converter"], "modules": ["eiq"],
            "libs": ["libneutron.so"]},
    "stm32ai": {"label": "ST Edge AI / STM32 NPU", "bins": ["stedgeai"], "modules": ["stedgeai"]},
    "tensorrt": {"label": "NVIDIA TensorRT / DLA", "modules": ["tensorrt"], "bins": ["trtexec"],
                 "libs": ["libnvinfer.so", "nvinfer_10.dll", "nvinfer_8.dll"]},
    "directml": {"label": "Windows DirectML", "modules": ["torch_directml"], "win_dll": "DirectML.dll"},
    "onnxruntime": {"label": "ONNX Runtime（由厂商 EP 插件提供 NPU）", "modules": ["onnxruntime"],
                    "bins": ["onnxruntime_perf_test"]},
    "purepy": {"label": "Amika 自研纯 Python INT8 微内核（所有平台/架构含手机 Termux 兜底）", "always": True},
}
VENDOR_RUNTIME_EP = {r: info.get("ep") for r, info in RUNTIMES.items() if info.get("ep")}


def _safe_find_spec(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _runtime_search_dirs() -> list[Path]:
    dirs: list[Path] = []
    try:
        import amika_ng
        root = Path(amika_ng.__file__).resolve().parents[1]
        dirs += [root / "runtime" / "npu", root / "runtime" / "pydeps"]
    except Exception:
        pass
    if sys.platform.startswith("linux") or "android" in sys.platform:
        dirs += [Path("/usr/local/lib"), Path("/usr/lib"), Path("/usr/lib64"),
                 Path("/system/lib64"), Path("/vendor/lib64"), Path("/system/lib"), Path("/vendor/lib"),
                 Path("/data/data/com.termux/files/usr/lib")]
    elif sys.platform == "darwin":
        dirs += [Path("/usr/local/lib"), Path("/opt/homebrew/lib"), Path("/System/Library/Frameworks")]
    if os.name == "nt":
        dirs += [Path(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    return dirs


def _is_ios_runtime() -> bool:
    """当前进程是否运行在 iOS/iPadOS 上（用于区分系统自带框架与实际可调用的原生运行时）。"""
    try:
        from . import platforms as pl
        return pl.detect_platform().get("os") == "ios"
    except Exception:
        return str(sys.platform).startswith("ios")


def runtime_status(runtime: str) -> dict:
    """检测某个 NPU 运行时是否在本机可用（不抛异常）。"""
    rt = str(runtime or "").strip().lower()
    info = RUNTIMES.get(rt)
    if not info:
        return {"runtime": rt, "available": False, "kind": "unknown", "detail": "未知运行时"}
    if info.get("always"):
        return {"runtime": rt, "available": True, "kind": "builtin", "detail": "内置纯 Python 实现，始终可用"}
    details: list[str] = []
    for mod in info.get("modules", []):
        if _safe_find_spec(mod):
            details.append(f"python:{mod}")
    for b in info.get("bins", []) or []:
        exe = shutil.which(b)
        if exe:
            details.append(f"cli:{exe}")
    for name in info.get("env", []) or []:
        val = os.environ.get(name)
        if val and Path(val).exists():
            details.append(f"env:{name}={val}")
    # 运行时私有目录（runtime/npu/<rt>）
    for base in _runtime_search_dirs():
        try:
            if base.name in ("npu", "pydeps") and (base / rt).exists():
                details.append(f"dir:{base / rt}")
        except Exception:
            continue
    libs = list(info.get("libs", []) or [])
    if info.get("win_dll"):
        libs.append(info["win_dll"])
    if libs:
        for base in _runtime_search_dirs():
            try:
                if not base.is_dir():
                    continue
                for lib in libs:
                    if (base / lib).exists():
                        details.append(f"lib:{base / lib}")
                        break
            except Exception:
                continue
    if rt == "coreml":
        fw = Path("/System/Library/Frameworks/CoreML.framework")
        # iOS 上 CoreML.framework 是系统自带，但只有原生 Xcode/App 宿主能调用；
        # a-Shell / PWA 内的 Python 不能直接调用 Core ML，需显式 AMIKA_IOS_NATIVE=1 才视为原生可用，否则如实走 purepy。
        if fw.exists():
            ios_native = str(os.environ.get("AMIKA_IOS_NATIVE") or "").strip().lower() in ("1", "true", "yes", "on")
            if "_is_ios_runtime()" and not ios_native:
                pass  # 系统框架存在但不计入可用，避免误报原生加速
            else:
                details.append("framework:CoreML")
    if rt == "nnapi":
        for base in (Path("/system/lib64"), Path("/vendor/lib64"), Path("/system/lib"), Path("/vendor/lib")):
            try:
                if (base / "libneuralnetworks.so").exists():
                    details.append(f"lib:{base / 'libneuralnetworks.so'}")
                    break
            except Exception:
                continue
    if rt == "directml" and os.name == "nt":
        for base in (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32",):
            try:
                if (base / "DirectML.dll").exists():
                    details.append(f"lib:{base / 'DirectML.dll'}")
            except Exception:
                pass
    for dev in info.get("devs", []) or []:
        if Path(dev).exists():
            details.append(f"dev:{dev}")
    available = bool(details)
    return {"runtime": rt, "available": available, "kind": "native" if available else "missing",
            "detail": "; ".join(dict.fromkeys(details))[:300] if details else "未检测到厂商运行时/库/CLI"}


def list_runtimes() -> list[dict]:
    out = []
    for rt, info in RUNTIMES.items():
        st = runtime_status(rt)
        out.append({**st, "label": info.get("label", rt), "ep": info.get("ep")})
    return out


# ---------------------------------------------------------------------------- 文本/属性 → 厂商
def match_vendor_text(text: str) -> Optional[str]:
    """按关键词把设备名 / SoC 型号 / 设备树字符串匹配到厂商 id。"""
    raw = str(text or "").strip().lower()
    if not raw:
        return None
    for v in VENDORS:
        for pat in v.get("keywords", []):
            try:
                if __import__("re").search(pat, raw):
                    return v["id"]
            except Exception:
                continue
    return None


def _vendor_entry(vendor: str, name: str, source: str, platform: str, *, runtime_hint: Optional[str] = None,
                  extra: Optional[dict] = None, runtime_cache: Optional[dict] = None) -> dict:
    v = VENDOR_BY_ID.get(vendor) or VENDOR_BY_ID["generic"]
    runtimes = list(v["runtimes"])
    # 按目标平台过滤运行时（避免 Android 上误选 directml / 非 Android 误选 nnapi / 非 macOS 误选 coreml）
    if platform != "android":
        runtimes = [r for r in runtimes if r != "nnapi"]
    if platform != "macos" and platform != "ios":
        runtimes = [r for r in runtimes if r != "coreml"]
    if platform != "windows":
        runtimes = [r for r in runtimes if r != "directml"]
    if "purepy" not in runtimes:
        runtimes.append("purepy")
    if runtime_hint and runtime_hint in RUNTIMES and runtime_hint not in runtimes:
        runtimes.insert(0, runtime_hint)
    cache = runtime_cache if runtime_cache is not None else {}
    def _st(rt: str) -> bool:
        if rt not in cache:
            cache[rt] = runtime_status(rt)["available"]
        return bool(cache[rt])
    chosen = next((r for r in runtimes if _st(r)), None)
    native_ready = bool(chosen and chosen != "purepy")
    if not native_ready:
        chosen = "purepy"
    item = {
        "vendor": v["id"], "vendor_label": v["label"], "name": name, "source": source,
        "platform": platform, "mobile": bool(v.get("mobile")),
        "runtime": runtimes[0] if runtimes else "purepy",
        "runtimes": runtimes,
        "native_ready": native_ready,
        "effective_runtime": chosen,
        "runtime_ready": {r: _st(r) for r in runtimes},
        "note": v.get("note", ""),
    }
    if extra:
        item.update(extra)
    return item


# ---------------------------------------------------------------------------- 各平台探测
def _props_from_getprop(keys: list[str]) -> dict:
    props: dict[str, str] = {}
    getprop = shutil.which("getprop") or ("/system/bin/getprop" if Path("/system/bin/getprop").exists() else None)
    if not getprop:
        return props
    for k in keys:
        try:
            import subprocess
            res = subprocess.run([getprop, k], capture_output=True, text=True, timeout=3)
            val = (res.stdout or "").strip()
            if val:
                props[k] = val
        except Exception:
            continue
    return props


ANDROID_PROP_KEYS = ["ro.soc.manufacturer", "ro.soc.model", "ro.board.platform", "ro.hardware", "ro.product.manufacturer",
                     "ro.product.brand", "ro.product.model", "ro.chipname", "ro.boot.hardware", "ro.product.board"]


def _android_vendor_from_props(props: dict) -> tuple[Optional[str], str, str]:
    """返回 (vendor_id, soc_name, manufacturer_text)。"""
    manuf = " ".join(str(props.get(k, "")) for k in ("ro.soc.manufacturer", "ro.product.manufacturer", "ro.product.brand")).strip()
    soc = " ".join(str(props.get(k, "")) for k in ("ro.soc.model", "ro.board.platform", "ro.chipname", "ro.hardware",
                                                   "ro.boot.hardware", "ro.product.board")).strip()
    vendor = match_vendor_text(manuf + " " + soc)
    # 型号粗匹配（有些设备 ro.soc.manufacturer 为空）
    if not vendor:
        low = (manuf + " " + soc).lower()
        if any(k in low for k in ("qcom", "sm8", "sm7", "sdm", "msm", "kalama", "taro", "pineapple")):
            vendor = "qualcomm"
        elif any(k in low for k in ("mt", "dimensity", "helio")) and "mt" in low:
            vendor = "mediatek"
        elif "exynos" in low or "universal" in low:
            vendor = "samsung"
        elif "tensor" in low or "gs101" in low or "zuma" in low:
            vendor = "google"
        elif "kirin" in low or "hi" in low or "hisi" in low:
            vendor = "huawei"
        elif "rk3" in low or "rockchip" in low:
            vendor = "rockchip"
        elif "unisoc" in low or "spreadtrum" in low:
            vendor = "unisoc"
    return vendor, soc, manuf


def _detect_android(props: Optional[dict], platform_info: dict, cache: dict) -> list[dict]:
    props = dict(props) if props is not None else _props_from_getprop(ANDROID_PROP_KEYS)
    out: list[dict] = []
    vendor, soc, manuf = _android_vendor_from_props(props)
    if vendor:
        v = VENDOR_BY_ID[vendor]
        name = f"{v['label']}（{soc or manuf or 'Android SoC'}）"
        runtime_hint = "qnn" if vendor == "qualcomm" else ("cann" if vendor == "huawei" else None)
        out.append(_vendor_entry(vendor, name, "android-props", "android", runtime_hint=runtime_hint,
                                 extra={"soc": soc, "props": {k: props[k] for k in props if k in ANDROID_PROP_KEYS}},
                                 runtime_cache=cache))
    # 设备节点补充（有 fastrpc/kgsl → 高通；/dev/mtk_* → 联发科）
    devs = [p for p in (Path("/dev/fastrpc-smd"), Path("/dev/adsprpc-smd"), Path("/dev/kgsl-3d0"),
                        Path("/dev/mtk_mdp"), Path("/dev/davinci0"), Path("/dev/rknpu"))
            if p.exists()]
    if devs and not vendor:
        text = " ".join(str(d) for d in devs)
        v2 = "qualcomm" if ("fastrpc" in text or "kgsl" in text) else ("mediatek" if "mtk" in text else
             ("huawei" if "davinci" in text else ("rockchip" if "rknpu" in text else None)))
        if v2:
            v = VENDOR_BY_ID[v2]
            out.append(_vendor_entry(v2, f"{v['label']}（设备节点）", "android-dev", "android", runtime_cache=cache))
    # 所有 Android 设备都提供 NNAPI 通用入口（把任意手机 NPU/GPU/CPU 统一暴露给应用）
    out.append(_vendor_entry("generic", "Android NNAPI 通用 NPU 调度", "nnapi", "android", runtime_hint="nnapi",
                             runtime_cache=cache))
    return out


def _read_text(path: str, limit: int = 4000) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore")[:limit]
    except Exception:
        return ""


def _detect_macos(platform_info: dict, cpu_brand: Optional[str], cache: dict, platform: str = "macos") -> list[dict]:
    out: list[dict] = []
    brand = str(cpu_brand or "").strip()
    if not brand:
        try:
            import subprocess
            if platform == "ios":
                try:
                    res = subprocess.run(["sysctl", "-n", "hw.machine"], capture_output=True, text=True, timeout=3)
                    brand = (res.stdout or "").strip()
                except Exception:
                    brand = ""
            else:
                res = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=3)
                brand = (res.stdout or "").strip()
        except Exception:
            brand = ""
    is_arm = platform_info.get("arch") == "arm64" or "apple m" in brand.lower()
    if platform == "ios":
        # 所有现代 iPhone/iPad 均为 Apple Silicon（A 系列 / M 系列），带 16 核 Neural Engine
        label = f"Apple Neural Engine（{(brand or 'iPhone/iPad A 系列').replace('iPhone', 'iPhone ')}）"
        out.append(_vendor_entry("apple", label, "soc", "ios", runtime_hint="coreml", runtime_cache=cache,
                                 extra={"soc": brand or "Apple A-Series"}))
        return out
    if is_arm or "apple" in brand.lower():
        out.append(_vendor_entry("apple", f"Apple Neural Engine（{brand or 'Apple Silicon'}）", "soc", "macos",
                                 runtime_cache=cache))
    return out


def _detect_windows(platform_info: dict, pnp_names: Optional[list[str]], cache: dict) -> list[dict]:
    out: list[dict] = []
    names: list[tuple[str, str]] = []
    if pnp_names is not None:
        names += [(n, "pnp") for n in pnp_names]
    else:
        try:
            from . import hardware as hw
            for n in (hw.detect_hardware().npus or []):
                names.append((getattr(n, "name", str(n)), getattr(n, "source", "pnp") or "pnp"))
        except Exception:
            pass
    # Windows on ARM：Snapdragon X 系列自带 Hexagon NPU
    if platform_info.get("arch") == "arm64" and not any("snapdragon" in n.lower() or "qualcomm" in n.lower() for n, _ in names):
        try:
            import subprocess
            res = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_Processor).Name"], capture_output=True, text=True, timeout=5)
            cpu = (res.stdout or "").strip()
        except Exception:
            cpu = ""
        if "snapdragon" in cpu.lower() or "qualcomm" in cpu.lower():
            names.append((cpu, "cpu"))
    for name, src in names:
        vendor = match_vendor_text(name)
        if vendor:
            v = VENDOR_BY_ID[vendor]
            out.append(_vendor_entry(vendor, name if vendor != "generic" else f"NPU：{name}", src or "pnp", "windows",
                                     runtime_cache=cache))
        else:
            out.append(_vendor_entry("generic", name, src or "pnp", "windows", runtime_cache=cache))
    return out


def _detect_linux(platform_info: dict, dt: Optional[str], pci: Optional[list[dict]], accel: Optional[list[str]],
                  dev_nodes: Optional[list[str]], cache: dict) -> list[dict]:
    out: list[dict] = []
    # 1) device-tree（ARM 开发板 / 手机 Linux 内核）
    dt_text = dt
    if dt_text is None:
        dt_text = _read_text("/proc/device-tree/compatible")
    dt_text = str(dt_text or "")
    if dt_text.strip():
        for chunk in dt_text.replace("\x00", "\n").splitlines():
            chunk = chunk.strip()
            if not chunk:
                continue
            for key, vid in (("rockchip,rk3", "rockchip"), ("rockchip,rk35", "rockchip"), ("rockchip,rv11", "rockchip"),
                             ("mediatek,mt", "mediatek"), ("qcom,", "qualcomm"), ("rknpu", "rockchip"),
                             ("arm,ethos", "arm"), ("nvidia,tegra", "nvidia"), ("hisilicon", "huawei"),
                             ("hisi,", "huawei"), ("nxp,imx", "nxp"), ("stmicro", "stmicro"), ("hailo", "hailo")):
                if key in chunk.lower():
                    v = VENDOR_BY_ID[vid]
                    out.append(_vendor_entry(vid, f"{v['label']}（device-tree: {chunk[:48]}）", "device-tree", "linux",
                                             runtime_cache=cache))
                    break
    # 2) /sys/class/accel
    accel_entries = accel
    if accel_entries is None:
        accel_entries = []
        base = Path("/sys/class/accel")
        if base.is_dir():
            try:
                for d in sorted(base.iterdir()):
                    accel_entries.append(d.name)
            except Exception:
                pass
    for name in accel_entries:
        out.append(_vendor_entry("generic", f"Linux accel 加速器 {name}", "sysfs-accel", "linux", runtime_cache=cache))
    # 3) PCI 加速器设备
    pci_list = pci
    if pci_list is None:
        pci_list = []
        base = Path("/sys/bus/pci/devices")
        if base.is_dir():
            try:
                for d in sorted(base.iterdir()):
                    vendor_id = _read_text(str(d / "vendor")).strip().lower()
                    device_id = _read_text(str(d / "device")).strip().lower()
                    cls = _read_text(str(d / "class")).strip().lower()
                    pci_list.append({"vendor": vendor_id, "device": device_id, "class": cls, "slot": d.name})
            except Exception:
                pass
    for dev in pci_list:
        vid_raw = str(dev.get("vendor", "")).lower()
        did_raw = str(dev.get("device", "")).lower()
        cls = str(dev.get("class", "")).lower()
        vendor = PCI_VENDOR_MAP.get(vid_raw)
        is_accel = cls.startswith("0x12") or cls.startswith("0x120")
        # NVIDIA 只在其 DLA/PVA 场景（Jetson/Tegra）才视为 NPU；普通独显不误报
        if vendor == "nvidia" and "tegra" not in (dt_text or "").lower():
            continue
        if not vendor or not is_accel:
            continue
        v = VENDOR_BY_ID[vendor]
        out.append(_vendor_entry(vendor, f"{v['label']}（PCI {vid_raw}:{did_raw} {dev.get('slot', '')}）".strip(),
                                 "pci", "linux", runtime_cache=cache))
    # 4) 设备节点
    devs = dev_nodes
    if devs is None:
        devs = []
        for pat in ("/dev/davinci0", "/dev/rknpu", "/dev/rknpu0", "/dev/hailo0", "/dev/accel/accel0", "/dev/npu0",
                    "/dev/fastrpc-smd", "/dev/adsprpc-smd"):
            if Path(pat).exists():
                devs.append(pat)
    for d in devs:
        low = str(d).lower()
        if "davinci" in low:
            out.append(_vendor_entry("huawei", f"Huawei Ascend NPU（{d}）", "dev", "linux", runtime_cache=cache))
        elif "rknpu" in low:
            out.append(_vendor_entry("rockchip", f"Rockchip RKNPU（{d}）", "dev", "linux", runtime_cache=cache))
        elif "hailo" in low:
            out.append(_vendor_entry("hailo", f"Hailo NPU（{d}）", "dev", "linux", runtime_cache=cache))
        elif "fastrpc" in low or "adsprpc" in low:
            out.append(_vendor_entry("qualcomm", f"Qualcomm Hexagon NPU（{d}）", "dev", "linux", runtime_cache=cache))
        else:
            out.append(_vendor_entry("generic", f"NPU 设备 {d}", "dev", "linux", runtime_cache=cache))
    return out


def _dedupe(items: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    out: list[dict] = []
    for it in items:
        key = (it.get("vendor"), it.get("name"), it.get("source"))
        if key in seen:
            continue
        seen.add(key)
        # 生成稳定 id
        slug = "".join(ch if ch.isalnum() else "-" for ch in f"{it.get('vendor')}-{it.get('name')}".lower())
        while "--" in slug:
            slug = slug.replace("--", "-")
        it["id"] = slug.strip("-")[:64]
        out.append(it)
    return out


def detect_npus(env: Optional[dict] = None, platform_info: Optional[dict] = None, *,
                android_props: Optional[dict] = None, pnp_names: Optional[list[str]] = None,
                dt_compatible: Optional[str] = None, pci_devices: Optional[list[dict]] = None,
                accel: Optional[list[str]] = None, dev_nodes: Optional[list[str]] = None,
                cpu_brand: Optional[str] = None) -> list[dict]:
    """探测本机（或注入的模拟平台）全部 NPU，返回统一结构列表（含手机 NPU 与通用 NNAPI 入口）。"""
    from . import platforms as pl
    env = os.environ if env is None else env
    p = platform_info or pl.detect_platform()
    os_key = p.get("os") or "linux"
    cache: dict = {}
    items: list[dict] = []
    # 环境变量强制指定（测试 / 特殊设备）
    forced = str(env.get("AMIKA_NG_NPU_NAME") or "").strip()
    if forced:
        v_id = env.get("AMIKA_NG_NPU_VENDOR") or match_vendor_text(forced) or "generic"
        items.append(_vendor_entry(str(v_id), forced, "env", os_key, runtime_cache=cache))
    if os_key == "android":
        items += _detect_android(android_props, p, cache)
    elif os_key == "ios":
        items += _detect_macos(p, cpu_brand, cache, platform="ios")
    elif os_key == "macos":
        items += _detect_macos(p, cpu_brand, cache)
    elif os_key == "windows":
        items += _detect_windows(p, pnp_names, cache)
    elif os_key == "linux":
        items += _detect_linux(p, dt_compatible, pci_devices, accel, dev_nodes, cache)
        # ARM64 Linux 服务器/开发板：CPU 品牌里若出现 Apple/Ryzen AI/Intel Core Ultra 不做猜测，仅处理明确设备树/PCI/节点
    items = _dedupe(items)
    # 按 native_ready 降序、厂商专用优先于 generic
    items.sort(key=lambda x: (0 if x.get("native_ready") else 1, 1 if x.get("vendor") == "generic" else 0))
    return items


def best_npu(npus: Optional[list[dict]] = None) -> Optional[dict]:
    npus = detect_npus() if npus is None else npus
    if not npus:
        return None
    return sorted(npus, key=lambda x: (0 if x.get("native_ready") else 1, 1 if x.get("vendor") == "generic" else 0))[0]


# ---------------------------------------------------------------------------- 运行时矩阵
def runtime_matrix() -> list[dict]:
    rows = []
    for v in VENDORS:
        rows.append({"vendor": v["id"], "label": v["label"], "mobile": v["mobile"], "platforms": v["platforms"],
                     "runtimes": v["runtimes"], "note": v["note"]})
    return rows


# ---------------------------------------------------------------------------- 自研 NPU-IR / INT8 微内核
class NpuError(ValueError):
    pass


def _clamp_int8(v: int) -> int:
    return -128 if v < -128 else (127 if v > 127 else int(v))


def quantize_symmetric(values: list[float]) -> tuple[list[int], float]:
    """对称 INT8 量化（per-tensor）：返回 (int8 列表, scale)，反量化 x ≈ q * scale。"""
    vals = [float(v) for v in values]
    if not vals:
        return [], 1.0
    amax = max(abs(v) for v in vals)
    scale = (amax / 127.0) if amax > 0 else 1.0
    if scale == 0:
        scale = 1.0
    q = [_clamp_int8(int(round(v / scale))) for v in vals]
    return q, scale


def quantize_matrix(rows: list[list[float]]) -> tuple[list[list[int]], float]:
    flat = [v for r in rows for v in r]
    q, scale = quantize_symmetric(flat)
    w = len(rows[0]) if rows else 0
    return [q[i * w:(i + 1) * w] for i in range(len(rows))], scale


def matmul_int8(a_q: list[list[int]], b_q: list[list[int]]) -> list[list[int]]:
    """INT8×INT8→INT32 矩阵乘累加（纯 Python，行主序）。"""
    if not a_q or not b_q:
        return []
    m, k = len(a_q), len(a_q[0])
    if len(b_q) != k:
        raise NpuError(f"矩阵维度不匹配：A 是 {m}x{k}，B 是 {len(b_q)}x{len(b_q[0]) if b_q[0] else 0}")
    n = len(b_q[0])
    out: list[list[int]] = []
    for i in range(m):
        ai = a_q[i]
        row = []
        for j in range(n):
            acc = 0
            for t in range(k):
                acc += ai[t] * b_q[t][j]
            row.append(acc)
        out.append(row)
    return out


def linear_int8(x: list[list[float]], weight: list[list[float]], bias: Optional[list[float]] = None,
                relu: bool = False) -> dict:
    """自研 NPU 风格 INT8 线性层：x[M,K] · weight[K,N] + bias[N]。

    全程整数累加 + 定点重量化（scale = sx*sy/sout），输出为反量化后的 float 列表，并附带量化参数。
    """
    if not x or not weight:
        raise NpuError("linear_int8 需要非空 x 与 weight")
    k = len(x[0])
    if len(weight) != k:
        raise NpuError(f"weight 形状不匹配：x 最后一维 {k}，weight 第一维 {len(weight)}")
    n = len(weight[0])
    if any(len(r) != n for r in weight) or any(len(r) != k for r in x):
        raise NpuError("x / weight 各行列长度不一致")
    xq, sx = quantize_matrix(x)
    wq, sw = quantize_matrix(weight)
    acc = matmul_int8(xq, wq)
    # 输出逐行对称量化，重量化因子：acc * (sx*sw/so) → int8 → * so
    out_rows: list[list[float]] = []
    out_scale: list[float] = []
    for i, row in enumerate(acc):
        floats = [a * sx * sw for a in row]
        if bias:
            floats = [f + float(bias[j]) for j, f in enumerate(floats)]
        so = (max(abs(f) for f in floats) / 127.0) if floats and max(abs(f) for f in floats) > 0 else 1.0
        q = [_clamp_int8(int(round(f / so))) for f in floats]
        if relu:
            q = [max(0, v) for v in q]
        out_rows.append([v * so for v in q])
        out_scale.append(so)
    return {"output": out_rows, "x_scale": sx, "w_scale": sw, "out_scale": out_scale,
            "runtime": "purepy-int8", "shape": [len(x), n]}


def _softmax_row(row: list[float]) -> list[float]:
    if not row:
        return []
    m = max(row)
    exps = [pow(2.718281828459045, v - m) for v in row]
    s = sum(exps) or 1.0
    return [e / s for e in exps]


def run_ir(graph: list[dict], inputs: dict) -> dict:
    """运行 Amika NPU-IR 图：支持 linear / relu / add / softmax 四种算子。

    graph 示例：[{"op":"linear","x":"input","weight":"W","bias":"b","out":"h","relu":True},
                 {"op":"softmax","x":"h","out":"prob"}]
    inputs 里放张量（二维列表，或 add 用的一维/二维列表）。
    """
    env = {k: [list(r) for r in v] if (isinstance(v, list) and v and isinstance(v[0], list)) else (list(v) if isinstance(v, list) else v)
           for k, v in (inputs or {}).items()}
    shapes: dict[str, list[int]] = {}
    if not isinstance(graph, list):
        raise NpuError("graph 必须是算子列表")
    for idx, node in enumerate(graph):
        if not isinstance(node, dict):
            raise NpuError(f"graph[{idx}] 不是对象")
        op = str(node.get("op") or "").lower()
        out_name = node.get("out") or f"t{idx}"
        try:
            if op == "linear":
                x = env[node.get("x")]
                w = env[node.get("weight")]
                b = env[node.get("bias")] if node.get("bias") else None
                res = linear_int8(x, w, b, relu=bool(node.get("relu")))
                env[out_name] = res["output"]
                shapes[out_name] = res["shape"]
            elif op == "relu":
                x = env[node.get("x")]
                env[out_name] = [[max(0.0, float(v)) for v in row] for row in x] if x and isinstance(x[0], list) else [max(0.0, float(v)) for v in x]
            elif op == "add":
                a, b = env[node.get("a")], env[node.get("b")]
                if isinstance(a[0], list):
                    env[out_name] = [[float(x) + float(y) for x, y in zip(ra, rb)] for ra, rb in zip(a, b)]
                else:
                    env[out_name] = [float(x) + float(y) for x, y in zip(a, b)]
            elif op == "softmax":
                x = env[node.get("x")]
                env[out_name] = [_softmax_row([float(v) for v in row]) for row in x] if isinstance(x[0], list) else _softmax_row([float(v) for v in x])
            else:
                raise NpuError(f"不支持的算子：{op}")
        except KeyError as exc:
            raise NpuError(f"graph[{idx}] 引用了不存在的张量：{exc}") from exc
        if out_name not in shapes and isinstance(env.get(out_name), list):
            shapes[out_name] = [len(env[out_name])] + ([len(env[out_name][0])] if env[out_name] and isinstance(env[out_name][0], list) else [])
    last = graph[-1].get("out") if graph else None
    return {"outputs": env, "result": env.get(last) if last else None, "shapes": shapes, "runtime": "purepy-int8"}


def benchmark_purepy(size: int = 32, rounds: int = 3) -> dict:
    """自研 INT8 微内核基准：size×size 矩阵乘，返回 GFLOP/s 估算（1 MAC = 2 FLOPs）。"""
    size = max(2, min(int(size or 32), 192))
    rounds = max(1, min(int(rounds or 3), 50))
    a = [[((i * 7 + j * 3) % 17) - 8 for j in range(size)] for i in range(size)]
    b = [[((i * 5 + j * 11) % 13) - 6 for j in range(size)] for i in range(size)]
    t0 = time.perf_counter()
    acc = None
    for _ in range(rounds):
        acc = matmul_int8(a, b)
    dt = max(1e-9, time.perf_counter() - t0)
    ops = 2.0 * size * size * size * rounds
    return {"runtime": "purepy-int8", "size": size, "rounds": rounds, "seconds": round(dt, 6),
            "gops": round(ops / dt / 1e9, 4), "checksum": sum(acc[0]) if acc else 0}


# ---------------------------------------------------------------------------- 统一规划
def plan_npu_inference(config: Optional[dict] = None, npus: Optional[list[dict]] = None) -> dict:
    """为推理选择 NPU 执行路线：厂商原生运行时 → 通用运行时 → 自研 purepy；返回 provider_options（ORT EP）。"""
    npus = detect_npus() if npus is None else npus
    cfg = (config or {}).get("npu") if isinstance(config, dict) else None
    cfg = cfg if isinstance(cfg, dict) else {}
    prefer = str(cfg.get("runtime") or "auto").strip().lower()
    allow_pure = bool(cfg.get("allow_pure_python", True))
    best = best_npu(npus)
    cache: dict = {}
    def _ready(rt: str) -> bool:
        if rt == "purepy":
            return True
        if rt not in cache:
            cache[rt] = runtime_status(rt)["available"]
        return cache[rt]
    # 没有任何 NPU 硬件：不假称走 NPU；仅按需回退自研纯 Python 微内核（CPU 通用执行）
    if not best:
        if allow_pure:
            return {"device": None, "vendor": None, "mobile": False, "runtime": "purepy", "mode": "emulated",
                    "chain": ["purepy"], "native_ready": False, "onnxruntime_provider": None,
                    "provider_options": None, "npus": npus,
                    "note": "未探测到 NPU 硬件；使用 Amika 自研 purepy INT8 微内核（CPU 通用，所有平台/手机 Termux 均可运行）"}
        return {"device": None, "vendor": None, "mobile": False, "runtime": None, "mode": "none",
                "chain": [], "native_ready": False, "onnxruntime_provider": None, "provider_options": None,
                "npus": npus, "note": "未探测到 NPU 硬件，且已禁用 purepy 回退（npu.allow_pure_python=false）"}
    chain: list[str] = []
    for r in [best.get("effective_runtime")] + list(best.get("runtimes") or []):
        if r and r not in chain:
            chain.append(r)
    for r in ("nnapi", "coreml", "directml", "onnxruntime", "purepy"):
        if r not in chain:
            chain.append(r)
    if prefer not in ("auto", "") and prefer in RUNTIMES:
        chain = [prefer] + [r for r in chain if r != prefer]
    chosen = None
    for r in chain:
        if r == "purepy" and not allow_pure:
            continue
        if _ready(r):
            chosen = r
            break
    provider, provider_options = None, None
    for r in best.get("runtimes") or []:
        ep = VENDOR_RUNTIME_EP.get(r)
        if ep and _ready(r):
            provider, provider_options = ep, _ort_options(r, best)
            break
    native = bool(chosen and chosen != "purepy")
    mode = "native" if native else ("emulated" if chosen == "purepy" else "none")
    return {
        "device": best.get("name"), "vendor": best.get("vendor"), "mobile": bool(best.get("mobile")),
        "runtime": chosen, "mode": mode, "chain": chain,
        "native_ready": native,
        "onnxruntime_provider": provider, "provider_options": provider_options,
        "npus": npus,
        "note": ("原生 NPU 运行时可用，将走硬件加速（" + str(chosen) + "）" if native else
                 ("未找到厂商原生运行时，使用 Amika 自研 purepy INT8 微内核（所有 CPU/架构/手机均可运行）" if mode == "emulated"
                  else "未找到可用 NPU 运行时，请启用 allow_pure_python 或安装厂商运行时")),
    }


def _ort_options(runtime: str, npu: dict) -> dict:
    if runtime == "openvino":
        return {"device_type": "NPU"}
    if runtime == "qnn":
        env_override = os.environ.get("AMIKA_QNN_BACKEND_PATH") or os.environ.get("QNN_BACKEND_PATH")
        return {"backend_path": env_override or "QnnHtp.dll", "htp_graph_finalization_optimization_mode": "3"}
    if runtime == "ryzenai":
        return {"config_file": os.environ.get("AMIKA_VITISAI_CONFIG") or os.environ.get("VITISAI_CONFIG_FILE") or "vaip_config.json"}
    if runtime == "cann":
        return {"device": "npu:0"}
    if runtime == "coreml":
        return {"ModelFormat": "NeuralNetwork", "MLComputeUnits": "ALL"}
    return {}


# ---------------------------------------------------------------------------- 文本输出
def format_detected(items: Optional[list[dict]] = None) -> str:
    items = detect_npus() if items is None else items
    from . import platforms as pl
    p = pl.detect_platform()
    lines = [f"Amika 自研 NPU 支持层 · 本机探测（{pl.summary_tag(p) if hasattr(pl, 'summary_tag') else p['os'] + '-' + p['arch']}）"]
    if not items:
        lines.append("  未探测到 NPU 硬件。")
    for it in items:
        mode = "原生：" + str(it["effective_runtime"]) if it.get("native_ready") else "无厂商运行时 → 自研 purepy INT8 兜底"
        lines.append(f"  · [{it['vendor']}] {it['name']}")
        lines.append(f"      来源：{it['source']}  ·  手机NPU：{'是' if it.get('mobile') else '否'}  ·  状态：{mode}")
        lines.append(f"      可接运行时：{', '.join(it.get('runtimes') or [])}")
    plan = plan_npu_inference(None, items)
    lines.append(f"  规划：运行时 {plan.get('runtime')}（{plan.get('mode')}） · {plan['note']}")
    lines.append("  提示：amika-ng npu matrix 查看 21 家厂商/运行时矩阵；amika-ng npu bench 自研 INT8 微内核基准")
    return "\n".join(lines)


def format_matrix() -> str:
    lines = ["Amika 全厂商 NPU 支持矩阵（自研统一探测 + 运行时清单 + purepy 兜底）：",
             f"  {'厂商':<12} {'手机':<4} {'运行时（按优先级）':<46} 说明"]
    for r in runtime_matrix():
        lines.append(f"  {r['vendor']:<12} {'是' if r['mobile'] else '否':<4} {', '.join(r['runtimes']):<46} {r['label']}")
    lines.append("  注：任何平台/架构/手机（含 Termux）始终可用内置 purepy INT8 微内核；原生加速取决于厂商驱动/运行时是否安装。")
    return "\n".join(lines)


def format_runtimes() -> str:
    lines = ["NPU 运行时可用性（本机检测）：", f"  {'运行时':<12} {'可用':<4} 说明 / 证据"]
    for r in list_runtimes():
        lines.append(f"  {r['runtime']:<12} {'✔' if r['available'] else '—':<4} {r['label']}  ·  {r['detail']}")
    return "\n".join(lines)


def format_plan(plan: Optional[dict] = None) -> str:
    plan = plan_npu_inference() if plan is None else plan
    lines = ["NPU 推理规划：",
             f"  设备：{plan.get('device') or '未探测到 NPU 硬件'}（{plan.get('vendor') or '-'}）",
             f"  选用运行时：{plan.get('runtime')}  模式：{plan.get('mode')}  原生加速：{'是' if plan.get('native_ready') else '否'}",
             f"  回退链：{' → '.join(plan.get('chain') or [])}",
             f"  ONNX Runtime EP：{plan.get('onnxruntime_provider') or '无'} {plan.get('provider_options') or ''}",
             f"  说明：{plan.get('note')}"]
    return "\n".join(lines)


def format_bench(res: Optional[dict] = None) -> str:
    res = benchmark_purepy() if res is None else res
    return (f"Amika 自研 NPU-IR 纯 Python INT8 微内核基准：{res['size']}×{res['size']} × {res['rounds']} 轮  "
            f"耗时 {res['seconds']}s  ≈ {res['gops']} GFLOP/s（纯解释器，无 NumPy/无驱动；同一代码可在手机 Termux 运行）")


def summary() -> dict:
    items = detect_npus()
    plan = plan_npu_inference(None, items)
    return {"platform": __import__("amika_ng.platforms", fromlist=["detect_platform"]).detect_platform(),
            "npus": items, "plan": plan, "runtimes": list_runtimes(), "vendors": len(VENDORS)}