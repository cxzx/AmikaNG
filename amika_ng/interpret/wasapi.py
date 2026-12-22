"""自研 WASAPI 音频采集（纯标准库 ctypes，直接调用 Windows Core Audio COM）。

不依赖 sounddevice / soundcard / PortAudio：
  * 枚举播放端点（用于系统内录回环）与录音端点（麦克风）；
  * 读取默认端点、设备友好名、采样格式（WAVEFORMATEX / EXTENSIBLE）；
  * 以共享模式打开 IAudioClient（回环加 AUDCLNT_STREAMFLAGS_LOOPBACK），轮询 IAudioCaptureClient
    拿到原生格式音频，再下混为单声道 16kHz 16 位 PCM。

只在 Windows 上可用；非 Windows 或没有音频设备时抛出 CaptureError/WasapiUnavailable。
"""
from __future__ import annotations
from .. import selfwin

import ctypes
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Iterator, Optional

TARGET_RATE = 16000
COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 23
STGM_READ = 0
E_RENDER = 0
E_CAPTURE = 1
DEVICE_STATE_ACTIVE = 1
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
WAVE_FORMAT_PCM = 1
WAVE_FORMAT_IEEE_FLOAT = 3
WAVE_FORMAT_EXTENSIBLE = 0xFFFE
VT_LPWSTR = 31

CLSID_MMDEVICE_ENUMERATOR = uuid.UUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_IMMDEVICE_ENUMERATOR = uuid.UUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
IID_IAUDIO_CLIENT = uuid.UUID("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
IID_IAUDIO_CAPTURE_CLIENT = uuid.UUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
PKEY_DEVICE_FRIENDLY_NAME = (uuid.UUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14)


class WasapiError(Exception):
    """WASAPI 调用失败。"""


class WasapiUnavailable(WasapiError):
    """当前系统无法使用自研 WASAPI（非 Windows / COM 组件缺失）。"""


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def from_uuid(cls, value: uuid.UUID) -> "_GUID":
        raw = value.bytes_le
        g = cls()
        ctypes.memmove(ctypes.byref(g), raw, 16)
        return g

    def __str__(self) -> str:  # pragma: no cover - 调试辅助
        raw = bytes(ctypes.string_at(ctypes.byref(self), 16))
        return "{" + str(uuid.UUID(bytes_le=raw)).upper() + "}"


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("wReserved1", ctypes.c_ushort),
                ("wReserved2", ctypes.c_ushort), ("wReserved3", ctypes.c_ushort),
                ("union", ctypes.c_void_p * 2)]


class _WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", ctypes.c_ushort), ("nChannels", ctypes.c_ushort),
                ("nSamplesPerSec", ctypes.c_uint32), ("nAvgBytesPerSec", ctypes.c_uint32),
                ("nBlockAlign", ctypes.c_ushort), ("wBitsPerSample", ctypes.c_ushort),
                ("cbSize", ctypes.c_ushort)]


class _WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("Format", _WAVEFORMATEX), ("wValidBitsPerSample", ctypes.c_ushort),
                ("dwChannelMask", ctypes.c_uint32), ("SubFormat", _GUID)]


@dataclass
class WaveFormat:
    tag: int
    channels: int
    rate: int
    bits: int
    block_align: int
    is_float: bool


@dataclass
class WasapiEndpoint:
    id: str
    name: str
    dataflow: str  # "render" | "capture"
    is_default: bool = False
    sample_rate: int = 48000
    channels: int = 2


# --------------------------------------------------------------------------- 基础 COM 封装
def _available() -> bool:
    return sys.platform.startswith("win") and hasattr(ctypes, "windll")


def _ole():
    if not _available():
        raise WasapiUnavailable("自研 WASAPI 仅支持 Windows")
    try:
        return selfwin.d("ole32")
    except Exception as exc:  # pragma: no cover
        raise WasapiUnavailable(f"无法加载 ole32：{exc}") from exc


def _check(hr: int, what: str) -> None:
    hr = int(hr) & 0xFFFFFFFF
    if hr & 0x80000000:
        raise WasapiError(f"{what} 失败（HRESULT=0x{hr:08X}）")


def _call(ptr: int, index: int, restype, argtypes: tuple, *args):
    """以 vtable 索引调用 COM 方法（64 位 Windows 使用 fastcall 调用约定）。"""
    if not ptr:
        raise WasapiError("空 COM 接口指针")
    vtbl = ctypes.cast(ctypes.c_void_p(ptr), ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    base = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p * (index + 1))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(base[index])(ptr, *args)


def _release(ptr) -> None:
    try:
        if ptr:
            _call(ptr, 2, ctypes.c_ulong, ())
    except Exception:
        pass


def com_initialize() -> bool:
    """在当前线程初始化 COM；返回是否需要由调用方 CoUninitialize。"""
    ole = _ole()
    hr = int(ole.CoInitializeEx(None, COINIT_MULTITHREADED)) & 0xFFFFFFFF
    # 0 = S_OK；1 = S_FALSE（已初始化）。其它（如 RPC_E_CHANGED_MODE 0x80010106）可继续使用。
    return hr == 0


def com_uninitialize() -> None:
    try:
        _ole().CoUninitialize()
    except Exception:
        pass


def _create_enumerator() -> int:
    ole = _ole()
    ole.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, ctypes.c_uint32,
                                     ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    ole.CoCreateInstance.restype = ctypes.c_long
    clsid = _GUID.from_uuid(CLSID_MMDEVICE_ENUMERATOR)
    iid = _GUID.from_uuid(IID_IMMDEVICE_ENUMERATOR)
    ptr = ctypes.c_void_p()
    hr = ole.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid), ctypes.byref(ptr))
    _check(hr, "CoCreateInstance(IMMDeviceEnumerator)")
    return int(ptr.value or 0)


def _task_free(ptr) -> None:
    try:
        _ole().CoTaskMemFree(ctypes.c_void_p(ptr))
    except Exception:
        pass


def _device_name(device: int) -> str:
    store = ctypes.c_void_p()
    try:
        _check(_call(device, 4, ctypes.c_long, (ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)),
                     STGM_READ, ctypes.byref(store)), "IMMDevice.OpenPropertyStore")
        pv = _PROPVARIANT()
        key = _PROPERTYKEY(fmtid=_GUID.from_uuid(PKEY_DEVICE_FRIENDLY_NAME[0]),
                           pid=PKEY_DEVICE_FRIENDLY_NAME[1])
        _check(_call(int(store.value), 5, ctypes.c_long,
                     (ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT)),
                     ctypes.byref(key), ctypes.byref(pv)), "IPropertyStore.GetValue")
        if pv.vt == VT_LPWSTR and pv.union[0]:
            name = ctypes.wstring_at(pv.union[0])
        else:
            name = ""
        if pv.vt != 0:
            try:
                _ole().PropVariantClear(ctypes.byref(pv))
            except Exception:
                pass
        return name or "未命名音频端点"
    finally:
        _release(store)


def _device_id(device: int) -> str:
    out = ctypes.c_void_p()
    hr = _call(device, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(out))
    if hr != 0 or not out.value:
        return ""
    try:
        return str(ctypes.wstring_at(out.value))
    finally:
        _task_free(out)


def _default_device(enumerator: int, flow: int) -> int:
    ptr = ctypes.c_void_p()
    hr = _call(enumerator, 4, ctypes.c_long,
               (ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
               flow, 0, ctypes.byref(ptr))
    if hr != 0:
        return 0
    return int(ptr.value or 0)


def list_endpoints(flow: Optional[int] = None) -> list[WasapiEndpoint]:
    """枚举活动端点。flow=0 播放（内录回环），1 录音（麦克风），None 两者。"""
    own = com_initialize()
    enum = 0
    collection = 0
    default_ids: dict[int, str] = {}
    try:
        enum = _create_enumerator()
        for f in ((E_RENDER, E_CAPTURE) if flow is None else (flow,)):
            dp = _default_device(enum, f)
            if dp:
                try:
                    default_ids[f] = _device_id(dp)
                finally:
                    _release(dp)
        out: list[WasapiEndpoint] = []
        for f in ((E_RENDER, E_CAPTURE) if flow is None else (flow,)):
            coll = ctypes.c_void_p()
            hr = _call(enum, 3, ctypes.c_long,
                       (ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
                       f, DEVICE_STATE_ACTIVE, ctypes.byref(coll))
            if hr != 0 or not coll.value:
                continue
            try:
                count = ctypes.c_uint32()
                _call(int(coll.value), 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_uint32),), ctypes.byref(count))
                for i in range(int(count.value)):
                    dev = ctypes.c_void_p()
                    hr = _call(int(coll.value), 4, ctypes.c_long, (ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)),
                               i, ctypes.byref(dev))
                    if hr != 0 or not dev.value:
                        continue
                    try:
                        did = _device_id(int(dev.value))
                        name = _device_name(int(dev.value))
                        out.append(WasapiEndpoint(
                            id=did, name=name, dataflow="capture" if f == E_CAPTURE else "render",
                            is_default=bool(default_ids.get(f) and did == default_ids.get(f)),
                            sample_rate=48000, channels=1 if f == E_CAPTURE else 2))
                    finally:
                        _release(dev)
            finally:
                _release(coll)
        out.sort(key=lambda e: (e.dataflow, not e.is_default, e.name.lower()))
        return out
    except WasapiError:
        raise
    except Exception as exc:  # pragma: no cover - COM 异常
        raise WasapiError(f"枚举 WASAPI 端点失败：{exc}") from exc
    finally:
        if enum:
            _release(enum)
        if collection:
            _release(collection)
        if own:
            com_uninitialize()


def _parse_wave_format(ptr: int) -> WaveFormat:
    wf = ctypes.cast(ptr, ctypes.POINTER(_WAVEFORMATEX)).contents
    tag = int(wf.wFormatTag)
    bits = int(wf.wBitsPerSample)
    if tag == WAVE_FORMAT_EXTENSIBLE and int(wf.cbSize) >= 22:
        ext = ctypes.cast(ptr, ctypes.POINTER(_WAVEFORMATEXTENSIBLE)).contents
        raw = bytes(ctypes.string_at(ctypes.byref(ext.SubFormat), 16))
        sub = uuid.UUID(bytes_le=raw)
        # KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = 00000003-0000-0010-8000-00aa00389b71
        if str(sub).lower() == "00000003-0000-0010-8000-00aa00389b71":
            tag = WAVE_FORMAT_IEEE_FLOAT
        elif str(sub).lower() == "00000001-0000-0010-8000-00aa00389b71":
            tag = WAVE_FORMAT_PCM
        else:
            tag = WAVE_FORMAT_PCM
    if tag not in (WAVE_FORMAT_PCM, WAVE_FORMAT_IEEE_FLOAT):
        raise WasapiError(f"不支持的 WASAPI 采样格式 tag={tag}")
    if bits not in (16, 24, 32):
        raise WasapiError(f"不支持的位深：{bits}")
    return WaveFormat(tag=tag, channels=max(1, int(wf.nChannels)), rate=int(wf.nSamplesPerSec),
                      bits=bits, block_align=max(1, int(wf.nBlockAlign)),
                      is_float=(tag == WAVE_FORMAT_IEEE_FLOAT))


# --------------------------------------------------------------------------- PCM 转换
def _samples_to_mono_pcm16(data: bytes, fmt: WaveFormat) -> bytes:
    """原生格式字节 → 单声道 int16 PCM（不改变采样率）。"""
    if not data:
        return b""
    step = max(1, fmt.bits // 8)
    frame = fmt.block_align if fmt.block_align >= step * fmt.channels else step * fmt.channels
    usable = (len(data) // frame) * frame
    if usable <= 0:
        return b""
    out = bytearray((usable // frame) * 2)
    channels = fmt.channels
    pos = 0
    for off in range(0, usable, frame):
        total = 0.0
        for ch in range(channels):
            p = off + ch * step
            if fmt.is_float and fmt.bits == 32:
                val = ctypes.c_float.from_buffer_copy(data[p:p + 4]).value
            elif fmt.bits == 16:
                val = int.from_bytes(data[p:p + 2], "little", signed=True) / 32768.0
            elif fmt.bits == 24:
                val = int.from_bytes(data[p:p + 3], "little", signed=True) / 8388608.0
            else:  # 32 位 PCM
                val = int.from_bytes(data[p:p + 4], "little", signed=True) / 2147483648.0
            total += val
        mono = max(-1.0, min(1.0, total / channels))
        sample = max(-32768, min(32767, int(round(mono * 32767.0))))
        out[pos:pos + 2] = sample.to_bytes(2, "little", signed=True)
        pos += 2
    return bytes(out)


def _resample(pcm: bytes, src_rate: int, dst_rate: int, state=None) -> tuple[bytes, object]:
    if src_rate == dst_rate or not pcm:
        return pcm, state
    try:
        import audioop
        return audioop.ratecv(pcm, 2, 1, src_rate, dst_rate, state)
    except Exception:
        # 兜底：线性插值（纯 Python）
        import array
        arr = array.array("h")
        arr.frombytes(pcm)
        if not arr:
            return b"", state
        ratio = src_rate / float(dst_rate)
        n_out = max(1, int(len(arr) / ratio))
        res = array.array("h", [0]) * n_out
        for i in range(n_out):
            src = i * ratio
            j = int(src)
            frac = src - j
            a = arr[min(j, len(arr) - 1)]
            b = arr[min(j + 1, len(arr) - 1)]
            res[i] = int(a + (b - a) * frac)
        return res.tobytes(), state


# --------------------------------------------------------------------------- 流对象
class WasapiStream:
    """一个打开的 WASAPI 采集流（麦克风或系统内录回环）。"""

    def __init__(self, *, endpoint_id: str = "", loopback: bool = False,
                 target_rate: int = TARGET_RATE, buffer_ms: int = 200):
        self.endpoint_id = str(endpoint_id or "")
        self.loopback = bool(loopback)
        self.target_rate = int(target_rate)
        self.buffer_ms = max(50, int(buffer_ms))
        self._own_com = False
        self._enum = 0
        self._device = 0
        self._client = 0
        self._capture = 0
        self._mix_ptr = 0
        self.fmt: Optional[WaveFormat] = None
        self.closed = False

    def open(self) -> "WasapiStream":
        self._own_com = com_initialize()
        try:
            self._enum = _create_enumerator()
            if self.endpoint_id:
                dev = ctypes.c_void_p()
                hr = _call(self._enum, 5, ctypes.c_long,
                           (ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)),
                           self.endpoint_id, ctypes.byref(dev))
                _check(hr, "IMMDeviceEnumerator.GetDevice")
                self._device = int(dev.value or 0)
            else:
                flow = E_RENDER if self.loopback else E_CAPTURE
                self._device = _default_device(self._enum, flow)
                if not self._device:
                    raise WasapiError("找不到默认音频端点")
            self._init_client()
            return self
        except Exception:
            self.close()
            raise

    def _init_client(self) -> None:
        iid = _GUID.from_uuid(IID_IAUDIO_CLIENT)
        client = ctypes.c_void_p()
        hr = _call(self._device, 3, ctypes.c_long,
                   (ctypes.POINTER(_GUID), ctypes.c_uint32, ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p)),
                   ctypes.byref(iid), CLSCTX_ALL, None, ctypes.byref(client))
        _check(hr, "IMMDevice.Activate(IAudioClient)")
        self._client = int(client.value or 0)
        mix = ctypes.c_void_p()
        _check(_call(self._client, 8, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(mix)),
               "IAudioClient.GetMixFormat")
        self._mix_ptr = int(mix.value or 0)
        self.fmt = _parse_wave_format(self._mix_ptr)
        flags = AUDCLNT_STREAMFLAGS_LOOPBACK if self.loopback else 0
        hns = int(self.buffer_ms * 10_000)
        _check(_call(self._client, 3, ctypes.c_long,
                     (ctypes.c_int, ctypes.c_uint32, ctypes.c_int64, ctypes.c_int64, ctypes.c_void_p),
                     AUDCLNT_SHAREMODE_SHARED, flags, hns, 0, self._mix_ptr),
               "IAudioClient.Initialize")
        ciid = _GUID.from_uuid(IID_IAUDIO_CAPTURE_CLIENT)
        cap = ctypes.c_void_p()
        _check(_call(self._client, 14, ctypes.c_long,
                     (ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)),
                     ctypes.byref(ciid), ctypes.byref(cap)), "IAudioClient.GetService(IAudioCaptureClient)")
        self._capture = int(cap.value or 0)
        _check(_call(self._client, 10, ctypes.c_long, ()), "IAudioClient.Start")

    def _drain_available(self) -> bytes:
        """读取当前所有可用数据包，返回原生格式字节（可能为空）。"""
        chunks: list[bytes] = []
        if not self._capture:
            return b""
        packet = ctypes.c_uint32()
        while True:
            hr = _call(self._capture, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_uint32),), ctypes.byref(packet))
            if hr != 0 or int(packet.value) == 0:
                break
            data = ctypes.c_void_p()
            frames = ctypes.c_uint32()
            flags = ctypes.c_uint32()
            devpos = ctypes.c_uint64()
            qpc = ctypes.c_uint64()
            hr = _call(self._capture, 3, ctypes.c_long,
                       (ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
                        ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint64),
                        ctypes.POINTER(ctypes.c_uint64)),
                       ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags),
                       ctypes.byref(devpos), ctypes.byref(qpc))
            if hr != 0:
                break
            try:
                n = int(frames.value)
                if n > 0 and self.fmt is not None:
                    if int(flags.value) & AUDCLNT_BUFFERFLAGS_SILENT or not data.value:
                        chunks.append(b"\x00" * (n * self.fmt.block_align))
                    else:
                        chunks.append(ctypes.string_at(data.value, n * self.fmt.block_align))
            finally:
                _call(self._capture, 4, ctypes.c_long, (ctypes.c_uint32,), frames)
        return b"".join(chunks)

    def read_pcm16(self, block_frames: int, *, timeout_s: float = 2.0) -> bytes:
        """读取约 block_frames（目标采样率）个单声道 16 位采样；内部处理下混与重采样状态。"""
        if self.closed or self.fmt is None:
            raise WasapiError("流未打开或已关闭")
        if not hasattr(self, "_resample_state"):
            self._resample_state = None
            self._pcm_buf = bytearray()
            self._last_drain = 0.0
        need_bytes = max(1, int(block_frames)) * 2
        deadline = time.monotonic() + max(0.05, timeout_s)
        while len(self._pcm_buf) < need_bytes and time.monotonic() < deadline:
            raw = self._drain_available()
            now = time.monotonic()
            if raw:
                mono = _samples_to_mono_pcm16(raw, self.fmt)
                pcm, self._resample_state = _resample(mono, self.fmt.rate, self.target_rate, self._resample_state)
                self._pcm_buf.extend(pcm)
                self._last_drain = now
            elif now - getattr(self, "_last_drain", 0.0) > 0.05:
                time.sleep(0.005)
            else:
                time.sleep(0.005)
        if len(self._pcm_buf) >= need_bytes:
            out = bytes(self._pcm_buf[:need_bytes])
            del self._pcm_buf[:need_bytes]
            return out
        # 超时/无活动播放流：WASAPI 回环不会产出数据包，补一块静音保持实时节拍
        out = bytes(self._pcm_buf)
        self._pcm_buf.clear()
        if not out:
            return b"\x00" * need_bytes
        if len(out) < need_bytes:
            out += b"\x00" * (need_bytes - len(out))
        return out

    def iter_pcm16(self, stop_event=None, *, block_ms: int = 100) -> Iterator[bytes]:
        try:
            self.open()
            block_frames = max(160, int(self.target_rate * max(10, block_ms) / 1000))
            while not (stop_event is not None and stop_event.is_set()):
                pcm = self.read_pcm16(block_frames, timeout_s=max(0.5, block_ms / 1000.0 * 2))
                if pcm:
                    yield pcm
        finally:
            self.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._client:
            try:
                _call(self._client, 11, ctypes.c_long, ())
            except Exception:
                pass
        for name in ("_capture", "_client"):
            p = getattr(self, name, 0)
            if p:
                _release(p)
                setattr(self, name, 0)
        if self._device:
            _release(self._device)
            self._device = 0
        if self._enum:
            _release(self._enum)
            self._enum = 0
        if self._mix_ptr:
            _task_free(self._mix_ptr)
            self._mix_ptr = 0
        if self._own_com:
            com_uninitialize()
            self._own_com = False


def status() -> dict:
    """供 doctor / 设置界面展示的自研 WASAPI 状态。"""
    if not _available():
        return {"available": False, "platform": sys.platform, "endpoints": [], "error": "仅 Windows 可用"}
    try:
        eps = list_endpoints()
        return {"available": True, "platform": sys.platform,
                "render": [e.__dict__ for e in eps if e.dataflow == "render"],
                "capture": [e.__dict__ for e in eps if e.dataflow == "capture"],
                "endpoints": [e.__dict__ for e in eps], "error": None}
    except Exception as exc:
        return {"available": False, "platform": sys.platform, "endpoints": [], "error": str(exc)}