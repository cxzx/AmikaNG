"""环境自举：统一检测并自动补齐 AmikaNG 运行所需的全部环境。

设计目标（0.4.0）：
  * 一份清单：Python 解释器、pip、tkinter、配置文件、Python 依赖包、
    whisper.cpp 可执行文件、语音识别模型、Piper（可选）全部由本模块列出；
  * 自动检测：`inspect_environment()` 返回每个组件的状态、说明与修复提示；
  * 自动安装：`ensure_environment()` 按缺失项逐项修复——pip 安装依赖、下载并解压官方原生
    whisper.cpp、下载 ASR / VAD 模型、
    把 Windows ML（onnxruntime-directml）安装进程序私有运行时目录 runtime/pydeps、复制配置；
  * 幂等：已存在的组件直接跳过；网络失败只记录错误，不影响其余组件的安装；
  * 单一入口：CLI `amika_ng setup`（只检查和自动修复）与 `amika_ng run`（自举后一体化启动
    网关 + 托盘 + 实时同传/字幕）都走这里。

运行时（onnxruntime-directml，MIT）、Windows ML 运行时（onnxruntime-directml，MIT）
收编在程序私有目录 runtime/pydeps，均由本模块自动下载安装。

所有需要联网的地址均为公开开源发布（whisper.cpp 与模型、PyPI），不访问任何私有服务。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

# ---------------------------------------------------------------------- 常量
MIN_PYTHON = (3, 10)
WHISPER_VERSION = "v1.9.2"
WHISPER_URL = (
    f"https://github.com/ggml-org/whisper.cpp/releases/download/{WHISPER_VERSION}/whisper-bin-x64.zip"
)
ASR_MODEL_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/"
DEFAULT_ASR_MODEL = "ggml-base-q5_1.bin"
HIGH_ASR_MODEL = "ggml-large-v3-turbo-q5_0.bin"


# Windows ML / ONNX Runtime：Windows 用 onnxruntime-directml（NPU/GPU 执行提供器 + CPU），其他平台用 onnxruntime。
# 不再装进系统 site-packages，而是收编进程序私有目录 runtime/pydeps（运行时优先加载它）。
ONNXRUNTIME_SPEC_WIN = "onnxruntime-directml>=1.20"
ONNXRUNTIME_SPEC_OTHER = "onnxruntime>=1.20"
PRIVATE_DEPS_DIR = "runtime/pydeps"
# 收编进 runtime/pydeps 的全部运行库来自统一清单 amika_ng/runtime_manifest.json
# （数值库 / ONNX Runtime + DirectML / 实时音频 / 文档解析 / PDF / PPTX / 系统监控 / 图像处理）。
# 随 EXE 安装包内置分发，目标机器无需 pip 安装、不改系统环境、不安装到宿主机。
from . import runtime_deps as _runtime_deps
PRIVATE_PIP_SPECS_WIN = tuple(_runtime_deps.manifest_specs("win32"))
PRIVATE_PIP_SPECS_OTHER = tuple(_runtime_deps.manifest_specs("non-win32"))
SILERO_VAD_NAME = "silero_vad.onnx"
SILERO_VAD_URL = (
    "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx"
)

# (组件 id, 模块名, pip 包名, 是否必需)
# 托盘 / 图标 / 字幕窗 / 设置中心全部自研（标准库 + ctypes Win32），不再依赖 pystray、Pillow；
# LLM 推理改用随包的原生 llama-server.exe（不再 pip 安装 llama-cpp-python）；Windows ML 运行时装在
# 程序私有目录 runtime/pydeps。必需 pip 包只剩基础运行库 numpy / typing-extensions；其余均为可选。
# 0.6.0 起 numpy / onnxruntime-directml / sounddevice / soundcard / python-docx 全部收编进程序私有目录
# runtime/pydeps（随 EXE 内置分发，运行时优先加载），不再 pip 安装到系统 site-packages；此表保留用于
# 额外可选 pip 组件（当前为空）。
PIP_MODULES: tuple[tuple[str, str, str, bool], ...] = ()

MIN_BYTES = {
    "whisper_zip": 100 * 1024,
    "asr_base": 10 * 1024 * 1024,
    "asr_high": 100 * 1024 * 1024,
    "silero_vad": 100 * 1024,          # Silero VAD ONNX 约 2.2MB
}


def winml_pip_spec() -> str:
    """Windows ML / ONNX Runtime 的 pip 包名（Windows 用 directml 包以启用 GPU/NPU 执行提供器）。"""
    return ONNXRUNTIME_SPEC_WIN if sys.platform == "win32" else ONNXRUNTIME_SPEC_OTHER


# ---------------------------------------------------------------------- 数据结构
@dataclass
class Component:
    id: str
    title: str
    kind: str          # python / pip / config / runtime / model / system / optional
    required: bool = True
    ok: bool = False
    detail: str = ""
    hint: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BootstrapReport:
    ok: bool
    components: list[Component] = field(default_factory=list)
    installed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    root: str = ""

    @property
    def missing_required(self) -> list[Component]:
        return [c for c in self.components if c.required and not c.ok]

    @property
    def missing_optional(self) -> list[Component]:
        return [c for c in self.components if (not c.required) and not c.ok]

    def to_dict(self) -> dict:
        return {
            "ok": self.ok, "root": self.root,
            "components": [c.to_dict() for c in self.components],
            "installed": list(self.installed), "errors": list(self.errors),
        }


# ---------------------------------------------------------------------- 基础工具
def project_root() -> Path:
    """AmikaNG 项目根目录（amika_ng 包的上一级）。"""
    return Path(__file__).resolve().parents[1]


def root_for_config(config: Optional[dict] = None) -> Path:
    """配置文件所在目录优先作为项目根（相对路径 runtime/ models/ 都相对它解析）。"""
    p = (config or {}).get("_config_path")
    if p:
        try:
            return Path(p).resolve().parent
        except Exception:
            pass
    return project_root()


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _resolve(root: Path, value: str | os.PathLike | None, default: str) -> Path:
    raw = str(value or "").strip() or default
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (root / p).resolve()


def _load_raw_config(root: Path, config: Optional[dict] = None) -> tuple[dict, Optional[Path]]:
    if isinstance(config, dict):
        cfg_path = config.get("_config_path")
        p = Path(cfg_path) if cfg_path else None
        # setup 刚复制出的 config.json 优先于内存里旧示例路径
        if p is not None and p.name == "config.example.json" and (root / "config.json").is_file():
            p = root / "config.json"
        if p is not None and p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                data["_config_path"] = str(p)
                return data, p
            except Exception:
                pass
        return config, p
    for name in ("config.json", "config.example.json"):
        path = root / name
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                data["_config_path"] = str(path)
                return data, path
            except Exception:
                continue
    return {}, None


def private_deps_dir(root: str | Path | None = None) -> Path:
    """程序私有 Python 运行时目录（Windows ML / onnxruntime-directml 装在这里，不进系统环境）。"""
    return (Path(root) if root else project_root()) / PRIVATE_DEPS_DIR


def private_deps_present(root: str | Path | None = None) -> bool:
    deps = private_deps_dir(root)
    return (deps / "onnxruntime").is_dir() and any(deps.glob("onnxruntime/capi/*"))


def private_deps_missing(root: str | Path | None = None) -> list[str]:
    """按统一清单检查 runtime/pydeps 中缺失的包（只看程序目录，不看宿主机 site-packages）。"""
    deps = private_deps_dir(root)
    missing: list[str] = []
    for item in _runtime_deps.manifest_packages():
        mod = str(item.get("module") or item.get("name") or "").strip()
        if not mod:
            continue
        if not ((deps / mod).exists() or (deps / f"{mod}.py").is_file()
                or (deps / f"{mod}.pyd").is_file()):
            missing.append(str(item.get("name") or mod))
    return missing


def private_pip_specs() -> tuple[str, ...]:
    return PRIVATE_PIP_SPECS_WIN if sys.platform == "win32" else PRIVATE_PIP_SPECS_OTHER


def install_private_runtime(
    root: str | Path | None = None,
    *,
    pip_index: Optional[str] = None,
    force: bool = False,
    log: Callable[[str], None] = print,
) -> Path:
    """把清单内全部运行库安装进程序私有目录 runtime/pydeps（绝不安装到宿主机）。

    正常安装 EXE 时该目录随安装包内置释放，不需要执行这一步；只有源码运行且缺少私有运行时时，
    `setup` 才会用它自动补齐（仍只写程序目录，不改系统环境）。
    """
    root = Path(root) if root else project_root()
    deps = private_deps_dir(root)
    if force and deps.exists():
        shutil.rmtree(deps, ignore_errors=True)
    deps.mkdir(parents=True, exist_ok=True)
    log(f"  [私有运行时] 安装 {', '.join(private_pip_specs())} → {deps}")
    pip_install(list(private_pip_specs()), index_url=pip_index, target=deps, force=False, upgrade=True)
    for d in deps.glob("**/__pycache__"):
        shutil.rmtree(d, ignore_errors=True)
    import importlib
    _runtime_deps.mount(search=[deps], force=True)
    importlib.invalidate_caches()
    bad = {}
    for item in _runtime_deps.manifest_packages():
        mod_name = str(item.get("module") or item.get("name") or "")
        try:
            mod = importlib.import_module(mod_name)
            origin = _runtime_deps._module_origin(mod)
            if not _runtime_deps._inside(origin, str(deps.resolve())):
                bad[str(item.get("name") or mod_name)] = origin or "unknown-origin"
        except Exception as exc:
            bad[str(item.get("name") or mod_name)] = f"{type(exc).__name__}: {exc}"
    if bad:
        raise RuntimeError(f"安装后仍有依赖不在程序目录 {deps}：{bad}")
    return deps


def install_winml_runtime(
    root: str | Path | None = None,
    *,
    pip_index: Optional[str] = None,
    force: bool = False,
    log: Callable[[str], None] = print,
) -> Path:
    """兼容旧名：安装程序私有运行时（含 Windows ML）。"""
    return install_private_runtime(root, pip_index=pip_index, force=force, log=log)


def _progress_printer(log: Callable[[str], None], label: str, every_s: float = 2.0):
    state = {"last": 0.0}

    def cb(done: int, total: int) -> None:
        now = time.time()
        finished = bool(total) and done >= total
        if finished or now - state["last"] >= every_s:
            state["last"] = now
            if total:
                log(f"  [下载] {label}: {done / 1048576:.1f}/{total / 1048576:.1f} MB（{done * 100 / total:.0f}%）")
            else:
                log(f"  [下载] {label}: {done / 1048576:.1f} MB")

    return cb


def download_file(
    url: str,
    dest: str | Path,
    *,
    min_bytes: int = 0,
    timeout: float = 60.0,
    force: bool = False,
    progress: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """下载 url 到 dest；文件已存在且体积足够时直接跳过（幂等）。使用 .part 临时文件保证原子性。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and not force and dest.stat().st_size >= max(1, int(min_bytes)):
        return dest
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "AmikaNG-bootstrap/0.4"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    try:
                        progress(done, total)
                    except Exception:
                        pass
        size = part.stat().st_size
        if size < int(min_bytes):
            raise RuntimeError(f"下载文件不完整：{dest.name} 仅 {size} 字节（至少需要 {min_bytes}）")
        os.replace(part, dest)
        return dest
    except Exception:
        try:
            if part.exists():
                part.unlink()
        except Exception:
            pass
        raise


def install_whisper(
    root: str | Path | None = None,
    *,
    url: str = WHISPER_URL,
    force: bool = False,
    zip_min_bytes: int = MIN_BYTES["whisper_zip"],
    log: Callable[[str], None] = print,
) -> Path:
    """下载并解压 whisper.cpp 预编译包到 runtime/asr/，返回 whisper-cli.exe 路径。"""
    root = Path(root) if root else project_root()
    asr_dir = root / "runtime" / "asr"
    exe = asr_dir / "whisper-cli.exe"
    if exe.is_file() and not force:
        return exe
    asr_dir.mkdir(parents=True, exist_ok=True)
    zip_path = asr_dir / "_whisper-bin-x64.zip"
    log(f"  [whisper.cpp] 下载 {url}")
    download_file(url, zip_path, min_bytes=int(zip_min_bytes), force=True,
                  progress=_progress_printer(log, "whisper.cpp"))
    extract_dir = Path(tempfile.mkdtemp(prefix="_extract_", dir=str(asr_dir)))
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(extract_dir)
        found = sorted(extract_dir.rglob("whisper-cli.exe"))
        if not found:
            raise RuntimeError("whisper.cpp 压缩包里没有找到 whisper-cli.exe")
        src_dir = found[0].parent
        for item in src_dir.iterdir():
            target = asr_dir / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)
        try:
            zip_path.unlink()
        except Exception:
            pass
    if not exe.is_file():
        raise RuntimeError("whisper.cpp 安装后仍未找到 whisper-cli.exe")
    log(f"  [whisper.cpp] 已安装到 {asr_dir}")
    return exe


def ensure_config(root: str | Path | None = None) -> Path:
    """若 config.json 不存在则从 config.example.json 复制。"""
    root = Path(root) if root else project_root()
    cfg = root / "config.json"
    example = root / "config.example.json"
    if not cfg.is_file() and example.is_file():
        shutil.copy2(example, cfg)
    return cfg


def pip_install(
    specs: Iterable[str],
    *,
    index_url: Optional[str] = None,
    no_deps: bool = False,
    force: bool = False,
    target: str | Path | None = None,
    upgrade: bool = False,
    timeout: float = 1800.0,
) -> None:
    """调用当前解释器的 pip 安装依赖；失败抛出 RuntimeError（带 pip 输出尾部）。

    target 指定时安装到该目录（--target，用于把 Windows ML 运行时收编进 runtime/pydeps），不改系统环境。
    """
    specs = list(specs)
    if not specs:
        return
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
    if force:
        cmd.append("--force-reinstall")
    if upgrade:
        cmd.append("--upgrade")
    if no_deps:
        cmd.append("--no-deps")
    if target:
        cmd.extend(["--target", str(target)])
    if index_url:
        cmd.extend(["--index-url", index_url])
    cmd.extend(specs)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout)
    if proc.returncode != 0:
        tail = "\n".join(((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:])
        raise RuntimeError(f"pip 安装失败（{', '.join(specs)}）：{tail}")


# ---------------------------------------------------------------------- 检测
def inspect_environment(
    root: str | Path | None = None,
    config: Optional[dict] = None,
    *,
    hw=None,
) -> list[Component]:
    """列出全部组件及其状态（不做任何安装 / 下载）。"""
    root = Path(root) if root else project_root()
    cfg, cfg_path = _load_raw_config(root, config)
    local_cfg = cfg.get("local") or {}
    interp_cfg = cfg.get("interpret") or {}
    asr_cfg = interp_cfg.get("asr") or {}
    tts_cfg = interp_cfg.get("tts") or {}
    super_cfg = cfg.get("supermode") if isinstance(cfg.get("supermode"), dict) else {}
    super_enabled = bool(super_cfg.get("enabled"))

    comps: list[Component] = []

    ver = sys.version_info
    comps.append(Component(
        "python", "Python 解释器", "python", required=True,
        ok=ver >= MIN_PYTHON,
        detail=f"{ver.major}.{ver.minor}.{ver.micro}（要求 ≥ {MIN_PYTHON[0]}.{MIN_PYTHON[1]}）",
        hint="" if ver >= MIN_PYTHON else "请安装 Python 3.10 或更高版本",
    ))
    comps.append(Component(
        "pip", "pip 包管理器", "system", required=True, ok=_module_available("pip"),
        detail="可用" if _module_available("pip") else "未安装",
        hint="" if _module_available("pip") else "运行 python -m ensurepip --upgrade",
    ))
    comps.append(Component(
        "tkinter", "tkinter 图形界面（字幕窗 / 托盘窗口）", "system", required=False,
        ok=_module_available("tkinter"),
        detail="可用" if _module_available("tkinter") else "未安装（无字幕窗，退回终端输出）",
        hint="" if _module_available("tkinter") else "重新运行 Python 安装程序并勾选 tcl/tk",
    ))

    comps.append(Component(
        "config", "配置文件 config.json", "config", required=True, ok=bool(cfg_path and cfg_path.name == "config.json"),
        detail=str(cfg_path) if cfg_path else "未找到 config.json / config.example.json",
        hint="" if (cfg_path and cfg_path.name == "config.json") else "运行 setup 自动从 config.example.json 复制",
    ))

    for cid, module_name, spec, required in PIP_MODULES:
        ok = _module_available(module_name) or _module_available(cid.replace("-", "_"))
        comps.append(Component(
            f"pip:{cid}", f"Python 包 {spec}", "pip", required=required, ok=ok,
            detail="已安装" if ok else "缺失",
            hint="" if ok else f"pip install \"{spec}\"",
        ))

    # Windows ML / ONNX Runtime：程序私有运行时 runtime/pydeps（0.6.0 起收编进程序目录，不依赖系统 site-packages）
    priv_deps = private_deps_dir(root)
    onnx_ok = private_deps_present(root)
    onnx_detail, onnx_hint = "缺失", f"运行 setup 自动把 {winml_pip_spec()} 安装到程序私有目录 {priv_deps}"
    if onnx_ok:
        onnx_detail = f"已收编进程序私有运行时 {priv_deps}（Windows ML / DirectML）"
        onnx_hint = ""
        try:
            from .backends.winml import status as winml_status
            info = winml_status()
            eps = "、".join(info.get("providers") or []) or "未知"
            src_note = ("已挂载进 AmikaNG 进程（进程内直载）" if info.get("source") == "private"
                        else f"来源：{info.get('source')}")
            onnx_detail = f"私有运行时 {PRIVATE_DEPS_DIR}：{info.get('version') or '?'}（执行提供器：{eps}；{src_note}）"
            if info.get("error"):
                onnx_detail += f"；{info['error']}"
        except Exception as exc:
            onnx_detail += f"（状态读取失败：{exc}）"
    comps.append(Component(
        "winml", f"Windows ML / ONNX Runtime（{winml_pip_spec()}，程序私有运行时）", "runtime",
        required=(sys.platform == "win32"), ok=onnx_ok, detail=onnx_detail, hint=onnx_hint,
    ))

    # 实时音频采集后端（sounddevice 麦克风 + soundcard WASAPI 内录）：0.6.0 起收编进程序私有运行时
    priv = private_deps_dir(root)
    audio_missing = [m for m in ("sounddevice", "soundcard")
                     if not ((priv / ("sounddevice.py" if m == "sounddevice" else "soundcard")).exists())]
    audio_ok = not audio_missing
    comps.append(Component(
        "audio", "实时音频采集后端（sounddevice / soundcard，程序私有运行时）", "runtime", required=True, ok=audio_ok,
        detail=("已收编进程序私有运行时 " + PRIVATE_DEPS_DIR) if audio_ok else "缺失：" + "、".join(audio_missing),
        hint="" if audio_ok else "运行 setup 自动安装到程序私有目录 runtime/pydeps（或安装内置运行时的 EXE，不改系统环境）",
    ))

    # 全部 Python 依赖包（统一清单）：只检查程序目录 runtime/pydeps，禁止要求安装到宿主机
    pkg_missing = private_deps_missing(root)
    comps.append(Component(
        "private_deps", "程序私有依赖包（统一清单：数值/ML/音频/文档/PDF/PPTX/系统监控）", "runtime",
        required=True, ok=not pkg_missing,
        detail=(f"已收编进 {PRIVATE_DEPS_DIR}（{len(_runtime_deps.manifest_packages())} 项清单）"
                if not pkg_missing else "程序目录缺失：" + "、".join(pkg_missing)),
        hint="" if not pkg_missing else "运行 setup 仅安装到程序目录 runtime/pydeps（不写宿主机）",
    ))

    # Amika-Super 自研超模型（0.21.0）：内置权重 + 自适应档位；启用后不再要求 llama.cpp / GGUF
    super_store = _resolve(root, super_cfg.get("store_dir"), "data/supermodel")
    super_profile = super_store / "profile.json"
    builtin_weights = Path(__file__).resolve().parent / "selfmodel" / "builtin" / "model.npz"
    super_ok = bool(super_enabled and (super_profile.is_file() or builtin_weights.is_file()))
    if super_enabled:
        super_detail = (f"已启用（档位 {super_cfg.get('tier') or '自动探测'}；"
                        f"{'已安装到 ' + str(super_store) if super_profile.is_file() else '使用随程序分发的内置自研权重'}）")
        super_hint = "" if super_ok else "运行 amika-ng super install 自动安装自研超模型"
    else:
        super_detail = "未启用（本地推理已统一为自研 NumPy 主核）"
        super_hint = "运行 amika-ng super install 或 setup 启用自包含自研超模型"
    comps.append(Component(
        "supermode", "Amika-Super 自研超模型（内置神经核 / Lite 零依赖后备，自包含无需其它本地大模型）", "model",
        required=super_enabled, ok=super_ok, detail=super_detail, hint=super_hint,
    ))

    whisper_bin = _resolve(root, asr_cfg.get("binary"), "runtime/asr/whisper-cli.exe")
    comps.append(Component(
        "whisper", "whisper.cpp 语音识别引擎", "runtime", required=True, ok=whisper_bin.is_file(),
        detail=str(whisper_bin) if whisper_bin.is_file() else f"缺失：{whisper_bin}",
        hint="" if whisper_bin.is_file() else "运行 setup 自动下载解压（开源 v1.9.2）",
    ))

    asr_model = _resolve(root, asr_cfg.get("model"), f"runtime/asr/models/{DEFAULT_ASR_MODEL}")
    comps.append(Component(
        "asr_base", "Whisper 标准识别模型（约 57MB）", "model", required=True, ok=asr_model.is_file(),
        detail=str(asr_model) if asr_model.is_file() else f"缺失：{asr_model}",
        hint="" if asr_model.is_file() else "运行 setup 自动下载 ggml-base-q5_1.bin",
    ))
    high_model = _resolve(root, asr_cfg.get("model_high"), f"runtime/asr/models/{HIGH_ASR_MODEL}")
    comps.append(Component(
        "asr_high", "Whisper 高精度模型（约 0.6GB）", "optional", required=False, ok=high_model.is_file(),
        detail=str(high_model) if high_model.is_file() else "未安装（高精度/混合模式需要时再装）",
        hint="" if high_model.is_file() else "运行 setup --all 下载",
    ))

    # Silero VAD（ONNX，经 Windows ML 运行时）：实时同传的首选断句器，缺失时退回能量 VAD
    vcfg = interp_cfg.get("vad") or {}
    silero_path = _resolve(root, vcfg.get("model"), f"runtime/asr/models/{SILERO_VAD_NAME}")
    comps.append(Component(
        "silero_vad", "Silero VAD 断句模型（ONNX，约 2MB）", "model", required=True, ok=silero_path.is_file(),
        detail=str(silero_path) if silero_path.is_file() else f"缺失：{silero_path}",
        hint="" if silero_path.is_file() else "运行 setup 自动下载（缺失时实时同传退回能量 VAD）",
    ))

    piper_bin = _resolve(root, tts_cfg.get("binary"), "runtime/tts/piper.exe")
    tts_engine = str(tts_cfg.get("engine") or "auto").strip().lower()
    tts_enabled = bool(tts_cfg.get("enabled"))
    # 0.41.2：自研 NumPy 主核 TTS 内置且默认自动启用，Piper 降级为可选外部引擎
    _self_tts = tts_enabled and tts_engine in (
        "auto", "self", "amika", "speech", "fallback", "amika_speech", "speech3", "speech_mel", "mel")
    comps.append(Component(
        "tts_self", "自研 TTS 语音播报（NumPy 主核）", "optional", required=False, ok=_self_tts,
        detail="已自动启用自研 NumPy 主核 TTS（无需 Piper / Windows 原生）" if _self_tts else "未启用",
        hint="" if _self_tts else "在 config.json 开启 interpret.tts.enabled",
    ))
    comps.append(Component(
        "piper", "Piper 语音播报（可选外部引擎）", "optional", required=False, ok=piper_bin.is_file(),
        detail=str(piper_bin) if piper_bin.is_file() else "未安装（自研 TTS 已接管，无需 Piper）",
        hint="" if piper_bin.is_file() else "如需 Piper 音色可后续安装",
    ))

    # 按电脑配置推荐的本地模型（硬件画像 → 推荐预设）
    try:
        from .catalog import recommend_model
        rec = recommend_model(hw)
        comps.append(Component(
            "model_recommendation", "按本机配置推荐的本地模型", "system", required=False, ok=True,
            detail=f"{rec['model']['name']}（{rec['model']['size_gb']} GB）— {rec['reason']}",
            hint="可在「设置 → 本地模型」中下载 / 更换；缺失模型时 setup 会自动下载推荐项",
        ))
    except Exception as exc:
        comps.append(Component(
            "model_recommendation", "按本机配置推荐的本地模型", "system", required=False, ok=False,
            detail=f"硬件推荐失败：{exc}", hint="运行 doctor 检查硬件探测",
        ))
    return comps


# ---------------------------------------------------------------------- 自动修复
def ensure_environment(
    root: str | Path | None = None,
    config: Optional[dict] = None,
    *,
    auto: bool = True,
    install_optional: bool = False,
    install_model: Optional[bool] = None,
    skip_pip: bool = False,
    skip_runtime: bool = False,
    pip_index: Optional[str] = None,
    hw=None,
    force: bool = False,
    log: Callable[[str], None] = print,
) -> BootstrapReport:
    """检测并自动补齐环境。auto=False 时只检测不安装。返回最新状态的报告。"""
    root = Path(root) if root else project_root()
    root = root.resolve()
    report = BootstrapReport(ok=False, root=str(root))
    comps = inspect_environment(root, config, hw=hw)
    if not auto:
        report.components = comps
        report.ok = not any(c.required and not c.ok for c in comps)
        return report

    by_id = {c.id: c for c in comps}
    errors: list[str] = []
    installed: list[str] = []

    def record(step_id: str, fn: Callable[[], None]) -> None:
        try:
            log(f"[安装] {step_id}")
            fn()
            installed.append(step_id)
        except Exception as exc:
            msg = f"{step_id}: {type(exc).__name__}: {exc}"
            errors.append(msg)
            log(f"[失败] {msg}")

    # 1) 配置文件（新建时立即按本机配置自动调优）
    if not by_id["config"].ok and (root / "config.example.json").is_file():
        record("config", lambda: ensure_config(root))
        try:
            from .tuning import apply_tuning
            apply_tuning(root, hw=hw, log=log)
        except Exception as exc:
            log(f"  [警告] 自动检测硬件调优失败（不影响使用）：{exc}")

    # 1.5) Amika-Super 自研超模型（0.21.0）：启用时自动按硬件探测结果安装，不依赖 llama.cpp / GGUF
    raw_now, _ = _load_raw_config(root, config)
    super_now = bool(((raw_now.get("supermode") or {}) if isinstance(raw_now.get("supermode"), dict) else {}).get("enabled"))

    def _install_supermode():
        from .supermode import install as install_super
        cfg_file = root / "config.json" if (root / "config.json").is_file() else root / "config.example.json"
        if cfg_file.is_file():
            res = install_super(str(cfg_file), cwd=str(root), write_config=True)
        else:
            res = install_super(config=raw_now, cwd=str(root), write_config=False)
        log(f"  [超模型] {res.get('label')}（{res.get('engine')} 引擎）→ {res.get('store_dir')}")

    if super_now and ("supermode" in by_id and (not by_id["supermode"].ok)) or (super_now and force):
        record("supermode", _install_supermode)

    # 2) Python 依赖
    if not skip_pip:
        # 只自动安装必需包；可选第三方组件（音频采集后端 / Word 导出）只在 --all 时安装
        missing_specs = [spec for cid, module_name, spec, req in PIP_MODULES
                         if req and not _module_available(module_name) and not _module_available(cid.replace("-", "_"))]
        if install_optional:
            missing_specs += [spec for cid, module_name, spec, req in PIP_MODULES
                              if (not req) and not _module_available(module_name)
                              and not _module_available(cid.replace("-", "_"))]
        if missing_specs:
            record("pip:" + ",".join(s.split(">=")[0] for s in missing_specs),
                   lambda: pip_install(missing_specs, index_url=pip_index))

        # 全部运行库统一收编进程序私有目录 runtime/pydeps（绝不安装到系统 site-packages）
        need_private = force or any(
            (k in by_id and not by_id[k].ok) for k in ("winml", "audio", "private_deps")
        )
        if need_private:
            record("private_deps", lambda: install_private_runtime(root, pip_index=pip_index,
                                                                    force=bool(force), log=log))

    # 3) 运行时（whisper.cpp + ASR 模型）
    if not skip_runtime:
        if not by_id["whisper"].ok or force:
            record("whisper", lambda: install_whisper(root, force=force, log=log))
        if not by_id["asr_base"].ok or force:
            dest = _resolve(root, ((_load_raw_config(root, config)[0].get("interpret") or {}).get("asr") or {}).get("model"),
                           f"runtime/asr/models/{DEFAULT_ASR_MODEL}")
            url = ASR_MODEL_BASE_URL + dest.name
            record(f"asr_base:{dest.name}", lambda d=dest, u=url: (
                log(f"  [模型] 下载 {u}"),
                download_file(u, d, min_bytes=MIN_BYTES["asr_base"], force=force,
                              progress=_progress_printer(log, dest.name)),
            ))
        if not by_id["silero_vad"].ok or force:
            cfg_now, _ = _load_raw_config(root, config)
            vcfg = ((cfg_now.get("interpret") or {}).get("vad") or {})
            dest = _resolve(root, vcfg.get("model"), f"runtime/asr/models/{SILERO_VAD_NAME}")
            record("silero_vad", lambda d=dest: (
                log(f"  [模型] 下载 Silero VAD：{SILERO_VAD_URL}"),
                download_file(SILERO_VAD_URL, d, min_bytes=MIN_BYTES["silero_vad"], force=force,
                              progress=_progress_printer(log, SILERO_VAD_NAME)),
            ))
        if install_optional and (not by_id["asr_high"].ok or force):
            dest = _resolve(root, ((_load_raw_config(root, config)[0].get("interpret") or {}).get("asr") or {}).get("model_high"),
                           f"runtime/asr/models/{HIGH_ASR_MODEL}")
            url = ASR_MODEL_BASE_URL + dest.name
            record(f"asr_high:{dest.name}", lambda d=dest, u=url: (
                log(f"  [模型] 下载 {u}（约 0.6GB，耗时较长）"),
                download_file(u, d, min_bytes=MIN_BYTES["asr_high"], force=force,
                              progress=_progress_printer(log, dest.name)),
            ))

    # 刷新状态
    fresh_cfg, _ = _load_raw_config(root, config)
    comps = inspect_environment(root, fresh_cfg, hw=hw)
    report.components = comps
    report.installed = installed
    report.errors = errors
    report.ok = not any(c.required and not c.ok for c in comps)
    return report


# ---------------------------------------------------------------------- 展示
def format_component_line(c: Component) -> str:
    mark = "✓" if c.ok else ("✗" if c.required else "○")
    tag = "" if c.required else "（可选）"
    line = f"  {mark} {c.title}{tag}: {c.detail}"
    if not c.ok and c.hint:
        line += f"  → {c.hint}"
    return line


def format_report_text(report: BootstrapReport, *, only_problems: bool = False) -> str:
    lines = ["【环境自检】"]
    comps = [c for c in report.components if (not c.ok) or (not only_problems)]
    for c in comps:
        lines.append(format_component_line(c))
    req_total = sum(1 for c in report.components if c.required)
    req_ok = sum(1 for c in report.components if c.required and c.ok)
    opt_total = sum(1 for c in report.components if not c.required)
    opt_ok = sum(1 for c in report.components if not c.required and c.ok)
    lines.append(f"必需组件: {req_ok}/{req_total} 就绪 | 可选组件: {opt_ok}/{opt_total} 就绪")
    if report.installed:
        lines.append("本次自动安装: " + "、".join(report.installed))
    if report.errors:
        lines.append("安装错误:")
        lines.extend(f"  - {e}" for e in report.errors)
    if report.ok:
        lines.append("环境完整，可直接运行。")
    else:
        lines.append("环境仍不完整：请检查网络后重新运行 python -m amika_ng setup，或按上方提示手动处理。")
    return "\n".join(lines)


def env_summary(components: list[Component]) -> tuple[int, int, list[Component], list[Component]]:
    """返回 (必需就绪数, 必需总数, 缺失必需, 缺失可选)，供 doctor 使用。"""
    req = [c for c in components if c.required]
    missing = [c for c in req if not c.ok]
    missing_opt = [c for c in components if (not c.required) and not c.ok]
    return len(req) - len(missing), len(req), missing, missing_opt