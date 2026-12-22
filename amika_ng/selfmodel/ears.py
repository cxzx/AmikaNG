"""NumPy 主核耳朵层：音频设备枚举/选择、麦克风与系统内录采集、PCM16 转换与重采样。

实现由 ``amika_ng.interpret.capture`` 并入 ``amika_ng.selfmodel``；自研 WASAPI 后端与
可选 sounddevice/soundcard 兼容后端通过延迟导入接入，旧路径保留兼容薄导出。
"""

from __future__ import annotations
from .. import selfwin

import ctypes
import os
import sys
import threading
from dataclasses import asdict, dataclass
from typing import Iterable, Iterator, Optional

import numpy as np

TARGET_RATE = 16000
_OFF_WORDS = {"off", "none", "disabled", "false", "0", "关闭", "禁用"}


class CaptureError(Exception):
    """音频采集失败。"""


class CaptureUnavailable(CaptureError):
    """缺少音频采集依赖。"""


@dataclass
class AudioDevice:
    id: str
    name: str
    kind: str  # "input" | "loopback"
    is_default: bool = False
    detail: str = ""
    sample_rate: int = 48000
    channels: int = 1

    def to_dict(self) -> dict:
        return asdict(self)


def _sd():
    try:
        import sounddevice as sd  # type: ignore
    except Exception as exc:  # pragma: no cover - 缺少依赖
        raise CaptureUnavailable("缺少 sounddevice，请先执行 pip install sounddevice") from exc
    return sd


def _sc():
    try:
        import soundcard as sc  # type: ignore
    except Exception as exc:  # pragma: no cover - 缺少依赖
        raise CaptureUnavailable("缺少 soundcard，请先执行 pip install soundcard") from exc
    return sc


def _np():
    try:
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover - 缺少依赖
        raise CaptureUnavailable("缺少 numpy，请先执行 pip install numpy") from exc
    return np


def ensure_com_initialized() -> None:
    """Windows：在采集线程里补一次 COM 初始化（WASAPI 回环需要）。

    soundcard 只在它被 import 的线程里初始化 COM；后台采集线程必须自己再调一次。
    重复初始化（S_FALSE / RPC_E_CHANGED_MODE）都无害，忽略返回值。
    """
    if not sys.platform.startswith("win"):
        return
    # soundcard 在首次 import 时会于当前线程调用 CoInitializeEx(MTA)，并把 S_FALSE（已初始化）
    # 误判为错误；因此先导入 soundcard，再由这里补 COM 初始化，避免先初始化后 soundcard 导入失败。
    if "soundcard" not in sys.modules:
        try:
            _sc()
        except Exception:
            pass
    try:
        selfwin.d("ole32").CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
    except Exception:
        pass


# ---------------------------------------------------------------------------- 设备枚举
def _audio_backend(backend: Optional[str] = None) -> str:
    raw = str(backend or os.environ.get("AMIKA_AUDIO_BACKEND") or "auto").strip().lower()
    if raw in ("wasapi", "native", "self", "builtin"):
        return "wasapi"
    if raw in ("thirdparty", "compat", "sounddevice", "legacy"):
        return "compat"
    return "auto"


def _native_devices(kind: str) -> list[AudioDevice]:
    from ..interpret import wasapi as _w
    flow = 0 if kind == "loopback" else 1
    eps = _w.list_endpoints(flow)
    out: list[AudioDevice] = []
    for e in eps:
        if kind == "loopback" and e.dataflow != "render":
            continue
        if kind == "input" and e.dataflow != "capture":
            continue
        out.append(AudioDevice(
            id="wasapi:" + e.id,
            name=e.name,
            kind="loopback" if kind == "loopback" else "input",
            is_default=e.is_default,
            detail="自研 WASAPI " + ("回环（扬声器输出）" if kind == "loopback" else "麦克风"),
            sample_rate=e.sample_rate, channels=e.channels,
        ))
    out.sort(key=lambda x: (not x.is_default, x.name.lower()))
    return out


def list_input_devices(backend: Optional[str] = None) -> list[AudioDevice]:
    """列出可用的麦克风。backend=auto 优先自研 WASAPI，枚举为空/失败时兜底 sounddevice。"""
    mode = _audio_backend(backend)
    if mode in ("auto", "wasapi"):
        try:
            native = _native_devices("input")
            if native:
                return native
        except Exception:
            if mode == "wasapi":
                raise
    sd = _sd()
    try:
        devices = list(sd.query_devices())
        hostapis = list(sd.query_hostapis())
    except Exception as exc:
        raise CaptureError(f"无法枚举录音输入设备：{exc}") from exc

    wasapi = [i for i, h in enumerate(hostapis) if "wasapi" in str(h.get("name", "")).lower()]
    picked: list[tuple[int, str, int]] = []  # (hostapi, host_name, default_input)
    for idx in wasapi:
        picked.append((idx, str(hostapis[idx].get("name") or "WASAPI"),
                       int(hostapis[idx].get("default_input_device", -1) or -1)))
    if not picked:
        picked = [(i, str(h.get("name") or f"hostapi-{i}"), int(h.get("default_input_device", -1) or -1))
                  for i, h in enumerate(hostapis)]

    out: list[AudioDevice] = []
    for api_idx, host_name, default_in in picked:
        for i, d in enumerate(devices):
            if int(d.get("hostapi", -1)) != api_idx:
                continue
            if int(d.get("max_input_channels", 0) or 0) <= 0:
                continue
            rate = int(round(float(d.get("default_samplerate") or 48000)))
            out.append(AudioDevice(
                id=str(i), name=str(d.get("name") or f"input-{i}"), kind="input",
                is_default=(i == default_in),
                detail=f"{host_name} · {int(d.get('max_input_channels', 0))}ch · {rate}Hz",
                sample_rate=rate,
            ))
    # 默认设备排前面，方便界面显示
    out.sort(key=lambda x: (not x.is_default,))
    return out


def _speaker_id(speaker) -> str:
    return str(getattr(speaker, "id", "") or "")


def list_loopback_devices(backend: Optional[str] = None) -> list[AudioDevice]:
    """列出可做系统内录（WASAPI 回环）的扬声器设备。默认自研 WASAPI。"""
    mode = _audio_backend(backend)
    if mode in ("auto", "wasapi"):
        try:
            native = _native_devices("loopback")
            if native:
                return native
        except Exception:
            if mode == "wasapi":
                raise
    sc = _sc()
    ensure_com_initialized()
    try:
        default_speaker = sc.default_speaker()
        default_id = _speaker_id(default_speaker)
        mics = sc.all_microphones(include_loopback=True)
    except Exception as exc:
        raise CaptureError(f"无法枚举系统内录设备：{exc}") from exc

    out: list[AudioDevice] = []
    for m in mics:
        if not getattr(m, "isloopback", False):
            continue
        mid = str(getattr(m, "id", "") or "")
        out.append(AudioDevice(
            id=mid, name=str(getattr(m, "name", "") or "loopback"), kind="loopback",
            is_default=bool(default_id and mid == default_id),
            detail="WASAPI 回环（扬声器输出）", sample_rate=48000, channels=int(getattr(m, "channels", 2) or 2),
        ))
    if out and not any(d.is_default for d in out):
        out[0].is_default = True
    out.sort(key=lambda x: (not x.is_default,))
    return out


def select_device(devices: Iterable[AudioDevice], key: Optional[str], kind: str = "") -> Optional[AudioDevice]:
    """按配置关键字选设备：auto=默认；支持 id 精确 / 名称精确 / 名称或 id 子串（忽略大小写）；off=关闭。"""
    items = list(devices or [])
    raw = str(key if key is not None else "auto").strip()
    if raw.lower() in _OFF_WORDS:
        return None
    if not raw or raw.lower() == "auto":
        for d in items:
            if d.is_default:
                return d
        return items[0] if items else None
    for d in items:
        if d.id == raw:
            return d
    low = raw.lower()
    for d in items:
        if d.name.lower() == low:
            return d
    for d in items:
        if low in d.name.lower() or low in d.id.lower():
            return d
    return None


def device_summary() -> dict:
    """给 doctor / --list-devices 用：枚举失败不抛异常，放进 errors。"""
    out: dict = {"inputs": [], "loopbacks": [], "errors": []}
    try:
        out["inputs"] = list_input_devices()
    except Exception as exc:
        out["errors"].append(f"{type(exc).__name__}: {exc}")
    try:
        out["loopbacks"] = list_loopback_devices()
    except Exception as exc:
        out["errors"].append(f"{type(exc).__name__}: {exc}")
    return out


# ---------------------------------------------------------------------------- 格式转换
def _resample_pcm16(pcm: bytes, from_rate: int, to_rate: int, state=None) -> tuple[bytes, object]:
    """纯 NumPy/ndarray 线性重采样（16-bit 单声道 PCM），不再依赖 audioop。"""
    if from_rate == to_rate:
        return pcm, state
    if from_rate <= 0 or to_rate <= 0:
        raise CaptureError(f"无法重采样 {from_rate}Hz → {to_rate}Hz：采样率必须为正")
    if not pcm:
        return pcm, state
    count = len(pcm) // 2
    if count <= 0:
        return pcm, state
    try:
        src = np.frombuffer(pcm[:count * 2], dtype="<i2").astype(np.float32)
        out_n = max(1, int(round(count * float(to_rate) / float(from_rate))))
        if count == 1:
            dst = np.repeat(src, out_n)
        else:
            x = np.linspace(0.0, float(count - 1), out_n, dtype=np.float64)
            dst = np.interp(x, np.arange(count, dtype=np.float64), src).astype(np.float32)
        out = np.clip(np.rint(dst), -32768, 32767).astype("<i2").tobytes()
        return out, state
    except Exception as exc:
        raise CaptureError(f"无法重采样 {from_rate}Hz → {to_rate}Hz：{exc}") from exc


def float_frames_to_pcm16(frames, channels: int) -> bytes:
    """把 [-1,1] 浮点帧转为单声道 int16 PCM bytes（实现已并入 selfmodel.audio_enhance）。"""
    from .audio_enhance import float_frames_to_pcm16 as _convert
    return _convert(frames, channels)


# ---------------------------------------------------------------------------- 采集
def capture_mic_blocks(device: AudioDevice, stop_event: threading.Event, *,
                       block_ms: int = 100, native_rate: Optional[int] = None) -> Iterator[bytes]:
    """麦克风采集生成器：逐块产出 16kHz 单声道 int16 PCM bytes（约 block_ms 一块）。"""
    sd = _sd()
    rate = int(native_rate or device.sample_rate or 48000)
    block_frames = max(160, int(rate * block_ms / 1000))
    dev_index = int(device.id) if str(device.id).isdigit() else None
    state = None
    try:
        with sd.InputStream(device=dev_index, channels=1, samplerate=rate, dtype="float32",
                            blocksize=block_frames) as stream:
            while not stop_event.is_set():
                data, _overflow = stream.read(block_frames)
                pcm = float_frames_to_pcm16(data, 1)
                pcm, state = _resample_pcm16(pcm, rate, TARGET_RATE, state)
                yield pcm
    except CaptureError:
        raise
    except Exception as exc:
        raise CaptureError(f"麦克风采集失败（{device.name}）：{exc}") from exc


def _find_loopback_mic(sc, device: AudioDevice):
    try:
        mic = sc.get_microphone(id=str(device.id), include_loopback=True)
        if mic is not None and getattr(mic, "isloopback", False):
            return mic
    except Exception:
        pass
    try:
        for m in sc.all_microphones(include_loopback=True):
            if getattr(m, "isloopback", False) and (str(m.id) == str(device.id) or str(m.name) == device.name):
                return m
    except Exception:
        pass
    return None


def capture_loopback_blocks(device: AudioDevice, stop_event: threading.Event, *,
                            block_ms: int = 100, native_rate: Optional[int] = None) -> Iterator[bytes]:
    """系统内录生成器：录扬声器正在播放的声音，逐块产出 16kHz 单声道 int16 PCM bytes。"""
    sc = _sc()
    ensure_com_initialized()
    mic = _find_loopback_mic(sc, device)
    if mic is None:
        raise CaptureError(f"找不到系统内录设备：{device.name}")
    channels = int(device.channels or 2)
    rates: list[int] = []
    for r in (int(native_rate or device.sample_rate or 48000), 48000, 44100):
        if r not in rates:
            rates.append(r)
    last_exc: Optional[Exception] = None
    for rate in rates:
        block_frames = max(160, int(rate * block_ms / 1000))
        try:
            with mic.recorder(samplerate=rate, channels=channels, blocksize=block_frames) as recorder:
                state = None
                while not stop_event.is_set():
                    data = recorder.record(numframes=block_frames)
                    pcm = float_frames_to_pcm16(data, channels)
                    pcm, state = _resample_pcm16(pcm, rate, TARGET_RATE, state)
                    yield pcm
            return
        except CaptureError:
            raise
        except Exception as exc:
            last_exc = exc
            if stop_event.is_set():
                return
            continue
    raise CaptureError(f"系统内录失败（{device.name}）：{last_exc}")


def capture_wasapi_blocks(device: AudioDevice, stop_event: threading.Event, *,
                          block_ms: int = 100) -> Iterator[bytes]:
    """自研 WASAPI 采集生成器：按 block_ms 产出 16kHz 单声道 int16 PCM。"""
    from ..interpret import wasapi as _w
    endpoint_id = str(device.id)
    if endpoint_id.startswith("wasapi:"):
        endpoint_id = endpoint_id[len("wasapi:"):]
    stream = _w.WasapiStream(endpoint_id=endpoint_id, loopback=(device.kind == "loopback"),
                             target_rate=TARGET_RATE)
    try:
        stream.open()
        frames = max(160, int(TARGET_RATE * max(10, int(block_ms)) / 1000))
        while not stop_event.is_set():
            pcm = stream.read_pcm16(frames, timeout_s=max(0.5, block_ms / 1000.0 * 2))
            if pcm:
                yield pcm
    except Exception as exc:
        raise CaptureError(f"自研 WASAPI 采集失败（{device.name}）：{exc}") from exc
    finally:
        stream.close()


def capture_blocks(device: AudioDevice, stop_event: threading.Event, *,
                   block_ms: int = 100, native_rate: Optional[int] = None) -> Iterator[bytes]:
    if str(device.id).startswith("wasapi:"):
        return capture_wasapi_blocks(device, stop_event, block_ms=block_ms)
    if device.kind == "loopback":
        return capture_loopback_blocks(device, stop_event, block_ms=block_ms, native_rate=native_rate)
    return capture_mic_blocks(device, stop_event, block_ms=block_ms, native_rate=native_rate)