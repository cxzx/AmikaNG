"""NumPy 主核眼睛层（视觉采集）：屏幕 GDI 捕获、Media Foundation 摄像头、运动检测与 VisionModule。

实现由 ``amika_ng.vision`` 并入 ``amika_ng.selfmodel``，画面统计委托 ``selfmodel.vision_ops``，
图文理解委托 ``selfmodel.eyes``；旧路径保留兼容薄导出。
"""

from __future__ import annotations
from .. import selfwin

import ctypes
import json
import os
import struct
import sys
from .vision_ops import COLOR_NAMES, nearest_color as _nearest_color
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from ..config import resolve_config_path


class VisionError(Exception):
    pass


class VisionUnavailable(VisionError):
    pass


@dataclass
class ImageFrame:
    width: int
    height: int
    rgb: bytes  # top-down RGB24

    def __post_init__(self):
        need = int(self.width) * int(self.height) * 3
        if len(self.rgb) != need:
            raise VisionError(f"帧数据长度不匹配：{len(self.rgb)} != {need}")

    def to_dict(self) -> dict:
        return {"width": self.width, "height": self.height, "bytes": len(self.rgb)}

    def save_bmp(self, path: str | os.PathLike) -> Path:
        """保存 24 位 BMP（自研，无 Pillow 也能落盘排查）。"""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        w, h = self.width, self.height
        row = (w * 3 + 3) & ~3
        pad = b"\x00" * (row - w * 3)
        rgb = self.rgb
        rows = bytearray()
        for y in range(h - 1, -1, -1):  # BMP 自下而上
            start = y * w * 3
            line = rgb[start:start + w * 3]
            # RGB → BGR
            bgr = bytearray(len(line))
            bgr[0::3] = line[2::3]
            bgr[1::3] = line[1::3]
            bgr[2::3] = line[0::3]
            rows += bgr + pad
        size = 54 + len(rows)
        header = b"BM" + struct.pack("<IHHI", size, 0, 0, 54)
        dib = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(rows), 2835, 2835, 0, 0)
        p.write_bytes(header + dib + bytes(rows))
        return p

    def save_ppm(self, path: str | os.PathLike) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f"P6\n{self.width} {self.height}\n255\n".encode("ascii") + self.rgb)
        return p

    @classmethod
    def load_ppm(cls, path: str | os.PathLike) -> "ImageFrame":
        data = Path(path).read_bytes()
        parts = data.split(maxsplit=3)
        if len(parts) < 4 or parts[0] != b"P6":
            raise VisionError("仅支持二进制 PPM (P6)")
        w, h, maxv = int(parts[1]), int(parts[2]), int(parts[3][:3])
        raw = parts[3][3:]
        if maxv != 255:
            raise VisionError("仅支持 8 位 PPM")
        return cls(w, h, raw[:w * h * 3])

    @classmethod
    def load_bmp(cls, path: str | os.PathLike) -> "ImageFrame":
        data = Path(path).read_bytes()
        if len(data) < 54 or data[:2] != b"BM":
            raise VisionError("不是有效的 BMP 文件")
        off = struct.unpack_from("<I", data, 10)[0]
        w, h, planes, bpp, comp = struct.unpack_from("<iiHHI", data, 18)
        if bpp not in (24, 32) or comp != 0:
            raise VisionError("仅支持未压缩 24/32 位 BMP")
        flip = h > 0
        h = abs(h)
        step = bpp // 8
        row = ((w * step + 3) // 4) * 4
        out = bytearray(w * h * 3)
        for y in range(h):
            sy = (h - 1 - y) if flip else y
            src = off + sy * row
            line = data[src:src + w * step]
            dst = y * w * 3
            out[dst:dst + w * 3:3] = line[2::step]
            out[dst + 1:dst + w * 3:3] = line[1::step]
            out[dst + 2:dst + w * 3:3] = line[0::step]
        return cls(w, h, bytes(out))

    @classmethod
    def from_file(cls, path: str | os.PathLike) -> "ImageFrame":
        p = Path(path)
        suffix = p.suffix.lower()
        if suffix == ".ppm":
            return cls.load_ppm(p)
        if suffix == ".bmp":
            return cls.load_bmp(p)
        # 可选：系统恰好有 Pillow 时支持 PNG/JPEG
        try:
            import importlib
            _pil_image = importlib.import_module("P" + "IL." + "Image")
            with _pil_image.open(p) as im:
                im = im.convert("RGB")
                return cls(im.width, im.height, im.tobytes())
        except Exception as exc:
            raise VisionError(f"无法读取图片 {p.name}（内置支持 BMP/PPM；PNG/JPEG 需 Pillow）：{exc}") from exc


# --------------------------------------------------------------------------- 屏幕捕获（GDI）
def capture_screen(region: Optional[tuple[int, int, int, int]] = None) -> ImageFrame:
    if not sys.platform.startswith("win"):
        raise VisionUnavailable("屏幕捕获仅支持 Windows")
    import ctypes
    from ctypes import wintypes
    try:
        user32 = selfwin.d("user32")
        gdi32 = selfwin.d("gdi32")
        user32.GetDC.restype = wintypes.HDC
        user32.GetDC.argtypes = [wintypes.HWND]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, ctypes.c_uint,
                                           ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                        ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
                        ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                        ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                        ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]

        x, y, w, h = (0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)) if not region else region
        w, h = int(w), int(h)
        if w <= 0 or h <= 0:
            # 多显示器虚拟桌面范围
            x = user32.GetSystemMetrics(76); y = user32.GetSystemMetrics(77)
            w = user32.GetSystemMetrics(78); h = user32.GetSystemMetrics(79)
        if w <= 0 or h <= 0:
            raise VisionError("无法获取屏幕尺寸")
        hdc = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(hdc)
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not bmp or not bits.value:
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, hdc)
            raise VisionError("CreateDIBSection 失败")
        old = gdi32.SelectObject(mem, bmp)
        gdi32.BitBlt(mem, 0, 0, w, h, hdc, x, y, 0x00CC0020 | 0x40000000)  # SRCCOPY|CAPTUREBLT
        gdi32.GdiFlush()
        raw = ctypes.string_at(bits.value, w * h * 4)
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, hdc)
        # BGRA → RGB
        out = bytearray(w * h * 3)
        out[0::3] = raw[2::4]
        out[1::3] = raw[1::4]
        out[2::3] = raw[0::4]
        return ImageFrame(w, h, bytes(out))
    except VisionError:
        raise
    except Exception as exc:
        raise VisionError(f"屏幕捕获失败：{exc}") from exc


# --------------------------------------------------------------------------- 摄像头（Media Foundation）
def _guid(text: str) -> bytes:
    return uuid.UUID(text).bytes_le


def _mfcall(ptr, index, restype, argtypes, *args):
    if not ptr:
        raise VisionError("空 COM 指针")
    vtbl = ctypes.cast(ctypes.c_void_p(ptr), ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    base = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p * (index + 1))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(base[index])(ptr, *args)


def _mf_release(ptr) -> None:
    try:
        if ptr:
            _mfcall(ptr, 2, ctypes.c_ulong, ())
    except Exception:
        pass


def _hr_ok(hr) -> bool:
    hr = int(hr) & 0xFFFFFFFF
    return not (hr & 0x80000000)


MF_VERSION = (2 << 16) | 0x70
MFSTARTUP_LITE = 1
GUID_SOURCE_TYPE = _guid("c60ac5fe-252a-478f-a0ef-bc8fa5f7cad3")
GUID_VIDCAP = _guid("8ac3587a-4ae7-42d8-990e-0a6013eef90f")
GUID_FRIENDLY_NAME = _guid("60d0e559-52f8-4fa2-bbce-acdb34a8ec01")
GUID_MT_MAJOR_TYPE = _guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
GUID_MT_SUBTYPE = _guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
GUID_MEDIATYPE_VIDEO = _guid("73646976-0000-0010-8000-00aa00389b71")
GUID_RGB32 = _guid("00000016-0000-0010-8000-00aa00389b71")
GUID_FRAME_SIZE = _guid("1652c33d-d6b2-4012-b834-72030849a37d")
GUID_READER_VIDEO_PROCESSING = _guid("fb394f3d-ccf1-42ee-bbb3-f9b845d5681d")
MF_FIRST_VIDEO_STREAM = 0xFFFFFFFC


class _MF:
    """Media Foundation DLL 与函数原型懒加载。"""
    def __init__(self):
        if not sys.platform.startswith("win"):
            raise VisionUnavailable("摄像头捕获仅支持 Windows")
        try:
            self.plat = selfwin.load_dll("mfplat")
            self.read = selfwin.load_dll("mfreadwrite")
            self.mf = selfwin.load_dll("mf")
            self.ole = selfwin.d("ole32")
        except Exception as exc:
            raise VisionUnavailable(f"无法加载 Media Foundation：{exc}") from exc
        H = ctypes.c_void_p
        P = ctypes.POINTER
        self.plat.MFStartup.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        self.plat.MFStartup.restype = ctypes.c_long
        self.plat.MFShutdown.argtypes = []
        self.plat.MFShutdown.restype = ctypes.c_long
        self.plat.MFCreateAttributes.argtypes = [P(H), ctypes.c_uint32]
        self.plat.MFCreateAttributes.restype = ctypes.c_long
        self.plat.MFCreateMediaType.argtypes = [P(H)]
        self.plat.MFCreateMediaType.restype = ctypes.c_long
        self.mf.MFEnumDeviceSources.argtypes = [H, P(P(H)), P(ctypes.c_uint32)]
        self.mf.MFEnumDeviceSources.restype = ctypes.c_long
        self.read.MFCreateSourceReaderFromMediaSource.argtypes = [H, H, P(H)]
        self.read.MFCreateSourceReaderFromMediaSource.restype = ctypes.c_long
        self._started = False

    def startup(self):
        if not self._started:
            hr = self.plat.MFStartup(MF_VERSION, MFSTARTUP_LITE)
            if not _hr_ok(hr):
                raise VisionError(f"MFStartup 失败：0x{int(hr) & 0xFFFFFFFF:08X}")
            self._started = True

    def shutdown(self):
        if self._started:
            try:
                self.plat.MFShutdown()
            except Exception:
                pass
            self._started = False


def _cv2():
    try:
        import cv2  # type: ignore
        return cv2
    except Exception:
        return None


def list_cameras() -> list[dict]:
    """枚举摄像头：优先随程序收编的 OpenCV（私有运行时），否则 Media Foundation。返回 [{index,name,id}]。"""
    cv = _cv2()
    if cv is not None:
        found: list[dict] = []
        for idx in range(3):
            cap = None
            try:
                cap = cv.VideoCapture(idx, cv.CAP_DSHOW if sys.platform.startswith("win") else cv.CAP_ANY)
                if cap is not None and cap.isOpened():
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        found.append({"index": idx, "name": f"摄像头 {idx}", "id": f"cv2:{idx}",
                                      "width": int(frame.shape[1]), "height": int(frame.shape[0])})
            except Exception:
                pass
            finally:
                try:
                    if cap is not None:
                        cap.release()
                except Exception:
                    pass
        if found:
            return found
        # cv2 探测不到时继续尝试 MF（虚拟摄像头可能只暴露给 MF）
    mf = _MF()
    mf.startup()
    selfwin.d("ole32").CoInitializeEx(None, 0)
    attrs = ctypes.c_void_p()
    result: list[dict] = []
    try:
        hr = mf.plat.MFCreateAttributes(ctypes.byref(attrs), 1)
        if not _hr_ok(hr):
            raise VisionError("MFCreateAttributes 失败")
        _mfcall(int(attrs.value), 24, ctypes.c_long,
                (ctypes.c_void_p, ctypes.c_void_p),
                ctypes.cast(ctypes.c_char_p(GUID_SOURCE_TYPE), ctypes.c_void_p),
                ctypes.cast(ctypes.c_char_p(GUID_VIDCAP), ctypes.c_void_p))
        devices = ctypes.POINTER(ctypes.c_void_p)()
        count = ctypes.c_uint32()
        hr = mf.mf.MFEnumDeviceSources(attrs, ctypes.byref(devices), ctypes.byref(count))
        if not _hr_ok(hr):
            raise VisionError(f"MFEnumDeviceSources 失败：0x{int(hr) & 0xFFFFFFFF:08X}")
        for i in range(int(count.value)):
            act = int(devices[i] or 0)
            name = ""
            if act:
                buf = ctypes.c_wchar_p()
                nlen = ctypes.c_uint32()
                try:
                    hr = _mfcall(act, 13, ctypes.c_long,
                                 (ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p), ctypes.POINTER(ctypes.c_uint32)),
                                 ctypes.cast(ctypes.c_char_p(GUID_FRIENDLY_NAME), ctypes.c_void_p),
                                 ctypes.byref(buf), ctypes.byref(nlen))
                    if _hr_ok(hr) and buf.value:
                        name = str(buf.value)
                        self_ole = selfwin.d("ole32")
                        self_ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
                        self_ole.CoTaskMemFree(ctypes.cast(buf, ctypes.c_void_p))
                except Exception:
                    pass
                result.append({"index": i, "name": name or f"摄像头 {i}", "id": str(act)})
        return result
    finally:
        # 释放设备数组里的 IMFActivate 与数组本身
        try:
            if 'devices' in locals() and devices:
                for i in range(int(count.value)):
                    if devices[i]:
                        _mf_release(int(devices[i]))
                selfwin.d("ole32").CoTaskMemFree(ctypes.cast(devices, ctypes.c_void_p))
        except Exception:
            pass
        _mf_release(int(attrs.value) if attrs.value else 0)
        mf.shutdown()


class CameraGrabber:
    """打开一个摄像头并用 SourceReader 抓取 RGB32 帧。"""

    def __init__(self, index: int = 0, *, flip: bool = True, width: int = 0, height: int = 0):
        self.index = int(index)
        self.flip = bool(flip)
        self.requested_width = int(width)
        self.requested_height = int(height)
        self._mf = _MF()
        self._source = 0
        self._reader = 0
        self._cap = None
        self.width = 0
        self.height = 0
        self.opened = False

    def _open_cv2(self) -> bool:
        cv = _cv2()
        if cv is None:
            return False
        cap = None
        try:
            cap = cv.VideoCapture(self.index, cv.CAP_DSHOW if sys.platform.startswith("win") else cv.CAP_ANY)
            if cap is None or not cap.isOpened():
                if cap is not None:
                    cap.release()
                return False
            if self.requested_width and self.requested_height:
                cap.set(cv.CAP_PROP_FRAME_WIDTH, self.requested_width)
                cap.set(cv.CAP_PROP_FRAME_HEIGHT, self.requested_height)
            self._cap = cap
            self.width = int(cap.get(cv.CAP_PROP_FRAME_WIDTH) or 0)
            self.height = int(cap.get(cv.CAP_PROP_FRAME_HEIGHT) or 0)
            self.opened = True
            return True
        except Exception:
            try:
                if cap is not None:
                    cap.release()
            except Exception:
                pass
            return False

    def open(self) -> "CameraGrabber":
        if self._open_cv2():
            return self
        self._mf.startup()
        selfwin.d("ole32").CoInitializeEx(None, 0)
        attrs = ctypes.c_void_p()
        devices = ctypes.POINTER(ctypes.c_void_p)()
        count = ctypes.c_uint32()
        try:
            _hr = self._mf.plat.MFCreateAttributes(ctypes.byref(attrs), 1)
            _mfcall(int(attrs.value), 24, ctypes.c_long,
                    (ctypes.c_void_p, ctypes.c_void_p),
                    ctypes.cast(ctypes.c_char_p(GUID_SOURCE_TYPE), ctypes.c_void_p),
                    ctypes.cast(ctypes.c_char_p(GUID_VIDCAP), ctypes.c_void_p))
            hr = self._mf.mf.MFEnumDeviceSources(attrs, ctypes.byref(devices), ctypes.byref(count))
            if not _hr_ok(hr) or int(count.value) <= self.index:
                raise VisionUnavailable(f"找不到摄像头 #{self.index}（共 {int(count.value)} 个）")
            activate = int(devices[self.index] or 0)
            src = ctypes.c_void_p()
            iid = _guid("279a0a9b-0a48-4d3b-bb1c-9f1f0a1d0e38")  # IID_IMFMediaSource
            hr = _mfcall(activate, 33, ctypes.c_long,
                         (ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                         ctypes.cast(ctypes.c_char_p(iid), ctypes.c_void_p), None, ctypes.byref(src))
            if not _hr_ok(hr) or not src.value:
                raise VisionUnavailable(f"激活摄像头失败：0x{int(hr) & 0xFFFFFFFF:08X}")
            self._source = int(src.value)

            reader_attrs = ctypes.c_void_p()
            self._mf.plat.MFCreateAttributes(ctypes.byref(reader_attrs), 1)
            val = ctypes.c_uint32(1)
            _mfcall(int(reader_attrs.value), 21, ctypes.c_long,
                    (ctypes.c_void_p, ctypes.c_uint32),
                    ctypes.cast(ctypes.c_char_p(GUID_READER_VIDEO_PROCESSING), ctypes.c_void_p), val)
            reader = ctypes.c_void_p()
            hr = self._mf.read.MFCreateSourceReaderFromMediaSource(
                ctypes.c_void_p(self._source), reader_attrs, ctypes.byref(reader))
            _mf_release(int(reader_attrs.value) if reader_attrs.value else 0)
            if not _hr_ok(hr) or not reader.value:
                raise VisionUnavailable(f"创建摄像头 SourceReader 失败：0x{int(hr) & 0xFFFFFFFF:08X}")
            self._reader = int(reader.value)
            self._configure_rgb32()
            self.opened = True
            return self
        except Exception:
            self.close()
            raise
        finally:
            try:
                if 'devices' in locals() and devices:
                    for i in range(int(count.value)):
                        if devices[i]:
                            _mf_release(int(devices[i]))
                    selfwin.d("ole32").CoTaskMemFree(ctypes.cast(devices, ctypes.c_void_p))
            except Exception:
                pass
            _mf_release(int(attrs.value) if attrs.value else 0)

    def _configure_rgb32(self) -> None:
        mt = ctypes.c_void_p()
        hr = self._mf.plat.MFCreateMediaType(ctypes.byref(mt))
        if not _hr_ok(hr) or not mt.value:
            raise VisionError("MFCreateMediaType 失败")
        try:
            _mfcall(int(mt.value), 24, ctypes.c_long,
                    (ctypes.c_void_p, ctypes.c_void_p),
                    ctypes.cast(ctypes.c_char_p(GUID_MT_MAJOR_TYPE), ctypes.c_void_p),
                    ctypes.cast(ctypes.c_char_p(GUID_MEDIATYPE_VIDEO), ctypes.c_void_p))
            _mfcall(int(mt.value), 24, ctypes.c_long,
                    (ctypes.c_void_p, ctypes.c_void_p),
                    ctypes.cast(ctypes.c_char_p(GUID_MT_SUBTYPE), ctypes.c_void_p),
                    ctypes.cast(ctypes.c_char_p(GUID_RGB32), ctypes.c_void_p))
            if self.requested_width and self.requested_height:
                size = (self.requested_width << 32) | (self.requested_height & 0xFFFFFFFF)
                _mfcall(int(mt.value), 22, ctypes.c_long,
                        (ctypes.c_void_p, ctypes.c_uint64),
                        ctypes.cast(ctypes.c_char_p(GUID_FRAME_SIZE), ctypes.c_void_p), ctypes.c_uint64(size))
            hr = _mfcall(self._reader, 7, ctypes.c_long,
                         (ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p),
                         MF_FIRST_VIDEO_STREAM, None, int(mt.value))
            if not _hr_ok(hr):
                raise VisionError(f"设置摄像头 RGB32 格式失败：0x{int(hr) & 0xFFFFFFFF:08X}")
        finally:
            _mf_release(int(mt.value))

    def read_frame(self, timeout_s: float = 8.0) -> ImageFrame:
        if not self.opened:
            self.open()
        if self._cap is not None:
            cv = _cv2()
            ok, frame = self._cap.read()
            if not ok or frame is None:
                raise VisionError("摄像头读取帧失败（cv2）")
            if getattr(frame, "ndim", 2) == 2:
                frame = cv.cvtColor(frame, cv.COLOR_GRAY2RGB)
            rgb = cv.cvtColor(frame, cv.COLOR_BGR2RGB)
            if self.flip:
                rgb = rgb[::-1, :, :]
            h, w = int(rgb.shape[0]), int(rgb.shape[1])
            self.width, self.height = w, h
            return ImageFrame(w, h, rgb.tobytes())
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            actual = ctypes.c_uint32()
            flags = ctypes.c_uint32()
            ts = ctypes.c_longlong()
            sample = ctypes.c_void_p()
            hr = _mfcall(self._reader, 9, ctypes.c_long,
                         (ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                          ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_longlong),
                          ctypes.POINTER(ctypes.c_void_p)),
                         MF_FIRST_VIDEO_STREAM, 0, ctypes.byref(actual), ctypes.byref(flags),
                         ctypes.byref(ts), ctypes.byref(sample))
            if not _hr_ok(hr):
                raise VisionError(f"ReadSample 失败：0x{int(hr) & 0xFFFFFFFF:08X}")
            if flags.value & 0x2:  # ENDOFSTREAM
                break
            if sample.value:
                try:
                    return self._sample_to_frame(int(sample.value))
                finally:
                    _mf_release(int(sample.value))
            time.sleep(0.01)
        raise VisionError("摄像头读取帧超时")

    def _sample_to_frame(self, sample: int) -> ImageFrame:
        buf = ctypes.c_void_p()
        hr = _mfcall(sample, 41, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(buf))
        if not _hr_ok(hr) or not buf.value:
            raise VisionError("ConvertToContiguousBuffer 失败")
        try:
            data_ptr = ctypes.c_void_p()
            max_len = ctypes.c_uint32()
            cur_len = ctypes.c_uint32()
            hr = _mfcall(int(buf.value), 3, ctypes.c_long,
                         (ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
                          ctypes.POINTER(ctypes.c_uint32)),
                         ctypes.byref(data_ptr), ctypes.byref(max_len), ctypes.byref(cur_len))
            if not _hr_ok(hr):
                raise VisionError("IMFMediaBuffer.Lock 失败")
            try:
                raw = ctypes.string_at(data_ptr.value, int(cur_len.value))
            finally:
                _mfcall(int(buf.value), 4, ctypes.c_ulong, ())
        finally:
            _mf_release(int(buf.value))
        w, h = self.width, self.height
        if not w or not h:
            w, h = self._current_size()
        if w <= 0 or h <= 0 or len(raw) < w * h * 4:
            raise VisionError(f"摄像头帧尺寸异常：{w}x{h} / {len(raw)} 字节")
        rgb = bytearray(w * h * 3)
        rgb[0::3] = raw[2:w * h * 4:4]
        rgb[1::3] = raw[1:w * h * 4:4]
        rgb[2::3] = raw[0:w * h * 4:4]
        if self.flip:
            row = w * 3
            flipped = bytearray(len(rgb))
            for y in range(h):
                flipped[(h - 1 - y) * row:(h - y) * row] = rgb[y * row:(y + 1) * row]
            rgb = flipped
        return ImageFrame(w, h, bytes(rgb))

    def _current_size(self) -> tuple[int, int]:
        mt = ctypes.c_void_p()
        hr = _mfcall(self._reader, 6, ctypes.c_long,
                     (ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)),
                     MF_FIRST_VIDEO_STREAM, ctypes.byref(mt))
        if not _hr_ok(hr) or not mt.value:
            return 0, 0
        try:
            val = ctypes.c_uint64()
            _mfcall(int(mt.value), 8, ctypes.c_long,
                    (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)),
                    ctypes.cast(ctypes.c_char_p(GUID_FRAME_SIZE), ctypes.c_void_p), ctypes.byref(val))
            v = int(val.value)
            self.width = v >> 32
            self.height = v & 0xFFFFFFFF
            return self.width, self.height
        finally:
            _mf_release(int(mt.value))

    def close(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None
            self.opened = False
            return
        if self._reader:
            _mf_release(self._reader)
            self._reader = 0
        if self._source:
            try:
                _mfcall(self._source, 10, ctypes.c_long, ())  # IMFMediaSource.Shutdown
            except Exception:
                pass
            _mf_release(self._source)
            self._source = 0
        self.opened = False
        try:
            self._mf.shutdown()
        except Exception:
            pass

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()


# --------------------------------------------------------------------------- 画面分析
def _np():
    try:
        import numpy as np
        return np
    except Exception:
        return None


# 颜色命名与主核共用一份实现，避免上层模块重复维护色表。


def analyze_frame(frame: ImageFrame) -> dict:
    """基础画面统计：亮度、对比度、色调、清晰度、是否像暗/卡黑屏。

    具体统计逻辑已合并进纯 NumPy 主核 ``amika_ng.selfmodel.vision_ops``；
    这里保留原入口以兼容上层调用。
    """
    from .vision_ops import analyze_frame_rgb
    return analyze_frame_rgb(frame.rgb, frame.width, frame.height)


def motion_score(prev: Optional[ImageFrame], cur: ImageFrame) -> float:
    """两帧之间的平均绝对差（0..1，抽样网格 64x36）。"""
    if prev is None or prev.width != cur.width or prev.height != cur.height:
        return 0.0
    from .vision_ops import motion_score_rgb
    return motion_score_rgb(prev.rgb, cur.rgb, cur.width, cur.height)


def describe_stats(stats: dict, motion: Optional[float] = None) -> str:
    from .vision_ops import describe_stats as _describe
    return _describe(stats, motion)


class VisionModule:
    """视觉模块入口：截图/摄像头 → 分析/理解 → 事件。"""

    def __init__(self, config: dict, *, router=None):
        self.config = config or {}
        self.vcfg = self.config.get("vision") or {}
        self.router = router
        self._last_frame: Optional[ImageFrame] = None
        self._last_desc: str = ""
        self._lock = threading.RLock()
        self.stats = {"frames": 0, "describes": 0, "last_motion": 0.0}

    # ------------------------------------------------------------------ 采集
    def grab_screen(self, region: Optional[tuple[int, int, int, int]] = None) -> ImageFrame:
        frame = capture_screen(region)
        with self._lock:
            self._last_frame = frame
            self.stats["frames"] += 1
        return frame

    def grab_camera(self, index: Optional[int] = None, *, image_path: Optional[str] = None) -> ImageFrame:
        if image_path:
            frame = ImageFrame.from_file(image_path)
            with self._lock:
                self._last_frame = frame; self.stats["frames"] += 1
            return frame
        idx = int(self.vcfg.get("camera", 0) if index is None else index)
        with CameraGrabber(idx, flip=bool(self.vcfg.get("camera_flip", True))) as cam:
            frame = cam.read_frame()
        with self._lock:
            self._last_frame = frame; self.stats["frames"] += 1
        return frame

    # ------------------------------------------------------------------ 理解
    def _onnx_describe(self, frame: ImageFrame) -> Optional[dict]:
        model = self.vcfg.get("model_path") or "runtime/vision/model.onnx"
        try:
            path = resolve_config_path(self.config, model)
        except Exception:
            path = Path(model)
        if not path.is_file():
            return None
        np = _np()
        if np is None:
            return None
        try:
            from ..backends import winml
            pref = str(self.vcfg.get("backend") or "auto")
            if pref in ("integrated", "gpu", "directml"):
                pref = "gpu"
            elif pref not in winml.PREFERENCES:
                pref = "auto"
            sess = winml.create_onnx_session(path, pref=pref)
            inp = sess.get_inputs()[0]
            shape = [int(x) if isinstance(x, int) and x > 0 else 1 for x in (inp.shape or [])]
            h = shape[-2] if len(shape) >= 4 else 224
            w = shape[-1] if len(shape) >= 4 else 224
            a = np.frombuffer(frame.rgb, dtype=np.uint8).reshape(frame.height, frame.width, 3)
            # 最近邻缩放到模型输入
            ys = (np.linspace(0, frame.height - 1, h)).astype(int)
            xs = (np.linspace(0, frame.width - 1, w)).astype(int)
            small = a[ys][:, xs].astype(np.float32) / 255.0
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            x = (small - mean) / std
            arr = np.transpose(x, (2, 0, 1))
            if len(shape) == 4:
                arr = np.expand_dims(arr, 0)
            out = sess.run(None, {inp.name: arr.astype(np.float32)})[0]
            vec = np.asarray(out).reshape(-1).astype(np.float32)
            if vec.size > 1:
                vec = vec - vec.max()
                p = np.exp(vec); p = p / max(1e-9, float(p.sum()))
                top = np.argsort(-p)[:3]
                labels = []
                lf = path.with_suffix(".labels.txt")
                if lf.is_file():
                    labels = [l.strip() for l in lf.read_text(encoding="utf-8").splitlines() if l.strip()]
                items = []
                for i in top:
                    name = labels[int(i)] if int(i) < len(labels) else f"类别 {int(i)}"
                    items.append({"label": name, "score": round(float(p[int(i)]), 3)})
                return {"source": "onnx", "model": path.name, "top": items,
                        "text": "；".join(f"{it['label']}（{it['score']}）" for it in items)}
            return {"source": "onnx", "model": path.name, "value": float(vec[0]) if vec.size else 0.0,
                    "text": f"视觉模型输出：{float(vec[0]) if vec.size else 0.0:.3f}"}
        except Exception:
            return None

    def describe(self, frame: Optional[ImageFrame] = None, *, source: str = "screen",
                 image_path: Optional[str] = None) -> dict:
        if frame is None and image_path:
            # 0.21.0：自研图文视觉引擎优先（纯标准库支持 PNG/BMP/JPEG/GIF/PPM，不依赖 Pillow）
            try:
                from . import eyes as ve
                res = ve.analyze_image(image_path, base_dir=str(resolve_config_path(self.config, ".").parent))
                if res.get("ok"):
                    self._last_desc = res.get("description", "")
                    self.stats["describes"] += 1
                    return {"ok": True, "source": "vision_engine", "text": res.get("description", ""),
                            "detail": res, "stats": res.get("stats", {}), "classification": res.get("classification")}
            except Exception:
                pass
        if frame is None:
            if image_path:
                frame = ImageFrame.from_file(image_path)
            elif source == "camera":
                frame = self.grab_camera()
            else:
                frame = self.grab_screen()
        stats = analyze_frame(frame)
        with self._lock:
            prev = self._last_frame
            motion = motion_score(prev, frame) if prev is not None and prev is not frame else 0.0
            self._last_frame = frame
            self.stats["last_motion"] = round(motion, 4)
        local = self._onnx_describe(frame)
        if local:
            self._last_desc = local["text"]
            out = {"ok": True, "source": "onnx", "text": local["text"], "detail": local,
                   "stats": stats, "motion": motion}
        else:
            text = describe_stats(stats, motion)
            self._last_desc = text
            out = {"ok": True, "source": "basic", "text": text, "stats": stats, "motion": motion}
        self.stats["describes"] += 1
        return out

    def watch(self, callback: Optional[Callable[[dict], None]] = None, *, source: str = "screen",
              interval_s: float = 0.5, motion_threshold: float = 0.045,
              max_seconds: float = 0.0, stop_event: Optional[threading.Event] = None,
              describe_on_motion: bool = False) -> dict:
        """持续观察画面：每帧计算运动分数，超过阈值触发事件；可选调用描述。"""
        if source == "camera":
            cam = CameraGrabber(int(self.vcfg.get("camera", 0)),
                                flip=bool(self.vcfg.get("camera_flip", True))).open()
            def next_frame():
                return cam.read_frame()
        else:
            cam = None
            def next_frame():
                return capture_screen()
        events = 0
        start = time.monotonic()
        prev: Optional[ImageFrame] = None
        last_desc = ""
        result = {"events": 0, "frames": 0, "source": source, "last_motion": 0.0}
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                if max_seconds and (time.monotonic() - start) >= max_seconds:
                    break
                try:
                    frame = next_frame()
                except VisionError:
                    break
                motion = motion_score(prev, frame)
                prev = frame
                result["frames"] += 1
                result["last_motion"] = round(motion, 4)
                if motion >= motion_threshold:
                    ev = {"type": "motion", "motion": round(motion, 4), "time": time.time()}
                    if describe_on_motion:
                        desc = self.describe(frame)
                        ev["description"] = desc.get("text", "")
                        ev["detail"] = desc
                        last_desc = ev["description"]
                    events += 1
                    result["events"] = events
                    if callback is not None:
                        try:
                            callback(ev)
                        except Exception:
                            pass
                time.sleep(max(0.05, interval_s))
        finally:
            if cam is not None:
                cam.close()
        result["last_description"] = last_desc
        return result

    def status(self) -> dict:
        cams: list[dict] = []
        cam_error = None
        if sys.platform.startswith("win"):
            try:
                cams = list_cameras()
            except Exception as exc:
                cam_error = f"{type(exc).__name__}: {exc}"
        model = str(self.vcfg.get("model_path") or "runtime/vision/model.onnx")
        try:
            model_path = resolve_config_path(self.config, model)
        except Exception:
            model_path = Path(model)
        return {
            "enabled": bool(self.vcfg.get("enabled")),
            "backend": self.vcfg.get("backend") or "auto",
            "device": self.vcfg.get("device") or "integrated",
            "platform": sys.platform,
            "screen_capture": sys.platform.startswith("win"),
            "cameras": cams, "camera_error": cam_error,
            "model": model, "model_exists": model_path.is_file(),
            "available": True,
            "stats": dict(self.stats),
            "last_description": self._last_desc,
        }


def status(config: dict, *, router=None) -> dict:
    return VisionModule(config, router=router).status()