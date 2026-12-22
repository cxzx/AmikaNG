# -*- coding: utf-8 -*-
"""2.5D 深度视差数字人渲染（自研 NumPy+cv2，无神经权重、不上云）。

方法论蒸馏（clean-room，不抄代码）：
- 3D-photo / LDI 分层深度视差：单图估深度→分层→虚拟相机 yaw/pitch 重投影，
  近层位移大+侧转时水平收缩（透视 foreshortening），远层补色防露洞。
- 动画十二原则：follow-through/overlapping action（发/裙/尾弹簧滞后）、
  slow-in-out（正弦+弹簧）、secondary action（眨眼/扫视/呼吸）。
- 口型=下颌刚性开合（下半脸整块下移），不拉伸脸颊 → 去橡皮感。
只用于小龙女（longnv）。主核不增文件，本模块属工具箱。
"""
from __future__ import annotations
import numpy as np
from typing import Optional

# 新立绘锚点（1254x1881 全身，黑底已抠）
FACE_CX = 0.385
EYE_Y = 0.152
MOUTH_Y = 0.184
CHIN_Y = 0.207
HEAD_CY = 0.16
TORSO_CX, TORSO_CY = 0.40, 0.34

_CACHE: dict = {}


def _smooth(x, a, b):
    t = np.clip((x - a) / max(1e-6, b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _g(nx, ny, cx, cy, sx, sy):
    return np.exp(-((nx - cx) ** 2) / (2 * sx * sx) - ((ny - cy) ** 2) / (2 * sy * sy))


class DepthRig:
    """单图深度分层装配（一次构建，逐帧复用）。"""

    def __init__(self, img: np.ndarray):
        import cv2
        self.h, self.w = img.shape[:2]
        h, w = self.h, self.w
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        nx, ny = xx / max(1, w), yy / max(1, h)
        alpha = img[..., 3].astype(np.float32) / 255.0
        rgb = img[..., :3].astype(np.float32)
        # --- 启发式深度：脸最前，角/发顶次之，躯干中，袖/裙中远，尾最远 ---
        D = np.full((h, w), 0.30, np.float32)
        D += 0.72 * _g(nx, ny, FACE_CX, 0.155, 0.085, 0.075)
        D += 0.45 * _g(nx, ny, 0.38, 0.06, 0.10, 0.05)
        D += 0.34 * _g(nx, ny, TORSO_CX, TORSO_CY, 0.16, 0.14)
        D += 0.18 * _g(nx, ny, 0.30, 0.47, 0.25, 0.12)
        tail_m = np.clip((nx - 0.60) / 0.30, 0, 1) * np.clip((ny - 0.45) / 0.30, 0, 1)
        D *= (1 - 0.55 * tail_m)
        D -= 0.10 * np.clip((ny - 0.55) / 0.40, 0, 1)
        D = np.clip(D, 0.05, 1.0)
        D = cv2.GaussianBlur(D, (0, 0), max(2.0, 0.02 * w))
        self.headness = cv2.GaussianBlur(
            np.clip(1 - (ny - 0.17) / 0.10, 0, 1) * _g(nx, ny, FACE_CX, 0.14, 0.17, 0.16),
            (0, 0), max(2.0, 0.015 * w))
        # --- 4 层 partition-of-unity 分层 ---
        c1 = _smooth(D, 0.30, 0.40); c2 = _smooth(D, 0.50, 0.60); c3 = _smooth(D, 0.70, 0.80)
        weights = [1 - c1, c1 * (1 - c2), c2 * (1 - c3), c3]
        self.layers = []
        k3 = np.ones((3, 3), np.uint8)
        for wk in weights:
            am = alpha * wk
            if am.max() < 0.02:
                continue
            z = float((D * am).sum() / max(1e-6, am.sum()))
            hn = float((self.headness * am).sum() / max(1e-6, am.sum()))
            # 补色：把本层颜色向外扩 6px，视差露洞时用扩展色填
            prem = rgb * wk[..., None]
            wext = wk.copy()
            for _ in range(6):
                prem = cv2.dilate(prem, k3)
                wext = cv2.dilate(wext, k3)
            rgb_ext = prem / np.maximum(wext[..., None], 1e-4)
            rgba_ext = np.dstack([np.clip(rgb_ext, 0, 255), am * 255]).astype(np.uint8)
            self.layers.append({"rgba": rgba_ext, "z": z, "hn": hn})
        self._prev: Optional[np.ndarray] = None
        self._sacc_t = -1.0
        self._sacc_target = 0.0
        # 静态权重场预计算（逐帧只做标量×场，保证实时）
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        nx, ny = xx / max(1, w), yy / max(1, h)
        F = {}
        F['tail_w'] = np.clip((nx - 0.60) / 0.30, 0, 1) * np.clip((ny - 0.45) / 0.35, 0, 1)
        F['tail_sx'] = np.sin(ny * 4.0 + 0.6); F['tail_sy'] = np.sin(nx * 3.0)
        F['hair_w'] = np.clip((0.55 - ny) / 0.45, 0, 1) * (np.clip((0.30 - nx) / 0.30, 0, 1) + np.clip((nx - 0.52) / 0.30, 0, 1))
        F['hair_s'] = np.sin(ny * 6.0 + 0.4)
        F['arm_w'] = np.exp(-((ny - 0.47) ** 2) / 0.02) * (np.clip((0.28 - nx) / 0.28, 0, 1) + np.clip((nx - 0.58) / 0.30, 0, 1))
        F['skirt_w'] = np.clip((ny - 0.50) / 0.45, 0, 1); F['skirt_s'] = np.sin(ny * 5.0 + 0.3)
        F['foot_w'] = np.clip((ny - 0.92) / 0.08, 0, 1)
        F['jaw'] = _smooth(ny, MOUTH_Y - 0.010, MOUTH_Y + 0.006) * (1 - _smooth(ny, CHIN_Y + 0.010, CHIN_Y + 0.035)) * np.exp(-((nx - FACE_CX) ** 2) / (2 * 0.055 ** 2))
        F['blink'] = np.clip(1 - np.abs(ny - EYE_Y) / 0.022, 0, 1) * np.exp(-((nx - FACE_CX) ** 2) / 0.010) * (EYE_Y * h - yy)
        F['eye_b'] = np.exp(-((ny - EYE_Y) ** 2) / (2 * 0.010 ** 2)) * np.exp(-((nx - FACE_CX) ** 2) / 0.006)
        F['brow'] = np.exp(-((ny - 0.128) ** 2) / 0.0012) * np.exp(-((nx - FACE_CX) ** 2) / 0.012)
        F['smile'] = np.exp(-((ny - 0.192) ** 2) / 0.0010) * (np.exp(-((nx - 0.345) ** 2) / 0.0010) + np.exp(-((nx - 0.425) ** 2) / 0.0010))
        F['eye_expr'] = np.clip(1 - np.abs(ny - 0.145) / 0.016, 0, 1) * np.exp(-((nx - FACE_CX) ** 2) / 0.012)
        self.F = {k: v.astype(np.float32) for k, v in F.items()}
        self.xx, self.yy = xx, yy

    def render(self, env: dict, t: float, state, fast: bool = False, dt: float = 1 / 30) -> np.ndarray:
        import cv2
        h, w = self.h, self.w
        energy = float(env.get("energy", env.get("open", 0.0)))
        nod = float(env.get("nod", 0.0))
        # 虚拟相机：yaw 顾盼 / pitch 点头 / roll 微偏头
        yaw = 0.11 * np.sin(t * 0.45) + 0.035 * np.sin(t * 1.15 + 1.7)
        pitch = 0.045 * np.sin(t * 0.7 + 0.5) + 0.06 * nod
        roll = 0.02 * np.sin(t * 0.5 + 2.0)
        st = state
        headx = st.update("headx", 6.0 * np.sin(t * 0.6), dt)
        heady = st.update("heady", 3.0 * np.sin(t * 0.9) + 5.0 * nod, dt)
        sway = float(env.get("sway", 0.0)) + 1.5 * np.sin(t * 0.7)
        br = np.sin(t * 1.6)
        accum = np.zeros((h, w, 4), np.float32)
        # 预分配缓冲，原地合成避免临时数组（实时关键）
        b3 = np.empty((h, w, 3), np.float32); b3b = np.empty((h, w, 3), np.float32)
        bA = np.empty((h, w, 1), np.float32); bAb = np.empty((h, w, 1), np.float32)
        sy_yaw = float(np.sin(yaw)); sy_pitch = float(np.sin(pitch))
        for L in self.layers:
            z, hn = L["z"], L["hn"]
            sx = 1.0 - 0.22 * abs(sy_yaw) * z          # 透视：侧转脸变窄
            sy = 1.0 + (0.010 * br if hn < 0.5 and z > 0.4 else 0.0)  # 呼吸仅躯干
            cx = (FACE_CX * hn + TORSO_CX * (1 - hn)) * w
            cy = (HEAD_CY * hn + 0.40 * (1 - hn)) * h
            deg = float(np.degrees(roll + yaw * 0.30 * hn))
            M = cv2.getRotationMatrix2D((cx, cy), deg, 1.0)
            M[0, 0] *= sx; M[1, 0] *= sx
            M[0, 1] *= sy; M[1, 1] *= sy
            M[0, 2] += sy_yaw * w * 0.22 * (z - 0.45) + headx * hn + sway
            M[1, 2] += sy_pitch * h * 0.10 * (z - 0.45) + heady * hn - (2.5 * br if hn < 0.5 and z > 0.4 else 0.0)
            wk = cv2.warpAffine(L["rgba"], M, (w, h), flags=cv2.INTER_LINEAR,
                                borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
            sa = wk[..., 3:4].astype(np.float32); sa /= 255.0
            omsa = 1.0 - sa
            np.multiply(wk[..., :3], sa, out=b3)
            np.multiply(accum[..., :3], omsa, out=b3b)
            np.add(b3, b3b, out=accum[..., :3])
            np.multiply(sa, 255.0, out=bA)
            np.multiply(accum[..., 3:4], omsa, out=bAb)
            np.add(bA, bAb, out=accum[..., 3:4])
        comp = accum.astype(np.uint8)
        comp = self._secondary(comp, env, t, st, dt, energy)
        # 时间平滑（轻微运动模糊，去抖/去 strobing）
        cf = comp.astype(np.float32)
        if self._prev is not None and self._prev.shape == cf.shape:
            cf = cv2.addWeighted(cf, 0.88, self._prev, 0.12, 0.0)
        self._prev = cf
        return cf.astype(np.uint8)

    def _secondary(self, comp: np.ndarray, env: dict, t: float, st, dt: float, energy: float) -> np.ndarray:
        """二级动作：静态权重场×标量弹簧（实时）；下颌刚性开合/眨眼/扫视/情绪。"""
        import cv2
        F = self.F
        tail = float(st.update("tail", 18.0 * np.sin(t * 1.3) + 8.0 * energy, dt))
        hair = float(st.update("hair", 9.0 * np.sin(t * 1.7) + 4.0 * energy, dt))
        skirt = float(st.update("skirt", 12.0 * np.sin(t * 1.1) + 5.0 * energy, dt))
        arm = float(st.update("arm", 7.0 * np.sin(t * 1.2), dt))
        foot = float(st.update("foot", 3.0 * np.sin(t * 0.6), dt))
        dx = F['tail_w'] * (tail * F['tail_sx']) + F['hair_w'] * (hair * F['hair_s']) \
            + F['arm_w'] * arm + F['skirt_w'] * (skirt * F['skirt_s']) + F['foot_w'] * foot
        dy = F['tail_w'] * (tail * 0.35 * F['tail_sy'])
        gest = env.get("gesture")
        if gest == "open":
            dx = dx + F['arm_w'] * 8.0; dy = dy + F['arm_w'] * -5.0
        elif gest == "point":
            dx = dx + F['arm_w'] * 11.0; dy = dy + F['arm_w'] * -8.0
        elif gest == "chop":
            dy = dy + F['arm_w'] * 9.0
        opn = float(env.get("open", 0.0))
        if opn > 0.01:
            dy = dy + F['jaw'] * (min(1.0, opn) * 8.0)
        blink = float(env.get("blink", 0.0))
        if blink > 0.01:
            dy = dy + F['blink'] * (min(1.0, blink) * 0.9)
        seg = int(t / 1.3)
        if seg != self._sacc_t:
            self._sacc_t = seg
            r = float(np.sin(seg * 12.9898) * 43758.5453)
            self._sacc_target = (r - np.floor(r) - 0.5) * 3.0
        sacc = st.update("sacc", self._sacc_target, dt, k=80.0, c=12.0)
        dx = dx + F['eye_b'] * sacc
        expr = env.get("expr") or {}
        brow = float(expr.get("brow", 0.0)); smile = float(expr.get("smile", 0.0)); eye = float(expr.get("eye", 0.0))
        if abs(brow) > 0.01:
            dy = dy + F['brow'] * (-6.0 * brow)
        if abs(smile) > 0.01:
            dy = dy + F['smile'] * (-4.5 * smile)
        if abs(eye) > 0.01:
            dy = dy + F['eye_expr'] * (-3.0 * eye)
        return cv2.remap(comp, (self.xx + dx).astype(np.float32), (self.yy + dy).astype(np.float32),
                         interpolation=cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))


def get_rig(img: np.ndarray) -> DepthRig:
    key = (img.shape, hash(img[::37, ::37].tobytes()))
    rig = _CACHE.get(key)
    if rig is None:
        rig = DepthRig(img)
        _CACHE.clear()
        _CACHE[key] = rig
    return rig


def render_frame(img: np.ndarray, env: dict, t: float, state=None, fast: bool = False, dt: float = 1 / 30) -> np.ndarray:
    """入口：深度视差渲染。fast=半分辨率。state 复用 digitalhuman_toolbox.SpringState。"""
    import cv2
    from .digitalhuman_toolbox import SpringState
    th, tw = img.shape[:2]
    work, sc = img, 1.0
    if fast and th > 320:
        sc = 0.5
        work = cv2.resize(img, (max(8, tw // 2), max(8, th // 2)), interpolation=cv2.INTER_AREA)
    rig = get_rig(work)
    out = rig.render(env, t, state if state is not None else SpringState(), fast=fast, dt=dt)
    if sc != 1.0:
        out = cv2.resize(out, (tw, th), interpolation=cv2.INTER_LINEAR)
    return out