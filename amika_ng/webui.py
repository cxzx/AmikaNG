"""移动端 Web / PWA 界面（0.20.0）—— 面向 iPhone / iPad / Android 手机与任意浏览器的 AmikaNG 入口。

纯 Python 标准库实现（http.server + 手写 PNG 图标 + Service Worker），零第三方依赖：

  * `amika-ng web`            本机起服务（默认 127.0.0.1:8765），浏览器打开即用
  * `amika-ng web --lan`      监听 0.0.0.0 并打印局域网地址，iPhone/iPad Safari 打开后
                              「分享 → 添加到主屏幕」即成为全屏 App（PWA）
  * `amika-ng web --token X`  设置访问口令（局域网共享时建议开启）

功能：
  * 移动端优先的对话界面（自绘龙女 SVG 头像 + 气泡对话 + 快捷指令）
  * 文件上传：相册照片、文件 App 文档、任意格式（multipart / 原始字节均可），
    直接进入 AmikaNG 附件库（attachments.py，复用磁盘探测自动换盘）
  * PWA：manifest.webmanifest + Service Worker + apple-touch-icon（iOS 主屏幕图标）
  * /api/status 返回平台、NPU 规划、存储概要；/api/chat 复用 PetAssistant 全部指令
    （/平台 /npu /软件 /生成 /生意 /账本 /技能 …），未配置大模型时给出本地兜底说明。
"""
from __future__ import annotations

import hmac
import json
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from . import __version__

# ---------------------------------------------------------------------------- 纯 Python PNG 图标
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    denom = vx * vx + vy * vy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
    cx, cy = ax + t * vx, ay + t * vy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def make_icon_png(size: int = 192) -> bytes:
    """生成 AmikaNG PWA 图标（深蓝渐变圆角底 + 青色龙女徽章 + 白色 A 字），纯标准库按需缓存。"""
    size = max(32, int(size))
    bg_top, bg_bot = _hex("#16233a"), _hex("#0c1422")
    teal, gold, white = _hex("#4fd1c5"), _hex("#f2c14e"), _hex("#f4f9ff")
    r = size * 0.22
    cx = cy = size / 2.0
    rows: list[bytes] = []
    for y in range(size):
        row = bytearray()
        ty = y / max(1, size - 1)
        br, bg, bb = (int(bg_top[i] + (bg_bot[i] - bg_top[i]) * ty) for i in range(3))
        for x in range(size):
            # 圆角矩形遮罩
            qx = min(x, size - 1 - x)
            qy = min(y, size - 1 - y)
            if qx < r and qy < r and ((qx - r) ** 2 + (qy - r) ** 2) > r * r:
                row += b"\x00\x00\x00\x00"
                continue
            rr, gg, bb2, aa = br, bg, bb, 255
            # 外圈青色光环
            d = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) ** 0.5
            if abs(d - size * 0.40) < size * 0.035:
                rr, gg, bb2 = teal
            # 龙角（金色小三角）
            for sx in (-1, 1):
                bx = cx + sx * size * 0.17
                if size * 0.55 < y < size * 0.76:
                    half = (size * 0.76 - y) * 0.42
                    if abs(x + 0.5 - bx) < half:
                        rr, gg, bb2 = gold
            # 龙女脸（浅肤色圆）
            fd = ((x + 0.5 - cx) / (size * 0.22)) ** 2 + ((y + 0.5 - cy - size * 0.04) / (size * 0.20)) ** 2
            if fd <= 1.0:
                rr, gg, bb2 = _hex("#ffe0cf")
                # 眼睛（青色，带眨眼横线）
                for sx in (-1, 1):
                    ex, ey = cx + sx * size * 0.085, cy + size * 0.03
                    if ((x + 0.5 - ex) ** 2 + (y + 0.5 - ey) ** 2) ** 0.5 < size * 0.032:
                        rr, gg, bb2 = teal
                # 腮红
                for sx in (-1, 1):
                    ex, ey = cx + sx * size * 0.15, cy + size * 0.11
                    if ((x + 0.5 - ex) ** 2 + (y + 0.5 - ey) ** 2) ** 0.5 < size * 0.03:
                        rr, gg, bb2 = _hex("#ff9aa2")
            # 白色 A 字（下半部）
            ax, ay = cx, cy + size * 0.005
            col = white
            d1 = _seg_dist(x + 0.5, y + 0.5, ax - size * 0.085, ay + size * 0.10, ax, ay - size * 0.06)
            d2 = _seg_dist(x + 0.5, y + 0.5, ax + size * 0.085, ay + size * 0.10, ax, ay - size * 0.06)
            d3 = _seg_dist(x + 0.5, y + 0.5, ax - size * 0.05, ay + size * 0.05, ax + size * 0.05, ay + size * 0.05)
            if y + 0.5 < cy + size * 0.13 and min(d1, d2, d3) < size * 0.018:
                rr, gg, bb2 = col
            row += bytes((rr, gg, bb2, aa))
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(raw, 9)) + _png_chunk(b"IEND", b""))


_ICON_CACHE: dict[int, bytes] = {}


def icon_png(size: int = 192) -> bytes:
    if size not in _ICON_CACHE:
        _ICON_CACHE[size] = make_icon_png(size)
    return _ICON_CACHE[size]


# ---------------------------------------------------------------------------- 前端页面
_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<meta name="theme-color" content="#0c1422">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="AmikaNG">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="icon" type="image/png" href="/icon.png">
<title>AmikaNG · 艾米卡数字人</title>
<style>
:root{--bg:#0c1422;--panel:#16233a;--line:#2a3d5c;--text:#e8f1ff;--muted:#8fa6c8;--accent:#4fd1c5;--gold:#f2c14e;--user:#1b7f8a}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0;height:100%;background:var(--bg);color:var(--text);font:15px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans SC","Microsoft YaHei",sans-serif;overscroll-behavior:none}
body{display:flex;flex-direction:column;height:100dvh;padding-top:env(safe-area-inset-top);padding-bottom:env(safe-area-inset-bottom);position:relative}
header{display:flex;align-items:center;gap:8px;padding:8px 12px;background:linear-gradient(180deg,#16233a,#101826);border-bottom:1px solid var(--line);flex:none;z-index:5}
header .name{font-weight:700;font-size:15px;letter-spacing:.3px;white-space:nowrap}
header .sub{font-size:10.5px;color:var(--muted);max-width:46vw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
header .dot{width:8px;height:8px;border-radius:50%;background:var(--accent);flex:none;box-shadow:0 0 8px var(--accent)}
.hbtn{flex:none;height:32px;padding:0 10px;border-radius:10px;border:1px solid var(--line);background:var(--panel);color:var(--text);font-size:12.5px;cursor:pointer}
.hbtn.on{border-color:var(--accent);color:var(--accent)}
#stage{position:relative;flex:none;height:31vh;min-height:180px;max-height:300px;background:#0c1422;border-bottom:1px solid var(--line);overflow:hidden}
#dh-canvas{width:100%;height:100%;display:block;touch-action:none}
#stage .tag{position:absolute;left:10px;top:8px;padding:3px 9px;border-radius:999px;background:rgba(12,20,34,.72);border:1px solid rgba(79,209,197,.35);font-size:11.5px;color:var(--text);pointer-events:none}
#stage .emo{position:absolute;right:10px;top:8px;padding:3px 9px;border-radius:999px;background:rgba(12,20,34,.72);border:1px solid rgba(242,193,78,.4);font-size:11.5px;color:var(--gold);pointer-events:none}
#stage .tools{position:absolute;right:8px;bottom:8px;display:flex;gap:6px}
#stage .tools button{height:30px;width:34px;border-radius:10px;border:1px solid var(--line);background:rgba(22,35,58,.82);color:var(--text);font-size:14px;line-height:1;cursor:pointer}
#stage .tools button.on{border-color:var(--accent);color:var(--accent)}
#stage .tools button:active{transform:scale(.94)}
#chat{flex:1;overflow-y:auto;padding:10px 12px 4px;display:flex;flex-direction:column;gap:8px;-webkit-overflow-scrolling:touch}
.msg{max-width:86%;padding:9px 12px;border-radius:16px;white-space:pre-wrap;word-break:break-word;font-size:14.5px;line-height:1.6}
.msg.bot{background:var(--panel);border:1px solid var(--line);border-bottom-left-radius:4px;align-self:flex-start}
.msg.user{background:var(--user);color:#fff;border-bottom-right-radius:4px;align-self:flex-end}
.msg.sys{align-self:center;background:transparent;color:var(--muted);font-size:12px;padding:1px 4px;text-align:center}
.msg a{color:var(--accent)}
#chips{display:flex;gap:7px;overflow-x:auto;padding:5px 12px;flex:none;scrollbar-width:none}
#chips::-webkit-scrollbar{display:none}
.chip{flex:none;padding:5px 11px;border:1px solid var(--line);border-radius:999px;background:#101826;color:var(--muted);font-size:12px;white-space:nowrap;cursor:pointer}
.chip:active{background:var(--panel);color:var(--text)}
#composer{display:flex;align-items:flex-end;gap:7px;padding:7px 9px calc(7px + env(safe-area-inset-bottom));background:#101826;border-top:1px solid var(--line);flex:none}
#attach{display:none}
.cbtn{width:40px;height:40px;border-radius:12px;border:1px solid var(--line);background:var(--panel);color:var(--accent);display:flex;align-items:center;justify-content:center;font-size:18px;flex:none;cursor:pointer;user-select:none}
.cbtn:active{background:#1e3354}
.cbtn.rec{background:#7a1f2b;border-color:#ff6b7d;color:#fff;animation:pulse 1s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.55}}
#input{flex:1;min-height:40px;max-height:110px;resize:none;border-radius:12px;border:1px solid var(--line);background:var(--panel);color:var(--text);padding:9px 11px;font:inherit;font-size:16px;outline:none}
#input:focus{border-color:var(--accent)}
#send{height:40px;padding:0 15px;border-radius:12px;border:0;background:var(--accent);color:#062126;font-weight:700;font-size:14.5px;flex:none;cursor:pointer}
#send:disabled{opacity:.45}
#hint{display:none;margin:0 12px 4px;padding:8px 10px;border-radius:10px;background:#1a2b44;color:var(--muted);font-size:12px}
#home-panel{position:absolute;left:0;right:0;top:0;bottom:0;background:rgba(8,13,22,.97);z-index:20;display:none;flex-direction:column;padding-top:env(safe-area-inset-top)}
#home-panel.show{display:flex}
#home-panel .hp-head{display:flex;align-items:center;gap:8px;padding:10px 12px;border-bottom:1px solid var(--line)}
#home-panel .hp-head b{flex:1;font-size:16px}
#home-panel .hp-actions{display:flex;gap:8px;padding:10px 12px;overflow-x:auto}
#home-panel .hp-actions button{flex:none;height:34px;padding:0 12px;border-radius:10px;border:1px solid var(--line);background:var(--panel);color:var(--text);font-size:13px;cursor:pointer}
#home-panel .hp-actions button.primary{background:var(--accent);color:#062126;border:0;font-weight:700}
#home-list{flex:1;overflow-y:auto;padding:4px 12px 20px;display:flex;flex-direction:column;gap:10px}
.dev-card{border:1px solid var(--line);background:var(--panel);border-radius:14px;padding:10px 12px}
.dev-card .top{display:flex;align-items:center;gap:8px}
.dev-card .nm{font-weight:600;font-size:14.5px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dev-card .badge{font-size:11px;padding:2px 7px;border-radius:999px;border:1px solid var(--line);color:var(--muted);flex:none}
.dev-card .badge.on{color:#062126;background:var(--accent);border:0}
.dev-card .meta{font-size:11.5px;color:var(--muted);margin-top:3px;word-break:break-all}
.dev-card .ops{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}
.dev-card .ops button{height:32px;padding:0 14px;border-radius:9px;border:1px solid var(--line);background:#101826;color:var(--text);font-size:13px;cursor:pointer}
.dev-card .ops button:active{background:#1e3354}
.empty{color:var(--muted);font-size:13px;text-align:center;padding:26px 10px;line-height:1.9}
#toast{position:absolute;left:50%;bottom:96px;transform:translateX(-50%);background:rgba(15,25,42,.95);border:1px solid var(--line);color:var(--text);padding:7px 13px;border-radius:999px;font-size:12.5px;z-index:30;display:none;max-width:86vw;text-align:center}
</style>
</head>
<body>
<header>
  <div class="dot"></div>
  <div style="flex:1;min-width:0">
    <div class="name" id="h-name">Amika · 艾米卡</div>
    <div class="sub" id="status">连接中…</div>
  </div>
  <button class="hbtn" id="btn-home" type="button">⌂ 家居</button>
  <button class="hbtn" id="btn-home-refresh" type="button" title="刷新设备" style="display:none">↻</button>
</header>
<section id="stage">
  <canvas id="dh-canvas"></canvas>
  <div class="tag" id="dh-tag">艾米卡 · 龙女助手</div>
  <div class="emo" id="dh-emo">平静</div>
  <div class="tools">
    <button id="btn-tts" type="button" title="语音朗读 / 口型同步">🔊</button>
    <button id="btn-char" type="button" title="切换数字人角色">👤</button>
    <button id="btn-pat" type="button" title="摸摸头">✋</button>
  </div>
</section>
<div id="hint">需要访问口令：请在地址后加 <b>?token=你的口令</b> 重新打开本页。</div>
<main id="chat"></main>
<div id="chips">
  <button class="chip" data-t="/平台">/平台</button>
  <button class="chip" data-t="/家居 设备">/家居</button>
  <button class="chip" data-t="/npu">/npu</button>
  <button class="chip" data-t="/生成 docx 一份工作周报模板">/生成</button>
  <button class="chip" data-t="/生意 开一家奶茶店怎么做">/生意</button>
  <button class="chip" data-t="/技能覆盖">/技能</button>
  <button class="chip" data-t="/数字人">/数字人</button>
</div>
<form id="composer" autocomplete="off">
  <input id="attach" type="file" multiple>
  <label class="cbtn" for="attach" title="上传图片/文件">＋</label>
  <button class="cbtn" id="btn-mic" type="button" title="语音输入">🎤</button>
  <textarea id="input" rows="1" placeholder="和 Amika 说点什么…（可上传图片/任意文件）"></textarea>
  <button id="send" type="submit">发送</button>
</form>
<section id="home-panel">
  <div class="hp-head">
    <b>🏠 智能家居</b>
    <button class="hbtn" id="hp-scan" type="button">局域网发现</button>
    <button class="hbtn" id="hp-deep" type="button">深扫子网</button>
    <button class="hbtn" id="hp-ha" type="button">同步 HA</button>
    <button class="hbtn" id="hp-close" type="button">关闭</button>
  </div>
  <div class="hp-actions" id="hp-actions">
    <button id="hp-reload" type="button">刷新列表</button>
    <span style="font-size:11.5px;color:var(--muted);align-self:center;padding-left:4px">参考 Home Assistant：ARP/SSDP/mDNS/子网扫描 + HA REST + Tasmota/Shelly/Hue/Yeelight 直控</span>
  </div>
  <div id="home-list"><div class="empty">正在读取设备…</div></div>
</section>
<div id="toast"></div>
<script>
const $ = s => document.querySelector(s);
const chat = $('#chat'), input = $('#input'), sendBtn = $('#send');
let TOKEN = new URLSearchParams(location.search).get('token') || localStorage.getItem('amika_token') || '';
if (TOKEN) localStorage.setItem('amika_token', TOKEN);
function api(path, opts){
  const u = new URL(path, location.origin);
  if (TOKEN) u.searchParams.set('token', TOKEN);
  return fetch(u, opts);
}
function esc(s){ return String(s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
function toast(t, ms){
  const el = $('#toast'); el.textContent = t; el.style.display = 'block';
  clearTimeout(el._t); el._t = setTimeout(() => { el.style.display = 'none'; }, ms || 2200);
}
function add(role, text){
  const d = document.createElement('div');
  d.className = 'msg ' + role;
  d.innerHTML = esc(text).replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener">$1</a>');
  chat.appendChild(d); chat.scrollTop = chat.scrollHeight; return d;
}

/* ---------------- 自研数字人 Canvas 引擎（参考开源数字人项目的表情/口型/TTS 交互思路） ---------------- */
const DH = {
  chars: [], ci: 0, emo: 'neutral', intensity: .4, gaze: {x: 0, y: 0},
  speaking: false, speakStart: 0, speakDur: 0, visemes: [], visIdx: 0,
  blinkAt: 0, patAt: 0, patEmo: '', petals: [], dpr: 1, w: 0, h: 0,
};
const EMO_LABEL = {neutral:'平静', happy:'开心', sad:'难过', angry:'生气', surprised:'惊讶', shy:'害羞', thinking:'思考'};
const charNow = () => DH.chars[DH.ci] || {name:'艾米卡', title:'东方青龙 · 真人感 AI 助手', hair:'#121e2c', hair_dark:'#0a121c', horn:'#70cac4', horn_dark:'#2f8a86', skin:'#f7e0cd', eye:'#2e949c', dress:'#165474', dress_dark:'#0c2e48', accent:'#4fd1c5', blush:'#ee9696', bg_top:'#10202c', bg_bottom:'#081018', voice_lang:'zh-CN', voice_pitch:1.06, voice_rate:1.0};
function setEmotion(emo, label, intensity){
  if (emo && EMO_LABEL[emo] !== undefined) DH.emo = emo;
  DH.intensity = Math.max(.2, Math.min(1, Number(intensity) || .45));
  $('#dh-emo').textContent = label || EMO_LABEL[DH.emo] || DH.emo;
}
function dhResize(){
  const c = $('#dh-canvas'), r = c.getBoundingClientRect();
  DH.dpr = Math.min(2, window.devicePixelRatio || 1);
  DH.w = Math.max(1, r.width); DH.h = Math.max(1, r.height);
  c.width = Math.round(DH.w * DH.dpr); c.height = Math.round(DH.h * DH.dpr);
}
function ellipse(ctx, x, y, rx, ry, fill, stroke){
  ctx.beginPath(); ctx.ellipse(x, y, Math.max(.1, rx), Math.max(.1, ry), 0, 0, Math.PI * 2);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.strokeStyle = stroke; ctx.stroke(); }
}
function mouthOpen(){
  if (!DH.speaking) return 0;
  const v = DH.visemes;
  const map = {a:1.0, o:.85, e:.6, i:.34, u:.45, m:.06, f:.22, c:.3, rest:.05};
  const idx = v.length ? DH.visIdx % v.length : 0;
  const base = v.length ? (map[v[idx]] ?? .25) : .55;
  const sway = .5 + .5 * Math.sin(performance.now() / 85);
  return Math.max(.04, base * (.65 + .35 * sway));
}
function drawFrame(now){
  const c = $('#dh-canvas'); const ctx = c.getContext('2d');
  const ch = charNow();
  const w = DH.w, h = DH.h;
  ctx.setTransform(DH.dpr, 0, 0, DH.dpr, 0, 0);
  // 背景渐变 + 光晕
  const g = ctx.createLinearGradient(0, 0, 0, h);
  g.addColorStop(0, ch.bg_top); g.addColorStop(1, ch.bg_bottom);
  ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
  const cx = w / 2, cy = h * 0.54;
  const S = Math.min(w / 330, h / 250) * 1.05;
  const halo = ctx.createRadialGradient(cx, cy - 6 * S, 6 * S, cx, cy, 120 * S);
  halo.addColorStop(0, (ch.accent || '#4fd1c5') + '55'); halo.addColorStop(1, 'transparent');
  ctx.fillStyle = halo; ctx.fillRect(0, 0, w, h);
  // 呼吸/漂浮
  const bob = Math.sin(now / 900) * 3 * S;
  ctx.save(); ctx.translate(cx, cy + bob); ctx.scale(S, S);
  // 肩/服装
  ctx.beginPath();
  ctx.moveTo(-74, 104); ctx.quadraticCurveTo(-66, 58, -26, 52);
  ctx.lineTo(26, 52); ctx.quadraticCurveTo(66, 58, 74, 104); ctx.closePath();
  ctx.fillStyle = ch.dress; ctx.fill();
  ctx.beginPath(); ctx.moveTo(-18, 50); ctx.quadraticCurveTo(0, 78, 18, 50); ctx.lineTo(8, 46); ctx.lineTo(-8, 46); ctx.closePath();
  ctx.fillStyle = ch.skin; ctx.fill();
  ctx.beginPath(); ctx.moveTo(-10, 78); ctx.quadraticCurveTo(0, 86, 10, 78); ctx.strokeStyle = ch.horn; ctx.lineWidth = 2; ctx.stroke();
  // 后发
  ellipse(ctx, 0, -8, 62, 66, ch.hair_dark);
  ctx.beginPath();
  ctx.moveTo(-58, -8); ctx.quadraticCurveTo(-74, 52, -50, 84); ctx.quadraticCurveTo(-42, 40, -44, -2); ctx.closePath(); ctx.fillStyle = ch.hair_dark; ctx.fill();
  ctx.beginPath();
  ctx.moveTo(58, -8); ctx.quadraticCurveTo(74, 52, 50, 84); ctx.quadraticCurveTo(42, 40, 44, -2); ctx.closePath(); ctx.fillStyle = ch.hair_dark; ctx.fill();
  // 龙角
  for (const sx of [-1, 1]) {
    ctx.beginPath();
    ctx.moveTo(sx * 28, -46);
    ctx.quadraticCurveTo(sx * 44, -72, sx * 36, -86);
    ctx.quadraticCurveTo(sx * 30, -70, sx * 18, -52); ctx.closePath();
    ctx.fillStyle = ch.horn; ctx.fill();
    ctx.strokeStyle = ch.horn_dark; ctx.lineWidth = 1.5; ctx.stroke();
  }
  // 耳朵
  ellipse(ctx, -43, 6, 7, 10, ch.skin); ellipse(ctx, 43, 6, 7, 10, ch.skin);
  // 脸
  ellipse(ctx, 0, 0, 44, 46, ch.skin);
  // 刘海：中分露额（东方青龙额印可见）
  for (const sx of [-1, 1]) {
    ctx.beginPath();
    ctx.moveTo(sx * 46, -6); ctx.quadraticCurveTo(sx * 43, -51, 0, -55);
    ctx.quadraticCurveTo(sx * 16, -45, sx * 8, -29);
    ctx.quadraticCurveTo(sx * 24, -27, sx * 36, -8); ctx.closePath();
    ctx.fillStyle = ch.hair; ctx.fill();
  }
  // 东方青龙额印：青玉龙鳞菱形 + 两侧云纹
  ctx.fillStyle = ch.horn; ctx.strokeStyle = '#e6fffb'; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(0, -39); ctx.lineTo(4.5, -32); ctx.lineTo(0, -25); ctx.lineTo(-4.5, -32); ctx.closePath(); ctx.fill(); ctx.stroke();
  ctx.strokeStyle = ch.accent + 'bb'; ctx.lineWidth = 1.2;
  for (const sx of [-1, 1]) {
    ctx.beginPath(); ctx.arc(sx * 10, -33, 4.5, sx > 0 ? -0.7 : 1.7, sx > 0 ? 1.2 : 3.6); ctx.stroke();
  }
  // 呆毛
  ctx.beginPath(); ctx.moveTo(0, -53); ctx.quadraticCurveTo(8, -66, 16, -60); ctx.strokeStyle = ch.hair; ctx.lineWidth = 3; ctx.stroke();
  // 眨眼
  if (now >= DH.blinkAt) { DH.blinkAt = now + 2600 + Math.random() * 3200; DH._blinkUntil = now + 120; }
  const blink = now < (DH._blinkUntil || 0);
  // 表情对眼睛/眉毛/嘴的影响
  const em = DH.emo;
  const eyeY = 5, gazeX = DH.gaze.x * 3.2, gazeY = DH.gaze.y * 2.4;
  for (const sx of [-1, 1]) {
    // 眉毛
    ctx.strokeStyle = ch.hair_dark; ctx.lineWidth = 2.2; ctx.lineCap = 'round';
    ctx.beginPath();
    let by = -14, tilt = 0;
    if (em === 'angry') tilt = sx * 3; else if (em === 'sad') tilt = -sx * 2.5; else if (em === 'surprised') by = -17;
    ctx.moveTo(sx * 12, by + tilt); ctx.quadraticCurveTo(sx * 20, by - 3, sx * 28, by + tilt * .4); ctx.stroke();
    // 眼睛
    if (blink || em === 'happy' && DH.intensity > .6 && false) {
      ctx.beginPath(); ctx.moveTo(sx * 12, eyeY); ctx.quadraticCurveTo(sx * 20, eyeY + 3, sx * 28, eyeY); ctx.strokeStyle = '#4a3b4f'; ctx.lineWidth = 2.2; ctx.stroke();
    } else if (em === 'happy' && false) {
      // reserved
    } else {
      const big = em === 'surprised' ? 1.22 : (em === 'shy' ? .9 : 1);
      ellipse(ctx, sx * 20, eyeY, 8.2, 9.6 * big, '#ffffff');
      ellipse(ctx, sx * 20 + gazeX, eyeY + gazeY, 5.6, 7.4 * big, ch.eye);
      ellipse(ctx, sx * 20 + gazeX, eyeY + gazeY, 2.7, 3.6 * big, '#12202b');
      ellipse(ctx, sx * 20 + gazeX - 2, eyeY + gazeY - 2.6 * big, 1.8, 2.0, '#ffffff');
      // 上挑丹凤眼线
      ctx.beginPath(); ctx.moveTo(sx * 11, eyeY - 4); ctx.quadraticCurveTo(sx * 20, eyeY - 12 * big, sx * 30, eyeY - 8); ctx.lineTo(sx * 33, eyeY - 11); ctx.strokeStyle = '#3b3147'; ctx.lineWidth = 2.4; ctx.stroke();
    }
  }
  // 腮红（害羞 / 被摸头）
  const patLeft = Math.max(0, 1 - (now - DH.patAt) / 1800);
  const blushA = Math.min(.9, (em === 'shy' ? .55 : (em === 'happy' ? .35 : .18)) + patLeft * .6);
  ellipse(ctx, -31, 16, 6.5, 3.6, 'rgba(255,154,162,' + blushA + ')');
  ellipse(ctx, 31, 16, 6.5, 3.6, 'rgba(255,154,162,' + blushA + ')');
  // 嘴：说话时口型同步；否则按情绪
  const open = mouthOpen();
  ctx.strokeStyle = '#b4545f'; ctx.fillStyle = '#7d2b3a'; ctx.lineWidth = 2; ctx.lineCap = 'round';
  if (DH.speaking && open > .08) {
    ctx.beginPath(); ctx.ellipse(0, 22, 6 + open * 6, 1.5 + open * 8, 0, 0, Math.PI * 2);
    ctx.fillStyle = '#8f3342'; ctx.fill(); ctx.strokeStyle = '#b4545f'; ctx.stroke();
  } else if (em === 'happy') {
    ctx.beginPath(); ctx.moveTo(-9, 20); ctx.quadraticCurveTo(0, 30, 9, 20); ctx.stroke();
  } else if (em === 'sad') {
    ctx.beginPath(); ctx.moveTo(-7, 25); ctx.quadraticCurveTo(0, 20, 7, 25); ctx.stroke();
  } else if (em === 'angry') {
    ctx.beginPath(); ctx.moveTo(-7, 24); ctx.lineTo(7, 24); ctx.stroke();
  } else if (em === 'surprised') {
    ctx.beginPath(); ctx.ellipse(0, 23, 3.4, 4.6, 0, 0, Math.PI * 2); ctx.fillStyle = '#8f3342'; ctx.fill();
  } else if (em === 'shy') {
    ctx.beginPath(); ctx.moveTo(-4, 22); ctx.quadraticCurveTo(0, 25, 4, 22); ctx.stroke();
  } else if (em === 'thinking') {
    ctx.beginPath(); ctx.moveTo(-3, 23); ctx.lineTo(5, 23); ctx.stroke();
  } else {
    ctx.beginPath(); ctx.moveTo(-7, 21); ctx.quadraticCurveTo(0, 26, 7, 21); ctx.stroke();
  }
  // 情绪粒子
  if (em === 'happy') {
    for (let i = 0; i < 3; i++) {
      const px = -34 + i * 34 + Math.sin(now / 700 + i) * 4, py = -58 - ((now / 22 + i * 30) % 26);
      ctx.fillStyle = ch.accent + 'cc'; ctx.beginPath();
      ctx.moveTo(px, py - 4); ctx.lineTo(px + 2.6, py); ctx.lineTo(px, py + 4); ctx.lineTo(px - 2.6, py); ctx.closePath(); ctx.fill();
    }
  }
  if (em === 'thinking') {
    for (let i = 0; i < 3; i++) {
      ctx.fillStyle = 'rgba(232,241,255,' + (0.25 + 0.5 * ((Math.sin(now / 300 - i) + 1) / 2)) + ')';
      ctx.beginPath(); ctx.arc(48 + i * 7, -40, 2.2, 0, Math.PI * 2); ctx.fill();
    }
  }
  // 摸头爱心
  if (patLeft > 0) {
    ctx.globalAlpha = patLeft; ctx.fillStyle = '#ff8fa3'; ctx.font = '16px sans-serif';
    ctx.fillText('♥', 28 + (1 - patLeft) * 14, -62 - (1 - patLeft) * 26); ctx.globalAlpha = 1;
  }
  ctx.restore();
  // 正在说话底栏进度微光
  if (DH.speaking) {
    const p = Math.min(1, (now - DH.speakStart) / Math.max(600, DH.speakDur));
    ctx.fillStyle = ch.accent + '88'; ctx.fillRect(0, h - 2, w * Math.max(.04, 1 - p), 2);
  }
  requestAnimationFrame(drawFrame);
}
function startLip(visemes, durationMs){
  DH.visemes = Array.isArray(visemes) ? visemes : [];
  DH.speakDur = Math.max(600, Number(durationMs) || 2400);
  DH.speakStart = performance.now(); DH.viTimer = DH.viTimer || setInterval(() => { DH.visIdx++; }, 105);
  DH.speaking = true; clearTimeout(DH.endTimer);
  DH.endTimer = setTimeout(() => { DH.speaking = false; }, DH.speakDur);
}
function stopLip(){ DH.speaking = false; clearTimeout(DH.endTimer); }
let ttsOn = localStorage.getItem('amika_tts') !== '0';
function refreshTtsBtn(){ $('#btn-tts').classList.toggle('on', ttsOn); $('#btn-tts').title = ttsOn ? '语音朗读：开' : '语音朗读：关'; }
function dhSpeak(text, visemes, durationMs, emotion, intensity){
  if (!text) return;
  setEmotion(emotion, null, intensity);
  const minimal = {speaking: true, visemes: visemes || [], duration_ms: durationMs || 2200};
  startLip(minimal.visemes, minimal.duration_ms);
  if (!ttsOn || !('speechSynthesis' in window)) return;
  try {
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    const ch = charNow();
    u.lang = ch.voice_lang || 'zh-CN'; u.pitch = Number(ch.voice_pitch) || 1.05; u.rate = Number(ch.voice_rate) || 1.02;
    const voices = window.speechSynthesis.getVoices ? window.speechSynthesis.getVoices() : [];
    const match = voices.find(v => (v.lang || '').toLowerCase().startsWith((u.lang || 'zh').slice(0, 2).toLowerCase()));
    if (match) u.voice = match;
    let est = Math.max(900, (durationMs || 2000));
    u.onstart = () => { startLip(minimal.visemes, est); };
    u.onboundary = () => { DH.visIdx += 2; };
    u.onend = () => { stopLip(); };
    u.onerror = () => { stopLip(); };
    window.speechSynthesis.speak(u);
  } catch (e) { /* 保持模拟口型 */ }
}
/* 触摸/鼠标：视线跟随 + 摸头 */
(function bindStage(){
  const c = $('#dh-canvas');
  function setGaze(ev){
    const r = c.getBoundingClientRect();
    const pt = ev.touches ? ev.touches[0] : ev;
    if (!pt) return;
    DH.gaze.x = Math.max(-1, Math.min(1, ((pt.clientX - (r.left + r.width / 2)) / (r.width / 2))));
    DH.gaze.y = Math.max(-1, Math.min(1, ((pt.clientY - (r.top + r.height * .45)) / (r.height / 2))));
  }
  c.addEventListener('pointermove', setGaze, {passive: true});
  c.addEventListener('pointerdown', ev => {
    setGaze(ev); DH.patAt = performance.now();
    DH.speakDur = DH.speakDur || 0;
    if (!DH.speaking) { setEmotion('shy', '害羞', .8); clearTimeout(DH._patEmoT); DH._patEmoT = setTimeout(() => setEmotion('neutral', null, .3), 1800); }
    toast(charNow().name + '：嘿嘿，摸头会害羞啦～', 1400);
  }, {passive: true});
  $('#btn-pat').addEventListener('click', () => { DH.patAt = performance.now(); setEmotion('shy', '害羞', .85); toast('摸摸头 ♥', 1200); clearTimeout(DH._patEmoT); DH._patEmoT = setTimeout(() => setEmotion('neutral', null, .3), 1800); });
  $('#btn-tts').addEventListener('click', () => { ttsOn = !ttsOn; localStorage.setItem('amika_tts', ttsOn ? '1' : '0'); refreshTtsBtn(); if (!ttsOn && 'speechSynthesis' in window) { try { window.speechSynthesis.cancel(); stopLip(); } catch(e){} } toast(ttsOn ? '语音朗读：开（说话时口型同步）' : '语音朗读：关'); });
  $('#btn-char').addEventListener('click', () => {
    if (!DH.chars.length) return; DH.ci = (DH.ci + 1) % DH.chars.length;
    const ch = charNow(); $('#h-name').textContent = 'Amika · ' + ch.name; $('#dh-tag').textContent = ch.name + ' · ' + (ch.title || '数字人');
    $('#dh-emo').textContent = EMO_LABEL[DH.emo] || '平静'; toast('已切换数字人：' + ch.name + '（' + (ch.title || '') + '）', 1600);
  });
  window.addEventListener('resize', dhResize);
  if (window.ResizeObserver) new ResizeObserver(dhResize).observe($('#stage'));
})();

/* ---------------- 对话 ---------------- */
function replyOrOffline(j){
  return (j && j.text) ? j.text : '（无回复）';
}
let busy = false;
async function send(text){
  text = (text || '').trim();
  if (!text || busy) return;
  busy = true; sendBtn.disabled = true;
  add('user', text); input.value = ''; input.style.height = 'auto';
  setEmotion('thinking', '思考', .5);
  const pending = add('bot', '思考中…');
  try {
    const r = await api('/api/chat', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({text})});
    if (r.status === 401){ pending.remove(); $('#hint').style.display = 'block'; add('sys', '需要访问口令（在地址后加 ?token=...）'); setEmotion('neutral', null, .3); return; }
    const j = await r.json();
    const txt = replyOrOffline(j);
    pending.textContent = txt;
    // 融合化身：后端切换了角色时，Web/PWA 数字人立即换成同一角色与配色
    if (j.digital_human && j.digital_human.character){
      const idx = (DH.chars || []).findIndex(c => c.id === j.digital_human.character);
      if (idx >= 0 && idx !== DH.ci){ DH.ci = idx; const c = charNow(); $('#h-name').textContent = 'Amika · ' + c.name; $('#dh-tag').textContent = c.name + ' · ' + (c.title || '数字人'); }
    }
    dhSpeak(j.speech_text || txt, j.visemes || [], j.duration_ms || 0, j.emotion || 'neutral', j.intensity);
    if (j.emotion) setEmotion(j.emotion, j.emotion_label, j.intensity);
  } catch(e) {
    pending.textContent = '网络错误：' + e; setEmotion('sad', '难过', .5);
  } finally {
    busy = false; sendBtn.disabled = false; chat.scrollTop = chat.scrollHeight;
  }
}
$('#composer').addEventListener('submit', e => { e.preventDefault(); send(input.value); });
input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey){ e.preventDefault(); send(input.value); } });
input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = Math.min(110, input.scrollHeight) + 'px'; });
document.querySelectorAll('.chip').forEach(b => b.addEventListener('click', () => {
  const t = b.dataset.t;
  if (t === '/upload') { $('#attach').click(); return; }
  send(t);
}));
$('#attach').addEventListener('change', async e => {
  const files = Array.from(e.target.files || []);
  e.target.value = '';
  for (const f of files){
    add('sys', '正在上传：' + f.name + '（' + (f.size/1024).toFixed(1) + ' KB）');
    const fd = new FormData(); fd.append('file', f, f.name);
    try {
      const r = await api('/api/upload', {method:'POST', body: fd});
      if (r.status === 401){ $('#hint').style.display = 'block'; add('sys', '需要访问口令才能上传'); continue; }
      const j = await r.json();
      if (j.ok) {
        const desc = (j.title || j.name || f.name) + ' · ' + (j.kind || 'file') + (j.chars ? ' · 提取 ' + j.chars + ' 字' : '') + (j.width ? ' · ' + j.width + '×' + j.height : '');
        add('sys', '已存入附件库：' + desc + (j.warning ? '\n' + j.warning : ''));
        send('/上传 ' + (j.title || j.name || f.name));
      } else {
        add('sys', '上传失败：' + (j.error || j.warning || '未知错误'));
      }
    } catch(err) { add('sys', '上传出错：' + err); }
  }
});
/* ---------------- 语音输入（浏览器支持 WebKit SpeechRecognition 时可用） ---------------- */
let rec = null, recOn = false;
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
$('#btn-mic').addEventListener('click', () => {
  if (!SR) { toast('当前浏览器不支持语音输入，可用键盘听写或手动输入', 2400); return; }
  if (recOn && rec) { try { rec.stop(); } catch(e){} return; }
  try {
    rec = new SR(); rec.lang = (charNow().voice_lang || 'zh-CN'); rec.interimResults = false; rec.maxAlternatives = 1;
    rec.onstart = () => { recOn = true; $('#btn-mic').classList.add('rec'); toast('正在听你说话…', 1200); };
    rec.onresult = ev => { const t = ev.results && ev.results[0] && ev.results[0][0] ? ev.results[0][0].transcript : ''; if (t) send(t); };
    rec.onerror = ev => { toast('语音识别失败：' + (ev.error || '未知'), 1800); };
    rec.onend = () => { recOn = false; $('#btn-mic').classList.remove('rec'); };
    rec.start();
  } catch (e) { toast('语音输入不可用：' + e, 1800); }
});

/* ---------------- 智能家居面板（参考 HA：发现 + 控制） ---------------- */
let homeDevices = [];
const KIND_NAME = {light:'灯', switch:'开关/插座', fan:'风扇', climate:'空调', cover:'窗帘', lock:'门锁', media:'影音', camera:'摄像头', hub:'中枢', bridge:'桥接器', router:'路由器', printer:'打印机', sensor:'传感器', vacuum:'扫地机', homekit:'HomeKit', xiaomi:'小米', device:'设备'};
function homeOpen(show){
  $('#home-panel').classList.toggle('show', !!show);
  $('#btn-home').classList.toggle('on', !!show);
  $('#btn-home-refresh').style.display = show ? '' : 'none';
  if (show) loadHome();
}
function stateBadge(d){
  const st = d.state || {};
  if (st.on === true) return '<span class="badge on">开</span>';
  if (st.on === false) return '<span class="badge">关</span>';
  if (st.state !== undefined && st.state !== null && st.state !== '') return '<span class="badge">' + esc(st.state) + '</span>';
  if (st.brightness_pct !== undefined) return '<span class="badge">' + esc(st.brightness_pct) + '%</span>';
  return '';
}
function renderHome(){
  const box = $('#home-list');
  if (!homeDevices.length){
    box.innerHTML = '<div class="empty">还没有发现设备。<br>点上方「局域网发现」（ARP + SSDP + mDNS + 已配置的 HA/Hue），<br>或「深扫子网」扫描私有网段的 80/443/8080/8123/5000/55443 端口。<br>也可以在 config.json → smarthome.ha_url / ha_token 接入 Home Assistant。</div>';
    return;
  }
  box.innerHTML = '';
  for (const d of homeDevices){
    const el = document.createElement('div'); el.className = 'dev-card';
    const ctrl = d.controllable;
    const ip = d.ip ? (' · ' + d.ip) : '';
    const src = d.source || '';
    const badge = stateBadge(d);
    let ops = '';
    if (ctrl) {
      ops = '<button data-a="turn_on">开</button><button data-a="turn_off">关</button><button data-a="toggle">切换</button>';
      if ((d.kind === 'light') || (d.capabilities || []).includes('light')) ops += '<button data-a="brightness">亮度 80%</button>';
      if (d.kind === 'cover') ops += '<button data-a="open">打开</button><button data-a="close">关闭</button>';
    } else {
      ops = '<span style="font-size:11.5px;color:var(--muted)">只读 / 需通过 Home Assistant 接入后控制</span>';
    }
    el.innerHTML = '<div class="top"><div class="nm">' + (KIND_NAME[d.kind] ? '[' + KIND_NAME[d.kind] + '] ' : '') + esc(d.name || d.id) + '</div>' + badge + '</div>'
      + '<div class="meta">' + esc(src) + esc(ip) + (d.model ? ' · ' + esc(d.model) : '') + (d.entity_id ? ' · ' + esc(d.entity_id) : '') + '<br>id: ' + esc(d.id) + '</div>'
      + '<div class="ops">' + ops + '</div>';
    el.querySelectorAll('.ops button').forEach(b => b.addEventListener('click', () => homeControl(d, b.dataset.a)));
    box.appendChild(el);
  }
}
async function loadHome(){
  try {
    const r = await api('/api/smarthome/devices');
    if (r.status === 401){ toast('需要访问口令', 1800); return; }
    const j = await r.json();
    homeDevices = j.devices || [];
    renderHome();
  } catch(e) { $('#home-list').innerHTML = '<div class="empty">读取失败：' + esc(e) + '</div>'; }
}
async function homeDiscover(deep){
  toast(deep ? '正在深扫私有子网（较慢，请稍候）…' : '正在局域网发现（ARP/SSDP/mDNS/HA/Hue）…', 2600);
  $('#hp-scan').disabled = true; $('#hp-deep').disabled = true;
  try {
    const r = await api('/api/smarthome/discover', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({scan: !!deep, timeout: 1.5})});
    if (r.status === 401){ toast('需要访问口令', 1800); return; }
    const j = await r.json();
    homeDevices = j.devices || [];
    renderHome();
    toast('发现完成：共 ' + (j.count || homeDevices.length) + ' 个设备' + (j.errors && j.errors.length ? '（提示：' + j.errors.length + ' 条）' : ''), 2600);
  } catch(e) { toast('发现失败：' + e, 2600); }
  finally { $('#hp-scan').disabled = false; $('#hp-deep').disabled = false; }
}
async function homeControl(d, action){
  const body = {id: d.id, action};
  if (action === 'brightness'){ body.action = 'turn_on'; body.brightness_pct = 80; }
  toast('正在控制：' + (d.name || d.id) + ' → ' + action, 1600);
  try {
    const r = await api('/api/smarthome/control', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
    if (r.status === 401){ toast('需要访问口令', 1800); return; }
    const j = await r.json();
    if (j.ok) toast('已执行：' + (d.name || d.id) + ' → ' + action, 1900);
    else toast('控制失败：' + (j.error || '未知错误'), 3200);
    setTimeout(loadHome, 600);
  } catch(e) { toast('控制请求失败：' + e, 2400); }
}
async function homeHaSync(){
  toast('正在从 Home Assistant 同步实体…', 2200);
  try {
    const r = await api('/api/smarthome/ha', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({action:'sync'})});
    const j = await r.json();
    if (j.ok){ homeDevices = j.devices || []; renderHome(); toast('HA 同步完成：' + (j.new_count || 0) + ' 个实体', 2200); }
    else toast('HA 同步失败：' + (j.error || '未配置 ha_url / ha_token'), 3200);
  } catch(e) { toast('HA 同步失败：' + e, 2400); }
}
$('#btn-home').addEventListener('click', () => homeOpen(!$('#home-panel').classList.contains('show')));
$('#btn-home-refresh').addEventListener('click', loadHome);
$('#hp-close').addEventListener('click', () => homeOpen(false));
$('#hp-reload').addEventListener('click', loadHome);
$('#hp-scan').addEventListener('click', () => homeDiscover(false));
$('#hp-deep').addEventListener('click', () => homeDiscover(true));
$('#hp-ha').addEventListener('click', homeHaSync);

/* ---------------- 启动 ---------------- */
(async () => {
  dhResize(); refreshTtsBtn(); requestAnimationFrame(drawFrame);
  try {
    const r = await api('/api/status'); const j = await r.json();
    $('#status').textContent = (j.platform ? j.platform.os_label + ' · ' + j.platform.arch : 'AmikaNG') + ' · v' + j.version + ' · 数字人';
  } catch(e) { $('#status').textContent = 'AmikaNG v__VERSION__'; }
  try {
    const r = await api('/api/avatar'); const j = await r.json();
    DH.chars = j.characters || []; DH.ci = Math.max(0, (DH.chars || []).findIndex(c => c.id === (j.current && j.current.id)));
    if (DH.ci < 0) DH.ci = 0;
    const ch = charNow();
    $('#h-name').textContent = 'Amika · ' + ch.name; $('#dh-tag').textContent = ch.name + ' · ' + (ch.title || '数字人');
  } catch(e) {}
  if (matchMedia('(display-mode: standalone)').matches || navigator.standalone) add('sys', '已作为主屏幕 App 运行');
  else if (/iPhone|iPad|iPod/.test(navigator.userAgent)) add('sys', '提示：点击 Safari 底部「分享」→「添加到主屏幕」，即可像 App 一样全屏使用。');
  const ch = charNow();
  add('bot', (ch.greeting || '你好呀～我是 Amika（艾米卡），有什么可以帮你？') + '\n\n支持数字人对话（表情 + 口型 + 语音朗读）、相册/文件上传、智能家居（右上角「家居」）。');
  setEmotion('happy', '开心', .55);
  setTimeout(() => { if (!DH.speaking) setEmotion('neutral', null, .3); }, 2600);
})();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(()=>{});
</script>
</body>
</html>"""

_SW_JS = r"""// AmikaNG PWA Service Worker (0.20.0) — 缓存应用外壳；API 始终走网络
const CACHE = 'amika-ng-shell-__VERSION__';
const SHELL = ['/', '/manifest.webmanifest', '/icon.png', '/apple-touch-icon.png'];
self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL).catch(()=>{}))); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/api/')) return;
  e.respondWith(fetch(e.request).then(r => { const cp = r.clone(); caches.open(CACHE).then(c => c.put(e.request, cp)).catch(()=>{}); return r; })
    .catch(() => caches.match(e.request).then(r => r || caches.match('/'))));
});
"""

_MANIFEST = {
    "name": "AmikaNG · 艾米卡",
    "short_name": "AmikaNG",
    "description": "AmikaNG 本地优先 AI 助手（移动端 Web/PWA）",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "orientation": "portrait-primary",
    "background_color": "#0c1422",
    "theme_color": "#0c1422",
    "lang": "zh-CN",
    "icons": [
        {"src": "/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
        {"src": "/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"},
    ],
}


# ---------------------------------------------------------------------------- 服务端
def _safe_name(raw: str) -> str:
    name = os.path.basename(urllib.parse.unquote(str(raw or "").replace("\\", "/")).strip()) or "upload.bin"
    name = re.sub(r"[\x00-\x1f]", "", name).strip(". ") or "upload.bin"
    return name[:180]


def _extract_upload(content_type: str, body: bytes, query_name: str = "") -> tuple[str, bytes]:
    """从 multipart/form-data 或原始字节中取出 (文件名, 内容)。"""
    ct = str(content_type or "")
    if ct.lower().startswith("multipart/form-data"):
        boundary = ""
        m = re.search(r'boundary=("?)([^";]+)\1', ct)
        if m:
            boundary = m.group(2).strip()
        if boundary:
            delim = ("--" + boundary).encode("utf-8", "replace")
            parts = body.split(delim)
            for part in parts[1:]:
                if part.startswith(b"--"):
                    break
                if part.startswith(b"\r\n"):
                    part = part[2:]
                head, sep, payload = part.partition(b"\r\n\r\n")
                if not sep:
                    continue
                if payload.endswith(b"\r\n"):
                    payload = payload[:-2]
                head_text = head.decode("utf-8", "replace")
                if "filename=" not in head_text and "filename*=" not in head_text:
                    continue
                fn = ""
                fm = re.search(r'filename\*=(?:UTF-8\'\')?([^;\r\n]+)', head_text, re.I)
                if fm:
                    fn = urllib.parse.unquote(fm.group(1).strip().strip('"'))
                else:
                    fm = re.search(r'filename="([^"]*)"', head_text)
                    fn = fm.group(1) if fm else ""
                return _safe_name(fn or query_name or "upload.bin"), payload
            return _safe_name(query_name or "upload.bin"), b""
    return _safe_name(query_name or "upload.bin"), body


def _build_handler():
    class Handler(BaseHTTPRequestHandler):
        server_version = "AmikaNG/" + __version__
        protocol_version = "HTTP/1.1"

        # ---- helpers（0.20.0：参考 fail2ban 的口令失败限速）
        def _auth_throttled(self) -> bool:
            lock = getattr(self.server, "auth_lock", None)
            fails = getattr(self.server, "auth_failures", None)
            if lock is None or fails is None:
                return False
            ip = str(self.client_address[0] if self.client_address else "")
            now = time.time()
            with lock:
                arr = [t for t in fails.get(ip, []) if now - t < 300]
                fails[ip] = arr
                return len(arr) >= 8

        def _auth_record_fail(self) -> None:
            lock = getattr(self.server, "auth_lock", None)
            fails = getattr(self.server, "auth_failures", None)
            if lock is None or fails is None:
                return
            ip = str(self.client_address[0] if self.client_address else "")
            with lock:
                arr = [t for t in fails.get(ip, []) if time.time() - t < 300]
                arr.append(time.time())
                fails[ip] = arr[-32:]

        def _auth_clear(self) -> None:
            lock = getattr(self.server, "auth_lock", None)
            fails = getattr(self.server, "auth_failures", None)
            if lock is None or fails is None:
                return
            ip = str(self.client_address[0] if self.client_address else "")
            with lock:
                fails.pop(ip, None)

        def _token_ok(self, query: dict) -> bool:
            need = getattr(self.server, "token", "") or ""
            if not need:
                return True
            got = ""
            if query.get("token"):
                got = query["token"][0]
            elif self.headers.get("X-Amika-Token"):
                got = self.headers.get("X-Amika-Token") or ""
            elif (self.headers.get("Authorization") or "").lower().startswith("bearer "):
                got = (self.headers.get("Authorization") or "")[7:].strip()
            ok = hmac.compare_digest(str(got), str(need))
            if ok:
                self._auth_clear()
            else:
                self._auth_record_fail()
            return ok

        def _send(self, code: int, body: bytes, ctype: str, extra: Optional[dict] = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _query(self) -> dict:
            q = urllib.parse.urlsplit(self.path).query
            return urllib.parse.parse_qs(q, keep_blank_values=True)

        def _path(self) -> str:
            return urllib.parse.unquote(urllib.parse.urlsplit(self.path).path or "/")

        def log_message(self, fmt, *args):  # 默认安静，--verbose 时由子类打开
            if getattr(self.server, "verbose", False):
                super().log_message(fmt, *args)

        # ---- GET
        def do_GET(self):
            path, query = self._path(), self._query()
            srv = self.server
            if path in ("/", "/index.html"):
                html = _HTML.replace("__VERSION__", __version__).encode("utf-8")
                self._send(200, html, "text/html; charset=utf-8")
                return
            if path == "/manifest.webmanifest":
                self._send(200, json.dumps(_MANIFEST, ensure_ascii=False).encode("utf-8"), "application/manifest+json; charset=utf-8")
                return
            if path == "/sw.js":
                self._send(200, _SW_JS.replace("__VERSION__", __version__).encode("utf-8"), "application/javascript; charset=utf-8")
                return
            if path in ("/icon.png", "/apple-touch-icon.png", "/favicon.ico"):
                size = 180 if path == "/apple-touch-icon.png" else 192
                self._send(200, icon_png(size), "image/png", {"Cache-Control": "public, max-age=86400"})
                return
            if path == "/healthz":
                self._json(200, {"ok": True, "app": "AmikaNG", "version": __version__, "time": int(time.time())})
                return
            if path.startswith("/api/"):
                if self._auth_throttled():
                    self._json(429, {"ok": False, "error": "访问口令失败次数过多，请 5 分钟后再试"})
                    return
                if not self._token_ok(query):
                    self._json(401, {"ok": False, "error": "需要访问口令（?token=... 或 X-Amika-Token）"})
                    return
                if path == "/api/status":
                    self._json(200, self._status())
                    return
                if path == "/api/npu":
                    try:
                        from . import npu as npu_mod
                        plan = npu_mod.plan_npu_inference(srv.config if isinstance(srv.config, dict) else None)
                        self._json(200, {"ok": True, "plan": {k: plan.get(k) for k in
                                      ("device", "vendor", "runtime", "mode", "native_ready", "onnxruntime_provider", "note")},
                                      "npus": [{k: it.get(k) for k in ("vendor", "name", "platform", "runtime", "effective_runtime", "mobile")}
                                               for it in (plan.get("npus") or [])]})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/attachments":
                    try:
                        from . import attachments as att
                        items = att.list_attachments(srv.config, limit=30)
                        self._json(200, {"ok": True, "items": [
                            {k: it.get(k) for k in ("id", "title", "name", "kind", "size", "chars", "preview", "created_at")}
                            for it in items]})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/avatar":
                    try:
                        from . import digitalhuman as dh
                        from . import dh_fusion as df
                        manifest = df.unified_avatar_manifest(srv.config)
                        manifest["current"] = manifest.get("character") or dh.get_character(None, srv.config)
                        manifest["emotions"] = dh.EMOTION_LABELS
                        manifest["fusion"] = {"engine": "unified-avatar", "unified": True,
                                              "surfaces": [x["id"] for x in df.UNIFIED_SURFACES],
                                              "natural_language": True}
                        self._json(200, manifest)
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/smarthome/devices":
                    try:
                        from . import smarthome as sh
                        self._json(200, {"ok": True, "devices": sh.list_devices(srv.config), "summary": sh.summary(srv.config)})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/smarthome/status":
                    try:
                        from . import smarthome as sh
                        self._json(200, {"ok": True, "ha": sh.ha_status(srv.config), "summary": sh.summary(srv.config)})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
            self._json(404, {"ok": False, "error": "not found"})

        # ---- POST
        def do_POST(self):
            path, query = self._path(), self._query()
            srv = self.server
            if self._auth_throttled():
                self._json(429, {"ok": False, "error": "访问口令失败次数过多，请 5 分钟后再试"})
                return
            if not self._token_ok(query):
                self._json(401, {"ok": False, "error": "需要访问口令（?token=... 或 X-Amika-Token）"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if path == "/api/chat":
                if length > 2 * 1024 * 1024:
                    self._json(413, {"ok": False, "error": "请求过大"})
                    return
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8", "replace") or "{}")
                except Exception:
                    data = {}
                text = str(data.get("text") or "").strip()
                if not text:
                    self._json(400, {"ok": False, "error": "没有输入内容"})
                    return
                self._json(200, self._chat(text))
                return
            if path == "/api/upload":
                max_bytes = int(getattr(srv, "max_upload_bytes", 200 * 1024 * 1024))
                if length > max_bytes + 1024 * 1024:
                    self._json(413, {"ok": False, "error": f"文件过大（上限 {max_bytes // 1024 // 1024} MB）"})
                    return
                body = self.rfile.read(length) if length else b""
                qname = (query.get("name") or [""])[0] or self.headers.get("X-Filename") or ""
                name, payload = _extract_upload(self.headers.get("Content-Type") or "", body, qname)
                self._json(200, self._upload(name, payload))
                return
            if path in ("/api/smarthome/discover", "/api/smarthome/control", "/api/smarthome/ha"):
                if length > 512 * 1024:
                    self._json(413, {"ok": False, "error": "请求过大"})
                    return
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8", "replace") or "{}")
                except Exception:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                try:
                    from . import smarthome as sh
                    if path == "/api/smarthome/discover":
                        deep = bool(data.get("scan"))
                        timeout = float(data.get("timeout") or (0.25 if deep else 1.5))
                        timeout = max(0.05, min(15.0, timeout))
                        if deep:
                            res = sh.discover_all(srv.config, timeout=timeout, scan=True,
                                                  subnet=data.get("subnet"), include_ssdp=False, include_mdns=False,
                                                  include_ha=False, include_hue=False, include_arp=True, save=True)
                        else:
                            res = sh.discover_all(srv.config, timeout=timeout, scan=False, save=True)
                        res["ok"] = True
                        self._json(200, res)
                        return
                    if path == "/api/smarthome/control":
                        target = str(data.get("id") or data.get("target") or "").strip()
                        action = str(data.get("action") or "").strip()
                        if not target or not action:
                            self._json(400, {"ok": False, "error": "缺少 id/target 或 action"})
                            return
                        params = {}
                        for k in ("brightness", "brightness_pct", "temperature", "position", "channel",
                                  "volume_level", "percentage"):
                            if data.get(k) is not None:
                                try:
                                    params[k] = float(data[k]) if k in ("brightness_pct", "temperature", "volume_level") else int(data[k])
                                except (TypeError, ValueError):
                                    pass
                        self._json(200, sh.control_device(srv.config, target, action, **params))
                        return
                    # /api/smarthome/ha
                    ha_action = str(data.get("action") or "status").strip().lower()
                    if ha_action in ("sync", "同步"):
                        r = sh.ha_discover(srv.config)
                        if r.get("error"):
                            self._json(200, {"ok": False, "error": r["error"]})
                            return
                        merged = sh.merge_devices(sh.load_registry(srv.config), r["devices"])
                        sh.save_registry(srv.config, merged)
                        self._json(200, {"ok": True, "count": len(merged), "new_count": len(r["devices"]),
                                         "devices": merged, "summary": sh.summary(srv.config)})
                        return
                    self._json(200, {"ok": True, "ha": sh.ha_status(srv.config)})
                    return
                except Exception as exc:
                    self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
            self._json(404, {"ok": False, "error": "not found"})

        # ---- 业务
        def _chat(self, text: str) -> dict:
            srv = self.server
            try:
                with srv.assistant_lock:
                    if srv.assistant is None:
                        from . import crossui
                        srv.assistant = crossui._build_assistant(srv.config, crossui._Companion(config=srv.config))
                    res = srv.assistant.handle(text)
            except Exception as exc:
                res = {"ok": False, "kind": "error", "text": f"处理失败（{type(exc).__name__}: {exc}）", "error": str(exc)}
            if not isinstance(res, dict):
                res = {"ok": True, "kind": "text", "text": str(res)}
            out = {"ok": bool(res.get("ok", True)), "kind": res.get("kind") or "text",
                   "text": str(res.get("text") or "")}
            if res.get("error"):
                out["error"] = str(res["error"])
            # 0.20.0：自研数字人状态（情绪 + 口型 viseme 序列 + 预计朗读时长 + 清理后的朗读文本）
            try:
                from . import digitalhuman as dh
                st = dh.build_state(emotion="auto", text=out["text"], config=srv.config)
                out["emotion"] = st.get("emotion")
                out["emotion_label"] = st.get("emotion_label")
                out["intensity"] = st.get("intensity")
                out["visemes"] = st.get("visemes") or []
                out["duration_ms"] = st.get("duration_ms")
                out["speech_text"] = st.get("speech_text") or ""
                out["digital_human"] = {"character": (st.get("character") or {}).get("id"),
                                        "emotion": st.get("emotion"), "visemes": st.get("visemes")}
            except Exception:
                pass
            return out

        def _upload(self, name: str, payload: bytes) -> dict:
            srv = self.server
            tmp = None
            try:
                suffix = Path(name).suffix[:16]
                fd, tmp = tempfile.mkstemp(prefix="amika_web_", suffix=suffix)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(payload)
                from . import attachments as att
                rec = att.ingest_file(srv.config, tmp, title=name, note="移动端 Web/PWA 上传", origin="web")
                ok = bool(rec.get("ok"))
                out = {"ok": ok}
                for k in ("id", "title", "name", "kind", "size", "chars", "pages", "width", "height",
                          "preview", "warning", "error", "status"):
                    if rec.get(k) is not None:
                        out[k] = rec.get(k)
                return out
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            finally:
                if tmp:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

        def _status(self) -> dict:
            srv = self.server
            from . import platforms as pl
            p = pl.detect_platform()
            out = {"ok": True, "app": "AmikaNG", "version": __version__,
                   "platform": {"os": p["os"], "os_label": p["os_label"], "arch": p["arch"],
                                "arch_label": p["arch_label"], "distro": p["distro_name"], "tag": pl.platform_tag(p)},
                   "web": {"mobile_pwa": True, "upload": True}}
            # 注意：完整 NPU 探测（Windows PnP/WMI）可能耗时数秒，状态接口保持毫秒级响应，
            # 这里只给出轻量结论；完整厂商/运行时矩阵由 `amika-ng npu detect|plan` 或 /api/npu 提供。
            out["npu_plan"] = {"runtime": "auto", "mode": "on-demand",
                               "device": None, "note": "完整 NPU 探测请运行 amika-ng npu 或 GET /api/npu"}
            try:
                from . import storage as st
                disks = st.probe_disks()
                out["storage"] = [{"drive": d.get("drive"), "free_gb": d.get("free_gb"), "total_gb": d.get("total_gb")}
                                  for d in disks[:6]]
            except Exception:
                out["storage"] = []
            return out

    return Handler


class AmikaHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(config: Optional[dict] = None, host: str = "127.0.0.1", port: int = 8765, *,
                  token: str = "", max_upload_mb: Optional[float] = None, verbose: bool = False,
                  config_path: Optional[str] = None) -> ThreadingHTTPServer:
    """创建（但不启动）移动端 Web/PWA HTTP 服务；port=0 时由系统分配空闲端口。"""
    cfg = dict(config or {})
    if config_path:
        cfg["_config_path"] = config_path
    max_mb = float(max_upload_mb or ((cfg.get("attachments") or {}).get("max_file_mb") if isinstance(cfg.get("attachments"), dict) else None) or 200)
    srv = AmikaHTTPServer((host, int(port)), _build_handler())
    srv.config = cfg  # type: ignore[attr-defined]
    srv.config_path = config_path  # type: ignore[attr-defined]
    srv.token = str(token or "")  # type: ignore[attr-defined]
    srv.max_upload_bytes = int(max_mb * 1024 * 1024)  # type: ignore[attr-defined]
    srv.verbose = bool(verbose)  # type: ignore[attr-defined]
    srv.assistant = None  # type: ignore[attr-defined]
    srv.assistant_lock = threading.Lock()  # type: ignore[attr-defined]
    srv.auth_failures = {}  # type: ignore[attr-defined]
    srv.auth_lock = threading.Lock()  # type: ignore[attr-defined]
    return srv


def _lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
        finally:
            s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def format_banner(host: str, port: int, token: str = "", *, lan: bool = False, config_path: Optional[str] = None) -> str:
    """生成启动提示（终端 URL / iPhone 使用步骤）。"""
    lines = [f"AmikaNG {__version__} · 移动端 Web/PWA 服务已启动（纯本地，无外网依赖）"]
    suffix = f"/?token={token}" if token else "/"
    if host in ("0.0.0.0", "::", ""):
        lines.append(f"  本机访问：http://127.0.0.1:{port}{suffix}")
        ips = _lan_ips()
        for ip in ips or ["<本机局域网IP>"]:
            lines.append(f"  手机/平板访问：http://{ip}:{port}{suffix}")
    else:
        lines.append(f"  本机访问：http://{host}:{port}{suffix}")
        if lan:
            for ip in _lan_ips() or ["<本机局域网IP>"]:
                lines.append(f"  手机/平板访问：http://{ip}:{port}{suffix}")
        else:
            lines.append("  （仅本机可访问；要让 iPhone/iPad/手机访问，请加 --lan 或 --host 0.0.0.0）")
    lines += [
        "  iPhone / iPad：用 Safari 打开上面地址 → 底部「分享」→「添加到主屏幕」→ 桌面 AmikaNG 图标（全屏 PWA）",
        "  Android：用 Chrome 打开 → 菜单「安装应用/添加到主屏幕」",
        "  支持对话（/平台 /npu /软件 /生成 /生意 /技能 …）与相册/文件上传（进入附件库）",
    ]
    if token:
        lines.append("  访问口令已开启（URL 已带 ?token=；也可用请求头 X-Amika-Token）")
    else:
        lines.append("  提示：局域网共享建议加 --token <口令>，避免同网段其他人访问")
    if config_path:
        lines.append(f"  配置文件：{config_path}")
    lines.append("  按 Ctrl+C 停止服务")
    return "\n".join(lines)


def run_web(config: Optional[dict] = None, *, config_path: Optional[str] = None, host: str = "127.0.0.1",
            port: int = 8765, token: str = "", lan: bool = False, open_browser: bool = False,
            verbose: bool = False, ready_cb=None) -> int:
    """启动移动端 Web/PWA 服务并阻塞运行；Ctrl+C 退出。"""
    if lan and host in ("127.0.0.1", "localhost", "::1"):
        host = "0.0.0.0"
    if lan and not token:
        token = uuid.uuid4().hex[:8]
        print(f"[web] 已自动生成访问口令：{token}", file=sys.stderr)
    srv = create_server(config, host, port, token=token, verbose=verbose, config_path=config_path)
    real_port = srv.server_address[1]
    print(format_banner(host, real_port, token, lan=lan, config_path=config_path), flush=True)
    if ready_cb:
        try:
            ready_cb(srv)
        except Exception:
            pass
    if open_browser:
        url_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        url = f"http://{url_host}:{real_port}/" + (f"?token={token}" if token else "")
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n[web] 正在停止服务…")
    finally:
        try:
            srv.shutdown()
        except Exception:
            pass
        srv.server_close()
    return 0