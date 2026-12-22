"""OpenGL GPU 3D 渲染后端（纯 ctypes，零第三方库）：opengl32.dll + 隐藏窗口离屏渲染。

特性：
  * 平滑 Gouraud 光照（GL_LIGHTING + 双面光照 + 顶点色）、Z-buffer、面部贴图（GL_TEXTURE_2D）；
  * 2x 超采样 + 盒式降采样抗锯齿；numpy 后处理加 1px 深色描边（赛璐璐轮廓）与预乘 alpha；
  * render_rgba(w, h, snap) → uint8 预乘 RGBA（H,W,4），可直接喂给 UpdateLayeredWindow。

注意：OpenGL 上下文属于创建它的线程，必须在同一线程内调用 render_rgba / close。
"""
from __future__ import annotations
from . import selfwin

import ctypes
import struct
import time
from typing import Optional

import numpy as np

from .live2d_3d import (DragonGirlRig, PetCamera, _extras_from_snap, build_character, face_state,
                        load_face_atlas)

# ---- OpenGL 常量
GL_DEPTH_TEST = 0x0B71
GL_LEQUAL = 0x0203
GL_COLOR_BUFFER_BIT = 0x00004000
GL_DEPTH_BUFFER_BIT = 0x00000100
GL_SMOOTH = 0x1D01
GL_LIGHTING = 0x0B50
GL_LIGHT0 = 0x4000
GL_LIGHT_MODEL_AMBIENT = 0x0B53
GL_LIGHT_MODEL_TWO_SIDE = 0x0B52
GL_COLOR_MATERIAL = 0x0B57
GL_FRONT_AND_BACK = 0x0408
GL_AMBIENT_AND_DIFFUSE = 0x1602
GL_SPECULAR = 0x1202
GL_SHININESS = 0x1601
GL_NORMALIZE = 0x0BA1
GL_POSITION = 0x1203
GL_AMBIENT = 0x1200
GL_DIFFUSE = 0x1201
GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE_ENV = 0x2300
GL_TEXTURE_ENV_MODE = 0x2200
GL_REPLACE = 0x1E01
GL_MODULATE = 0x2100
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_MIN_FILTER = 0x2801
GL_LINEAR = 0x2601
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_CLAMP_TO_EDGE = 0x812F
GL_VERTEX_ARRAY = 0x8074
GL_NORMAL_ARRAY = 0x8075
GL_COLOR_ARRAY = 0x8076
GL_TEXTURE_COORD_ARRAY = 0x8078
GL_PROJECTION = 0x1701
GL_MODELVIEW = 0x1700
GL_UNPACK_ALIGNMENT = 0x0CF5
GL_PACK_ALIGNMENT = 0x0D05
GL_RGBA = 0x1908
GL_RGBA8 = 0x8058
GL_UNSIGNED_BYTE = 0x1401
GL_UNSIGNED_INT = 0x1405
GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004
GL_CULL_FACE = 0x0B44
GL_DEPTH_COMPONENT = 0x1902

OUTLINE_COLOR = np.array([0.055, 0.065, 0.115], dtype=np.float32)


class GLUnavailable(RuntimeError):
    pass


class _GL:
    """opengl32.dll 函数原型（64 位安全）。"""

    def __init__(self):
        if not __import__("sys").platform.startswith("win"):
            raise GLUnavailable("OpenGL 后端仅支持 Windows")
        self.gl = selfwin.d("opengl32")
        g = self.gl
        c_void_p, c_int, c_uint, c_float, c_double = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_float, ctypes.c_double
        g.glClearColor.argtypes = [c_float, c_float, c_float, c_float]
        g.glClear.argtypes = [c_uint]
        g.glViewport.argtypes = [c_int, c_int, c_int, c_int]
        g.glMatrixMode.argtypes = [c_uint]
        g.glLoadMatrixf.argtypes = [ctypes.POINTER(c_float)]
        g.glEnable.argtypes = [c_uint]
        g.glDisable.argtypes = [c_uint]
        g.glEnableClientState.argtypes = [c_uint]
        g.glDisableClientState.argtypes = [c_uint]
        g.glVertexPointer.argtypes = [c_int, c_uint, c_int, c_void_p]
        g.glNormalPointer.argtypes = [c_uint, c_int, c_void_p]
        g.glColorPointer.argtypes = [c_int, c_uint, c_int, c_void_p]
        g.glTexCoordPointer.argtypes = [c_int, c_uint, c_int, c_void_p]
        g.glDrawElements.argtypes = [c_uint, c_int, c_uint, c_void_p]
        g.glReadPixels.argtypes = [c_int, c_int, c_int, c_int, c_uint, c_uint, c_void_p]
        g.glGenTextures.argtypes = [c_int, ctypes.POINTER(c_uint)]
        g.glDeleteTextures.argtypes = [c_int, ctypes.POINTER(c_uint)]
        g.glBindTexture.argtypes = [c_uint, c_uint]
        g.glTexParameteri.argtypes = [c_uint, c_uint, c_int]
        g.glTexImage2D.argtypes = [c_uint, c_int, c_int, c_int, c_int, c_int, c_uint, c_uint, c_void_p]
        g.glTexSubImage2D.argtypes = [c_uint, c_int, c_int, c_int, c_int, c_int, c_uint, c_uint, c_void_p]
        g.glTexEnvi.argtypes = [c_uint, c_uint, c_int]
        g.glShadeModel.argtypes = [c_uint]
        g.glLightModelfv.argtypes = [c_uint, ctypes.POINTER(c_float)]
        g.glLightModeli.argtypes = [c_uint, c_int]
        g.glLightfv.argtypes = [c_uint, c_uint, ctypes.POINTER(c_float)]
        g.glMaterialfv.argtypes = [c_uint, c_uint, ctypes.POINTER(c_float)]
        g.glColorMaterial.argtypes = [c_uint, c_uint]
        g.glPixelStorei.argtypes = [c_uint, c_int]
        g.glDepthFunc.argtypes = [c_uint]
        g.glClearDepth.argtypes = [c_double]
        g.glFinish.argtypes = []
        g.glGetString.argtypes = [c_uint]
        g.glGetString.restype = ctypes.c_char_p
        g.glFlush.argtypes = []
        self.f = lambda arr: arr.ctypes.data_as(c_void_p)


class GL3DRenderer:
    """OpenGL 离屏 3D 渲染器。必须在将要渲染的线程内创建与销毁。"""

    def __init__(self, detail: str = "high", supersample: int = 2, outline: bool = True):
        self.gl = _GL()
        g = self.gl.gl
        self.ss = max(1, min(3, int(supersample)))
        self.outline = bool(outline)
        self.detail = detail
        self.mesh = build_character(detail)
        self.rig = DragonGirlRig(self.mesh)
        self.atlas = load_face_atlas()
        self.nontex_idx = np.ascontiguousarray(self.mesh.tris[~self.mesh.tri_tex].astype(np.uint32))
        self.tex_idx = np.ascontiguousarray(self.mesh.tris[self.mesh.tri_tex].astype(np.uint32))
        self.uvs = np.ascontiguousarray(self.mesh.uvs.astype(np.float32))
        self.colors = np.ascontiguousarray(self.mesh.colors.astype(np.float32))
        self.last_ms = 0.0
        self.last_tile = None
        self.frames = 0
        self._buf: Optional[np.ndarray] = None
        self._buf_shape = (0, 0)
        self._tex_id = 0
        self._create_context()
        self._setup_state()
        self.gl_version = (g.glGetString(0x1F02) or b"").decode("utf-8", "replace")
        self.gl_renderer = (g.glGetString(0x1F01) or b"").decode("utf-8", "replace")
        if self.atlas is not None:
            ids = (ctypes.c_uint * 1)()
            g.glGenTextures(1, ids)
            self._tex_id = int(ids[0])
            g.glBindTexture(GL_TEXTURE_2D, self._tex_id)
            g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
            g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
            g.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
            g.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
            tile = np.ascontiguousarray(self.atlas[0, 0][::-1])
            g.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, 1024, 512, 0, GL_RGBA, GL_UNSIGNED_BYTE, self.gl.f(tile))
            self.last_tile = (0, 0)

    # ------------------------------------------------------------------ Win32 / WGL
    def _create_context(self):
        from ctypes import wintypes
        user32 = selfwin.d("user32")
        gdi32 = selfwin.d("gdi32")
        kernel32 = selfwin.d("kernel32")
        gl = self.gl.gl
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        user32.GetDC.restype = wintypes.HDC
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        gdi32.ChoosePixelFormat.argtypes = [wintypes.HDC, ctypes.c_void_p]
        gdi32.ChoosePixelFormat.restype = ctypes.c_int
        gdi32.SetPixelFormat.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_void_p]
        gdi32.SetPixelFormat.restype = wintypes.BOOL
        gdi32.DescribePixelFormat.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]
        gl.wglCreateContext.argtypes = [wintypes.HDC]
        gl.wglCreateContext.restype = ctypes.c_void_p
        gl.wglMakeCurrent.argtypes = [wintypes.HDC, ctypes.c_void_p]
        gl.wglMakeCurrent.restype = wintypes.BOOL
        gl.wglDeleteContext.argtypes = [ctypes.c_void_p]
        gl.wglDeleteContext.restype = wintypes.BOOL
        hinst = kernel32.GetModuleHandleW(None)
        hwnd = user32.CreateWindowExW(0, "STATIC", "AmikaPetGL", 0x80000000, 0, 0, 1600, 1600, None, None, hinst, None)
        if not hwnd:
            raise GLUnavailable("创建 OpenGL 隐藏窗口失败")
        hdc = user32.GetDC(hwnd)
        pfd = ctypes.create_string_buffer(40)
        struct.pack_into("<HHI", pfd, 0, 40, 1, 0x00000025)  # DRAW_TO_WINDOW | SUPPORT_OPENGL | DOUBLEBUFFER
        buf = bytearray(pfd.raw)
        buf[9] = 32    # cColorBits
        buf[16] = 8    # cAlphaBits
        buf[23] = 24   # cDepthBits
        pfd = ctypes.create_string_buffer(bytes(buf), 40)
        fmt = gdi32.ChoosePixelFormat(hdc, ctypes.byref(pfd))
        if not fmt:
            user32.ReleaseDC(hwnd, hdc)
            user32.DestroyWindow(hwnd)
            raise GLUnavailable("ChoosePixelFormat 失败")
        if not gdi32.SetPixelFormat(hdc, fmt, ctypes.byref(pfd)):
            user32.ReleaseDC(hwnd, hdc)
            user32.DestroyWindow(hwnd)
            raise GLUnavailable("SetPixelFormat 失败")
        hrc = gl.wglCreateContext(hdc)
        if not hrc:
            user32.ReleaseDC(hwnd, hdc)
            user32.DestroyWindow(hwnd)
            raise GLUnavailable("wglCreateContext 失败")
        if not gl.wglMakeCurrent(hdc, hrc):
            gl.wglDeleteContext(hrc)
            user32.ReleaseDC(hwnd, hdc)
            user32.DestroyWindow(hwnd)
            raise GLUnavailable("wglMakeCurrent 失败")
        self._user32, self._gdi32 = user32, gdi32
        self._hdc, self._hrc, self._gl_hwnd = hdc, hrc, hwnd

    def _setup_state(self):
        g = self.gl.gl
        g.glEnable(GL_DEPTH_TEST)
        g.glDepthFunc(GL_LEQUAL)
        g.glEnable(GL_LIGHTING)
        g.glEnable(GL_LIGHT0)
        g.glShadeModel(GL_SMOOTH)
        g.glEnable(GL_NORMALIZE)
        g.glDisable(GL_CULL_FACE)
        g.glLightModeli(GL_LIGHT_MODEL_TWO_SIDE, 1)
        amb = (ctypes.c_float * 4)(0.42, 0.43, 0.49, 1.0)
        g.glLightModelfv(GL_LIGHT_MODEL_AMBIENT, amb)
        g.glEnable(GL_COLOR_MATERIAL)
        g.glColorMaterial(GL_FRONT_AND_BACK, GL_AMBIENT_AND_DIFFUSE)
        spec = (ctypes.c_float * 4)(0.16, 0.16, 0.18, 1.0)
        g.glMaterialfv(GL_FRONT_AND_BACK, GL_SPECULAR, spec)
        shin = (ctypes.c_float * 1)(28.0)
        g.glMaterialfv(GL_FRONT_AND_BACK, GL_SHININESS, shin)
        g.glLightfv(GL_LIGHT0, GL_AMBIENT, (ctypes.c_float * 4)(0.0, 0.0, 0.0, 1.0))
        g.glLightfv(GL_LIGHT0, GL_DIFFUSE, (ctypes.c_float * 4)(0.66, 0.64, 0.61, 1.0))
        g.glLightfv(GL_LIGHT0, GL_SPECULAR, (ctypes.c_float * 4)(0.16, 0.16, 0.18, 1.0))
        g.glMatrixMode(GL_MODELVIEW)
        g.glLoadIdentity()
        g.glLightfv(GL_LIGHT0, GL_POSITION, (ctypes.c_float * 4)(-0.40, 0.62, 0.74, 0.0))
        g.glPixelStorei(GL_PACK_ALIGNMENT, 1)

    # ------------------------------------------------------------------ 纹理
    def _bind_tile(self, eye: int, mstate: int):
        if self.atlas is None or not self._tex_id:
            return False
        if self.last_tile == (eye, mstate):
            return True
        g = self.gl.gl
        tile = np.ascontiguousarray(self.atlas[eye, mstate][::-1])
        g.glBindTexture(GL_TEXTURE_2D, self._tex_id)
        g.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        g.glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, 1024, 512, GL_RGBA, GL_UNSIGNED_BYTE, self.gl.f(tile))
        self.last_tile = (eye, mstate)
        return True

    # ------------------------------------------------------------------ 渲染
    def render_rgba(self, w: int, h: int, snap: dict) -> np.ndarray:
        """渲染一帧，返回预乘 alpha 的 RGBA uint8（H,W,4）。"""
        t0 = time.perf_counter()
        w, h = int(max(1, w)), int(max(1, h))
        ss = self.ss
        W, H = w * ss, h * ss
        gl = self.gl.gl
        extras = _extras_from_snap(snap)
        cam = PetCamera(W, H, extras)
        world, normals = self.rig.pose(snap, extras)
        eye, mstate = face_state(snap)
        world = np.ascontiguousarray(world, dtype=np.float32)
        normals = np.ascontiguousarray(normals, dtype=np.float32)
        P = np.ascontiguousarray(cam.gl_projection().T, dtype=np.float32)   # 列主序
        V = np.ascontiguousarray(cam.gl_modelview().T, dtype=np.float32)
        gl.glViewport(0, 0, W, H)
        gl.glClearColor(0.0, 0.0, 0.0, 0.0)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        gl.glMatrixMode(GL_PROJECTION)
        gl.glLoadMatrixf(P.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
        gl.glMatrixMode(GL_MODELVIEW)
        gl.glLoadMatrixf(V.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
        # 顶点数组
        gl.glEnableClientState(GL_VERTEX_ARRAY)
        gl.glEnableClientState(GL_NORMAL_ARRAY)
        gl.glEnableClientState(GL_COLOR_ARRAY)
        gl.glVertexPointer(3, GL_FLOAT, 0, self.gl.f(world))
        gl.glNormalPointer(GL_FLOAT, 0, self.gl.f(normals))
        gl.glColorPointer(3, GL_FLOAT, 0, self.gl.f(self.colors))
        # 1) 非贴图网格
        gl.glDisable(GL_TEXTURE_2D)
        gl.glDisableClientState(GL_TEXTURE_COORD_ARRAY)
        if len(self.nontex_idx):
            gl.glDrawElements(GL_TRIANGLES, int(self.nontex_idx.size), GL_UNSIGNED_INT, self.gl.f(self.nontex_idx))
        # 2) 贴图网格（头部/面部，纹理替换颜色）
        if len(self.tex_idx) and self._bind_tile(eye, mstate):
            gl.glEnable(GL_TEXTURE_2D)
            gl.glBindTexture(GL_TEXTURE_2D, self._tex_id)
            gl.glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_REPLACE)
            gl.glEnableClientState(GL_TEXTURE_COORD_ARRAY)
            gl.glTexCoordPointer(2, GL_FLOAT, 0, self.gl.f(self.uvs))
            gl.glDrawElements(GL_TRIANGLES, int(self.tex_idx.size), GL_UNSIGNED_INT, self.gl.f(self.tex_idx))
            gl.glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_MODULATE)
            gl.glDisableClientState(GL_TEXTURE_COORD_ARRAY)
            gl.glDisable(GL_TEXTURE_2D)
        gl.glDisableClientState(GL_COLOR_ARRAY)
        gl.glDisableClientState(GL_NORMAL_ARRAY)
        gl.glDisableClientState(GL_VERTEX_ARRAY)
        gl.glFinish()
        if self._buf_shape != (H, W):
            self._buf = np.zeros((H, W, 4), dtype=np.uint8)
            self._buf_shape = (H, W)
        gl.glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, self.gl.f(self._buf))
        out = self._postprocess(self._buf, w, h, ss)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        self.frames += 1
        return out

    def _postprocess(self, buf: np.ndarray, w: int, h: int, ss: int) -> np.ndarray:
        # ss×ss 盒式降采样（预乘分量求和，uint16 足够），再翻转行序
        sums = np.zeros((h, w, 4), dtype=np.uint16)
        for i in range(ss):
            for j in range(ss):
                sums += buf[i::ss, j::ss]
        img = sums[::-1].astype(np.float32)
        img *= (1.0 / (255.0 * ss * ss))
        alpha = img[..., 3]
        rgb = img[..., :3]
        if self.outline:
            pad = np.pad(alpha, 1, mode="constant")
            dil = np.zeros_like(alpha)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    dil = np.maximum(dil, pad[1 + dy:1 + dy + h, 1 + dx:1 + dx + w])
            out_a = np.clip((dil - alpha), 0.0, 1.0) * 0.80
            rgb = np.clip(rgb + OUTLINE_COLOR[None, None, :] * out_a[..., None], 0.0, 1.0)
            alpha = np.clip(alpha + out_a, 0.0, 1.0)
        out = np.empty((h, w, 4), dtype=np.uint8)
        np.clip(rgb * 255.0 + 0.5, 0, 255, out=rgb)
        np.clip(alpha * 255.0 + 0.5, 0, 255, out=alpha)
        out[..., :3] = rgb.astype(np.uint8)
        out[..., 3] = alpha.astype(np.uint8)
        return out

    def status(self) -> dict:
        return {"engine": "opengl-gpu", "gl_renderer": self.gl_renderer, "gl_version": self.gl_version,
                "vertices": int(len(self.mesh.verts)), "triangles": int(len(self.mesh.tris)),
                "last_frame_ms": round(self.last_ms, 2), "supersample": self.ss, "outline": self.outline,
                "frames": self.frames, "detail": self.detail}

    def close(self) -> None:
        try:
            g = self.gl.gl
            if self._tex_id:
                ids = (ctypes.c_uint * 1)(self._tex_id)
                g.glDeleteTextures(1, ids)
                self._tex_id = 0
            g.wglMakeCurrent(None, None)
            if self._hrc:
                g.wglDeleteContext(self._hrc)
                self._hrc = None
            if self._hdc:
                self._user32.ReleaseDC(self._gl_hwnd, self._hdc)
                self._hdc = None
            if self._gl_hwnd:
                self._user32.DestroyWindow(self._gl_hwnd)
                self._gl_hwnd = None
        except Exception:
            pass