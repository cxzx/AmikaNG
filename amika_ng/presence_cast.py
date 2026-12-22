"""AmikaNG 0.37.0 —— 随叫随到的身体投屏（有线/无线局域网）。

核心链路：
    唤醒词 -> 发现同一局域网的可投屏屏幕 -> 用标准投屏协议送出实时身体 ->
    “回去/退下” -> 停止投屏并收回。

支持协议：
  * DLNA / UPnP AVTransport（电视、盒子、投影仪；优先 MP4 循环，缺 ffmpeg 时 JPEG）
  * Chromecast / Google Cast（通过可选 pychromecast 桥接；无桥接时返回可直接打开的 URL）
  * AirPlay（旧式 /play 直投；AirPlay 2 需要配对时明确返回 needs_pairing）
  * Miracast（系统级 Wi‑Fi Direct；有线环境不适用，返回系统配对入口与替代建议）

网络：
  同时枚举以太网与 Wi‑Fi 的活动 IPv4 网卡；SSDP 按网卡分别发组播，因此有线电视/盒子与
  无线路由下的设备都能发现，并优先选择通过有线网卡发现的屏幕。
"""
from __future__ import annotations

import html
import http.client
import http.server
import importlib
import io
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any, Optional

VERSION = "0.37.0-presence-cast"
SSDP_ADDR = ("239.255.255.250", 1900)
DEFAULT_PORT = 8877
_ROOT = Path(__file__).resolve().parent.parent
_DATA_DIR = _ROOT / "data" / "presence_cast"
_STATE_PATH = _DATA_DIR / "state.json"

SUMMON_NAMES = ("阿米卡", "amika", "米卡", "小龙女", "龙女", "小青龙")
SUMMON_CUES = ("过来", "来一下", "来我这", "到我这", "出来", "现身", "投过来", "显示出来", "来")
DISMISS_CUES = ("回去", "退下", "别投了", "关掉投屏", "关闭投屏", "收回", "消失", "走吧")


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?；;：:]+", "", str(text or "")).lower()


def parse_voice_intent(text: str) -> Optional[str]:
    """识别“一喊就过来/回去”的意图。"""
    t = _norm(text)
    if not t:
        return None
    if any(c in t for c in ("回去", "退下", "别投了", "关掉投屏", "关闭投屏", "收回", "消失")):
        return "dismiss"
    has_name = any(_norm(n) in t for n in SUMMON_NAMES)
    has_cue = any(c in t for c in SUMMON_CUES)
    if has_name and has_cue:
        return "summon"
    if t in ("过来", "来", "来一下", "到我这来"):
        return "summon"
    return None


def _kind_from_name(name: str) -> str:
    n = (name or "").lower()
    if any(k in n for k in ("vethernet", "wsl", "hyper-v", "hyperv", "virtual", "docker", "vmware", "vbox", "loopback")):
        return "virtual"
    if any(k in n for k in ("wi-fi", "wifi", "wlan", "无线", "wlp", "wlx")):
        return "wireless"
    if any(k in n for k in ("ethernet", "以太网", "本地连接", "eth", "enp", "eno", "enx", "lan")):
        return "wired"
    return "unknown"


def _prefix_broadcast(ip: str, netmask: Optional[str]) -> str:
    try:
        if netmask and not netmask.startswith("255.255.255."):
            net = ipaddress.IPv4Network(f"{ip}/{netmask}", strict=False)
            return str(net.broadcast_address)
        octets = ip.split(".")
        return ".".join(octets[:3] + ["255"])
    except Exception:
        return "255.255.255.255"


def list_network_interfaces() -> list[dict[str, Any]]:
    """枚举活动 IPv4 网卡（有线 + 无线），不依赖 Wi‑Fi。"""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    try:
        import psutil  # type: ignore
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        for name, items in addrs.items():
            st = stats.get(name)
            if st is not None and not st.isup:
                continue
            for a in items:
                if getattr(a, "family", None) != socket.AF_INET:
                    continue
                ip = str(a.address)
                if ip.startswith(("127.", "169.254.", "0.")):
                    continue
                mask = str(a.netmask) if a.netmask else None
                key = (name, ip)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"interface": name, "ip": ip, "netmask": mask,
                            "broadcast": _prefix_broadcast(ip, mask),
                            "kind": _kind_from_name(name), "up": True})
    except Exception:
        pass
    if out:
        out.sort(key=lambda it: (0 if it.get("kind") in ("wired", "wireless") else 1 if it.get("kind") == "unknown" else 2,
                                 0 if it.get("kind") == "wired" else 1, it.get("ip", "")))
        return out

    # 纯标准库兜底：主机名解析 + ipconfig/ip
    candidates: list[tuple[str, str]] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidates.append(("", str(info[4][0])))
    except Exception:
        pass
    if os.name == "nt":
        try:
            raw = subprocess.run(["ipconfig"], capture_output=True, text=True, errors="replace", timeout=5).stdout
            cur = ""
            for line in raw.splitlines():
                head = line.strip()
                if line and not line[0].isspace() and head.endswith(":"):
                    label = head[:-1].strip()
                    cur = re.sub(r"^(?:ethernet\s+adapter|wireless\s+lan\s+adapter|unknown\s+adapter|.*?适配器)\s*", "", label, flags=re.I).strip() or label
                    continue
                m = re.search(r"(?:IPv4\s*地址|IPv4\s*Address)[^:]*:\s*([\d.]+)", line, re.I)
                if m:
                    candidates.append((cur, m.group(1)))
        except Exception:
            pass
    else:
        try:
            raw = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=4).stdout
            for line in raw.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[2] == "inet":
                    candidates.append((parts[1], parts[3].split("/")[0]))
        except Exception:
            pass

    def _ip_rank(ip: str) -> tuple[int, int]:
        try:
            addr = ipaddress.IPv4Address(ip)
        except Exception:
            return (-1, -1)
        if ip.startswith("198.18.") or ip.startswith("198.19."):
            return (0, 0)  # 基准测试/代理虚拟网卡，排后
        if ip.startswith("192.168."):
            return (4, 0)
        if ip.startswith("10."):
            return (4, 1)
        if ip.startswith("172."):
            second = int(ip.split(".")[1])
            if 16 <= second <= 31:
                return (3, 0)
        if addr.is_private:
            return (2, 0)
        return (1, 0)

    by_ip: dict[str, dict[str, Any]] = {}
    for name, ip in candidates:
        if ip.startswith(("127.", "169.254.", "0.")):
            continue
        kind = _kind_from_name(name)
        cur_it = by_ip.get(ip)
        cand = {"interface": name or "lan", "ip": ip, "netmask": None,
                "broadcast": _prefix_broadcast(ip, None),
                "kind": kind, "up": True}
        if cur_it is None or (cur_it.get("kind") == "unknown" and kind != "unknown"):
            by_ip[ip] = cand
    items = list(by_ip.values())
    items.sort(key=lambda it: (-_ip_rank(it["ip"])[0], 0 if it.get("kind") == "wired" else 1, it["ip"]))
    return items


def primary_local_ip(target_ip: Optional[str] = None) -> str:
    if target_ip:
        for it in list_network_interfaces():
            try:
                net = ipaddress.IPv4Network(f"{it['ip']}/{it.get('netmask') or '255.255.255.0'}", strict=False)
                if ipaddress.IPv4Address(target_ip) in net:
                    return it["ip"]
            except Exception:
                continue
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((target_ip, 9))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            pass
    its = list_network_interfaces()
    for it in its:
        if it.get("kind") == "wired":
            return it["ip"]
    for it in its:
        if it.get("kind") != "virtual":
            return it["ip"]
    return its[0]["ip"] if its else "127.0.0.1"


def _ssdp_for_interface(iface: dict[str, Any], timeout: float, results: list[dict[str, Any]],
                        seen: set[str], lock: threading.Lock) -> None:
    ip = iface["ip"]
    queries = [
        ("ssdp:all", 'ssdp:all'),
        ("MediaRenderer", "urn:schemas-upnp-org:device:MediaRenderer:1"),
        ("DIAL", "urn:dial-multiscreen-org:service:dial:1"),
    ]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.22)
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        except Exception:
            pass
        try:
            sock.bind((ip, 0))
        except Exception:
            sock.bind(("", 0))
        for _label, st in queries:
            msg = (
                "M-SEARCH * HTTP/1.1\r\n"
                "HOST: 239.255.255.250:1900\r\n"
                'MAN: "ssdp:discover"\r\n'
                "MX: 1\r\n"
                f"ST: {st}\r\n\r\n"
            ).encode("ascii")
            try:
                sock.sendto(msg, SSDP_ADDR)
            except Exception:
                pass
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except Exception:
                break
            text = data.decode("utf-8", "replace")
            headers: dict[str, str] = {}
            for line in text.splitlines()[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            key = headers.get("usn") or headers.get("udn") or headers.get("location") or addr[0]
            with lock:
                if key in seen:
                    continue
                seen.add(key)
            item = {"ip": addr[0], "location": headers.get("location"),
                    "st": headers.get("st") or headers.get("nt") or "",
                    "usn": headers.get("usn") or "", "server": headers.get("server") or "",
                    "local_ip": ip, "interface": iface.get("interface"),
                    "link": iface.get("kind"), "source": "ssdp"}
            with lock:
                results.append(item)
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _fetch_upnp_description(location: str, timeout: float = 1.6) -> dict[str, Any]:
    try:
        req = urllib.request.Request(location, headers={"User-Agent": "AmikaNG-PresenceCast/0.34"})
        raw = urllib.request.urlopen(req, timeout=timeout).read(512_000)
        root = ET.fromstring(raw)
    except Exception as exc:
        return {"description_error": f"{type(exc).__name__}: {exc}"}
    vals: dict[str, str] = {}
    services: list[dict[str, str]] = []
    wanted = {"friendlyName", "manufacturer", "modelName", "modelNumber", "deviceType", "UDN"}
    for el in root.iter():
        tag = _local_tag(el.tag)
        if tag in wanted and tag not in vals:
            vals[tag] = (el.text or "").strip()
        if tag == "service":
            svc = {_local_tag(c.tag): (c.text or "").strip() for c in el}
            svc["controlURL"] = urllib.parse.urljoin(location, svc.get("controlURL", ""))
            svc["eventSubURL"] = urllib.parse.urljoin(location, svc.get("eventSubURL", ""))
            services.append(svc)
    return {"friendly_name": vals.get("friendlyName") or vals.get("modelName") or "UPnP 设备",
            "manufacturer": vals.get("manufacturer", ""), "model": vals.get("modelName", ""),
            "device_type": vals.get("deviceType", ""), "udn": vals.get("UDN", ""),
            "services": services, "raw": raw.decode("utf-8", "replace")[:4000]}


def _mdns_discover(timeout: float = 1.2) -> list[dict[str, Any]]:
    """可选 zeroconf 发现 Chromecast/AirPlay；未安装时静默跳过，不影响有线 SSDP。"""
    try:
        from zeroconf import ServiceBrowser, Zeroconf  # type: ignore
    except Exception:
        return []
    found: list[dict[str, Any]] = []
    zc = Zeroconf()

    class _Listener:
        type_ = "_googlecast._tcp.local."
        proto = "googlecast"

        def add_service(self, zc_, type_, name):
            info = zc_.get_service_info(type_, name, timeout=1000)
            if not info:
                return
            addrs = []
            for a in info.parsed_addresses() or []:
                if ":" not in a and not a.startswith("127."):
                    addrs.append(a)
            props = {}
            try:
                props = {k.decode() if isinstance(k, bytes) else k: (v.decode() if isinstance(v, bytes) else v)
                         for k, v in (info.properties or {}).items()}
            except Exception:
                pass
            for ip in addrs:
                found.append({"protocol": "chromecast", "ip": ip, "port": info.port,
                              "name": (props.get("fn") or name.split(".")[0]).strip(),
                              "friendly_name": (props.get("fn") or name.split(".")[0]).strip(),
                              "model": props.get("md", "Chromecast"), "source": "mdns",
                              "link": "unknown", "location": "", "services": []})

        def remove_service(self, *a):
            pass

        def update_service(self, *a):
            pass

    listeners: list[tuple[Any, Any]] = []
    try:
        for stype, proto in (("_googlecast._tcp.local.", "chromecast"),
                             ("_airplay._tcp.local.", "airplay"),
                             ("_miracast._tcp.local.", "miracast")):
            class _L(_Listener):
                type_ = stype

                def add_service(self, zc_, type_, name, proto=proto):
                    info = zc_.get_service_info(type_, name, timeout=700)
                    if not info:
                        return
                    ip = next((a for a in (info.parsed_addresses() or []) if ":" not in a and not a.startswith("127.")), None)
                    if not ip:
                        return
                    pretty = name.split(".")[0].replace("\\032", " ")
                    found.append({"protocol": proto, "ip": ip, "port": info.port, "name": pretty,
                                  "friendly_name": pretty, "model": proto, "source": "mdns",
                                  "link": "unknown", "location": "", "services": []})
            l = _L()
            br = ServiceBrowser(zc, stype, l)
            listeners.append((br, l))
        time.sleep(timeout)
    finally:
        try:
            zc.close()
        except Exception:
            pass
    return found


def discover_casting_targets(timeout: float = 1.6, *, include_mdns: bool = True) -> list[dict[str, Any]]:
    """发现局域网内的 DLNA/UPnP、Chromecast、AirPlay、Miracast 屏幕。"""
    ifaces = list_network_interfaces() or [{"interface": "default", "ip": primary_local_ip(),
                                             "netmask": None, "broadcast": "255.255.255.255",
                                             "kind": "unknown", "up": True}]
    raw: list[dict[str, Any]] = []
    seen: set[str] = set()
    lock = threading.Lock()
    threads: list[threading.Thread] = []
    for it in ifaces:
        th = threading.Thread(target=_ssdp_for_interface, args=(it, timeout, raw, seen, lock), daemon=True)
        th.start()
        threads.append(th)
    for th in threads:
        th.join(timeout + 0.8)

    targets: list[dict[str, Any]] = []
    known_ip_name: set[tuple[str, str]] = set()
    for item in raw:
        loc = item.get("location") or ""
        desc: dict[str, Any] = {}
        if loc:
            desc = _fetch_upnp_description(loc)
        name = desc.get("friendly_name") or item.get("server") or item["ip"]
        services = desc.get("services") or []
        av = next((s for s in services if "AVTransport" in s.get("serviceType", "")), None)
        st = (item.get("st") or "").lower()
        server = (item.get("server") or "").lower()
        dtype = (desc.get("device_type") or "").lower()
        protocol = "dlna"
        if "dial" in st or "google" in server or "chromecast" in name.lower() or "android tv" in name.lower():
            protocol = "chromecast"
        elif "mediarenderer" in dtype or av:
            protocol = "dlna"
        if not av and protocol == "dlna" and "mediarenderer" not in st and "mediarenderer" not in dtype:
            continue
        targets.append({
            "name": name, "friendly_name": name, "protocol": protocol,
            "ip": item.get("ip"), "port": 8009 if protocol == "chromecast" else None,
            "location": loc, "control_url": av.get("controlURL") if av else None,
            "avtransport_type": av.get("serviceType") if av else None,
            "services": services, "manufacturer": desc.get("manufacturer", ""),
            "model": desc.get("model", ""), "udn": desc.get("udn") or item.get("usn"),
            "local_ip": item.get("local_ip"), "interface": item.get("interface"),
            "link": item.get("link", "unknown"), "source": "ssdp",
        })
        known_ip_name.add((str(item.get("ip")), protocol))

    if include_mdns:
        for m in _mdns_discover(timeout=min(1.2, timeout)):
            key = (m["ip"], m["protocol"])
            if key in known_ip_name:
                continue
            known_ip_name.add(key)
            m.setdefault("local_ip", primary_local_ip(m["ip"]))
            m.setdefault("interface", "")
            targets.append(m)

    targets.sort(key=lambda x: (0 if x.get("link") == "wired" else 1,
                                0 if x.get("protocol") in ("dlna", "chromecast", "airplay") else 1,
                                str(x.get("name", ""))))
    return targets


def _jpeg_size(data: bytes) -> tuple[int, int]:
    try:
        Image = importlib.import_module("PIL.Image")
        im = Image.open(io.BytesIO(data))
        return im.size
    except Exception:
        return (0, 0)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _encode_png(width: int, height: int, rgb: bytearray) -> bytes:
    """纯标准库 PNG 编码（无 numpy/Pillow 时兜底）。"""
    rows = bytearray()
    stride = width * 3
    for y in range(height):
        rows.append(0)
        rows.extend(rgb[y * stride:(y + 1) * stride])
    return (b"\x89PNG\r\n\x1a\n" +
            _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            _png_chunk(b"IDAT", zlib.compress(bytes(rows), 6)) +
            _png_chunk(b"IEND", b""))


def _draw_fallback_body(width: int, height: int, t: float) -> bytes:
    """低配兜底：纯标准库绘制 Amika 龙女身体剪影（渐变背景 + 龙角/长发/裙装 + 呼吸摆动）。"""
    w, h = width, height
    buf = bytearray(w * h * 3)
    for y in range(h):
        r0 = int(8 + 6 * y / h)
        g0 = int(18 + 26 * (1 - y / h))
        b0 = int(30 + 34 * (1 - y / h))
        row = y * w * 3
        for x in range(w):
            k = x * 3
            buf[row + k] = r0
            buf[row + k + 1] = g0
            buf[row + k + 2] = b0

    def blend(px: int, py: int, color: tuple[int, int, int], alpha: float = 1.0):
        if px < 0 or py < 0 or px >= w or py >= h:
            return
        i = (py * w + px) * 3
        for c in range(3):
            buf[i + c] = int(buf[i + c] * (1 - alpha) + color[c] * alpha)

    def ellipse(cx: float, cy: float, rx: float, ry: float, color: tuple[int, int, int], alpha: float = 1.0):
        for py in range(max(0, int(cy - ry)), min(h, int(cy + ry) + 1)):
            for px in range(max(0, int(cx - rx)), min(w, int(cx + rx) + 1)):
                dx, dy = (px - cx) / max(1e-3, rx), (py - cy) / max(1e-3, ry)
                if dx * dx + dy * dy <= 1.0:
                    blend(px, py, color, alpha)

    def polygon(points: list[tuple[float, float]], color: tuple[int, int, int], alpha: float = 1.0):
        ys = [p[1] for p in points]
        ymin, ymax = max(0, int(min(ys))), min(h - 1, int(max(ys)))
        for py in range(ymin, ymax + 1):
            xs = []
            for i in range(len(points)):
                x1, y1 = points[i]
                x2, y2 = points[(i + 1) % len(points)]
                if (y1 <= py < y2) or (y2 <= py < y1):
                    xs.append(x1 + (py - y1) * (x2 - x1) / (y2 - y1))
            xs.sort()
            for j in range(0, len(xs) - 1, 2):
                for px in range(max(0, int(xs[j])), min(w - 1, int(xs[j + 1])) + 1):
                    blend(px, py, color, alpha)

    sway = math.sin(t * 0.9) * w * 0.012
    cx = w * 0.5 + sway
    head_y = h * 0.25
    skin = (238, 205, 186)
    hair = (26, 170, 190)
    hair_dark = (12, 82, 112)
    horn = (244, 214, 128)
    dress = (26, 110, 150)
    glow = (90, 230, 255)

    # 龙角
    polygon([(cx - w * .14, head_y - h * .08), (cx - w * .25, head_y - h * .22),
             (cx - w * .10, head_y - h * .14)], horn)
    polygon([(cx + w * .14, head_y - h * .08), (cx + w * .25, head_y - h * .22),
             (cx + w * .10, head_y - h * .14)], horn)
    # 长发后层
    ellipse(cx, head_y + h * .02, w * .19, h * .13, hair_dark)
    polygon([(cx - w * .18, head_y + h * .02), (cx - w * .24, h * .64),
             (cx - w * .08, h * .60), (cx - w * .06, head_y + h * .08)], hair_dark)
    polygon([(cx + w * .18, head_y + h * .02), (cx + w * .24, h * .64),
             (cx + w * .08, h * .60), (cx + w * .06, head_y + h * .08)], hair_dark)
    # 身体/手臂
    ellipse(cx, h * .46, w * .085, h * .07, skin)
    polygon([(cx - w * .12, h * .49), (cx + w * .12, h * .49),
             (cx + w * .22, h * .86), (cx - w * .22, h * .86)], dress)
    ellipse(cx - w * .20, h * .57, w * .035, h * .12, skin)
    ellipse(cx + w * .20, h * .57, w * .035, h * .12, skin)
    # 头/刘海/五官
    ellipse(cx, head_y, w * .135, h * .085, skin)
    ellipse(cx, head_y - h * .045, w * .15, h * .05, hair)
    ellipse(cx - w * .05, head_y + h * .005, w * .018, h * .011, (20, 42, 60))
    ellipse(cx + w * .05, head_y + h * .005, w * .018, h * .011, (20, 42, 60))
    ellipse(cx - w * .05, head_y + h * .001, w * .006, h * .004, glow)
    ellipse(cx + w * .05, head_y + h * .001, w * .006, h * .004, glow)
    ellipse(cx, head_y + h * .038, w * .022, h * .007, (190, 96, 108), 0.8)
    # 衣摆流光
    polygon([(cx - w * .22, h * .86), (cx + w * .22, h * .86),
             (cx + w * .15, h * .95), (cx - w * .15, h * .95)], (18, 68, 102))
    ellipse(cx, h * .95, w * .30, h * .012, glow, 0.16)
    return _encode_png(w, h, buf)


class AvatarRenderer:
    """把现有 3D 龙女身体渲染成可投屏的 JPEG/视频帧（惰性加载 numpy/Pillow）。"""

    def __init__(self, width: int = 480, height: int = 640, detail: str = "medium"):
        self.width = int(width)
        self.height = int(height)
        self.detail = detail
        self._renderer = None
        self._lock = threading.Lock()
        self._last: Optional[bytes] = None
        self._last_t = 0.0
        self.last_error = ""
        self.emotion_state = None  # 可选 pet_emotion.EmotionState（青龙情绪状态机）

    def set_emotion_state(self, state) -> None:
        self.emotion_state = state

    def _with_emotion(self, snap: dict, now: float) -> dict:
        if self.emotion_state is None:
            return snap
        return self.emotion_state.apply(snap, now)

    def _ensure(self):
        if self._renderer is None:
            from .live2d_3d import Software3DRenderer
            self._renderer = Software3DRenderer(region_h=max(160, self.height - 130), detail=self.detail)
        return self._renderer

    def supports_jpeg(self) -> bool:
        try:
            importlib.import_module("numpy")
            importlib.import_module("PIL")
            return True
        except Exception:
            return False

    def supports_3d(self) -> bool:
        try:
            import numpy  # noqa: F401
            return True
        except Exception:
            return False

    def render_rgb_frame(self, t: Optional[float] = None) -> bytes:
        """3D 龙女 → RGB24 原始帧（只依赖 numpy，不需要 Pillow）。"""
        import numpy as np
        now = time.time() if t is None else float(t)
        r = self._ensure()
        snap = {
            "t": now, "time": now, "speaking": False, "emotion": "calm",
            "mouth_open": max(0.0, 0.15 + 0.12 * math.sin(now * 2.2)),
            "look": [math.sin(now * 0.7) * 0.18, math.sin(now * 0.45) * 0.08],
            "yaw": math.sin(now * 0.55) * 0.10, "pitch": 0.015,
            "breath": 0.5 + 0.5 * math.sin(now * 1.6), "tail": math.sin(now * 1.1),
            "region": [self.width / 2, self.height * 0.30],
        }
        snap = self._with_emotion(snap, now)
        rgba = r.render_rgba(self.width, self.height, snap).astype(np.float32)
        w, h = self.width, self.height
        # 深青黑渐变背景（向量化，无 Pillow）
        ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        xs = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
        g = (22.0 + 26.0 * (1.0 - ys) + 10.0 * xs)
        bg = np.empty((h, w, 3), dtype=np.float32)
        bg[:, :, 0] = 6.0
        bg[:, :, 1] = g
        bg[:, :, 2] = g + 16.0
        a = np.clip(rgba[:, :, 3:4] / 255.0, 0.0, 1.0)
        out = np.clip(rgba[:, :, :3] * a + bg * (1.0 - a), 0.0, 255.0).astype(np.uint8)
        self._last_t = now
        return out.tobytes()

    def render_png(self, t: Optional[float] = None) -> bytes:
        """numpy 可用时输出真实 3D 龙女 PNG（无需 Pillow）；否则纯标准库 2D 兜底。"""
        now = time.time() if t is None else float(t)
        if self.supports_3d():
            try:
                return _encode_png(self.width, self.height, bytearray(self.render_rgb_frame(now)))
            except Exception as exc:
                self.last_error = f"3D PNG failed: {type(exc).__name__}: {exc}"
        return _draw_fallback_body(self.width, self.height, now)

    def _compose(self, rgba):
        Image = importlib.import_module("PIL.Image")
        arr = rgba
        im = Image.fromarray(arr, mode="RGBA")
        # 深青黑渐变背景，避免绿幕色；身体居中略偏右。
        bg = Image.new("RGBA", im.size, (8, 14, 22, 255))
        px = bg.load()
        w, h = im.size
        for y in range(0, h, 4):
            for x in range(0, w, 4):
                g = int(22 + 26 * (1 - y / max(1, h)) + 10 * (x / max(1, w)))
                for yy in range(y, min(h, y + 4)):
                    for xx in range(x, min(w, x + 4)):
                        px[xx, yy] = (6, min(255, g), min(255, g + 16), 255)
        bg.alpha_composite(im)
        return bg.convert("RGB")

    def render_jpeg(self, t: Optional[float] = None, *, refresh: bool = False) -> bytes:
        now = time.time() if t is None else float(t)
        with self._lock:
            if self._last is not None and not refresh and abs(now - self._last_t) < 0.04:
                return self._last
            try:
                r = self._ensure()
                snap = {
                    "t": now, "time": now, "speaking": False, "emotion": "calm",
                    "mouth_open": max(0.0, 0.15 + 0.12 * math.sin(now * 2.2)),
                    "look": [math.sin(now * 0.7) * 0.18, math.sin(now * 0.45) * 0.08],
                    "yaw": math.sin(now * 0.55) * 0.10, "pitch": 0.015,
                    "breath": 0.5 + 0.5 * math.sin(now * 1.6), "tail": math.sin(now * 1.1),
                    "region": [self.width / 2, self.height * 0.30],
                }
                snap = self._with_emotion(snap, now)
                rgba = r.render_rgba(self.width, self.height, snap)
                im = self._compose(rgba)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=86, optimize=True)
                self._last = buf.getvalue()
                self._last_t = now
                self.last_error = ""
                return self._last
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                raise

    def status(self) -> dict[str, Any]:
        mode = "3D 龙女（numpy/Pillow）" if self.supports_jpeg() else "2D 龙女兜底（纯标准库 PNG）"
        return {"width": self.width, "height": self.height, "detail": self.detail,
                "renderer_loaded": self._renderer is not None, "last_error": self.last_error,
                "jpeg_available": self.supports_jpeg(), "body": f"Amika {mode}"}


class BodyCastServer:
    """把身体以 MJPEG/JPEG/MP4 暴露给局域网投屏设备。"""

    def __init__(self, *, host: str = "0.0.0.0", port: int = DEFAULT_PORT,
                 renderer: Optional[AvatarRenderer] = None):
        self.host = host
        self.port = int(port)
        self.renderer = renderer or AvatarRenderer()
        self.media_path: Optional[Path] = None
        self.media_mime = ""
        self._httpd: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._start_lock = threading.Lock()
        self._running = False

    def start(self) -> dict[str, Any]:
        with self._start_lock:
            if self._httpd is not None and self._running:
                return {"ok": True, "host": self.host, "port": self.port,
                        "urls": self.urls()}
            server_ref = self

            class Handler(http.server.BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, fmt, *args):
                    return

                def _send(self, code: int, body: bytes, ctype: str, extra: Optional[dict] = None):
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    for k, v in (extra or {}).items():
                        self.send_header(k, v)
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except Exception:
                        pass

                def do_OPTIONS(self):
                    self._send(204, b"", "text/plain")

                def do_GET(self):
                    parsed = urllib.parse.urlparse(self.path)
                    path = parsed.path
                    if path in ("/", "/body", "/index.html"):
                        html_doc = _body_page_html().encode("utf-8")
                        self._send(200, html_doc, "text/html; charset=utf-8")
                        return
                    if path == "/health":
                        res = {"ok": True, "service": "amika-presence-cast", "version": VERSION,
                               "renderer": server_ref.renderer.status()}
                        self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"),
                                   "application/json; charset=utf-8")
                        return
                    if path in ("/body.jpg", "/avatar.jpg", "/frame.jpg"):
                        try:
                            data = server_ref.renderer.render_jpeg(refresh=True)
                            self._send(200, data, "image/jpeg")
                        except Exception as exc:
                            self._send(503, json.dumps({"ok": False, "error": str(exc),
                                                        "fallback": "/body.png"}).encode("utf-8"),
                                       "application/json; charset=utf-8")
                        return
                    if path in ("/body.png", "/avatar.png", "/frame.png"):
                        try:
                            data = server_ref.renderer.render_png()
                            self._send(200, data, "image/png")
                        except Exception as exc:
                            self._send(503, json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"),
                                       "application/json; charset=utf-8")
                        return
                    if path in ("/body.mjpg", "/avatar.mjpg"):
                        boundary = b"amika-body-frame"
                        self.send_response(200)
                        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=amika-body-frame")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        try:
                            while True:
                                try:
                                    jpg = server_ref.renderer.render_jpeg(refresh=True)
                                except Exception:
                                    time.sleep(0.5)
                                    continue
                                head = (b"--" + boundary + b"\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                        str(len(jpg)).encode() + b"\r\n\r\n")
                                self.wfile.write(head + jpg + b"\r\n")
                                self.wfile.flush()
                                time.sleep(1.0 / 8.0)
                        except Exception:
                            return
                        return
                    if path in ("/media/body_loop.mp4", "/body.mp4") and server_ref.media_path and server_ref.media_path.exists():
                        data = server_ref.media_path.read_bytes()
                        self._send(200, data, "video/mp4", {"Accept-Ranges": "bytes"})
                        return
                    self._send(404, b"not found", "text/plain")

            self._httpd = http.server.ThreadingHTTPServer((self.host, self.port), Handler)
            self._httpd.daemon_threads = True
            self._running = True
            self._thread = threading.Thread(target=self._httpd.serve_forever, name="amika-body-cast", daemon=True)
            self._thread.start()
            return {"ok": True, "host": self.host, "port": self.port, "urls": self.urls()}

    def urls(self, public_ip: Optional[str] = None) -> dict[str, str]:
        ip = public_ip or primary_local_ip()
        base = f"http://{ip}:{self.port}"
        return {"base": base, "body": f"{base}/body", "frame": f"{base}/body.jpg",
                "png": f"{base}/body.png", "mjpeg": f"{base}/body.mjpg", "mp4": f"{base}/body.mp4",
                "health": f"{base}/health"}

    def ensure_loop_video(self, *, seconds: float = 1.8, fps: float = 6.0, force: bool = False) -> Optional[str]:
        """优先用 ffmpeg 生成循环 MP4（DLNA 电视兼容性最高）；没有 ffmpeg 返回 None。"""
        if not self.renderer.supports_jpeg():
            return None
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        out = _DATA_DIR / "body_loop.mp4"
        if out.exists() and out.stat().st_size > 1000 and not force:
            self.media_path = out
            self.media_mime = "video/mp4"
            return str(out)
        try:
            n = max(4, int(seconds * fps))
            cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "-s", f"{self.renderer.width}x{self.renderer.height}", "-r", str(fps), "-i", "-",
                   "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "25",
                   "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            Image = importlib.import_module("PIL.Image")
            for i in range(n):
                jpg = self.renderer.render_jpeg(t=time.time() + i / fps, refresh=True)
                im = Image.open(io.BytesIO(jpg)).convert("RGB")
                proc.stdin.write(im.tobytes())
            proc.stdin.close()
            rc = proc.wait(timeout=60)
            if rc != 0 or not out.exists():
                return None
            self.media_path = out
            self.media_mime = "video/mp4"
            return str(out)
        except Exception:
            return None

    def stop(self) -> None:
        with self._start_lock:
            self._running = False
            if self._httpd is not None:
                try:
                    self._httpd.shutdown()
                    self._httpd.server_close()
                except Exception:
                    pass
                self._httpd = None


def _body_page_html() -> str:
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Amika 身体投屏</title>
<style>
html,body{margin:0;height:100%;background:#05090f;color:#cfe9ff;font-family:system-ui,sans-serif;overflow:hidden}
.stage{height:100%;display:flex;align-items:center;justify-content:center;position:relative}
img{max-width:100%;max-height:100%;object-fit:contain;filter:drop-shadow(0 0 30px rgba(80,200,255,.25))}
.badge{position:fixed;left:16px;top:14px;padding:6px 12px;border:1px solid rgba(120,220,255,.35);
border-radius:999px;background:rgba(8,20,32,.65);font-size:13px;letter-spacing:.08em}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#52e6b0;margin-right:8px;
box-shadow:0 0 10px #52e6b0}
</style></head><body><div class="badge"><span class="dot"></span>AMIKA · 实时身体</div>
<div class="stage"><img id="body" src="/body.mjpg" onerror="this.onerror=null;this.src='/body.png'" alt="Amika 3D body"></div></body></html>"""


def _soap_call(control_url: str, service_type: str, action: str, args: dict[str, Any],
               timeout: float = 4.0) -> dict[str, Any]:
    if not control_url:
        return {"ok": False, "error": "缺少 AVTransport 控制地址"}
    body_args = "".join(
        f"<{k}>{html.escape(str(v), quote=False)}</{k}>" for k, v in args.items()
    )
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f"<s:Body><u:{action} xmlns:u=\"{service_type}\">{body_args}</u:{action}></s:Body></s:Envelope>"
    ).encode("utf-8")
    req = urllib.request.Request(control_url, data=envelope, method="POST", headers={
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": f'"{service_type}#{action}"',
        "User-Agent": "AmikaNG-PresenceCast/0.34",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"ok": 200 <= r.status < 300, "status": r.status,
                    "body": r.read(4096).decode("utf-8", "replace")}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _didl_lite(title: str, url: str, mime: str, *, video: bool) -> str:
    cls = "object.item.videoItem" if video else "object.item.imageItem.photo"
    upnp_class = "object.item.videoItem" if video else "object.item.imageItem.photo"
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        f'<item id="amika-body-1" parentID="-1" restricted="1">'
        f"<dc:title>{html.escape(title)}</dc:title><upnp:class>{upnp_class}</upnp:class>"
        f'<res protocolInfo="http-get:*:{mime}:*">{html.escape(url)}</res></item></DIDL-Lite>'
    ).replace(f"<upnp:class>{cls}</upnp:class>", f"<upnp:class>{upnp_class}</upnp:class>")


def dlna_cast(target: dict[str, Any], media_url: str, mime: str, title: str = "Amika") -> dict[str, Any]:
    """DLNA/UPnP AVTransport：SetAVTransportURI -> Play -> 尽量单曲循环。"""
    control = target.get("control_url")
    service = target.get("avtransport_type") or "urn:schemas-upnp-org:service:AVTransport:1"
    if not control:
        return {"ok": False, "protocol": "dlna", "error": "该设备没有 AVTransport 控制服务"}
    meta = html.escape(_didl_lite(title, media_url, mime, video=mime.startswith("video/")), quote=True)
    r1 = _soap_call(control, service, "SetAVTransportURI", {
        "InstanceID": 0, "CurrentURI": media_url, "CurrentURIMetaData": meta})
    if not r1.get("ok"):
        return {"ok": False, "protocol": "dlna", "stage": "SetAVTransportURI", "error": r1.get("error") or r1.get("body")}
    _soap_call(control, service, "SetPlayMode", {"InstanceID": 0, "NewPlayMode": "REPEAT_ONE"})
    r2 = _soap_call(control, service, "Play", {"InstanceID": 0, "Speed": 1})
    return {"ok": bool(r2.get("ok")), "protocol": "dlna", "media_url": media_url, "mime": mime,
            "stage": "Play", "error": None if r2.get("ok") else (r2.get("error") or r2.get("body"))}


def dlna_stop(target: dict[str, Any]) -> dict[str, Any]:
    control = target.get("control_url")
    service = target.get("avtransport_type") or "urn:schemas-upnp-org:service:AVTransport:1"
    r = _soap_call(control, service, "Stop", {"InstanceID": 0})
    return {"ok": bool(r.get("ok")), "protocol": "dlna", "error": r.get("error")}


def airplay_cast(target: dict[str, Any], media_url: str) -> dict[str, Any]:
    host = target.get("ip")
    port = int(target.get("port") or 7000)
    if not host:
        return {"ok": False, "protocol": "airplay", "error": "目标地址缺失"}
    try:
        conn = http.client.HTTPConnection(host, port, timeout=4)
        conn.request("POST", "/play", body=media_url.encode("utf-8"), headers={
            "Content-Location": media_url, "X-Apple-ProtocolVersion": "1",
            "Content-Type": "text/parameters", "User-Agent": "AirPlay/2.0 AmikaNG",
        })
        resp = conn.getresponse()
        body = resp.read(300).decode("utf-8", "replace")
        conn.close()
        ok = resp.status in (200, 201, 202, 204)
        return {"ok": ok, "protocol": "airplay", "status": resp.status,
                "media_url": media_url,
                "error": None if ok else f"AirPlay 设备返回 {resp.status}（AirPlay 2 可能需要在设备上确认配对）: {body}"}
    except Exception as exc:
        return {"ok": False, "protocol": "airplay", "error": f"{type(exc).__name__}: {exc}"}


def airplay_stop(target: dict[str, Any]) -> dict[str, Any]:
    try:
        conn = http.client.HTTPConnection(target.get("ip"), int(target.get("port") or 7000), timeout=3)
        conn.request("POST", "/stop", body=b"", headers={"Content-Type": "text/parameters"})
        resp = conn.getresponse(); resp.read(200); conn.close()
        return {"ok": resp.status < 400, "protocol": "airplay", "status": resp.status}
    except Exception as exc:
        return {"ok": False, "protocol": "airplay", "error": str(exc)}


def chromecast_cast(target: dict[str, Any], media_url: str, mime: str) -> dict[str, Any]:
    """优先 pychromecast；未安装时返回可手动 Cast 的 URL，不伪装成功。"""
    name = target.get("name") or target.get("friendly_name") or ""
    try:
        import pychromecast  # type: ignore
    except Exception:
        return {"ok": False, "protocol": "chromecast", "needs_bridge": "pychromecast",
                "media_url": media_url,
                "error": "本机未安装可选 CastV2 桥接 pychromecast；可把 media_url 用 Chrome「投射」到该屏幕，或安装后重试"}
    try:
        casts, browser = pychromecast.get_chromecasts(timeout=4)
        cc = next((c for c in casts if name and (name.lower() in (c.name or "").lower() or
                  (c.cast_info.friendly_name or "").lower() == name.lower())), None)
        if cc is None and casts:
            cc = casts[0]
        if cc is None:
            return {"ok": False, "protocol": "chromecast", "error": "没有找到 Chromecast"}
        cc.wait(timeout=5)
        cc.media_controller.play_media(media_url, mime)
        cc.media_controller.block_until_active(timeout=5)
        return {"ok": True, "protocol": "chromecast", "media_url": media_url,
                "device": cc.name, "mime": mime}
    except Exception as exc:
        return {"ok": False, "protocol": "chromecast", "media_url": media_url,
                "error": f"{type(exc).__name__}: {exc}"}


def chromecast_stop(target: dict[str, Any]) -> dict[str, Any]:
    try:
        import pychromecast  # type: ignore
        casts, browser = pychromecast.get_chromecasts(timeout=3)
        name = (target.get("name") or "").lower()
        for cc in casts:
            if not name or name in (cc.name or "").lower():
                cc.media_controller.stop()
                return {"ok": True, "protocol": "chromecast"}
        return {"ok": False, "protocol": "chromecast", "error": "没有找到 Chromecast"}
    except Exception as exc:
        return {"ok": False, "protocol": "chromecast", "error": str(exc)}


def cast_to_target(target: dict[str, Any], server: BodyCastServer,
                   public_ip: Optional[str] = None) -> dict[str, Any]:
    protocol = (target.get("protocol") or "dlna").lower()
    local_ip = public_ip or primary_local_ip(target.get("ip"))
    urls = server.urls(local_ip)
    if protocol == "miracast":
        return {"ok": False, "protocol": "miracast", "url": urls["body"],
                "system_uri": "ms-settings:connectabledevices",
                "error": "Miracast 是 Wi‑Fi Direct 系统级协议，有线网络不支持，也无法仅靠 HTTP 投屏；"
                         "请用 Windows「投影到此电脑」配对，或改用 DLNA/Chromecast/AirPlay/浏览器打开 url"}
    media_url = urls["body"]
    mime = "text/html"
    if protocol == "dlna":
        mp4 = server.ensure_loop_video() if server.renderer.supports_jpeg() else None
        if mp4:
            media_url, mime = urls["mp4"], "video/mp4"
        elif server.renderer.supports_jpeg():
            media_url, mime = urls["frame"], "image/jpeg"
        else:
            media_url, mime = urls["png"], "image/png"
        return dlna_cast(target, media_url, mime, "Amika 实时身体")
    if protocol == "chromecast":
        return chromecast_cast(target, urls["body"], "text/html")
    if protocol == "airplay":
        mp4 = server.ensure_loop_video()
        if not mp4:
            return {"ok": False, "protocol": "airplay", "url": urls["body"],
                    "error": "AirPlay 视频直投需要先生成 MP4（需 ffmpeg + numpy/Pillow）；可先用浏览器打开 url，或等待 AirPlay 2 配对桥接"}
        return airplay_cast(target, urls["mp4"])
    return {"ok": False, "protocol": protocol, "url": urls["body"], "error": "未知投屏协议"}


def stop_target(target: dict[str, Any]) -> dict[str, Any]:
    p = (target.get("protocol") or "dlna").lower()
    if p == "dlna":
        return dlna_stop(target)
    if p == "chromecast":
        return chromecast_stop(target)
    if p == "airplay":
        return airplay_stop(target)
    return {"ok": True, "protocol": p, "note": "该协议无软件停止接口"}


def _save_state(state: dict[str, Any]) -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _load_state() -> dict[str, Any]:
    try:
        return json.loads(_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


class PresenceCastService:
    """“一喊就过来”的投屏会话管理。"""

    def __init__(self, *, port: int = DEFAULT_PORT, server: Optional[BodyCastServer] = None):
        self.port = int(port)
        self.server = server or BodyCastServer(port=self.port)
        self.target: Optional[dict[str, Any]] = None
        self.session: Optional[dict[str, Any]] = None

    def status(self) -> dict[str, Any]:
        return {"ok": True, "version": VERSION, "interfaces": list_network_interfaces(),
                "session": self.session, "renderer": self.server.renderer.status(),
                "protocols": {
                    "dlna": {"supported": True, "note": "SSDP + AVTransport；MP4 优先，JPEG 兜底；有线/无线均可"},
                    "chromecast": {"supported": True, "note": "SSDP/DIAL/mDNS 发现；发送依赖可选 pychromecast"},
                    "airplay": {"supported": True, "note": "旧式 /play 直投；AirPlay 2 需设备配对确认"},
                    "miracast": {"supported": False, "note": "Wi‑Fi Direct 系统协议，有线网络不适用"},
                }}

    def discover(self, timeout: float = 1.6) -> list[dict[str, Any]]:
        return discover_casting_targets(timeout=timeout)

    def _pick_target(self, targets: list[dict[str, Any]], name: Optional[str]) -> Optional[dict[str, Any]]:
        if not targets:
            return None
        if name:
            n = name.lower()
            for t in targets:
                if n in str(t.get("name", "")).lower() or n == str(t.get("ip", "")):
                    return t
        # 已排序：有线接口优先，其次 DLNA/Chromecast/AirPlay
        return targets[0]

    def summon(self, *, target_name: Optional[str] = None, timeout: float = 1.6,
               auto_video: bool = True) -> dict[str, Any]:
        targets = self.discover(timeout=timeout)
        target = self._pick_target(targets, target_name)
        local_ip = primary_local_ip(target.get("ip") if target else None)
        self.server.port = self.port
        start = self.server.start()
        urls = self.server.urls(local_ip)
        if not target:
            self.session = {"active": False, "stage": "no_target", "targets": len(targets),
                            "urls": urls, "hint": "没有发现可投屏屏幕；可在同一有线/无线局域网设备的浏览器打开 body URL"}
            _save_state({"updated": time.time(), "session": self.session})
            return {"ok": False, **self.session}
        if auto_video and self.server.renderer.supports_jpeg():
            try:
                self.server.ensure_loop_video()
            except Exception:
                pass
        res = cast_to_target(target, self.server, public_ip=local_ip)
        self.target = target
        self.session = {"active": bool(res.get("ok")), "stage": "casting" if res.get("ok") else "cast_failed",
                        "target": target, "cast": res, "urls": urls, "started": time.time(),
                        "voice": {"summon": ["阿米卡过来", "Amika 来一下"], "dismiss": ["回去", "退下"]}}
        _save_state({"updated": time.time(), "session": self.session})
        out = {"ok": bool(res.get("ok")), **self.session, "session": self.session}
        if not res.get("ok"):
            out["hint"] = "投屏未成功；可用同一局域网设备浏览器打开 urls.body，或按 cast.error 处理"
        return out

    def dismiss(self) -> dict[str, Any]:
        stopped: dict[str, Any] = {"ok": True}
        if self.target:
            stopped = stop_target(self.target)
        self.server.stop()
        self.session = {"active": False, "stage": "dismissed", "target": self.target,
                        "stop": stopped, "ended": time.time()}
        _save_state({"updated": time.time(), "session": self.session})
        return {"ok": True, **self.session, "session": self.session}

    def handle_utterance(self, text: str, *, target_name: Optional[str] = None,
                         timeout: float = 1.6, dry_run: bool = False) -> dict[str, Any]:
        intent = parse_voice_intent(text)
        if intent == "summon":
            if self.session and self.session.get("active"):
                return {"ok": True, "intent": "summon", "already": True, "session": self.session}
            if dry_run:
                targets = self.discover(timeout=timeout)
                return {"ok": True, "intent": "summon", "dry_run": True,
                        "target": self._pick_target(targets, target_name), "targets": targets}
            return {"intent": "summon", **self.summon(target_name=target_name, timeout=timeout)}
        if intent == "dismiss":
            return {"intent": "dismiss", **self.dismiss()}
        return {"ok": False, "intent": None, "text": text, "note": "未命中唤醒词/收回词"}


def run_presence_daemon(*, port: int = DEFAULT_PORT, config: Optional[dict] = None,
                        text_source=None, max_loops: int = 0, target_name: Optional[str] = None,
                        on_event=None) -> dict[str, Any]:
    """常驻语音唤醒：听到“阿米卡过来”就找屏投身体，听到“回去”就收回。

    text_source 可注入测试/自定义 ASR；否则使用 SuperMultimodal.listen_once()。
    """
    svc = PresenceCastService(port=port)
    events: list[dict[str, Any]] = []

    def emit(ev):
        events.append(ev)
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    if text_source is None:
        try:
            from .superbody import SuperMultimodal
            mm = SuperMultimodal(config or {})
            text_source = lambda: mm.listen_once()
        except Exception as exc:
            return {"ok": False, "error": f"无法初始化超模语音监听: {exc}", "events": events}

    loops = 0
    emit({"event": "started", "interfaces": list_network_interfaces(),
          "voice": "阿米卡过来 / Amika 来一下 -> 投屏；回去 / 退下 -> 收回"})
    while max_loops <= 0 or loops < max_loops:
        loops += 1
        try:
            text = text_source()
        except Exception as exc:
            emit({"event": "listen_error", "error": f"{type(exc).__name__}: {exc}"})
            if max_loops and loops >= max_loops:
                break
            time.sleep(0.4)
            continue
        if not text:
            continue
        intent = parse_voice_intent(text)
        if intent:
            res = svc.handle_utterance(text, target_name=target_name)
            emit({"event": intent, "text": text, "result_ok": res.get("ok"), "session": res.get("session") or res})
    return {"ok": True, "loops": loops, "events": events, "session": svc.session}


def presence_status() -> dict[str, Any]:
    saved = _load_state().get("session")
    return {"ok": True, "version": VERSION, "interfaces": list_network_interfaces(),
            "saved_session": saved,
            "wake_words": list(SUMMON_NAMES), "summon_examples": ["阿米卡过来", "Amika 来一下", "龙女现身"],
            "dismiss_examples": ["回去", "退下", "关掉投屏"]}


def presence_targets(timeout: float = 1.6) -> dict[str, Any]:
    targets = discover_casting_targets(timeout=timeout)
    return {"ok": True, "count": len(targets), "targets": targets,
            "wired_ready": any(t.get("link") == "wired" for t in targets)}


def summon_now(target_name: Optional[str] = None, port: int = DEFAULT_PORT) -> dict[str, Any]:
    return PresenceCastService(port=port).summon(target_name=target_name)


def dismiss_now() -> dict[str, Any]:
    svc = PresenceCastService()
    saved = _load_state().get("session") or {}
    # 重新发现目标后向 DLNA/Chromecast/AirPlay 发 Stop；即使目标已离线也会关闭本地投屏服务。
    if saved.get("target") and saved.get("active"):
        svc.target = saved.get("target")
        return svc.dismiss()
    svc.session = {"active": False, "stage": "already_idle"}
    return {"ok": True, **svc.session}