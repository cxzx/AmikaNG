"""硬件探测：CPU 线程、内存、GPU（区分 NVIDIA / AMD / Intel，独显 / 集显）。

Windows 11 为主，Linux 可测试，不依赖第三方库（有 psutil 则优先用）。
支持：
  * NVIDIA 独显：nvidia-smi
  * AMD 独显 / 集显：Windows 注册表 qwMemorySize（比 WMI AdapterRAM 准确）→ WMI 兜底
  * Intel 集显：Windows 注册表 / WMI
  * Linux AMD：/sys/class/drm 显存节点
  * 集显自动识别，用于视觉模块（眼睛）默认跑集显

环境变量覆盖（方便测试 / 手动指定）：
  AMIKA_NG_GPU_VRAM_MB      总显存（MiB）
  AMIKA_NG_GPU_FREE_MB      可用显存（MiB，默认等于总显存）
  AMIKA_NG_GPU_NAME         GPU 名称
  AMIKA_NG_GPU_VENDOR       nvidia / amd / intel / other
  AMIKA_NG_GPU_KIND         discrete / integrated
  AMIKA_NG_VISION_GPU_ONLY  设为 1 时只报告集显（调试用）
"""
from __future__ import annotations
from . import selfwin

import ctypes
import glob
import json
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass, asdict, field
from typing import List, Optional


@dataclass
class GpuInfo:
    name: str
    vram_total_mb: float
    vram_free_mb: float
    source: str = ""
    vendor: str = "other"     # nvidia | amd | intel | other
    kind: str = "unknown"     # discrete | integrated | unknown

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class NpuInfo:
    name: str
    vendor: str = "other"     # intel | amd | qualcomm | huawei | other
    source: str = ""
    runtime: str = ""         # openvino | ryzenai | qnn | cann | onnxruntime

    def to_dict(self) -> dict:
        return asdict(self)


def _npu_vendor_of(name: str) -> str:
    lname = (name or "").lower()
    if any(k in lname for k in ("intel", "ai boost", "vpu")):
        return "intel"
    if any(k in lname for k in ("amd", "ryzen ai", "xdna", "ipu")):
        return "amd"
    if any(k in lname for k in ("qualcomm", "hexagon", "snapdragon")):
        return "qualcomm"
    if any(k in lname for k in ("ascend", "huawei", "davinci")):
        return "huawei"
    return "other"


def _npu_runtime_for(vendor: str) -> str:
    return {
        "intel": "openvino",     # Intel NPU：OpenVINO（也可走 OpenVINO → DirectML）
        "amd": "ryzenai",        # AMD XDNA / Ryzen AI：Ryzen AI SDK / ONNX Runtime Vitis AI EP
        "qualcomm": "qnn",       # Snapdragon Hexagon NPU：QNN SDK
        "huawei": "cann",        # 昇腾：CANN
    }.get(vendor, "onnxruntime")


def _make_npu(name: str, source: str = "", vendor: str | None = None) -> NpuInfo:
    v = vendor or _npu_vendor_of(name)
    return NpuInfo(name=name, vendor=v, source=source, runtime=_npu_runtime_for(v))


def _classify_gpu(name: str, vendor: str, vram_mb: float) -> str:
    """粗分类独显 / 集显。名称 + 显存体积启发式，覆盖常见桌面显卡。"""
    lname = (name or "").lower()
    if vendor == "nvidia" or any(k in lname for k in ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla", "mx")):
        return "discrete" if vendor == "nvidia" or "geforce" in lname or "rtx" in lname or "gtx" in lname else "unknown"
    if vendor == "intel" or "intel" in lname:
        if any(k in lname for k in ("arc", "iris xe max")):
            return "discrete"
        return "integrated"
    if vendor == "amd" or any(k in lname for k in ("amd", "radeon", "ati ")):
        if any(k in lname for k in (" rx ", "rx ", "radeon pro", "firepro", "radeon vii", "r9 ", "r7 ")):
            return "discrete"
        if "graphics" in lname or "vega" in lname:
            # Radeon(TM) Graphics / Vega 8 这类是 APU 集显；独立 Vega 56/64 已在上面的规则里
            return "integrated"
        return "discrete" if vram_mb >= 1024 else "integrated"
    return "discrete" if vram_mb >= 1024 else "integrated"


def _vendor_of(name: str, source: str = "") -> str:
    lname = (name or "").lower()
    if source == "nvidia-smi" or any(k in lname for k in ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla")):
        return "nvidia"
    if "intel" in lname or "iris" in lname or "uhd" in lname or "hd graphics" in lname:
        return "intel"
    if any(k in lname for k in ("amd", "radeon", "ati ")):
        return "amd"
    return "other"


@dataclass
class HardwareProfile:
    cpu_threads: int
    ram_total_mb: float
    ram_available_mb: float
    gpus: List[GpuInfo] = field(default_factory=list)
    npus: List[NpuInfo] = field(default_factory=list)

    # ---------- NPU ----------
    def best_npu(self) -> Optional[NpuInfo]:
        """有 NPU 时返回（优先已带推理运行时的类型：intel / amd / qualcomm）。"""
        if not self.npus:
            return None
        order = {"intel": 0, "amd": 1, "qualcomm": 2, "huawei": 3, "other": 4}
        return sorted(self.npus, key=lambda n: order.get(n.vendor, 9))[0]

    def npu_backend_hint(self) -> str:
        npu = self.best_npu()
        return npu.runtime if npu else ""

    def to_dict(self) -> dict:
        vgpu = self.vision_gpu()
        npu = self.best_npu()
        return {
            "cpu_threads": self.cpu_threads,
            "ram_total_mb": round(self.ram_total_mb, 1),
            "ram_available_mb": round(self.ram_available_mb, 1),
            "gpus": [g.to_dict() for g in self.gpus],
            "npus": [n.to_dict() for n in self.npus],
            "vision_plan": {
                "device": vgpu.name if vgpu else "cpu",
                "kind": "integrated" if vgpu else "cpu",
                "backend": self.vision_backend_hint(),
                "note": ("视觉模块默认关闭；开启后自动跑集显，不占独显显存。"
                         if vgpu else "未检测到集显，视觉模块开启时走 CPU 兜底。"),
            },
            "npu_plan": {
                "available": npu is not None,
                "device": npu.name if npu else None,
                "vendor": npu.vendor if npu else None,
                "runtime": npu.runtime if npu else None,
                "note": (
                    f"检测到 NPU（{npu.vendor}），可用推理运行时：{npu.runtime}；"
                    "语言模型优先独显，无独显或模型较小时可用 NPU 加速（P1 接入）。"
                    if npu else "未检测到 NPU；语言模型按 独显 → CPU 顺序使用。"
                ),
            },
        }
    def discrete_gpus(self) -> List[GpuInfo]:
        return [g for g in self.gpus if g.kind == "discrete" and g.vram_total_mb > 0]

    def integrated_gpus(self) -> List[GpuInfo]:
        return [g for g in self.gpus if g.kind == "integrated"]

    def best_gpu(self) -> Optional[GpuInfo]:
        """语言模型用的显卡：只选独显（显存最大者）；集显永远留给视觉模块，不作语言模型兜底。"""
        discrete = self.discrete_gpus()
        if discrete:
            return max(discrete, key=lambda g: g.vram_total_mb)
        return None

    def vision_gpu(self) -> Optional[GpuInfo]:
        """视觉模块（眼睛）用的显卡：自动识别集显，绝不占用独显。"""
        integrated = self.integrated_gpus()
        if integrated:
            return max(integrated, key=lambda g: g.vram_total_mb)
        return None

    def vision_backend_hint(self) -> str:
        gpu = self.vision_gpu()
        if gpu is None:
            return "cpu"
        if gpu.vendor == "intel":
            return "openvino"
        return "directml"


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    # 用临时文件接 stdout（而非 PIPE）：Windows 上 PIPE 的读者线程在超时 kill 后
    # 仍可能因孙进程持有管道而永久阻塞（subprocess._communicate join 读者线程）。
    import tempfile
    try:
        with tempfile.TemporaryFile(mode="w+b") as tf:
            proc = subprocess.Popen(cmd, stdout=tf, stderr=subprocess.DEVNULL)
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            tf.seek(0)
            raw = tf.read()
        return raw.decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def _bytes_to_mb(value) -> float:
    try:
        return round(float(value) / (1024 * 1024), 1)
    except (TypeError, ValueError):
        return 0.0


def _detect_gpus_nvidia() -> List[GpuInfo]:
    gpus: List[GpuInfo] = []
    smi = shutil.which("nvidia-smi")
    if not smi:
        return gpus
    out = _run([smi, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"])
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            total = float(parts[1])
            free = float(parts[2])
        except ValueError:
            continue
        gpus.append(GpuInfo(parts[0], total, free, "nvidia-smi", "nvidia", "discrete"))
    return gpus


def _powershell() -> str:
    return shutil.which("powershell") or shutil.which("pwsh") or ""


def _detect_gpus_windows_registry() -> List[GpuInfo]:
    """通过显卡类注册表读取所有显示适配器及真实显存（qwMemorySize），N/A/I 卡都覆盖。"""
    ps = _powershell()
    if not ps:
        return []
    script = (
        "$base='HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Class\\{4d36e968-e325-11ce-bfc1-08002be10318}';"
        "$out=@();"
        "Get-ChildItem -Path $base -ErrorAction SilentlyContinue | ForEach-Object {"
        "  $p=Get-ItemProperty -Path $_.PSPath -ErrorAction SilentlyContinue;"
        "  if ($p.DriverDesc) {"
        "    $mem=0; try { $mem=[int64]$p.'HardwareInformation.qwMemorySize' } catch {};"
        "    $out += [pscustomobject]@{ Name=[string]$p.DriverDesc; VramBytes=$mem }"
        "  }"
        "};"
        "$out | ConvertTo-Json -Compress"
    )
    out = _run([ps, "-NoProfile", "-Command", script], timeout=10)
    return _parse_windows_gpu_json(out, source="registry")


def _detect_gpus_windows_wmi() -> List[GpuInfo]:
    ps = _powershell()
    if not ps:
        return []
    script = (
        "Get-CimInstance Win32_VideoController | "
        "Select-Object Name,AdapterRAM | ConvertTo-Json -Compress"
    )
    out = _run([ps, "-NoProfile", "-Command", script], timeout=10)
    rows = _parse_windows_gpu_json(out, source="wmi")
    # WMI 的 AdapterRAM 是 32 位，超过 4GB 会溢出；只在没有注册表数据时兜底使用
    for g in rows:
        if g.vram_total_mb <= 0:
            g.vram_total_mb = 0
    return rows


def _parse_windows_gpu_json(out: str, source: str) -> List[GpuInfo]:
    gpus: List[GpuInfo] = []
    if not out:
        return gpus
    try:
        data = json.loads(out)
    except ValueError:
        return gpus
    if isinstance(data, dict):
        data = [data]
    seen = set()
    for row in data:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or row.get("name") or "").strip()
        if not name or name in seen:
            continue
        if "basic display" in name.lower() or "基本显示" in name:
            continue
        raw = row.get("VramBytes") or row.get("AdapterRAM") or 0
        try:
            raw = int(raw)
        except (TypeError, ValueError):
            raw = 0
        if raw < 0:
            raw = 0
        total = _bytes_to_mb(raw)
        vendor = _vendor_of(name, source)
        kind = _classify_gpu(name, vendor, total)
        gpus.append(GpuInfo(name, total, total, source, vendor, kind))
        seen.add(name)
    return gpus


def _detect_npus() -> List[NpuInfo]:
    """探测 NPU：Intel AI Boost（Core Ultra）、AMD IPU/XDNA（Ryzen AI）、Qualcomm Hexagon、昇腾等。"""
    env_name = os.environ.get("AMIKA_NG_NPU_NAME")
    if env_name:
        return [_make_npu(env_name, "env", os.environ.get("AMIKA_NG_NPU_VENDOR"))]

    npus: List[NpuInfo] = []
    system = platform.system().lower()

    if system == "windows":
        ps = _powershell()
        if ps:
            script = (
                "Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
                "Where-Object { $_.FriendlyName -match 'NPU|AI Boost|Ryzen AI|IPU Device|Hexagon|Neural' } | "
                "Select-Object FriendlyName,Status | ConvertTo-Json -Compress"
            )
            out = _run([ps, "-NoProfile", "-Command", script], timeout=10)
            if out:
                try:
                    data = json.loads(out)
                except ValueError:
                    data = []
                if isinstance(data, dict):
                    data = [data]
                seen = set()
                for row in data if isinstance(data, list) else []:
                    if not isinstance(row, dict):
                        continue
                    name = str(row.get("FriendlyName") or row.get("Name") or "").strip()
                    status = str(row.get("Status") or "").strip().upper()
                    if not name or name in seen:
                        continue
                    if status and status not in ("OK", "UNKNOWN", "DEGRADED"):
                        continue
                    seen.add(name)
                    npus.append(_make_npu(name, "pnp"))

    elif system == "linux":
        for path in sorted(glob.glob("/sys/class/accel/accel*")):
            drv = ""
            try:
                drv = os.path.basename(os.path.realpath(os.path.join(path, "device", "driver")))
            except Exception:
                pass
            if "intel" in drv or "vpu" in drv:
                npus.append(_make_npu(f"Intel NPU ({drv})", "sysfs", "intel"))
            elif "amd" in drv or "xdna" in drv:
                npus.append(_make_npu("AMD NPU (amdxdna)", "sysfs", "amd"))
            elif drv and drv != "accel":
                npus.append(_make_npu(f"加速器 {os.path.basename(path)} ({drv})", "sysfs"))
        if os.path.exists("/dev/davinci0"):
            npus.append(_make_npu("Huawei Ascend NPU", "dev", "huawei"))

    # 去重
    unique: List[NpuInfo] = []
    for n in npus:
        if not any(n.name == u.name for u in unique):
            unique.append(n)
    return unique


def _detect_gpus_linux_sysfs() -> List[GpuInfo]:
    gpus: List[GpuInfo] = []
    for path in sorted(glob.glob("/sys/class/drm/card*/device/mem_info_vram_total")):
        try:
            with open(path, "r", encoding="ascii") as fh:
                total = _bytes_to_mb(fh.read().strip())
        except Exception:
            continue
        if total <= 0:
            continue
        used = 0.0
        used_path = path.replace("vram_total", "vram_used")
        try:
            if os.path.isfile(used_path):
                with open(used_path, "r", encoding="ascii") as fh:
                    used = _bytes_to_mb(fh.read().strip())
        except Exception:
            pass
        # Linux sysfs 拿不到营销名：按显存体积粗分（>=1GB 视为独显）
        kind = "discrete" if total >= 1024 else "integrated"
        gpus.append(GpuInfo("AMD GPU (amdgpu)", total, max(0.0, total - used), "sysfs", "amd", kind))
    return gpus


def _detect_gpus() -> List[GpuInfo]:
    # 0) 环境变量模拟 / 手动覆盖
    env_vram = os.environ.get("AMIKA_NG_GPU_VRAM_MB")
    if env_vram:
        try:
            total = float(env_vram)
            free = float(os.environ.get("AMIKA_NG_GPU_FREE_MB", total))
            name = os.environ.get("AMIKA_NG_GPU_NAME", "手动指定的 GPU")
            vendor = os.environ.get("AMIKA_NG_GPU_VENDOR", _vendor_of(name))
            kind = os.environ.get("AMIKA_NG_GPU_KIND") or _classify_gpu(name, vendor, total)
            return [GpuInfo(name, total, free, "env", vendor, kind)]
        except ValueError:
            pass

    gpus: List[GpuInfo] = []
    # 1) NVIDIA
    gpus.extend(_detect_gpus_nvidia())

    # 2) Windows：注册表（含 AMD / Intel）→ WMI 兜底
    if platform.system().lower() == "windows":
        win_gpus = _detect_gpus_windows_registry()
        if not win_gpus:
            win_gpus = _detect_gpus_windows_wmi()
        # 如果 nvidia-smi 已给出 N 卡，不要用注册表里的重复项覆盖它
        nvidia_names = {g.name.lower() for g in gpus}
        for g in win_gpus:
            if g.vendor == "nvidia" and any(n in g.name.lower() or g.name.lower() in n for n in nvidia_names):
                continue
            if any(g.name.lower() == x.name.lower() for x in gpus):
                continue
            gpus.append(g)

    # 3) Linux AMD sysfs
    if platform.system().lower() == "linux":
        for g in _detect_gpus_linux_sysfs():
            if not any(x.name == g.name for x in gpus):
                gpus.append(g)

    if os.environ.get("AMIKA_NG_VISION_GPU_ONLY") == "1":
        gpus = [g for g in gpus if g.kind == "integrated"]
    return gpus


def _ram_windows() -> tuple[float, float]:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if selfwin.d("kernel32").GlobalMemoryStatusEx(ctypes.byref(stat)):
        return _bytes_to_mb(stat.ullTotalPhys), _bytes_to_mb(stat.ullAvailPhys)
    return 0.0, 0.0


def _ram_linux() -> tuple[float, float]:
    total = available = 0.0
    try:
        with open("/proc/meminfo", "r", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) / 1024.0
                elif line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) / 1024.0
    except Exception:
        pass
    return round(total, 1), round(available, 1)


def detect_ram_mb() -> tuple[float, float]:
    try:
        import psutil  # type: ignore
        vm = psutil.virtual_memory()
        return _bytes_to_mb(vm.total), _bytes_to_mb(vm.available)
    except Exception:
        pass
    system = platform.system().lower()
    if system == "windows":
        return _ram_windows()
    if system == "linux":
        return _ram_linux()
    return 0.0, 0.0


def detect_hardware() -> HardwareProfile:
    cpu_threads = os.cpu_count() or 4
    ram_total, ram_available = detect_ram_mb()
    gpus = _detect_gpus()
    npus = _detect_npus()
    return HardwareProfile(
        cpu_threads=cpu_threads,
        ram_total_mb=ram_total,
        ram_available_mb=ram_available,
        gpus=gpus,
        npus=npus,
    )