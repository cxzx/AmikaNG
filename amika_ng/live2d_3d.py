"""自研 3D 龙女渲染引擎（AmikaNG 0.23.0 东方青龙 · 真人感）：零第三方 3D 引擎 / 零外部模型文件。

组成：
  * 高精度程序化龙女网格（东方青龙：墨蓝长发、青玉分叉龙角、龙鳍耳、青龙长尾、玄青金纹汉风长裙，无翼）；
  * 真人比例：头部缩小、肩腰自然、腿部修长，面部为丹凤眼/远山眉/朱唇的东方青龙少女；
  * 真正的骨骼蒙皮（root/hips/spine/chest/neck/head、双臂三段、双腿三段、长发链、呆毛、8 节龙尾）；
  * 面部 1024x512 程序化贴图图集（4 种眼态 x 4 种口型，npz 由 numpy 直接加载，运行时不依赖 Pillow）；
  * 程序化动画：待机呼吸、鼠标视线跟随、拖拽惯性、15+ 动作、桌面漫游步态；
  * 纯 numpy 软件光栅化兜底渲染器 Software3DRenderer（带 Z-buffer、平滑光照、纹理采样）。

GPU 渲染在 live2d_gl.py（OpenGL 固定管线 + 超采样）；本模块的 DragonGirlRig / build_character 同时服务两种后端。
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np

# 与 GDI 分层窗口的透明色键保持一致（COLORREF RGB(1,2,3) → R=1,G=2,B=3）
KEY_RGB = (1, 2, 3)

ASSET_DIR = Path(__file__).resolve().parent / "assets" / "pet"
FACE_ATLAS_FILE = ASSET_DIR / "face_atlas.npz"

# 头部椭球（面贴图 UV 映射用，必须与 scripts/gen_pet_face_atlas.py 一致）
HEAD_CENTER = (0.0, 0.64, 0.0)
HEAD_RADII = (0.46, 0.48, 0.44)

# 0.23.0 东方青龙 · 真人比例：头身比收敛（头缩小）、肩腰更自然、腿更修长
REAL_HEAD_SCALE = 0.64
REAL_BODY_X = 1.14
REAL_LEG_STRETCH = 1.16
REAL_NECK_Y = 0.26
REAL_LEG_TOP = -0.62
MODEL_HEIGHT = 3.36
MODEL_CENTER_Y = -0.44


def C(r: float, g: float, b: float) -> np.ndarray:
    return np.array([r, g, b], dtype=np.float32) / 255.0


def _lerp(a, b, t: float):
    return a * (1.0 - t) + b * t


def _grad(stops):
    """颜色渐变函数：t∈[0,1] → rgb。"""
    def fn(t):
        t = float(max(0.0, min(1.0, t)))
        for k in range(len(stops) - 1):
            t0, c0 = stops[k]
            t1, c1 = stops[k + 1]
            if t <= t1 or k == len(stops) - 2:
                u = 0.0 if t1 <= t0 else max(0.0, min(1.0, (t - t0) / (t1 - t0)))
                return c0 * (1.0 - u) + c1 * u
        return stops[-1][1]
    return fn


def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else v


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], dtype=np.float32)


def _rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], dtype=np.float32)


def _rot_z(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=np.float32)


def _euler(rx: float, ry: float, rz: float) -> np.ndarray:
    return _rot_y(ry) @ _rot_x(rx) @ _rot_z(rz)


# 蛇形龙尾控制点（P0 尾根 … P8 尾尖），半径逐节收细
TAIL_PTS = [
    (0.00, -0.64, -0.24),
    (0.10, -0.84, -0.42),
    (0.27, -0.98, -0.52),
    (0.47, -1.01, -0.52),
    (0.66, -0.92, -0.46),
    (0.81, -0.77, -0.38),
    (0.90, -0.61, -0.30),
    (0.96, -0.45, -0.22),
    (1.00, -0.30, -0.16),
]
TAIL_RADII = [0.112, 0.102, 0.092, 0.082, 0.072, 0.062, 0.052, 0.042, 0.030]


# =========================================================================== 骨骼
def _bone_table() -> dict:
    t = {
        "root": (None, (0.0, -0.62, 0.0)),
        "hips": ("root", (0.0, -0.62, 0.0)),
        "spine": ("hips", (0.0, -0.46, 0.0)),
        "chest": ("spine", (0.0, -0.24, 0.0)),
        "neck": ("chest", (0.0, 0.06, 0.0)),
        "head": ("neck", (0.0, 0.16, 0.0)),
        "hair_b1": ("head", (0.0, 0.70, -0.34)),
        "hair_b2": ("hair_b1", (0.0, 0.10, -0.46)),
        "hair_b3": ("hair_b2", (0.0, -0.48, -0.44)),
        "hair_l1": ("head", (-0.43, 0.66, -0.06)),
        "hair_l2": ("hair_l1", (-0.46, -0.10, -0.06)),
        "hair_r1": ("head", (0.43, 0.66, -0.06)),
        "hair_r2": ("hair_r1", (0.46, -0.10, -0.06)),
        "ahoge": ("head", (0.0, 1.10, 0.02)),
        "upper_arm_l": ("chest", (-0.21, -0.05, 0.0)),
        "forearm_l": ("upper_arm_l", (-0.385, -0.40, 0.02)),
        "hand_l": ("forearm_l", (-0.485, -0.70, 0.05)),
        "upper_arm_r": ("chest", (0.21, -0.05, 0.0)),
        "forearm_r": ("upper_arm_r", (0.385, -0.40, 0.02)),
        "hand_r": ("forearm_r", (0.485, -0.70, 0.05)),
        "thigh_l": ("hips", (-0.15, -0.80, 0.0)),
        "shin_l": ("thigh_l", (-0.15, -1.30, 0.01)),
        "foot_l": ("shin_l", (-0.15, -1.70, 0.02)),
        "thigh_r": ("hips", (0.15, -0.80, 0.0)),
        "shin_r": ("thigh_r", (0.15, -1.30, 0.01)),
        "foot_r": ("shin_r", (0.15, -1.70, 0.02)),
    }
    for k in range(8):
        parent = "hips" if k == 0 else f"tail{k}"
        t[f"tail{k + 1}"] = (parent, TAIL_PTS[k])
    return t


# =========================================================================== 网格容器
@dataclass
class CharacterMesh:
    verts: np.ndarray
    normals: np.ndarray
    colors: np.ndarray
    uvs: np.ndarray
    tris: np.ndarray
    tri_tex: np.ndarray
    bone: np.ndarray
    parts: np.ndarray
    bone_names: list = field(default_factory=list)
    armature: dict = field(default_factory=dict)
    detail: str = "high"


class _Builder:
    def __init__(self, armature: dict):
        self.armature = armature
        self.bone_names = list(armature.keys())
        self.bone_id = {n: i for i, n in enumerate(self.bone_names)}
        self._chunks: list[dict] = []

    def add(self, verts, tris, normals, colors, bone: str, part: str, uvs=None, tex: bool = False,
            orient: bool = True):
        verts = np.asarray(verts, dtype=np.float32).reshape(-1, 3)
        normals = np.asarray(normals, dtype=np.float32).reshape(-1, 3)
        tris = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
        if len(verts) == 0 or len(tris) == 0:
            return
        colors = np.asarray(colors, dtype=np.float32)
        if colors.ndim == 1:
            colors = np.tile(colors.reshape(1, 3), (len(verts), 1))
        if uvs is None:
            uvs = np.zeros((len(verts), 2), dtype=np.float32)
        uvs = np.asarray(uvs, dtype=np.float32).reshape(-1, 2)
        if orient:
            p0, p1, p2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
            fn = np.cross(p1 - p0, p2 - p0)
            vn = normals[tris[:, 0]] + normals[tris[:, 1]] + normals[tris[:, 2]]
            neg = (fn * vn).sum(axis=1) < 0.0
            if neg.any():
                tris = tris.copy()
                tris[neg] = tris[neg][:, [0, 2, 1]]
        self._chunks.append({
            "verts": verts, "normals": normals, "colors": colors, "uvs": uvs, "tris": tris,
            "bone": np.full(len(verts), self.bone_id[bone], dtype=np.int16),
            "part": part, "tex": bool(tex),
        })

    def compile(self, detail: str = "high") -> CharacterMesh:
        if not self._chunks:
            raise RuntimeError("empty mesh")
        offs = 0
        V, N, Cc, U, T, tex, B, P = [], [], [], [], [], [], [], []
        for ch in self._chunks:
            n = len(ch["verts"])
            V.append(ch["verts"]); N.append(ch["normals"]); Cc.append(ch["colors"]); U.append(ch["uvs"])
            T.append(ch["tris"] + offs)
            tex.append(np.full(len(ch["tris"]), ch["tex"], dtype=bool))
            B.append(ch["bone"])
            P.append(np.full(n, ch["part"], dtype=object))
            offs += n
        return CharacterMesh(
            verts=np.concatenate(V).astype(np.float32),
            normals=np.concatenate(N).astype(np.float32),
            colors=np.clip(np.concatenate(Cc), 0.0, 1.0).astype(np.float32),
            uvs=np.concatenate(U).astype(np.float32),
            tris=np.concatenate(T).astype(np.int32),
            tri_tex=np.concatenate(tex),
            bone=np.concatenate(B),
            parts=np.concatenate(P),
            bone_names=list(self.bone_names),
            armature=self.armature,
            detail=detail,
        )


# =========================================================================== 基本体
def _ellipsoid(b: _Builder, center, radii, color, bone: str, part: str, *, seg=24, rings=14,
               keep: Optional[Callable] = None, color_fn: Optional[Callable] = None,
               uv: bool = False, tex: bool = False):
    cx, cy, cz = center
    rx, ry, rz = radii
    cols = seg
    rows = rings + 1
    verts = np.zeros((rows, cols, 3), dtype=np.float32)
    norms = np.zeros((rows, cols, 3), dtype=np.float32)
    unit = np.zeros((rows, cols, 3), dtype=np.float32)
    uvs = np.zeros((rows, cols, 2), dtype=np.float32)
    for r in range(rows):
        th = math.pi * r / max(1, rings)
        st, ct = math.sin(th), math.cos(th)
        for s in range(cols):
            ph = 2.0 * math.pi * s / cols
            ux, uy, uz = st * math.cos(ph), ct, st * math.sin(ph)
            unit[r, s] = (ux, uy, uz)
            verts[r, s] = (cx + rx * ux, cy + ry * uy, cz + rz * uz)
            norms[r, s] = _unit(np.array([ux / rx, uy / ry, uz / rz], dtype=np.float32))
            if uv:
                az = max(-math.pi / 2, min(math.pi / 2, math.atan2(ux, uz)))
                el = math.asin(max(-1.0, min(1.0, uy)))
                uvs[r, s] = (0.5 + az / math.pi, 0.5 + el / math.pi)
    tris = []
    for r in range(rings):
        for s in range(cols):
            a = r * cols + s
            b_ = r * cols + (s + 1) % cols
            c = (r + 1) * cols + s
            d = (r + 1) * cols + (s + 1) % cols
            tris.append((a, c, b_))
            tris.append((b_, c, d))
    tris = np.asarray(tris, dtype=np.int32)
    if keep is not None:
        uu = unit.reshape(-1, 3)
        cent = (uu[tris[:, 0]] + uu[tris[:, 1]] + uu[tris[:, 2]]) / 3.0
        mask = np.array([bool(keep(float(p[0]), float(p[1]), float(p[2]))) for p in cent], dtype=bool)
        tris = tris[mask]
    flat_v = verts.reshape(-1, 3)
    flat_n = norms.reshape(-1, 3)
    flat_u = unit.reshape(-1, 3)
    flat_uv = uvs.reshape(-1, 2)
    if color_fn is not None:
        col = np.stack([np.asarray(color_fn(flat_u[i], flat_v[i]), dtype=np.float32) for i in range(len(flat_v))])
    else:
        col = np.asarray(color, dtype=np.float32)
    b.add(flat_v, tris, flat_n, col, bone, part, uvs=flat_uv, tex=tex)


def _accumulate_normals(nv: int, tris: np.ndarray, fn: np.ndarray) -> np.ndarray:
    areas = np.linalg.norm(fn, axis=1, keepdims=True)
    wn = fn / np.maximum(areas, 1e-9)
    out = np.zeros((nv, 3), dtype=np.float32)
    for k in range(3):
        np.add.at(out, tris[:, k], wn)
    ln = np.linalg.norm(out, axis=1, keepdims=True)
    out = np.where(ln > 1e-8, out / np.maximum(ln, 1e-8), np.array([0.0, 1.0, 0.0], dtype=np.float32))
    return out.astype(np.float32)


def _lathe(b: _Builder, profile, color, bone: str, part: str, *, seg=26, center=(0.0, 0.0, 0.0),
           z_scale=0.86, ripple: Optional[Callable] = None, color_fn: Optional[Callable] = None):
    """绕 Y 轴的旋转体（躯干/裙摆/腰带/领口）。profile: [(y, r), ...] 从高到低。"""
    cx, cy, cz = center
    rows = len(profile)
    cols = seg
    verts = np.zeros((rows, cols, 3), dtype=np.float32)
    ts = np.zeros(rows, dtype=np.float32)
    y0, y1 = profile[0][0], profile[-1][0]
    for r, (y, rad) in enumerate(profile):
        ts[r] = (y0 - y) / (y0 - y1) if abs(y0 - y1) > 1e-6 else 0.0
        for s in range(cols):
            ph = 2.0 * math.pi * s / cols
            rr = rad * (float(ripple(ph, y)) if ripple is not None else 1.0)
            verts[r, s] = (cx + rr * math.cos(ph), cy + y, cz + rr * math.sin(ph) * z_scale)
    tris = []
    for r in range(rows - 1):
        for s in range(cols):
            a = r * cols + s
            b_ = r * cols + (s + 1) % cols
            c = (r + 1) * cols + s
            d = (r + 1) * cols + (s + 1) % cols
            tris.append((a, b_, c))
            tris.append((b_, d, c))
    tris = np.asarray(tris, dtype=np.int32)
    flat_v = verts.reshape(-1, 3)
    p0, p1, p2 = flat_v[tris[:, 0]], flat_v[tris[:, 1]], flat_v[tris[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    cent = (p0 + p1 + p2) / 3.0
    rad = cent - np.array([cx, 0.0, cz], dtype=np.float32)
    dot = fn[:, 0] * rad[:, 0] + fn[:, 2] * rad[:, 2]
    neg = dot < 0.0
    if neg.any():
        tris = tris.copy()
        tris[neg] = tris[neg][:, [0, 2, 1]]
        fn[neg] = -fn[neg]
    normals = _accumulate_normals(len(flat_v), tris, fn)
    if color_fn is not None:
        col = np.stack([np.asarray(color_fn(float(ts[i // cols]), (i % cols) / cols, flat_v[i]), dtype=np.float32)
                        for i in range(len(flat_v))])
    else:
        col = np.asarray(color, dtype=np.float32)
    b.add(flat_v, tris, normals, col, bone, part, orient=False)


def _frames(points: np.ndarray, dirs=None):
    n = len(points)
    tang = np.zeros((n, 3), dtype=np.float32)
    for i in range(n):
        if i == 0:
            t = points[1] - points[0]
        elif i == n - 1:
            t = points[-1] - points[-2]
        else:
            t = points[i + 1] - points[i - 1]
        tang[i] = _unit(t)
    if dirs is not None:
        sides = np.array([_unit(d[0]) for d in dirs], dtype=np.float32)
        norms = np.array([_unit(d[1]) for d in dirs], dtype=np.float32)
        return tang, sides, norms
    sides = np.zeros((n, 3), dtype=np.float32)
    norms = np.zeros((n, 3), dtype=np.float32)
    ref = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    if abs(float(np.dot(tang[0], ref))) > 0.9:
        ref = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    side = _unit(np.cross(tang[0], ref))
    sides[0] = side
    norms[0] = _unit(np.cross(side, tang[0]))
    for i in range(1, n):
        side = _unit(sides[i - 1] - tang[i] * float(np.dot(sides[i - 1], tang[i])))
        sides[i] = side
        norms[i] = _unit(np.cross(side, tang[i]))
    return tang, sides, norms


def _tube(b: _Builder, points, radii, color, bone: str, part: str, *, sides=10, flat=1.0,
          dirs=None, color_fn: Optional[Callable] = None, caps=True):
    """沿折线扫掠椭圆截面（flat<1 压扁），返回平滑法线。"""
    pts = np.asarray(points, dtype=np.float32)
    n = len(pts)
    if len(radii) != n:
        radii = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(radii)), radii)
    radii = np.asarray(radii, dtype=np.float32)
    tang, sides_v, norms_v = _frames(pts, dirs)
    verts = np.zeros((n, sides, 3), dtype=np.float32)
    for i in range(n):
        for s in range(sides):
            a = 2.0 * math.pi * s / sides
            verts[i, s] = pts[i] + sides_v[i] * (math.cos(a) * radii[i]) + norms_v[i] * (math.sin(a) * radii[i] * flat)
    verts = verts.reshape(-1, 3)
    tris = []
    for i in range(n - 1):
        for s in range(sides):
            a = i * sides + s
            b_ = i * sides + (s + 1) % sides
            c = (i + 1) * sides + s
            d = (i + 1) * sides + (s + 1) % sides
            tris.append((a, c, b_))
            tris.append((b_, c, d))
    tris = np.asarray(tris, dtype=np.int32)
    fn = np.cross(verts[tris[:, 1]] - verts[tris[:, 0]], verts[tris[:, 2]] - verts[tris[:, 0]])
    ring_centers = np.repeat(pts, sides, axis=0)
    cent = (verts[tris[:, 0]] + verts[tris[:, 1]] + verts[tris[:, 2]]) / 3.0
    outdir = cent - (ring_centers[tris[:, 0]] + ring_centers[tris[:, 1]] + ring_centers[tris[:, 2]]) / 3.0
    neg = (fn * outdir).sum(axis=1) < 0.0
    if neg.any():
        tris = tris.copy()
        tris[neg] = tris[neg][:, [0, 2, 1]]
        fn[neg] = -fn[neg]
    normals = _accumulate_normals(len(verts), tris, fn)
    ts = np.repeat(np.linspace(0.0, 1.0, n, dtype=np.float32), sides)
    if color_fn is not None:
        col = np.stack([np.asarray(color_fn(float(t)), dtype=np.float32) for t in ts])
    else:
        col = np.asarray(color, dtype=np.float32)
    b.add(verts, tris, normals, col, bone, part, orient=False)
    if caps:
        for end in (0, n - 1):
            center = pts[end]
            nrm = -tang[end] if end == 0 else tang[end]
            ring_idx = [end * sides + s for s in range(sides)]
            cverts = np.vstack([verts[ring_idx], center.reshape(1, 3)]).astype(np.float32)
            ctris = np.asarray([(s, (s + 1) % sides, sides) for s in range(sides)], dtype=np.int32)
            cn = np.tile(nrm.reshape(1, 3), (sides + 1, 1))
            if color_fn is not None:
                ccol = np.tile(np.asarray(color_fn(float(ts[end * sides])), dtype=np.float32).reshape(1, 3), (sides + 1, 1))
            else:
                ccol = np.asarray(color, dtype=np.float32)
            b.add(cverts, ctris, cn, ccol, bone, part, orient=False)


def _catmull(points, sub=3):
    pts = [np.asarray(p, dtype=np.float32) for p in points]
    out = []
    for i in range(len(pts) - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(len(pts) - 1, i + 2)]
        for k in range(sub):
            t = k / sub
            t2, t3 = t * t, t * t * t
            p = 0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
                       + (-p0 + 3 * p1 - 3 * p2 + p3) * t3)
            out.append(p)
    out.append(pts[-1])
    return np.asarray(out, dtype=np.float32)


def _interp_list(vals, t_grid):
    return np.interp(t_grid, np.linspace(0, 1, len(vals)), vals)


# =========================================================================== 龙女网格
_MESH_CACHE: dict[str, CharacterMesh] = {}


def build_character(detail: str = "high") -> CharacterMesh:
    """构建 3D 龙女（东方青龙 · 真人感：无翼，墨蓝长发，青玉分叉龙角，鳍耳，青龙长尾，玄青金纹汉风长裙）。"""
    if detail in _MESH_CACHE:
        return _MESH_CACHE[detail]
    hi = detail != "medium"
    seg_head = 26 if hi else 18
    ring_head = 16 if hi else 11
    seg_lathe = 26 if hi else 18
    tube_sides = 10 if hi else 7
    sub = 3 if hi else 2

    SKIN = C(247, 224, 205)          # 冷白暖肤（与真人感面部贴图一致）
    HAIR = C(18, 30, 44)              # 东方青龙：墨蓝黑长发
    HAIR_HI = C(56, 108, 132)         # 青色光泽
    HAIR_SH = C(8, 16, 26)
    HAIR_TIP = C(42, 132, 152)
    HORN = C(112, 202, 196)           # 青龙玉角
    HORN_TIP = C(226, 250, 244)
    DRESS_DEEP = C(12, 46, 72)        # 玄青 / 靛蓝
    DRESS = C(22, 84, 116)
    DRESS_LIGHT = C(64, 156, 170)
    DRESS_PALE = C(156, 224, 220)
    GOLD = C(226, 188, 96)            # 古金点缀
    GOLD_HI = C(250, 232, 170)
    WHITE = C(238, 246, 244)
    WHITE_SH = C(198, 218, 220)
    TAIL_DARK = C(18, 74, 96)         # 青龙尾
    TAIL_LIGHT = C(110, 210, 200)
    FIN_BASE = C(38, 132, 146)
    FIN_EDGE = C(208, 240, 228)
    SHOE = C(14, 52, 78)

    arm = _bone_table()
    b = _Builder(arm)

    # ---------------------------------------------------------------- 头部（贴图）+ 颈部
    _ellipsoid(b, HEAD_CENTER, HEAD_RADII, (1.0, 1.0, 1.0), "head", "head",
               seg=seg_head, rings=ring_head, uv=True, tex=True)
    _tube(b, [(0.0, 0.02, 0.0), (0.0, 0.16, 0.0), (0.0, 0.26, 0.0)], [0.10, 0.095, 0.10], SKIN, "neck", "body",
          sides=tube_sides, caps=False)

    # ---------------------------------------------------------------- 龙角（青玉分叉龙角）
    for sx in (-1.0, 1.0):
        main = _catmull([(sx * 0.24, 0.99, 0.03), (sx * 0.33, 1.22, -0.03), (sx * 0.41, 1.44, -0.12),
                         (sx * 0.45, 1.63, -0.19)], sub * 2)
        rad = _interp_list([0.078, 0.062, 0.044, 0.022], np.linspace(0, 1, len(main)))
        _tube(b, main, rad, HORN, "head", "head", sides=tube_sides,
              color_fn=_grad([(0.0, HORN), (0.75, HORN), (1.0, HORN_TIP)]))
        branch1 = _catmull([(sx * 0.325, 1.20, -0.02), (sx * 0.45, 1.27, 0.08), (sx * 0.56, 1.40, 0.13)], sub * 2)
        _tube(b, branch1, _interp_list([0.048, 0.032, 0.012], np.linspace(0, 1, len(branch1))), HORN, "head", "head",
              sides=max(6, tube_sides - 2), color_fn=_grad([(0.0, HORN), (1.0, HORN_TIP)]))
        branch2 = _catmull([(sx * 0.40, 1.40, -0.10), (sx * 0.32, 1.50, -0.03), (sx * 0.27, 1.58, 0.02)], sub * 2)
        _tube(b, branch2, _interp_list([0.040, 0.026, 0.010], np.linspace(0, 1, len(branch2))), HORN, "head", "head",
              sides=max(6, tube_sides - 2), color_fn=_grad([(0.0, HORN), (1.0, HORN_TIP)]))
        _tube(b, [(sx * 0.235, 0.975, 0.035), (sx * 0.245, 1.03, 0.03)], [0.092, 0.088], GOLD_HI, "head", "head",
              sides=tube_sides, caps=False)

    # ---------------------------------------------------------------- 龙鳍耳（贴着头侧向后的小鳍，无翼）
    for sx in (-1.0, 1.0):
        root = np.array([sx * 0.44, 0.63, -0.02], dtype=np.float32)
        for tip, width in (((sx * 0.78, 0.75, -0.17), 0.070),
                           ((sx * 0.80, 0.61, -0.19), 0.078),
                           ((sx * 0.71, 0.47, -0.15), 0.062)):
            tipv = np.array(tip, dtype=np.float32)
            mid = root * 0.45 + tipv * 0.55 + np.array([0.0, 0.02, -0.02], dtype=np.float32)
            pts = np.array([root, mid, tipv], dtype=np.float32)
            side_dir = _unit(np.array([0.15 * sx, 0.70, 0.70], dtype=np.float32))
            norm_dir = _unit(np.cross(_unit(tipv - root), side_dir))
            dirs = [(side_dir, norm_dir)] * 3
            _tube(b, pts, [width, width * 0.8, 0.010], FIN_BASE, "head", "head", sides=6, flat=0.20, dirs=dirs,
                  color_fn=_grad([(0.0, FIN_BASE), (0.60, C(120, 178, 200)), (1.0, FIN_EDGE)]), caps=False)
        _ellipsoid(b, (sx * 0.44, 0.63, 0.01), (0.045, 0.055, 0.055), GOLD, "head", "head", seg=10, rings=6)

    # ---------------------------------------------------------------- 头发
    def hair_cap_color(u, p):
        t = max(0.0, min(1.0, (float(u[1]) + 0.5) / 1.3))
        return _lerp(HAIR_SH, HAIR_HI, t)

    _ellipsoid(b, (0.0, 0.67, -0.015), (0.505, 0.535, 0.495), HAIR, "head", "hair", seg=seg_head, rings=ring_head,
               keep=lambda x, y, z: (y > 0.42 + 0.16 * abs(x) or z < -0.10), color_fn=hair_cap_color)

    # 刘海：覆盖额头的宽发束，从头顶前部垂到眉眼上方
    n_bang = 8 if hi else 6   # 中分露额（露出青龙额印），更接近真人中分长发
    for i in range(n_bang):
        f = (i / (n_bang - 1)) * 2.0 - 1.0
        az = f * 1.02
        edge = abs(f) ** 1.25
        tip_elev = 0.50 - 0.16 * edge + (0.035 if i % 2 else -0.015)
        elevs = [0.98, 0.80, 0.68, 0.58, tip_elev]
        pts, dirs, rds = [], [], []
        for k, el in enumerate(elevs):
            ca, sa = math.cos(el), math.sin(el)
            d = np.array([math.sin(az) * ca, sa, math.cos(az) * ca], dtype=np.float32)
            p = np.asarray(HEAD_CENTER, dtype=np.float32) + d * np.array([0.490, 0.512, 0.472], dtype=np.float32)
            tang = _unit(np.array([0.0, 1.0, 0.0]) - d * float(d[1]))
            side = _unit(np.cross(d, tang))
            pts.append(p)
            dirs.append((side, d))
            rds.append((0.082 - 0.016 * edge) * (1.0 - 0.10 * k))
        rds[-1] = 0.016
        _tube(b, pts, rds, HAIR, "head", "hair", sides=6, flat=0.36, dirs=dirs,
              color_fn=_grad([(0.0, HAIR), (0.5, HAIR_HI), (0.85, HAIR), (1.0, HAIR_TIP)]), caps=True)

    # 鬓发
    for sx, bn1, bn2 in ((-1.0, "hair_l1", "hair_l2"), (1.0, "hair_r1", "hair_r2")):
        ctrl = [(sx * 0.40, 0.86, 0.06), (sx * 0.47, 0.44, 0.10), (sx * 0.48, -0.02, 0.10),
                (sx * 0.44, -0.46, 0.08), (sx * 0.36, -0.86, 0.04)]
        curve = _catmull(ctrl, sub * 2)
        npts = len(curve)
        split = int(npts * 0.46)
        rad_all = _interp_list([0.075, 0.085, 0.070, 0.052, 0.022], np.linspace(0, 1, npts))
        cfn = _grad([(0.0, HAIR), (0.5, HAIR), (1.0, HAIR_TIP)])
        _tube(b, curve[:split + 1], rad_all[:split + 1], HAIR, bn1, "hair", sides=tube_sides, flat=0.78, color_fn=cfn)
        _tube(b, curve[split:], rad_all[split:], HAIR, bn2, "hair", sides=tube_sides, flat=0.78, color_fn=cfn)
        _ellipsoid(b, tuple(curve[split]), (float(rad_all[split]),) * 3, HAIR, bn1, "hair", seg=8, rings=5)
        tipc = _catmull([(sx * 0.455, -0.40, 0.115), (sx * 0.40, -0.72, 0.075), (sx * 0.35, -0.96, 0.035)], sub)
        _tube(b, tipc, _interp_list([0.036, 0.028, 0.010], np.linspace(0, 1, len(tipc))), HAIR_TIP, bn2, "hair",
              sides=max(6, tube_sides - 2), flat=0.7)

    # 后发
    back_specs = [
        (0.00, 0.255, -0.50, -1.16, "hair_b"),
        (-0.15, 0.215, -0.47, -1.08, "hair_l"),
        (0.15, 0.215, -0.47, -1.08, "hair_r"),
        (-0.32, 0.150, -0.38, -0.98, "hair_l"),
        (0.32, 0.150, -0.38, -0.98, "hair_r"),
    ]
    for sx, rad0, zmid, ytip, chain in back_specs:
        ctrl = [(sx * 0.62, 0.90, -0.20), (sx * 1.0, 0.55, zmid), (sx * 1.06, 0.0, zmid - 0.02),
                (sx * 1.08, -0.50, zmid + 0.03), (sx * 1.00, ytip, zmid + 0.12)]
        curve = _catmull(ctrl, sub * 2)
        npts = len(curve)
        rad_all = _interp_list([rad0 * 0.85, rad0, rad0 * 0.94, rad0 * 0.68, 0.035], np.linspace(0, 1, npts))
        cfn = _grad([(0.0, HAIR_SH), (0.25, HAIR), (0.62, HAIR), (1.0, HAIR_TIP)])
        i1, i2 = int(npts * 0.34), int(npts * 0.66)
        if chain == "hair_b":
            parts = [(0, i1, "hair_b1"), (i1, i2, "hair_b2"), (i2, npts - 1, "hair_b3")]
        elif chain == "hair_l":
            parts = [(0, i2, "hair_l1"), (i2, npts - 1, "hair_l2")]
        else:
            parts = [(0, i2, "hair_r1"), (i2, npts - 1, "hair_r2")]
        for a0, a1, bn in parts:
            _tube(b, curve[a0:a1 + 1], rad_all[a0:a1 + 1], HAIR, bn, "hair", sides=tube_sides, flat=0.72, color_fn=cfn)
            if a0 > 0:
                _ellipsoid(b, tuple(curve[a0]), (float(rad_all[a0]),) * 3, HAIR_SH, parts[0][2], "hair", seg=8, rings=5)
    for sx in (-0.08, 0.08):
        hl = _catmull([(sx, 0.80, -0.47), (sx * 1.3, 0.30, -0.52), (sx * 1.3, -0.25, -0.50), (sx * 1.2, -0.72, -0.42)], sub * 2)
        _tube(b, hl, _interp_list([0.03, 0.045, 0.036, 0.012], np.linspace(0, 1, len(hl))), HAIR_HI, "hair_b2", "hair",
              sides=max(6, tube_sides - 2), flat=0.6)

    # 呆毛
    ah = _catmull([(0.0, 1.08, 0.03), (0.02, 1.24, 0.02), (0.09, 1.32, 0.01), (0.17, 1.28, 0.00)], sub * 2)
    _tube(b, ah, _interp_list([0.035, 0.030, 0.020, 0.006], np.linspace(0, 1, len(ah))), HAIR, "ahoge", "hair",
          sides=6, flat=0.5, color_fn=_grad([(0.0, HAIR), (1.0, HAIR_HI)]))

    # ---------------------------------------------------------------- 躯干 + 领口 + 铃铛
    def dress_grad(t, phi, v):
        return _lerp(DRESS_LIGHT, DRESS, min(1.0, t * 1.6))

    _lathe(b, [(0.10, 0.098), (0.04, 0.165), (-0.04, 0.192), (-0.14, 0.196), (-0.24, 0.178),
               (-0.34, 0.158), (-0.44, 0.162)], DRESS, "spine", "body",
           seg=seg_lathe, z_scale=0.80, color_fn=dress_grad)
    _lathe(b, [(-0.44, 0.162), (-0.52, 0.172), (-0.62, 0.186)], DRESS_DEEP, "hips", "body",
           seg=seg_lathe, z_scale=0.82)
    _lathe(b, [(0.105, 0.108), (0.06, 0.150), (0.00, 0.175)], WHITE, "chest", "body", seg=seg_lathe, z_scale=0.82,
           color_fn=lambda t, phi, v: _lerp(WHITE, WHITE_SH, 0.25 * (1.0 - t)))
    _lathe(b, [(0.055, 0.150), (0.035, 0.152)], GOLD, "chest", "body", seg=seg_lathe, z_scale=0.82)
    _ellipsoid(b, (0.0, -0.035, 0.165), (0.048, 0.055, 0.040), HORN, "chest", "body", seg=14, rings=9,
               color_fn=lambda u, p: _lerp(HORN, HORN_TIP, 0.35 + 0.35 * float(u[1])))
    _ellipsoid(b, (0.0, -0.005, 0.168), (0.022, 0.016, 0.020), GOLD, "chest", "body", seg=10, rings=6)
    _ellipsoid(b, (0.0, -0.052, 0.208), (0.016, 0.016, 0.010), C(70, 46, 20), "chest", "body", seg=8, rings=5)

    # ---------------------------------------------------------------- 裙摆
    def skirt_ripple(phi, y):
        k = max(0.0, min(1.0, (-0.44 - y) / 0.56))
        return 1.0 + 0.028 * k * math.sin(8.0 * phi + 0.4) + 0.009 * k * math.sin(4.0 * phi + 1.1)

    skirt_prof = [(-0.44, 0.166), (-0.50, 0.205), (-0.58, 0.252), (-0.68, 0.312), (-0.78, 0.368),
                  (-0.88, 0.420), (-0.96, 0.455), (-1.01, 0.470)]

    def skirt_col(t, phi, v):
        if t < 0.45:
            return _lerp(DRESS_DEEP, DRESS, t / 0.45)
        return _lerp(DRESS, DRESS_LIGHT, (t - 0.45) / 0.55)

    _lathe(b, skirt_prof, DRESS, "hips", "body", seg=seg_lathe, z_scale=0.90, ripple=skirt_ripple, color_fn=skirt_col)
    _lathe(b, [(-0.93, 0.448), (-0.98, 0.474), (-1.04, 0.488), (-1.075, 0.480)], WHITE_SH, "hips", "body",
           seg=seg_lathe, z_scale=0.90, ripple=skirt_ripple,
           color_fn=lambda t, phi, v: _lerp(WHITE, DRESS_PALE, 0.35 * t))
    for yy, rr in ((-0.935, 0.442), (-0.785, 0.384)):
        _lathe(b, [(yy + 0.022, rr), (yy, rr + 0.010), (yy - 0.022, rr + 0.004)], GOLD, "hips", "body",
               seg=seg_lathe, z_scale=0.92, ripple=skirt_ripple,
               color_fn=lambda t, phi, v: _lerp(GOLD, GOLD_HI, 1.0 - t))
    _lathe(b, [(-0.415, 0.170), (-0.44, 0.178), (-0.468, 0.176), (-0.485, 0.172)], GOLD, "hips", "body",
           seg=seg_lathe, z_scale=0.84, color_fn=lambda t, phi, v: _lerp(GOLD_HI, GOLD, t))
    _ellipsoid(b, (0.0, -0.445, 0.158), (0.050, 0.058, 0.030), GOLD_HI, "hips", "body", seg=12, rings=8)
    _ellipsoid(b, (0.0, -0.445, 0.180), (0.022, 0.030, 0.016), C(50, 150, 180), "hips", "body", seg=10, rings=6)
    # 裙面金鳞饰：仅保留 1 枚小菱形宝石（避免成对金球显得杂乱）
    _ellipsoid(b, (0.0, -0.70, 0.372), (0.026, 0.040, 0.012), GOLD, "hips", "body", seg=10, rings=6)
    _ellipsoid(b, (0.0, -0.70, 0.386), (0.015, 0.024, 0.010), GOLD_HI, "hips", "body", seg=10, rings=6)

    # ---------------------------------------------------------------- 手臂
    for sx, bu, bf, bh in ((-1.0, "upper_arm_l", "forearm_l", "hand_l"),
                           (1.0, "upper_arm_r", "forearm_r", "hand_r")):
        lp = "arm_l" if sx < 0 else "arm_r"
        sh = np.array([sx * 0.21, -0.05, 0.0], dtype=np.float32)
        el = np.array([sx * 0.385, -0.40, 0.02], dtype=np.float32)
        wr = np.array([sx * 0.485, -0.70, 0.05], dtype=np.float32)
        hd = np.array([sx * 0.505, -0.785, 0.06], dtype=np.float32)
        _ellipsoid(b, tuple(sh + np.array([sx * 0.025, -0.055, 0.005], dtype=np.float32)), (0.078, 0.092, 0.078),
                   DRESS_LIGHT, bu, lp, seg=16, rings=10,
                   color_fn=lambda u, p: _lerp(DRESS_LIGHT, DRESS, 0.45 * (1.0 - float(u[1]))))
        cuff_c = sh + (el - sh) * 0.34
        _tube(b, [tuple(cuff_c - (el - sh) * 0.03), tuple(cuff_c + (el - sh) * 0.03)], [0.086, 0.082], GOLD, bu,
              lp, sides=tube_sides, caps=False)
        _tube(b, [tuple(sh + (el - sh) * 0.20), tuple(sh + (el - sh) * 0.65), tuple(el)], [0.070, 0.064, 0.058],
              DRESS, bu, lp, sides=tube_sides,
              color_fn=_grad([(0.0, DRESS_LIGHT), (1.0, DRESS)]))
        _ellipsoid(b, tuple(el), (0.060, 0.060, 0.060), SKIN, bu, lp, seg=10, rings=7)
        _tube(b, [tuple(el), tuple(el + (wr - el) * 0.5), tuple(wr)], [0.057, 0.050, 0.043], DRESS, bf,
              lp, sides=tube_sides, color_fn=_grad([(0.0, DRESS), (1.0, DRESS_LIGHT)]))
        band = el + (wr - el) * 0.80
        _tube(b, [tuple(band - (wr - el) * 0.04), tuple(band + (wr - el) * 0.04)], [0.052, 0.052], GOLD, bf,
              lp, sides=tube_sides, caps=False)
        _ellipsoid(b, tuple(wr + (hd - wr) * 0.55), (0.052, 0.075, 0.046), SKIN, bh, lp, seg=12, rings=8)

    # ---------------------------------------------------------------- 腿 + 长袜 + 鞋
    for sx, bt, bs, bfo in ((-1.0, "thigh_l", "shin_l", "foot_l"), (1.0, "thigh_r", "shin_r", "foot_r")):
        hip = np.array([sx * 0.15, -0.80, 0.0], dtype=np.float32)
        knee = np.array([sx * 0.15, -1.30, 0.01], dtype=np.float32)
        ank = np.array([sx * 0.15, -1.70, 0.02], dtype=np.float32)
        lp = "leg_l" if sx < 0 else "leg_r"
        _tube(b, [tuple(hip), tuple(hip + (knee - hip) * 0.35), tuple(hip + (knee - hip) * 0.62)],
              [0.105, 0.098, 0.086], SKIN, bt, lp, sides=tube_sides)
        _tube(b, [tuple(hip + (knee - hip) * 0.58), tuple(knee)], [0.089, 0.080], SKIN, bt, lp,
              sides=tube_sides)
        # 靛青过膝长靴（真人感剪裁，取代白袜）
        _tube(b, [tuple(knee - (knee - hip) * 0.10), tuple(knee)], [0.086, 0.082], SHOE, bt, lp,
              sides=tube_sides, color_fn=_grad([(0.0, DRESS), (1.0, SHOE)]))
        _ellipsoid(b, tuple(knee), (0.082, 0.082, 0.084), SHOE, bs, lp, seg=12, rings=8)
        _tube(b, [tuple(knee), tuple(knee + (ank - knee) * 0.5), tuple(ank)], [0.080, 0.064, 0.046], SHOE, bs, lp,
              sides=tube_sides, color_fn=_grad([(0.0, SHOE), (1.0, DRESS)]))
        _tube(b, [tuple(knee + (ank - knee) * 0.12), tuple(knee + (ank - knee) * 0.22)], [0.080, 0.078], GOLD, bs, lp,
              sides=tube_sides, caps=False)
        _ellipsoid(b, (sx * 0.15, -1.815, 0.055), (0.092, 0.075, 0.155), SHOE, bfo, lp, seg=16, rings=10,
                   color_fn=lambda u, p: _lerp(SHOE, DRESS_LIGHT, 0.45 * max(0.0, float(u[1]))))
        _ellipsoid(b, (sx * 0.15, -1.80, 0.165), (0.045, 0.038, 0.030), GOLD, bfo, lp, seg=10, rings=6)
        _lathe(b, [(-1.715, 0.060), (-1.745, 0.064)], GOLD, bfo, lp, seg=12, center=(sx * 0.15, 0.0, 0.02), z_scale=1.05)

    # ---------------------------------------------------------------- 蛇形长尾
    tail_ctrl = _catmull(TAIL_PTS, sub * 2)
    npt = len(tail_ctrl)
    trad = _interp_list(TAIL_RADII, np.linspace(0, 1, npt))
    seg_len = npt // (len(TAIL_PTS) - 1)
    tail_cfn = _grad([(0.0, TAIL_DARK), (0.45, C(52, 132, 162)), (1.0, TAIL_LIGHT)])
    for k in range(len(TAIL_PTS) - 1):
        a0 = k * seg_len
        a1 = npt - 1 if k == len(TAIL_PTS) - 2 else (k + 1) * seg_len
        _tube(b, tail_ctrl[a0:a1 + 1], trad[a0:a1 + 1], TAIL_DARK, f"tail{k + 1}", "tail", sides=tube_sides,
              flat=0.88, color_fn=tail_cfn)
        if k > 0:
            rr = float(trad[a0]) * 0.98
            _ellipsoid(b, tuple(tail_ctrl[a0]), (rr, rr, rr), C(48, 126, 158), f"tail{k}", "tail", seg=10, rings=7)
    belly_pts = tail_ctrl[npt // 3:]
    _tube(b, belly_pts + np.array([0.0, -0.035, 0.015], dtype=np.float32),
          _interp_list([0.026, 0.020, 0.010], np.linspace(0, 1, len(belly_pts))),
          GOLD_HI, "tail6", "tail", sides=6, flat=0.55,
          color_fn=_grad([(0.0, C(214, 238, 236)), (1.0, C(250, 244, 214))]))
    tip = tail_ctrl[-1]
    prev = tail_ctrl[-3]
    tdir = _unit(tip - prev)
    d1 = _unit(np.array([-tdir[1], tdir[0], 0.0], dtype=np.float32))
    for (du, dv, length) in ((-0.10, 0.02, 0.30), (0.03, 0.06, 0.36), (0.14, 0.00, 0.27)):
        fdir = _unit(tdir * 0.6 + d1 * (du * 3.0) + np.array([0.0, dv * 2.0, 0.2], dtype=np.float32))
        fp = np.array([tip, tip + fdir * length * 0.55, tip + fdir * length], dtype=np.float32)
        side = _unit(np.cross(fdir, np.array([0.0, 0.0, 1.0], dtype=np.float32)))
        if np.linalg.norm(side) < 0.1:
            side = np.array([1.0, 0.0, 0.0], dtype=np.float32)
        ndir = _unit(np.cross(side, fdir))
        _tube(b, fp, [0.075, 0.062, 0.010], GOLD, "tail8", "tail", sides=6, flat=0.16, dirs=[(side, ndir)] * 3,
              color_fn=_grad([(0.0, GOLD), (0.6, GOLD_HI), (1.0, C(255, 248, 220))]))

    mesh = b.compile(detail=detail)
    mesh = _apply_realistic_proportions(mesh)
    _MESH_CACHE[detail] = mesh
    return mesh


def _realistic_is_head_bone(bone: str) -> bool:
    return bone == "head" or bone == "ahoge" or bone.startswith("hair_")


def _realistic_is_leg_bone(bone: str) -> bool:
    return bone.startswith(("thigh_", "shin_", "foot_"))


def _realistic_bone_pos(name: str, p):
    """与网格一致的骨骼位置变换（东方青龙真人比例）。"""
    x, y, z = float(p[0]), float(p[1]), float(p[2])
    if _realistic_is_head_bone(name):
        x *= REAL_HEAD_SCALE
        z *= REAL_HEAD_SCALE
        if name == "head" or y >= REAL_NECK_Y:
            y = REAL_NECK_Y + (y - REAL_NECK_Y) * REAL_HEAD_SCALE
        return (x, y, z)
    if name.startswith("tail"):
        return (x, y, z)
    x *= REAL_BODY_X
    if _realistic_is_leg_bone(name) and y < REAL_LEG_TOP:
        y = REAL_LEG_TOP + (y - REAL_LEG_TOP) * REAL_LEG_STRETCH
    return (x, y, z)


def _apply_realistic_proportions(mesh: CharacterMesh) -> CharacterMesh:
    """真人比例后处理：头/发缩小、肩腰自然、腿拉长；保持 UV、蒙皮与骨骼一致。"""
    names = mesh.bone_names
    V = mesh.verts.copy()
    N = mesh.normals.copy()
    for i in range(len(V)):
        bn = names[int(mesh.bone[i])]
        x, y, z = map(float, V[i])
        nx, ny, nz = map(float, N[i])
        if bn == "head" or bn == "ahoge" or bn.startswith("hair_"):
            head_like = (bn == "head") or (y >= REAL_NECK_Y)
            x *= REAL_HEAD_SCALE
            z *= REAL_HEAD_SCALE
            nx /= REAL_HEAD_SCALE
            nz /= REAL_HEAD_SCALE
            if head_like:
                y = REAL_NECK_Y + (y - REAL_NECK_Y) * REAL_HEAD_SCALE
                ny /= REAL_HEAD_SCALE
            V[i] = (x, y, z)
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            N[i] = (nx / ln, ny / ln, nz / ln)
            continue
        if bn.startswith("tail"):
            continue
        # 身体：肩腰略展；裙摆略收以贴近真人 A 字裙剪裁
        bx = REAL_BODY_X
        if mesh.parts[i] == "body" and y < -0.45:
            bx *= 0.90
        x *= bx
        nx /= bx
        if _realistic_is_leg_bone(bn) and y < REAL_LEG_TOP:
            y = REAL_LEG_TOP + (y - REAL_LEG_TOP) * REAL_LEG_STRETCH
            ny /= REAL_LEG_STRETCH
        V[i] = (x, y, z)
        ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        N[i] = (nx / ln, ny / ln, nz / ln)
    mesh.verts = V.astype(np.float32)
    mesh.normals = N.astype(np.float32)
    # 骨骼位置同步变换（保持动画枢轴与网格一致）
    arm = dict(mesh.armature)
    for k, (parent, pos) in arm.items():
        arm[k] = (parent, _realistic_bone_pos(k, pos))
    mesh.armature = arm
    return mesh


def build_character_mesh(detail: str = "high") -> CharacterMesh:
    return build_character(detail)


# =========================================================================== 姿态 / 动作
def _ease(ap: float) -> float:
    ap = max(0.0, min(1.0, ap))
    return ap * ap * (3.0 - 2.0 * ap)


class DragonGirlRig:
    """骨骼蒙皮 + 程序化动画。pose(snap, extras) 返回 (world_verts, world_normals)。"""

    def __init__(self, mesh: CharacterMesh):
        self.mesh = mesh
        self.arm = mesh.armature
        self.bone_names = list(mesh.bone_names)
        self.bone_id = {n: i for i, n in enumerate(self.bone_names)}
        self.parents: list[int] = []
        self.pivots: list[np.ndarray] = []
        for n in self.bone_names:
            par, pivot = self.arm[n]
            self.parents.append(self.bone_id[par] if par is not None else -1)
            self.pivots.append(np.asarray(pivot, dtype=np.float32))
        self.groups = [np.where(mesh.bone == i)[0] for i in range(len(self.bone_names))]
        self.last_pose_ms = 0.0
        self.last_rots: dict = {}

    def _motion(self, snap: dict, extras: dict):
        phase = float(snap.get("phase", 0.0) or 0.0)
        state = str(snap.get("state") or "idle")
        action = str(snap.get("action") or "idle")
        at = max(0.0, float(snap.get("action_t", 0.0) or 0.0))
        ad = max(0.3, float(snap.get("action_duration", 1.0) or 1.0))
        ap = max(0.0, min(1.0, float(snap.get("action_progress", at / ad) or 0.0)))
        env = math.sin(math.pi * ap) if action != "idle" else 0.0
        roam = bool(extras.get("roam", False)) and action in ("idle", "walk")
        gx = max(-1.0, min(1.0, float(extras.get("gaze_x", 0.0) or 0.0)))
        gy = max(-1.0, min(1.0, float(extras.get("gaze_y", 0.0) or 0.0)))
        facing = -1.0 if float(extras.get("facing", 1.0) or 1.0) < 0 else 1.0
        sway_x = max(-1.0, min(1.0, float(extras.get("drag_vx", 0.0) or 0.0)))
        sway_y = max(-1.0, min(1.0, float(extras.get("drag_vy", 0.0) or 0.0)))

        rots: dict[str, list[float]] = {n: [0.0, 0.0, 0.0] for n in self.bone_names}

        def add(name: str, rx=0.0, ry=0.0, rz=0.0):
            r = rots.get(name)
            if r is None:
                return
            r[0] += rx; r[1] += ry; r[2] += rz

        # ---------------- 基础待机（呼吸 + 视线跟随 + 歪头）
        breath = math.sin(phase * 2.2)
        add("hips", rz=0.015 * math.sin(phase * 0.7), ry=0.03 * math.sin(phase * 0.45))
        add("spine", rx=0.020 * breath)
        add("chest", rx=0.026 * math.sin(phase * 2.2 + 0.3))
        add("neck", rx=0.028 * math.sin(phase * 1.0) + gy * 0.14, ry=0.10 * math.sin(phase * 0.55) + gx * 0.34,
            rz=0.035 * math.sin(phase * 0.63))
        add("head", rx=0.030 * math.sin(phase * 1.1) + gy * 0.16, ry=0.07 * math.sin(phase * 0.62 + 0.5) + gx * 0.22,
            rz=0.040 * math.sin(phase * 0.8))
        if state == "listening":
            add("neck", ry=0.10, rz=0.07)
            add("head", rz=0.06, rx=-0.03)
        elif state == "thinking":
            add("head", rz=0.10, rx=0.04, ry=0.12)
        elif state == "speaking":
            add("head", rx=0.04 * math.sin(phase * 5.0), rz=0.04 * math.sin(phase * 2.3))
        add("upper_arm_r", rz=0.035 + 0.03 * breath, rx=0.04 * math.sin(phase * 1.0))
        add("upper_arm_l", rz=-0.035 - 0.03 * breath, rx=0.04 * math.sin(phase * 1.0 + 0.7))
        add("forearm_r", rx=-0.14 - 0.03 * math.sin(phase * 1.1))
        add("forearm_l", rx=-0.14 - 0.03 * math.sin(phase * 1.1 + 0.5))
        add("hand_r", rx=-0.05); add("hand_l", rx=-0.05)

        # 头发次级摆动（呼吸 + 拖拽惯性）
        hb = math.sin(phase * 1.2)
        add("hair_b1", rx=0.035 * hb + sway_y * 0.10, rz=0.035 * math.sin(phase * 0.9) - sway_x * 0.12)
        add("hair_b2", rx=0.055 * math.sin(phase * 1.2 + 0.5) + sway_y * 0.14,
            rz=0.055 * math.sin(phase * 0.9 + 0.4) - sway_x * 0.16)
        add("hair_b3", rx=0.070 * math.sin(phase * 1.2 + 1.0) + sway_y * 0.18,
            rz=0.070 * math.sin(phase * 0.9 + 0.8) - sway_x * 0.20)
        add("hair_l1", rx=0.03 * hb, rz=0.04 * math.sin(phase * 1.0 + 0.4) - sway_x * 0.10)
        add("hair_l2", rx=0.04 * math.sin(phase * 1.0 + 0.8), rz=0.05 * math.sin(phase * 1.0 + 0.9) - sway_x * 0.14)
        add("hair_r1", rx=0.03 * hb, rz=-0.04 * math.sin(phase * 1.0 + 0.4) - sway_x * 0.10)
        add("hair_r2", rx=0.04 * math.sin(phase * 1.0 + 0.8), rz=-0.05 * math.sin(phase * 1.0 + 0.9) - sway_x * 0.14)
        add("ahoge", rx=0.09 * math.sin(phase * 1.6) + sway_y * 0.15, rz=0.12 * math.sin(phase * 1.3) - sway_x * 0.15)

        for k in range(8):
            ph = phase * 1.35 - k * 0.5
            add(f"tail{k + 1}", ry=0.075 * math.sin(ph) - sway_x * 0.035, rz=0.040 * math.sin(ph * 0.8 + 0.5))

        # ---------------- 桌面漫游步态（循环走路）
        if roam:
            c = phase * 6.8
            s = math.sin(c)
            add("thigh_l", rx=-0.50 * s)
            add("shin_l", rx=0.62 * max(0.0, math.sin(c + 0.9)) + 0.10)
            add("thigh_r", rx=0.50 * s)
            add("shin_r", rx=0.62 * max(0.0, math.sin(c + 0.9 + math.pi)) + 0.10)
            add("foot_l", rx=-0.15 * s); add("foot_r", rx=0.15 * s)
            add("upper_arm_r", rx=-0.36 * s, rz=0.06)
            add("upper_arm_l", rx=0.36 * s, rz=-0.06)
            add("forearm_r", rx=-0.38); add("forearm_l", rx=-0.38)
            add("hips", ry=0.08 * s, rz=0.04 * s)
            add("chest", ry=-0.07 * s)
            add("spine", rx=0.05)

        root_dy = 0.0
        root_rx = 0.0
        spin_yaw = 0.0
        tail_extra = 0.0

        # ---------------- 动作
        if action == "wave":
            add("upper_arm_r", rz=env * (2.08 + 0.24 * math.sin(at * 15.0)), rx=-0.12 * env)
            add("forearm_r", rz=env * (0.28 + 0.20 * math.sin(at * 15.0 + 0.4)), rx=-0.10 * env)
            add("hand_r", rz=0.25 * math.sin(at * 15.0 + 0.8) * env)
            add("upper_arm_l", rz=-0.14 * env)
            add("neck", rz=0.08 * env); add("head", rz=0.06 * env)
        elif action == "nod":
            add("neck", rx=0.12 * math.sin(at * 7.0) * env)
            add("head", rx=0.36 * math.sin(at * 7.0) * env)
        elif action == "shake":
            add("neck", ry=0.16 * math.sin(at * 8.0) * env)
            add("head", ry=0.40 * math.sin(at * 8.0) * env)
        elif action == "look":
            add("neck", ry=0.42 * math.sin(at * 3.4), rx=-0.05 * env)
            add("head", ry=0.30 * math.sin(at * 3.4 + 0.3), rz=0.06 * math.sin(at * 3.4))
        elif action == "walk":
            c = at * 7.6
            s = math.sin(c)
            add("thigh_l", rx=-0.52 * s * env); add("shin_l", rx=0.62 * max(0.0, math.sin(c + 0.9)) * env)
            add("thigh_r", rx=0.52 * s * env); add("shin_r", rx=0.62 * max(0.0, math.sin(c + 0.9 + math.pi)) * env)
            add("upper_arm_r", rx=-0.36 * s * env, rz=0.07); add("upper_arm_l", rx=0.36 * s * env, rz=-0.07)
            add("forearm_r", rx=-0.40 * env); add("forearm_l", rx=-0.40 * env)
            add("hips", ry=0.08 * s * env, rz=0.04 * s * env); add("chest", ry=-0.07 * s * env)
            add("spine", rx=0.05 * env)
            root_dy += abs(s) * 0.04 * env
        elif action == "jump":
            root_dy += math.sin(math.pi * ap) * 0.55
            add("thigh_l", rx=-0.45 * env); add("thigh_r", rx=-0.45 * env)
            add("shin_l", rx=0.80 * env); add("shin_r", rx=0.80 * env)
            add("upper_arm_r", rz=1.15 * env); add("upper_arm_l", rz=-1.15 * env)
            add("forearm_r", rx=-0.35 * env); add("forearm_l", rx=-0.35 * env)
            add("head", rx=-0.08 * env); add("spine", rx=0.06 * env)
        elif action == "dance":
            c = at * 8.5
            s = math.sin(c)
            root_dy += abs(s) * 0.09 * env
            add("hips", rz=0.16 * s * env, ry=0.12 * math.sin(c * 0.5) * env)
            add("spine", rz=-0.07 * s * env); add("chest", rz=-0.06 * s * env)
            add("upper_arm_r", rz=env * (1.85 + 0.45 * math.sin(c)), rx=0.10 * env)
            add("upper_arm_l", rz=-env * (1.85 + 0.45 * math.sin(c + math.pi)), rx=0.10 * env)
            add("forearm_r", rz=0.30 * env, rx=-0.25 * env)
            add("forearm_l", rz=-0.30 * env, rx=-0.25 * env)
            add("thigh_l", rx=-0.26 * s * env); add("shin_l", rx=0.34 * max(0.0, s) * env)
            add("thigh_r", rx=0.26 * s * env); add("shin_r", rx=0.34 * max(0.0, -s) * env)
            add("head", rz=-0.12 * s * env); add("neck", rz=-0.06 * s * env)
            tail_extra = 0.7
        elif action == "fly":
            root_dy += 0.34 * env + 0.04 * math.sin(at * 4.0) * env
            add("spine", rx=0.12 * env); add("chest", rx=0.08 * env)
            add("upper_arm_r", rx=0.55 * env, rz=0.80 * env); add("upper_arm_l", rx=0.55 * env, rz=-0.80 * env)
            add("forearm_r", rx=0.15 * env, rz=0.20 * env); add("forearm_l", rx=0.15 * env, rz=-0.20 * env)
            add("thigh_l", rx=0.32 * env); add("thigh_r", rx=0.32 * env)
            add("shin_l", rx=0.45 * env); add("shin_r", rx=0.45 * env)
            add("neck", rx=-0.20 * env); add("head", rx=-0.10 * env)
            add("hair_b1", rx=0.18 * env); add("hair_b2", rx=0.20 * env); add("hair_b3", rx=0.22 * env)
            for k in range(8):
                add(f"tail{k + 1}", rz=0.10 * env, ry=0.05 * math.sin(at * 5.0 - k * 0.5) * env)
        elif action == "stretch":
            add("upper_arm_r", rz=2.55 * env); add("upper_arm_l", rz=-2.55 * env)
            add("forearm_r", rz=0.22 * env, rx=-0.05 * env); add("forearm_l", rz=-0.22 * env, rx=-0.05 * env)
            add("spine", rx=-0.16 * env); add("chest", rx=-0.12 * env)
            add("neck", rx=-0.14 * env); add("head", rx=-0.10 * env, rz=0.05 * math.sin(at * 3.0) * env)
            root_dy += 0.04 * env
        elif action == "shy":
            add("upper_arm_r", rx=-0.72 * env, rz=-0.20 * env); add("upper_arm_l", rx=-0.72 * env, rz=0.20 * env)
            add("forearm_r", rx=-1.10 * env, rz=-0.32 * env); add("forearm_l", rx=-1.10 * env, rz=0.32 * env)
            add("hand_r", rx=-0.25 * env); add("hand_l", rx=-0.25 * env)
            add("head", rz=0.16 * env + 0.05 * math.sin(at * 4.0) * env, rx=0.10 * env)
            add("neck", rz=0.06 * env)
            add("hips", ry=0.10 * math.sin(at * 2.2) * env, rz=0.03 * math.sin(at * 2.2) * env)
            for k in range(8):
                add(f"tail{k + 1}", ry=0.12 * env, rz=0.05 * env)
        elif action == "spin":
            spin_yaw = math.pi * 2.0 * _ease(ap)
            add("upper_arm_r", rz=0.55 * env); add("upper_arm_l", rz=-0.55 * env)
            add("thigh_l", rx=-0.22 * env); add("shin_l", rx=0.55 * env)
            add("head", rz=0.05 * env)
        elif action == "think":
            add("upper_arm_r", rx=-0.95 * env, rz=0.28 * env)
            add("forearm_r", rx=-1.75 * env, rz=0.38 * env)
            add("hand_r", rx=-0.25 * env)
            add("upper_arm_l", rx=0.22 * env, rz=0.48 * env)
            add("forearm_l", rx=-0.95 * env, rz=0.58 * env)
            add("neck", rz=0.12 * env); add("head", rx=0.07 * env, rz=0.08 * env)
        elif action == "bow":
            root_rx += 0.55 * env
            add("neck", rx=0.15 * env)
            add("upper_arm_r", rx=0.15 * env, rz=0.12 * env); add("upper_arm_l", rx=0.15 * env, rz=-0.12 * env)
        elif action == "tail_wag":
            tail_extra = 3.2
            add("hips", ry=0.10 * math.sin(at * 8.0) * env)
            add("head", rz=0.06 * math.sin(at * 8.0) * env)
            add("upper_arm_r", rz=0.18 * env); add("upper_arm_l", rz=-0.18 * env)
        elif action in ("sit", "sleep", "eat"):
            s = env if action == "eat" else min(1.0, env * 1.7)
            add("thigh_l", rx=-1.38 * s); add("thigh_r", rx=-1.38 * s)
            add("shin_l", rx=1.42 * s + 0.06 * s * math.sin(phase * 1.5))
            add("shin_r", rx=1.42 * s)
            add("foot_l", rx=0.10 * s); add("foot_r", rx=0.10 * s)
            root_dy -= 0.45 * s
            add("spine", rx=0.06 * s)
            add("upper_arm_r", rx=-0.16 * s, rz=-0.06 * s); add("upper_arm_l", rx=-0.16 * s, rz=0.06 * s)
            add("forearm_r", rx=-0.45 * s); add("forearm_l", rx=-0.45 * s)
            for k in range(8):
                add(f"tail{k + 1}", ry=0.16 * s, rz=0.03 * s * math.sin(phase * 1.2 - k * 0.5))
            if action == "sleep":
                add("neck", rx=0.26 * s)
                add("head", rx=0.20 * s + 0.04 * math.sin(phase * 1.4) * s, rz=0.12 * s)
                add("upper_arm_r", rx=0.12 * s); add("upper_arm_l", rx=0.12 * s)
            elif action == "eat":
                add("upper_arm_r", rx=-0.60 * env, rz=0.24 * env)
                add("forearm_r", rx=-1.62 * env + 0.18 * math.sin(at * 10.0) * env, rz=0.26 * env)
                add("hand_r", rx=-0.20 * env, rz=0.15 * math.sin(at * 10.0) * env)
                add("upper_arm_l", rx=-0.34 * env, rz=0.15 * env)
                add("forearm_l", rx=-1.20 * env)
                add("head", rx=0.05 * env + 0.05 * math.sin(at * 10.0) * env, rz=0.05 * env)
            else:
                add("head", rz=0.05 * math.sin(phase * 0.9) * s, rx=0.03 * s)
                add("upper_arm_r", rz=0.10 * s); add("upper_arm_l", rz=-0.10 * s)

        if tail_extra:
            for k in range(8):
                add(f"tail{k + 1}", ry=tail_extra * 0.13 * math.sin(at * 9.0 - k * 0.65) * max(env, 0.45))

        if facing < 0:
            rots["root"][1] += math.pi
        rots["root"][1] += spin_yaw
        rots["root"][0] += root_rx
        return rots, np.array([0.0, root_dy, 0.0], dtype=np.float32)

    def pose(self, snap: dict, extras: Optional[dict] = None):
        t0 = time.perf_counter()
        extras = extras or {}
        rots, root_t = self._motion(snap, extras)
        self.last_rots = rots
        nb = len(self.bone_names)
        Rs = [np.eye(3, dtype=np.float32) for _ in range(nb)]
        Ts = [np.zeros(3, dtype=np.float32) for _ in range(nb)]
        for i in range(nb):
            par = self.parents[i]
            if par < 0:
                pr, pt = np.eye(3, dtype=np.float32), np.zeros(3, dtype=np.float32)
            else:
                pr, pt = Rs[par], Ts[par]
            rx, ry, rz = rots[self.bone_names[i]]
            Rl = _euler(rx, ry, rz)
            p = self.pivots[i]
            Rs[i] = pr @ Rl
            Ts[i] = pr @ (p - Rl @ p) + pt
        mesh = self.mesh
        world = np.empty_like(mesh.verts)
        wn = np.empty_like(mesh.normals)
        for i in range(nb):
            idx = self.groups[i]
            if len(idx) == 0:
                continue
            world[idx] = mesh.verts[idx] @ Rs[i].T + Ts[i] + root_t
            wn[idx] = mesh.normals[idx] @ Rs[i].T
        ln = np.linalg.norm(wn, axis=1, keepdims=True)
        wn = wn / np.maximum(ln, 1e-8)
        self.last_pose_ms = (time.perf_counter() - t0) * 1000.0
        return world.astype(np.float32), wn.astype(np.float32)


# =========================================================================== 面部状态
def face_state(snap: dict) -> tuple[int, int]:
    """从快照推导面部贴图瓦片 (eye_state, mouth_state)。"""
    expr = str(snap.get("expression") or "neutral")
    action = str(snap.get("action") or "idle")
    at = max(0.0, float(snap.get("action_t", 0.0) or 0.0))
    ad = max(0.3, float(snap.get("action_duration", 1.0) or 1.0))
    ap = max(0.0, min(1.0, float(snap.get("action_progress", at / ad) or 0.0)))
    env = math.sin(math.pi * ap) if action != "idle" else 0.0
    blink = max(0.0, min(1.0, float(snap.get("blink", 0.0) or 0.0)))
    mouth = max(0.0, min(1.0, float(snap.get("mouth", 0.0) or 0.0)))
    if action == "sleep":
        eye = 2
        mouth = 0.05
    else:
        if blink > 0.6:
            eye = 2
        elif expr == "happy":
            eye = 3
        elif blink > 0.25:
            eye = 1
        else:
            eye = 0
        if action == "eat":
            mouth = max(mouth, (0.45 + 0.35 * abs(math.sin(at * 10.0))) * env)
        if expr == "surprised" and blink < 0.3:
            mouth = max(mouth, 0.58)
        if action == "stretch" and env > 0.45:
            mouth = max(mouth, 0.42)
    if mouth < 0.08:
        mstate = 0
    elif mouth < 0.34:
        mstate = 1
    elif mouth < 0.68:
        mstate = 2
    else:
        mstate = 3
    return eye, mstate


_ATLAS_CACHE: Optional[np.ndarray] = None


def load_face_atlas() -> Optional[np.ndarray]:
    """加载面部贴图图集 (4,4,512,1024,4) uint8；缺失返回 None（头显为无五官皮肤色）。"""
    global _ATLAS_CACHE
    if _ATLAS_CACHE is not None:
        return _ATLAS_CACHE
    try:
        with np.load(str(FACE_ATLAS_FILE)) as z:
            arr = np.asarray(z["tiles"], dtype=np.uint8)
        if arr.ndim == 5 and arr.shape[0] == 4 and arr.shape[1] == 4:
            _ATLAS_CACHE = arr
            return arr
    except Exception:
        return None
    return None


def _extras_from_snap(snap: dict) -> dict:
    """把快照里的交互字段归一化为渲染 extras（兼容旧快照缺省值）。"""
    gaze = snap.get("gaze")
    if isinstance(gaze, (list, tuple)) and len(gaze) >= 2:
        gx, gy = float(gaze[0]), float(gaze[1])
    else:
        gx, gy = float(snap.get("gaze_x", 0.0) or 0.0), float(snap.get("gaze_y", 0.0) or 0.0)
    return {
        "gaze_x": gx, "gaze_y": gy,
        "facing": float(snap.get("facing", 1.0) or 1.0),
        "roam": bool(snap.get("roam", False)),
        "drag_vx": float(snap.get("drag_vx", 0.0) or 0.0),
        "drag_vy": float(snap.get("drag_vy", 0.0) or 0.0),
        "view_yaw": float(snap.get("view_yaw", 0.0) or 0.0),
        "view_pitch": float(snap.get("view_pitch", 0.0) or 0.0),
        "zoom": max(0.5, min(3.0, float(snap.get("zoom", 1.0) or 1.0))),
        "region": snap.get("region"),
    }


# =========================================================================== 相机
class PetCamera:
    """把模型坐标投影到 w×h 画布：支持视角旋转（view_yaw/view_pitch）、缩放、子区域适配。"""

    def __init__(self, w: int, h: int, extras: dict):
        self.w = int(max(1, w))
        self.h = int(max(1, h))
        self.zoom = max(0.5, min(3.0, float(extras.get("zoom", 1.0) or 1.0)))
        self.yaw = float(extras.get("view_yaw", 0.0) or 0.0)
        self.pitch = max(-0.7, min(0.7, float(extras.get("view_pitch", 0.0) or 0.0)))
        reg = extras.get("region")
        if isinstance(reg, (list, tuple)) and len(reg) == 2:
            y0 = max(0.0, min(float(self.h) - 20.0, float(reg[0])))
            rh = max(30.0, min(float(self.h) - y0, float(reg[1])))
        else:
            y0, rh = 0.0, float(self.h)
        self.region_y0 = y0
        self.region_h = rh
        self.cam_z = 4.6
        self.focal = self.cam_z * (0.88 * rh) / MODEL_HEIGHT * self.zoom
        self.cx = self.w * 0.5
        self.cy = y0 + rh * 0.5
        self.center = np.array([0.0, MODEL_CENTER_Y, 0.0], dtype=np.float32)

    def view_rot(self) -> np.ndarray:
        return _rot_x(self.pitch) @ _rot_y(self.yaw)

    def rotate(self, verts: np.ndarray) -> np.ndarray:
        if abs(self.yaw) < 1e-6 and abs(self.pitch) < 1e-6:
            return verts
        R = self.view_rot()
        return (verts - self.center) @ R.T + self.center

    def project(self, v_cam: np.ndarray):
        z = v_cam[:, 2]
        dist = np.maximum(self.cam_z - z, 0.30)
        sx = self.cx + v_cam[:, 0] * self.focal / dist
        sy = self.cy - (v_cam[:, 1] - MODEL_CENTER_Y) * self.focal / dist
        return sx, sy, dist

    # ---- OpenGL 矩阵（行主序数学矩阵；上传时需转置为列主序）
    def gl_projection(self) -> np.ndarray:
        n, f = 0.1, 50.0
        r = n * self.w / (2.0 * self.focal)
        t = n * self.h / (2.0 * self.focal)
        P = np.array([
            [2 * n / (r + r), 0.0, 0.0, 0.0],
            [0.0, 2 * n / (t + t), 0.0, 0.0],
            [0.0, 0.0, -(f + n) / (f - n), -2.0 * f * n / (f - n)],
            [0.0, 0.0, -1.0, 0.0],
        ], dtype=np.float64)
        # 模型中心 y 对齐到 cy 像素：ndc 偏移
        ndc0 = 1.0 - 2.0 * self.cy / self.h
        P[1, 2] = -ndc0
        return P.astype(np.float32)

    def gl_modelview(self) -> np.ndarray:
        R = self.view_rot().astype(np.float64)
        Cc = self.center.astype(np.float64)
        # e = R (v - C) - (0,0,cam_z)
        V = np.eye(4, dtype=np.float64)
        V[:3, :3] = R
        V[:3, 3] = -(R @ Cc) - np.array([0.0, 0.0, self.cam_z])
        return V.astype(np.float32)


# =========================================================================== 软件光栅化兜底
class Software3DRenderer:
    """纯 numpy 软件 3D 渲染器（兜底；GPU 可用时由 live2d_gl.GL3DRenderer 接管）。"""

    def __init__(self, region_h: int = 260, detail: str = "medium"):
        self.mesh = build_character(detail)
        self.rig = DragonGirlRig(self.mesh)
        self.verts = self.mesh.verts
        self.faces = self.mesh.tris
        self.colors = self.mesh.colors
        self.parts = self.mesh.parts
        self.tri_tex = self.mesh.tri_tex
        self.uvs = self.mesh.uvs
        self.region_h = region_h
        self.camera_z = 4.6
        self.focal = 195.0
        self.last_ms = 0.0
        self._pidx = {p: np.where(self.parts == p)[0] for p in set(self.parts.tolist())}
        self._atlas = load_face_atlas()

    def status(self) -> dict:
        return {"engine": "software3d", "vertices": int(len(self.verts)), "triangles": int(len(self.faces)),
                "last_frame_ms": round(self.last_ms, 2), "numpy": np.__version__, "detail": self.mesh.detail}

    def _shade_frame(self, world, normals, cam: PetCamera, tile, w: int, h: int, alpha_bg: bool):
        t0 = time.perf_counter()
        v = cam.rotate(world)
        if abs(cam.yaw) < 1e-6 and abs(cam.pitch) < 1e-6:
            n = normals
        else:
            n = normals @ cam.view_rot().T
        sx, sy, dist = cam.project(v)
        z_view = v[:, 2]
        light = _unit(np.array([-0.35, 0.62, 0.70], dtype=np.float32))
        nd = np.abs(n @ light)
        rim = np.abs(n[:, 2]) * 0.10
        lit = np.clip(0.46 + 0.50 * nd + rim, 0.0, 1.12)
        shaded = np.clip(self.colors * lit[:, None], 0.0, 1.0)
        if alpha_bg:
            img = np.zeros((h, w, 4), dtype=np.float32)
        else:
            img = np.zeros((h, w, 3), dtype=np.float32)
            img[:, :] = np.array(KEY_RGB, dtype=np.float32) / 255.0
        zbuf = np.full((h, w), -1e9, dtype=np.float32)
        tris = self.faces
        order = np.argsort(z_view[tris].mean(axis=1))
        px, py, zv = sx, sy, z_view
        for ti in order:
            i0, i1, i2 = tris[ti]
            x0, x1, x2 = px[i0], px[i1], px[i2]
            y0, y1, y2 = py[i0], py[i1], py[i2]
            minx = max(0, int(math.floor(min(x0, x1, x2))))
            maxx = min(w - 1, int(math.ceil(max(x0, x1, x2))))
            miny = max(0, int(math.floor(min(y0, y1, y2))))
            maxy = min(h - 1, int(math.ceil(max(y0, y1, y2))))
            if minx > maxx or miny > maxy:
                continue
            denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(denom) < 1e-6:
                continue
            xs = np.arange(minx, maxx + 1, dtype=np.float32) + 0.5
            ys = np.arange(miny, maxy + 1, dtype=np.float32) + 0.5
            gx, gy = np.meshgrid(xs, ys)
            w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
            w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
            w2 = 1.0 - w0 - w1
            mask = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
            if not mask.any():
                continue
            zz = w0 * zv[i0] + w1 * zv[i1] + w2 * zv[i2]
            sub = zbuf[miny:maxy + 1, minx:maxx + 1]
            mask &= zz > sub
            if not mask.any():
                continue
            sub[mask] = zz[mask]
            sub_img = img[miny:maxy + 1, minx:maxx + 1]
            if self.tri_tex[ti] and self._atlas is not None and tile is not None:
                u = w0 * self.uvs[i0, 0] + w1 * self.uvs[i1, 0] + w2 * self.uvs[i2, 0]
                vv = w0 * self.uvs[i0, 1] + w1 * self.uvs[i1, 1] + w2 * self.uvs[i2, 1]
                tx = np.clip((u * 1024).astype(np.int32), 0, 1023)
                ty = np.clip(((1.0 - vv) * 512).astype(np.int32), 0, 511)
                texel = tile[ty, tx, :3].astype(np.float32) / 255.0
                lsh = (w0 * lit[i0] + w1 * lit[i1] + w2 * lit[i2])[..., None]
                col = np.clip(texel * (0.60 + 0.42 * lsh), 0.0, 1.0)
                if alpha_bg:
                    sub_img[mask, :3] = col[mask]
                    sub_img[mask, 3] = 1.0
                else:
                    sub_img[mask] = col[mask]
            else:
                c = (shaded[i0] + shaded[i1] + shaded[i2]) / 3.0
                if alpha_bg:
                    sub_img[mask, :3] = c
                    sub_img[mask, 3] = 1.0
                else:
                    sub_img[mask] = c
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return img

    def render_rgba(self, w: int, h: int, snap: dict) -> np.ndarray:
        """返回直通 alpha 的 RGBA uint8（H,W,4）。"""
        extras = _extras_from_snap(snap)
        cam = PetCamera(w, h, extras)
        world, normals = self.rig.pose(snap, extras)
        eye, mstate = face_state(snap)
        tile = self._atlas[eye, mstate] if self._atlas is not None else None
        img = self._shade_frame(world, normals, cam, tile, w, h, alpha_bg=True)
        return np.clip(img * 255.0 + 0.5, 0, 255).astype(np.uint8)

    def render(self, w: int, h: int, snap: dict) -> np.ndarray:
        """返回 uint8 RGB（背景为 KEY_RGB，兼容 GDI 色键窗口）。"""
        t0 = time.perf_counter()
        full_w, full_h = w, h
        ds = 2 if (w >= 240 and h >= 200) else 1
        sw, sh = max(1, w // ds), max(1, h // ds)
        extras = _extras_from_snap(snap)
        reg = extras.get("region")
        if isinstance(reg, (list, tuple)) and len(reg) == 2:
            extras = dict(extras)
            extras["region"] = [float(reg[0]) / ds, float(reg[1]) / ds]
        cam = PetCamera(sw, sh, extras)
        world, normals = self.rig.pose(snap, extras)
        eye, mstate = face_state(snap)
        tile = self._atlas[eye, mstate] if self._atlas is not None else None
        img = self._shade_frame(world, normals, cam, tile, sw, sh, alpha_bg=False)
        rgb = np.clip(img * 255.0 + 0.5, 0, 255).astype(np.uint8)
        if ds > 1:
            rgb = np.repeat(np.repeat(rgb, ds, axis=0), ds, axis=1)[:full_h, :full_w]
            if rgb.shape[0] < full_h or rgb.shape[1] < full_w:
                pad = np.empty((full_h, full_w, 3), dtype=np.uint8)
                pad[:, :] = KEY_RGB
                pad[:rgb.shape[0], :rgb.shape[1]] = rgb
                rgb = pad
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return rgb