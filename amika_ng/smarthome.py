"""AmikaNG 自研智能家居中枢（0.20.0）—— 参考 Home Assistant 的管理思路，纯 Python 标准库实现局域网发现与控制。

零第三方依赖、默认只读/只发局域网内请求，不访问公网；所有扫描目标必须是私有/回环地址（防止误扫互联网）。

能力：
  1) 局域网设备发现（用户显式执行 `smarthome discover/scan` 或 Web 家居面板点「扫描」时才联网）：
       * ARP 邻居表：Windows `arp -a` / macOS `arp -an` / Linux `/proc/net/arp`，按 MAC OUI 识别厂商
       * SSDP / UPnP（M-SEARCH 239.255.255.250:1900）：发现电视、音箱、路由器、打印机、智能家居桥接器，
         可选抓取 LOCATION 的 device description 得到 friendlyName / manufacturer / modelName
       * mDNS（224.0.0.251:5353）：查询 `_hap._tcp`（HomeKit）、`_http._tcp`、`_googlecast._tcp`、`_miio._udp`、
         `_shelly._tcp`、`_esphomelib._tcp` 等常见智能家居服务，解析 PTR/SRV/TXT/A 记录
       * 子网 TCP + HTTP 指纹探测：对私有网段常见智能家居端口（80/443/8080/8123/5000/55443）做并发探测，
         识别 Tasmota（`/cm?cmnd=Status%200`）、Shelly Gen1（`/status`）/ Gen2（`/describe.json`）、
         飞利浦 Hue 桥（`/description.xml`）、Home Assistant（8123 端口/首页特征）
  2) Home Assistant（HA）接入：配置 `smarthome.ha_url` + `smarthome.ha_token`（或环境变量
     `AMIKA_HA_URL` / `AMIKA_HA_TOKEN`），通过 HA REST API `/api/states` 导入全部实体，
     `/api/services/<domain>/<service>` 控制灯 / 开关 / 空调 / 窗帘 / 门锁 / 媒体播放器 / 风扇，也支持任意 service 调用。
  3) 不经过 HA 的直接控制：
       * Tasmota / ESPHome 类 HTTP 开关：`http://<ip>/cm?cmnd=Power%20ON|OFF|TOGGLE`
       * Shelly Gen1：`/relay/<i>?turn=on|off|toggle`；Shelly Gen2：`/rpc/Switch.Set?id=<i>&on=true|false`
       * Philips Hue Bridge：`PUT /api/<username>/lights/<id>/state`（on / bri / ct / hue / sat）
       * Yeelight（小米系 Wi-Fi 灯，LAN 控制端口 55443）：JSON `set_power` / `set_bright`
  4) 设备注册表：发现/手动设备保存到 `data/smarthome_devices.json`（复用 storage.py 自动换盘）；
     `config.json → smarthome.devices` 可写手动设备。

配置示例（config.json）：
  "smarthome": {
    "enabled": true,
    "ha_url": "http://192.168.1.10:8123",
    "ha_token": "在你的 HA → 个人资料 → 长期访问令牌 生成",
    "hue": {"bridge": "192.168.1.20", "username": "Hue API username"},
    "scan": {"ports": [80, 443, 8080, 8123, 5000, 55443], "timeout": 0.25},
    "devices": [{"id": "tasmota:192.168.1.30", "name": "客厅插座", "kind": "switch", "ip": "192.168.1.30", "source": "tasmota", "controllable": true}]
  }

CLI：amika-ng smarthome [discover|scan|list|control|ha]
助手：/家居  /家居 扫描  /家居 设备  /家居 开 <设备>  /家居 关 <设备>  /家居 切换 <设备>  /家居 状态
"""
from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import os
import re
import socket
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional


class SmartHomeError(RuntimeError):
    pass


DEFAULT_PORTS = (80, 443, 8080, 8123, 5000, 55443)
MAX_SCAN_HOSTS = 1024

# 常见智能家居 / 嵌入式厂商 MAC OUI 前缀（用于 ARP 表识别）
OUI_VENDORS = {
    "00:17:88": "Philips Hue", "ec:b5:fa": "Philips Hue", "00:55:da": "Philips Hue",
    "b0:ce:18": "Shelly", "c4:5b:be": "Shelly", "84:cc:a8": "Shelly", "e8:db:84": "Shelly",
    "b8:27:eb": "Raspberry Pi", "dc:a6:32": "Raspberry Pi", "e4:5f:01": "Raspberry Pi", "d8:3a:dd": "Raspberry Pi",
    "24:0a:c4": "Espressif (ESP32)", "30:ae:a4": "Espressif (ESP32)", "3c:61:05": "Espressif (ESP32)",
    "3c:71:bf": "Espressif (ESP32)", "40:f5:20": "Espressif", "48:3f:da": "Espressif",
    "50:02:91": "Espressif", "5c:cf:7f": "Espressif (ESP8266)", "60:01:94": "Espressif (ESP8266)",
    "68:c6:3a": "Espressif", "7c:9e:bd": "Espressif", "84:f3:eb": "Espressif (ESP8266)",
    "8c:aa:b5": "Espressif", "94:b9:7e": "Espressif", "a0:20:a6": "Espressif (ESP8266)",
    "a4:7b:9d": "Espressif", "a4:cf:12": "Espressif", "ac:67:b2": "Espressif",
    "b4:e6:2d": "Espressif", "c4:4f:33": "Espressif", "c8:c9:a3": "Espressif",
    "cc:50:e3": "Espressif (ESP8266)", "d8:f1:5b": "Espressif", "ec:fa:bc": "Espressif (ESP8266)",
    "34:ea:e7": "Xiaomi", "50:ec:50": "Xiaomi", "64:09:80": "Xiaomi", "78:11:dc": "Xiaomi",
    "f0:b4:29": "Xiaomi", "28:6c:07": "Xiaomi", "8c:53:c3": "Xiaomi", "a4:da:22": "Xiaomi",
    "d4:3a:2e": "Xiaomi", "fc:64:ba": "Xiaomi", "54:48:e6": "Xiaomi",
    "d0:03:4b": "Apple", "a4:83:e7": "Apple", "f0:18:98": "Apple", "bc:92:6b": "Apple",
    "1c:1a:c0": "Apple", "40:98:ad": "Apple", "7c:d1:c3": "Apple", "90:fd:61": "Apple",
    "f4:f5:e8": "Google", "1c:f2:9a": "Google", "54:60:09": "Google", "6c:ad:f8": "Google",
    "dc:a6:32:00": "Google", "20:df:b9": "Google", "64:16:66": "Google",
    "8c:79:f5": "Samsung", "5c:49:7d": "Samsung", "bc:14:85": "Samsung", "f8:04:2e": "Samsung",
    "50:c7:bf": "TP-Link / Kasa", "a4:2b:b0": "TP-Link / Kasa", "b0:4e:26": "TP-Link / Kasa",
    "98:da:c4": "TP-Link / Kasa", "48:22:54": "TP-Link / Kasa", "1c:3b:f3": "TP-Link / Kasa",
    "00:1e:c0": "Sonos", "5c:aa:fd": "Sonos", "78:28:ca": "Sonos", "b8:e9:37": "Sonos",
    "d8:31:34": "Roku", "b0:a7:37": "Roku", "cc:6d:a0": "Roku", "ac:3a:7a": "Roku",
}

DEFAULT_MDNS_SERVICES = (
    "_hap._tcp.local",
    "_http._tcp.local",
    "_googlecast._tcp.local",
    "_miio._udp.local",
    "_shelly._tcp.local",
    "_esphomelib._tcp.local",
    "_airplay._tcp.local",
    "_printer._tcp.local",
)


# ---------------------------------------------------------------------------- 基础工具
def is_lan_ip(ip: str) -> bool:
    """仅允许私有/回环/链路本地地址，禁止扫描公网。"""
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return False
    return bool(a.is_private or a.is_loopback or a.is_link_local)


def _num(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        finally:
            s.close()
    except Exception:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "127.0.0.1"


def default_subnet() -> str:
    ip = local_ip()
    parts = ip.split(".")
    if len(parts) == 4 and parts[0] != "127":
        return ".".join(parts[:3]) + ".0/24"
    return "127.0.0.0/30"


def expand_subnet(subnet: Optional[str] = None) -> list[str]:
    """把 CIDR（192.168.1.0/24）、范围（192.168.1.1-50）或单个 IP 展开为主机列表；只接受私有/回环地址。"""
    raw = str(subnet or default_subnet()).strip()
    if "-" in raw and "/" not in raw:
        a, b = raw.split("-", 1)
        a = a.strip(); b = b.strip()
        try:
            start = ipaddress.ip_address(a)
            if "." in b:
                end = ipaddress.ip_address(b)
            else:
                end = ipaddress.ip_address(".".join(a.split(".")[:3]) + "." + b)
            if not is_lan_ip(str(start)) or not is_lan_ip(str(end)):
                raise SmartHomeError("只允许扫描私有/局域网地址（如 192.168.x.x / 10.x.x.x / 172.16-31.x.x）")
            if int(end) < int(start):
                raise SmartHomeError("地址范围结束小于开始")
            if int(end) - int(start) + 1 > MAX_SCAN_HOSTS:
                raise SmartHomeError(f"一次最多扫描 {MAX_SCAN_HOSTS} 个地址")
            return [str(ipaddress.ip_address(int(start) + i)) for i in range(int(end) - int(start) + 1)]
        except ValueError as exc:
            raise SmartHomeError(f"无法解析地址范围：{exc}")
    try:
        net = ipaddress.ip_network(raw, strict=False)
    except ValueError as exc:
        raise SmartHomeError(f"无法解析网段：{exc}")
    if not (net.is_private or net.is_loopback or net.is_link_local):
        raise SmartHomeError("只允许扫描私有/局域网地址（禁止扫描公网地址）")
    if net.num_addresses > MAX_SCAN_HOSTS:
        raise SmartHomeError(f"网段过大（{net.num_addresses} 个地址），一次最多扫描 {MAX_SCAN_HOSTS} 个")
    if net.num_addresses <= 2:
        return [str(a) for a in net]
    return [str(a) for a in net.hosts()]


def _norm_mac(mac: str) -> str:
    m = re.sub(r"[^0-9a-fA-F]", "", str(mac or "")).lower()
    if len(m) != 12:
        return ""
    return ":".join(m[i:i + 2] for i in range(0, 12, 2))


def vendor_from_mac(mac: str) -> str:
    m = _norm_mac(mac)
    if not m:
        return ""
    return OUI_VENDORS.get(m[:8], "")


# ---------------------------------------------------------------------------- ARP 邻居表
def parse_arp_table(text: str, style: str = "auto") -> list[dict]:
    """解析 Windows `arp -a` / macOS `arp -an` / Linux `/proc/net/arp` 输出。"""
    out: list[dict] = []
    seen: set = set()
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.lower().startswith(("interface:", "internet address", "address")):
            continue
        ip = ""
        mac = ""
        # Linux: 192.168.1.5 0x1 0x2 dc:a6:32:aa:bb:cc * eth0
        m = re.match(r"^(\d{1,3}(?:\.\d{1,3}){3})\s+\S+\s+\S+\s+([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b", line)
        if m:
            ip, mac = m.group(1), m.group(2)
        if not ip:
            # macOS: ? (192.168.1.10) at 0:17:88:aa:bb:cc on en0 ifscope [ethernet]
            m = re.search(r"\((\d{1,3}(?:\.\d{1,3}){3})\)\s+at\s+([0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5})", line)
            if m:
                ip, mac = m.group(1), m.group(2)
        if not ip:
            # Windows: 192.168.1.10   00-17-88-aa-bb-cc   dynamic
            m = re.match(r"^(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})\b", line)
            if m:
                ip, mac = m.group(1), m.group(2)
        if not ip or not mac or ip.startswith(("224.", "239.", "255.")):
            continue
        nm = _norm_mac(mac)
        if not nm or nm in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"):
            continue
        if nm.endswith(":00:00:00") or nm.startswith("01:00:5e"):
            continue
        if not is_lan_ip(ip) or ip in seen:
            continue
        seen.add(ip)
        out.append({"ip": ip, "mac": nm, "vendor": vendor_from_mac(nm)})
    return out


def read_arp_table() -> str:
    try:
        if sys.platform.startswith("linux"):
            p = Path("/proc/net/arp")
            if p.exists():
                return p.read_text(encoding="utf-8", errors="replace")
        if os.name == "nt":
            import subprocess
            r = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=4)
            return r.stdout or ""
        if sys.platform == "darwin":
            import subprocess
            r = subprocess.run(["arp", "-an"], capture_output=True, text=True, timeout=4)
            return r.stdout or ""
    except Exception:
        pass
    return ""


def arp_devices() -> list[dict]:
    devs: list[dict] = []
    for row in parse_arp_table(read_arp_table()):
        vendor = row.get("vendor") or "未知厂商"
        devs.append({
            "id": f"arp:{row['ip']}", "name": f"{vendor} 设备（{row['ip']}）", "kind": "device",
            "source": "arp", "ip": row["ip"], "port": 0, "mac": row["mac"], "vendor": row["vendor"],
            "model": "", "controllable": False, "capabilities": [], "state": {},
        })
    return devs


# ---------------------------------------------------------------------------- HTTP 探测
def http_request(url: str, *, method: str = "GET", data: Optional[bytes] = None, headers: Optional[dict] = None,
                 timeout: float = 2.0) -> tuple[int, bytes, dict]:
    """通用 HTTP 请求（不抛异常）：返回 (status, body, headers)；网络错误 status=0。"""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            return int(getattr(resp, "status", 200)), resp.read(256 * 1024), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(64 * 1024)
        except Exception:
            body = b""
        return int(exc.code), body, dict(exc.headers or {})
    except Exception:
        return 0, b"", {}


def _json_or_none(raw: bytes):
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None


def http_probe(ip: str, port: int = 80, timeout: float = 0.8) -> Optional[dict]:
    """对单个 IP:port 做智能家居指纹识别（Tasmota / Shelly / Hue Bridge / Home Assistant）。"""
    if not is_lan_ip(ip):
        return None
    scheme = "https" if int(port) == 443 else "http"
    base = f"http://{ip}" if int(port) == 80 else f"{scheme}://{ip}:{int(port)}"
    # 1) Philips Hue Bridge
    st, body, _ = http_request(base + "/description.xml", timeout=timeout)
    low = body[:4096].decode("utf-8", "replace").lower()
    if st == 200 and "hue" in low and ("philips" in low or "bridge" in low):
        return {"id": f"hue:{ip}", "name": "Philips Hue Bridge", "kind": "bridge", "source": "hue",
                "ip": ip, "port": int(port), "vendor": "Philips Hue", "model": "Hue Bridge",
                "controllable": True, "capabilities": ["light"], "state": {}}
    # 2) Shelly Gen2 (/describe.json)
    st, body, _ = http_request(base + "/describe.json", timeout=timeout)
    j = _json_or_none(body) if st == 200 else None
    if isinstance(j, dict) and isinstance(j.get("device"), dict) and ("app" in j.get("device", {}) or "model" in j.get("device", {})):
        dev = j["device"] or {}
        name = str(dev.get("name") or "Shelly Gen2")
        model = str(dev.get("model") or "Shelly")
        comps = dev.get("components") or []
        caps = ["switch"] if any("switch" in str(c).lower() for c in comps) or not comps else ["switch"]
        return {"id": f"shelly:{ip}", "name": f"{name}（{ip}）", "kind": "switch", "source": "shelly",
                "ip": ip, "port": int(port), "vendor": "Shelly", "model": model, "gen": 2,
                "controllable": True, "capabilities": caps, "state": {"on": None}}
    # 3) Shelly Gen1 (/status)
    st, body, _ = http_request(base + "/status", timeout=timeout)
    j = _json_or_none(body) if st == 200 else None
    if isinstance(j, dict) and ("relays" in j or ("mac" in j and ("device" in j or "wifi" in j) and "uptime" in j)):
        relays = j.get("relays") or []
        on = None
        if relays and isinstance(relays, list) and isinstance(relays[0], dict):
            on = relays[0].get("ison")
        name = str((j.get("device") or {}).get("hostname") or (j.get("device") or {}).get("type") or f"Shelly {ip}")
        return {"id": f"shelly:{ip}", "name": f"{name}（{ip}）", "kind": "switch", "source": "shelly",
                "ip": ip, "port": int(port), "vendor": "Shelly", "model": str((j.get("device") or {}).get("type") or "Shelly Gen1"),
                "gen": 1, "controllable": True, "capabilities": ["switch"], "state": {"on": on}}
    # 4) Tasmota (/cm?cmnd=Status%200)
    st, body, _ = http_request(base + "/cm?cmnd=Status%200", timeout=timeout)
    j = _json_or_none(body) if st == 200 else None
    if isinstance(j, dict) and isinstance(j.get("Status"), dict):
        names = (j.get("Status") or {}).get("FriendlyName") or []
        name = str(names[0]) if isinstance(names, list) and names else f"Tasmota {ip}"
        power = (j.get("StatusSTS") or {}).get("POWER") if isinstance(j.get("StatusSTS"), dict) else None
        state = {"on": (str(power).upper() == "ON") if power is not None else None}
        return {"id": f"tasmota:{ip}", "name": f"{name}（{ip}）", "kind": "switch", "source": "tasmota",
                "ip": ip, "port": int(port), "vendor": "Tasmota / ESP", "model": str((j.get("Status") or {}).get("Module") or "Tasmota"),
                "controllable": True, "capabilities": ["switch"], "state": state}
    # 5) Home Assistant 首页特征
    st, body, _ = http_request(base + "/", timeout=timeout)
    txt = body[:8192].decode("utf-8", "replace").lower() if st == 200 else ""
    if "home assistant" in txt and ("<title>" in txt or port in (8123,)):
        return {"id": f"ha-local:{ip}", "name": f"Home Assistant（{ip}）", "kind": "hub", "source": "ha-local",
                "ip": ip, "port": int(port), "vendor": "Home Assistant", "model": "Home Assistant",
                "controllable": False, "capabilities": [], "state": {}}
    return None


# ---------------------------------------------------------------------------- TCP 子网扫描
def _tcp_open(ip: str, port: int, timeout: float) -> bool:
    s = None
    try:
        s = socket.create_connection((ip, int(port)), timeout=float(timeout))
        return True
    except Exception:
        return False
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass


def scan_subnet(subnet: Optional[str] = None, ports: Optional[list[int]] = None, timeout: float = 0.25,
                max_workers: int = 64, http_timeout: Optional[float] = None, progress=None) -> list[dict]:
    """并发 TCP 探测私有网段端口，并对开放主机做 HTTP 智能家居指纹识别；返回识别到的设备。"""
    hosts = expand_subnet(subnet)
    use_ports = [int(p) for p in (ports or DEFAULT_PORTS)]
    h_timeout = float(http_timeout if http_timeout is not None else max(0.5, min(2.0, timeout * 4)))
    tasks = [(ip, p) for ip in hosts for p in use_ports]
    open_map: dict[str, list[int]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(int(max_workers), 128))) as ex:
        futs = {ex.submit(_tcp_open, ip, p, timeout): (ip, p) for ip, p in tasks}
        done = 0
        total = len(futs)
        for fut in concurrent.futures.as_completed(futs):
            ip, p = futs[fut]
            done += 1
            if progress and (done % 50 == 0 or done == total):
                try:
                    progress(done, total)
                except Exception:
                    pass
            try:
                if fut.result():
                    open_map.setdefault(ip, []).append(p)
            except Exception:
                pass
    devices: list[dict] = []
    for ip, open_ports in open_map.items():
        found = None
        for p in open_ports:
            dev = http_probe(ip, p, timeout=h_timeout)
            if dev:
                found = dev
                break
        if found:
            found["open_ports"] = sorted(open_ports)
            devices.append(found)
    # 用 ARP 表补齐 MAC / 厂商
    try:
        arp = {r["ip"]: r for r in parse_arp_table(read_arp_table())}
    except Exception:
        arp = {}
    for d in devices:
        row = arp.get(d.get("ip") or "")
        if row:
            d.setdefault("mac", row.get("mac") or "")
            if not d.get("vendor"):
                d["vendor"] = row.get("vendor") or ""
    return devices


# ---------------------------------------------------------------------------- SSDP / UPnP
def parse_ssdp_response(raw: bytes | str) -> Optional[dict]:
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
    lines = [ln.strip() for ln in text.replace("\r", "").split("\n") if ln.strip()]
    if not lines or not lines[0].upper().startswith("HTTP/"):
        return None
    out: dict = {"_status": lines[0]}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            out[k.strip().upper()] = v.strip()
    if not out.get("LOCATION") and not out.get("ST") and not out.get("USN"):
        return None
    return out


def fetch_upnp_description(location: str, timeout: float = 1.0) -> dict:
    """抓取 UPnP device description XML 并提取 friendlyName/manufacturer/modelName/deviceType。"""
    out: dict = {}
    if not location:
        return out
    try:
        parsed = urllib.parse.urlsplit(location)
        host = parsed.hostname or ""
        if host and not is_lan_ip(host) and host != "localhost":
            return out
    except Exception:
        return out
    st, body, _ = http_request(location, timeout=timeout)
    if st != 200 or not body:
        return out
    try:
        root = ET.fromstring(body[:128 * 1024])
    except Exception:
        return out
    def pick(tag: str) -> str:
        for el in root.iter():
            if str(el.tag).split("}")[-1] == tag and el.text and el.text.strip():
                return el.text.strip()
        return ""
    out["friendly_name"] = pick("friendlyName")
    out["manufacturer"] = pick("manufacturer")
    out["model"] = pick("modelName")
    out["device_type"] = pick("deviceType")
    return out


def _ssdp_kind(device_type: str, server: str, name: str) -> str:
    s = (device_type + " " + server + " " + name).lower()
    if "internetgateway" in s or "router" in s:
        return "router"
    if "mediarenderer" in s or "media server" in s or "mediaserver" in s or "dial" in s or "tv" in s:
        return "media"
    if "printer" in s:
        return "printer"
    if "light" in s or "hue" in s:
        return "light"
    return "device"


def ssdp_discover(timeout: float = 2.0, *, target: tuple[str, int] = ("239.255.255.250", 1900),
                  bind: tuple[str, int] = ("", 0), fetch: bool = True, max_devices: int = 64) -> list[dict]:
    """发送 SSDP M-SEARCH 并收集局域网 UPnP 设备。target/bind 可注入本地测试 UDP 端点。"""
    msg = ("M-SEARCH * HTTP/1.1\r\n"
           "HOST: 239.255.255.250:1900\r\n"
           'MAN: "ssdp:discover"\r\n'
           "MX: 2\r\n"
           "ST: ssdp:all\r\n"
           "CPFN.UPNP.ORG: AmikaNG\r\n\r\n").encode("utf-8")
    replies: list[dict] = []
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(bind if bind else ("", 0))
        try:
            sock.sendto(msg, (target[0], int(target[1])))
        except OSError:
            return []
        end = time.time() + max(0.1, float(timeout))
        seen: set = set()
        while time.time() < end and len(replies) < max_devices * 2:
            left = max(0.05, end - time.time())
            sock.settimeout(min(0.4, left))
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            parsed = parse_ssdp_response(data)
            if not parsed:
                continue
            key = parsed.get("USN") or parsed.get("LOCATION") or addr[0]
            if key in seen:
                continue
            seen.add(key)
            parsed["_from"] = addr[0]
            replies.append(parsed)
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    # 过滤掉自己发出的 M-SEARCH？（M-SEARCH 首行不是 HTTP/，parse 已排除）
    by_ip: dict[str, dict] = {}
    for r in replies[:max_devices * 2]:
        loc = r.get("LOCATION") or ""
        ip = r.get("_from") or ""
        port = 0
        if loc:
            try:
                u = urllib.parse.urlsplit(loc)
                ip = u.hostname or ip
                port = u.port or (443 if u.scheme == "https" else 80)
            except Exception:
                pass
        if not ip or not is_lan_ip(ip):
            continue
        desc = fetch_upnp_description(loc, timeout=min(1.0, max(0.2, timeout))) if (fetch and loc) else {}
        name = desc.get("friendly_name") or r.get("SERVER") or r.get("ST") or "UPnP 设备"
        kind = _ssdp_kind(desc.get("device_type") or r.get("ST") or "", r.get("SERVER") or "", name)
        usn = r.get("USN") or loc or ip
        existing = by_ip.get(ip)
        cand = {
            "id": f"ssdp:{ip}", "name": f"{name}（{ip}）" if ip not in name else name, "kind": kind,
            "source": "ssdp", "ip": ip, "port": port, "mac": "", "vendor": desc.get("manufacturer") or "",
            "model": desc.get("model") or r.get("SERVER") or "", "controllable": False,
            "capabilities": [], "state": {}, "location": loc, "usn": usn,
        }
        if existing is None or (desc.get("friendly_name") and not existing.get("_named")):
            cand["_named"] = bool(desc.get("friendly_name"))
            by_ip[ip] = cand
    out = []
    for d in by_ip.values():
        d.pop("_named", None)
        out.append(d)
    return sorted(out, key=lambda x: x["ip"])


# ---------------------------------------------------------------------------- mDNS
def _dns_encode_name(name: str) -> bytes:
    out = b""
    for label in str(name).strip(".").split("."):
        if not label:
            continue
        b = label.encode("utf-8")[:63]
        out += bytes([len(b)]) + b
    return out + b"\x00"


def _dns_read_name(data: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    next_off = offset
    seen = set()
    while True:
        if offset >= len(data) or offset in seen:
            break
        seen.add(offset)
        ln = data[offset]
        if ln == 0:
            offset += 1
            if not jumped:
                next_off = offset
            break
        if (ln & 0xC0) == 0xC0:
            if offset + 1 >= len(data):
                break
            ptr = ((ln & 0x3F) << 8) | data[offset + 1]
            if not jumped:
                next_off = offset + 2
            jumped = True
            offset = ptr
            continue
        offset += 1
        labels.append(data[offset:offset + ln].decode("utf-8", "replace"))
        offset += ln
    return ".".join(labels), next_off


def build_mdns_query(services: tuple[str, ...] | list[str] = DEFAULT_MDNS_SERVICES) -> bytes:
    qs = b""
    names = 0
    for svc in services:
        qs += _dns_encode_name(svc) + struct.pack(">HH", 12, 1)  # PTR IN
        names += 1
    return struct.pack(">HHHHHH", 0, 0, names, 0, 0, 0) + qs


_DNS_TYPES = {1: "A", 12: "PTR", 16: "TXT", 28: "AAAA", 33: "SRV"}


def parse_mdns_packet(data: bytes) -> list[dict]:
    """解析 mDNS/DNS 响应包中的 PTR/SRV/TXT/A/AAAA 记录。"""
    data = bytes(data or b"")
    if len(data) < 12:
        return []
    _id, _flags, qd, an, ns, ar = struct.unpack(">HHHHHH", data[:12])
    off = 12
    try:
        for _ in range(qd):
            _n, off = _dns_read_name(data, off)
            off += 4
    except Exception:
        return []
    records: list[dict] = []
    total = an + ns + ar
    for _ in range(total):
        if off + 10 > len(data):
            break
        try:
            name, off = _dns_read_name(data, off)
            if off + 10 > len(data):
                break
            rtype, rclass, ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
            off += 10
            rdata_start = off
            rdata = data[off:off + rdlen]
            off += rdlen
        except Exception:
            break
        tname = _DNS_TYPES.get(rtype, str(rtype))
        val: Any = None
        try:
            if rtype == 12:
                val, _ = _dns_read_name(data, rdata_start)
            elif rtype == 33 and len(rdata) >= 6:
                prio, weight, port = struct.unpack(">HHH", rdata[:6])
                target, _ = _dns_read_name(data, rdata_start + 6)
                val = {"priority": prio, "weight": weight, "port": port, "target": target}
            elif rtype == 16:
                parts = []
                i = 0
                while i < len(rdata):
                    ln = rdata[i]
                    i += 1
                    parts.append(rdata[i:i + ln].decode("utf-8", "replace"))
                    i += ln
                val = parts
            elif rtype == 1 and len(rdata) == 4:
                val = socket.inet_ntoa(rdata)
            elif rtype == 28 and len(rdata) == 16:
                val = socket.inet_ntop(socket.AF_INET6, rdata)
            else:
                continue
        except Exception:
            continue
        records.append({"name": name, "type": tname, "value": val, "ttl": int(ttl)})
    return records


def _mdns_kind(service: str, txt: list[str]) -> str:
    s = (service + " " + " ".join(txt or [])).lower()
    if "hap" in s or "homekit" in s:
        return "homekit"
    if "googlecast" in s or "airplay" in s or "spotify" in s:
        return "media"
    if "miio" in s:
        return "xiaomi"
    if "shelly" in s:
        return "switch"
    if "esphomelib" in s:
        return "switch"
    if "printer" in s:
        return "printer"
    return "device"


def mdns_discover(services: tuple[str, ...] | list[str] = DEFAULT_MDNS_SERVICES, timeout: float = 1.5, *,
                  target: tuple[str, int] = ("224.0.0.251", 5353), bind: tuple[str, int] = ("", 0)) -> list[dict]:
    """发送 mDNS PTR 查询并解析响应，返回服务设备列表（纯标准库 UDP）。"""
    pkt = build_mdns_query(services)
    records: list[dict] = []
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(bind if bind else ("", 0))
        sock.sendto(pkt, (target[0], int(target[1])))
        end = time.time() + max(0.1, float(timeout))
        while time.time() < end:
            sock.settimeout(min(0.3, max(0.05, end - time.time())))
            try:
                data, _addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            records.extend(parse_mdns_packet(data))
    except OSError:
        return []
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return mdns_records_to_devices(records)


def mdns_records_to_devices(records: list[dict]) -> list[dict]:
    """把 mDNS 记录归并成设备（PTR → 实例；SRV → 端口/主机；A → IP；TXT → 属性）。"""
    ptrs = [r for r in records if r.get("type") == "PTR"]
    srvs = {str(r.get("name", "")).lower(): r for r in records if r.get("type") == "SRV"}
    txts = {str(r.get("name", "")).lower(): r for r in records if r.get("type") == "TXT"}
    a_map = {str(r.get("name", "")).lower(): r.get("value") for r in records if r.get("type") == "A"}
    aaaa_map = {str(r.get("name", "")).lower(): r.get("value") for r in records if r.get("type") == "AAAA"}
    # 有些设备只回 SRV/TXT 不回 PTR，也纳入
    instances: dict[str, dict] = {}
    for p in ptrs:
        inst = str(p.get("value") or p.get("name") or "")
        svc = str(p.get("name") or "")
        if inst:
            instances[inst] = {"instance": inst, "service": svc}
    for key in list(srvs.keys()) + list(txts.keys()):
        if key and key.endswith(".local") and key not in instances and not key.startswith("_"):
            instances[key] = {"instance": key, "service": ""}
    out: list[dict] = []
    for inst, meta in instances.items():
        lk = inst.lower()
        srv = srvs.get(lk) or {}
        sv = srv.get("value") if isinstance(srv.get("value"), dict) else {}
        target_name = str(sv.get("target") or "").lower()
        ip = a_map.get(target_name) or aaaa_map.get(target_name) or ""
        port = int(sv.get("port") or 0)
        txt_rec = txts.get(lk) or {}
        txt = txt_rec.get("value") if isinstance(txt_rec.get("value"), list) else []
        service = meta.get("service") or ""
        if not service:
            # 从实例名后缀推断服务类型，如 "Shelly-xxx._http._tcp.local"
            parts = inst.split(".")
            service = ".".join(parts[1:]) if len(parts) > 2 else ""
        nice = inst.split(".")[0].replace("\\032", " ")
        kind = _mdns_kind(service, txt)
        dev_id = f"mdns:{nice}:{ip or target_name or port}"
        out.append({
            "id": dev_id, "name": f"{nice}（{ip}）" if ip and ip not in nice else nice, "kind": kind,
            "source": "mdns", "ip": ip, "port": port, "mac": "", "vendor": "",
            "model": service, "controllable": False, "capabilities": [], "state": {},
            "txt": txt, "hostname": sv.get("target") or "",
        })
    # 按 ip/name 去重
    seen: set = set()
    uniq: list[dict] = []
    for d in out:
        k = (d.get("ip"), d.get("name"))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(d)
    return uniq


# ---------------------------------------------------------------------------- Home Assistant REST
class HomeAssistantClient:
    """Home Assistant REST API 极简客户端（纯 urllib）。"""

    def __init__(self, base_url: str, token: str, timeout: float = 5.0):
        self.base_url = str(base_url or "").rstrip("/")
        self.token = str(token or "")
        self.timeout = float(timeout)
        if not self.base_url:
            raise SmartHomeError("缺少 Home Assistant 地址（config.json → smarthome.ha_url 或 AMIKA_HA_URL）")
        if not self.token:
            raise SmartHomeError("缺少 Home Assistant 长期访问令牌（config.json → smarthome.ha_token 或 AMIKA_HA_TOKEN）")

    @classmethod
    def from_config(cls, config: Optional[dict] = None, timeout: float = 5.0) -> "HomeAssistantClient":
        cfg = (config or {}).get("smarthome") if isinstance(config, dict) else {}
        cfg = cfg if isinstance(cfg, dict) else {}
        url = str(cfg.get("ha_url") or os.environ.get("AMIKA_HA_URL") or "").strip()
        tok = str(cfg.get("ha_token") or os.environ.get("AMIKA_HA_TOKEN") or "").strip()
        return cls(url, tok, timeout=float(cfg.get("ha_timeout") or timeout))

    def _call(self, method: str, path: str, payload: Any = None) -> Any:
        url = self.base_url + path
        data = None
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read(1024 * 1024)
                if not raw:
                    return None
                try:
                    return json.loads(raw.decode("utf-8", "replace"))
                except Exception:
                    return raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read(300).decode("utf-8", "replace")
            except Exception:
                pass
            raise SmartHomeError(f"Home Assistant HTTP {exc.code}: {body[:200]}")
        except SmartHomeError:
            raise
        except Exception as exc:
            raise SmartHomeError(f"无法连接 Home Assistant（{self.base_url}）：{type(exc).__name__}: {exc}")

    def config(self) -> dict:
        r = self._call("GET", "/api/config")
        return r if isinstance(r, dict) else {}

    def states(self) -> list[dict]:
        r = self._call("GET", "/api/states")
        return r if isinstance(r, list) else []

    def services(self) -> list[dict]:
        r = self._call("GET", "/api/services")
        return r if isinstance(r, list) else []

    def call_service(self, domain: str, service: str, data: Optional[dict] = None) -> Any:
        domain = str(domain or "").strip()
        service = str(service or "").strip()
        if not domain or not service:
            raise SmartHomeError("HA service 调用需要 domain 和 service")
        return self._call("POST", f"/api/services/{urllib.parse.quote(domain)}/{urllib.parse.quote(service)}", data or {})


_HA_KIND = {
    "light": "light", "switch": "switch", "fan": "fan", "climate": "climate", "cover": "cover",
    "lock": "lock", "media_player": "media", "camera": "camera", "vacuum": "vacuum",
    "humidifier": "humidifier", "water_heater": "water_heater", "scene": "scene", "script": "script",
}
_HA_CONTROLLABLE = {"light", "switch", "fan", "climate", "cover", "lock", "media_player", "vacuum", "humidifier", "scene", "script"}
_HA_ATTRS = ("friendly_name", "brightness", "color_mode", "color_temp", "color_temp_kelvin", "temperature",
             "current_temperature", "hvac_action", "hvac_modes", "current_position", "unit_of_measurement",
             "device_class", "media_title", "volume_level", "percentage", "preset_mode", "min_temp", "max_temp")


def normalize_ha_states(states: list[dict]) -> list[dict]:
    out: list[dict] = []
    for st in states or []:
        if not isinstance(st, dict) or not st.get("entity_id"):
            continue
        eid = str(st["entity_id"])
        domain = eid.split(".", 1)[0]
        attrs = st.get("attributes") if isinstance(st.get("attributes"), dict) else {}
        name = str(attrs.get("friendly_name") or eid)
        kind = _HA_KIND.get(domain, "sensor" if domain in ("sensor", "binary_sensor") else domain)
        state_val = st.get("state")
        state: dict = {"entity_id": eid, "state": state_val}
        if domain == "light":
            if attrs.get("brightness") is not None:
                state["brightness"] = attrs.get("brightness")
                state["brightness_pct"] = round(_num(attrs.get("brightness")) * 100 / 254)
            state["on"] = state_val == "on"
        elif domain in ("switch", "fan", "input_boolean"):
            state["on"] = state_val == "on"
        elif domain == "cover":
            state["position"] = attrs.get("current_position")
        elif domain == "climate":
            state["temperature"] = attrs.get("temperature")
            state["current_temperature"] = attrs.get("current_temperature")
        kept = {k: attrs.get(k) for k in _HA_ATTRS if k in attrs}
        out.append({
            "id": f"ha:{eid}", "name": name, "kind": kind, "source": "ha", "ip": "", "port": 0, "mac": "",
            "vendor": "Home Assistant", "model": domain, "controllable": domain in _HA_CONTROLLABLE,
            "capabilities": [domain], "state": state, "entity_id": eid, "attributes": kept,
        })
    return out


def ha_discover(config: Optional[dict] = None, timeout: float = 5.0) -> dict:
    """从 HA 拉取所有实体并标准化；返回 {devices, config, error}（不抛异常）。"""
    try:
        cli = HomeAssistantClient.from_config(config, timeout=timeout)
        states = cli.states()
        cfg = {}
        try:
            cfg = cli.config()
        except Exception:
            pass
        devs = normalize_ha_states(states)
        # 标注 HA 实例位置（location_name/version 写入第一个 hub 设备）
        return {"devices": devs, "config": cfg, "error": ""}
    except SmartHomeError as exc:
        return {"devices": [], "config": {}, "error": str(exc)}
    except Exception as exc:
        return {"devices": [], "config": {}, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------- Hue / Yeelight 直接控制
def _hue_cfg(config: Optional[dict]) -> tuple[str, str]:
    cfg = (config or {}).get("smarthome") if isinstance(config, dict) else {}
    hue = (cfg or {}).get("hue") if isinstance(cfg, dict) else {}
    hue = hue if isinstance(hue, dict) else {}
    bridge = str(hue.get("bridge") or os.environ.get("AMIKA_HUE_BRIDGE") or "").strip()
    user = str(hue.get("username") or os.environ.get("AMIKA_HUE_USERNAME") or "").strip()
    return bridge, user


def hue_discover(config: Optional[dict] = None, timeout: float = 3.0) -> dict:
    bridge, user = _hue_cfg(config)
    if not bridge or not user:
        return {"devices": [], "error": "未配置 smarthome.hue.bridge / username"}
    st, body, _ = http_request(f"http://{bridge}/api/{user}/lights", timeout=timeout)
    data = _json_or_none(body) if st == 200 else None
    if not isinstance(data, dict):
        return {"devices": [], "error": f"Hue Bridge 返回异常（HTTP {st}）"}
    out = []
    for lid, info in data.items():
        if not isinstance(info, dict):
            continue
        stt = info.get("state") if isinstance(info.get("state"), dict) else {}
        bri = stt.get("bri")
        state = {"on": bool(stt.get("on")), "reachable": stt.get("reachable")}
        if bri is not None:
            state["brightness"] = bri
            state["brightness_pct"] = round(_num(bri) * 100 / 254)
        out.append({
            "id": f"hue:{lid}", "name": f"{info.get('name') or ('Hue ' + str(lid))}（{bridge}）", "kind": "light",
            "source": "hue", "ip": bridge, "port": 80, "mac": "", "vendor": "Philips Hue",
            "model": str(info.get("modelid") or info.get("type") or "Hue Light"), "controllable": True,
            "capabilities": ["light"], "state": state, "light_id": str(lid),
        })
    return {"devices": out, "error": ""}


def hue_control(config: Optional[dict], light_id: str, action: str, **params) -> dict:
    bridge, user = _hue_cfg(config)
    if not bridge or not user:
        raise SmartHomeError("未配置 smarthome.hue.bridge / username")
    act = _norm_action(action)
    payload: dict = {}
    if act == "turn_on":
        payload["on"] = True
    elif act == "turn_off":
        payload["on"] = False
    elif act == "toggle":
        return hue_control(config, light_id, "turn_on" if not hue_is_on(config, light_id) else "turn_off", **params)
    else:
        raise SmartHomeError(f"不支持的 Hue 动作：{action}")
    if params.get("brightness_pct") is not None or params.get("brightness") is not None:
        pct = params.get("brightness_pct")
        bri = int(round(_num(pct) * 254 / 100)) if pct is not None else int(_num(params.get("brightness")))
        payload["bri"] = max(1, min(254, bri))
    for key in ("ct", "hue", "sat", "transitiontime"):
        if params.get(key) is not None:
            payload[key] = int(_num(params[key]))
    st, body, _ = http_request(f"http://{bridge}/api/{user}/lights/{light_id}/state", method="PUT",
                               data=json.dumps(payload).encode("utf-8"),
                               headers={"Content-Type": "application/json"}, timeout=5.0)
    if st != 200:
        raise SmartHomeError(f"Hue 控制失败（HTTP {st}）：{body[:160].decode('utf-8', 'replace')}")
    return {"status": st, "response": _json_or_none(body)}


def hue_is_on(config: Optional[dict], light_id: str) -> bool:
    bridge, user = _hue_cfg(config)
    if not bridge or not user:
        raise SmartHomeError("未配置 smarthome.hue.bridge / username")
    st, body, _ = http_request(f"http://{bridge}/api/{user}/lights/{light_id}", timeout=3.0)
    j = _json_or_none(body) if st == 200 else None
    return bool(((j or {}).get("state") or {}).get("on")) if isinstance(j, dict) else False


def yeelight_control(ip: str, action: str, *, brightness: Optional[int] = None, brightness_pct: Optional[float] = None,
                     timeout: float = 2.0) -> dict:
    """Yeelight 局域网 JSON 协议（TCP 55443）：set_power / set_bright。"""
    if not is_lan_ip(ip):
        raise SmartHomeError("Yeelight 只能控制局域网设备")
    act = _norm_action(action)
    method = {"turn_on": "set_power", "turn_off": "set_power", "toggle": "toggle", "on": "set_power", "off": "set_power"}
    with socket.create_connection((ip, 55443), timeout=timeout) as s:
        s.settimeout(timeout)
        rid = 1
        if act in ("turn_on", "turn_off", "toggle", "on", "off"):
            m = "toggle" if act == "toggle" else "set_power"
            p = [] if act == "toggle" else ["on" if act in ("turn_on", "on") else "off", "smooth", 300]
            s.sendall((json.dumps({"id": rid, "method": m, "params": p}) + "\r\n").encode("utf-8"))
            rid += 1
        if brightness is not None or brightness_pct is not None:
            val = int(brightness) if brightness is not None else int(round(min(100.0, _num(brightness_pct)) * 100 / 100))
            val = max(1, min(100, val))
            s.sendall((json.dumps({"id": rid, "method": "set_bright", "params": [val, "smooth", 300]}) + "\r\n").encode("utf-8"))
        try:
            reply = s.recv(4096).decode("utf-8", "replace").strip()
        except Exception:
            reply = ""
    return {"reply": reply[:300]}


# ---------------------------------------------------------------------------- Tasmota / Shelly 直接控制
def _norm_action(action: str) -> str:
    a = str(action or "").strip().lower()
    table = {"on": "turn_on", "开": "turn_on", "打开": "turn_on", "启动": "turn_on", "turn_on": "turn_on",
             "off": "turn_off", "关": "turn_off", "关闭": "turn_off", "停止": "turn_off", "turn_off": "turn_off",
             "toggle": "toggle", "切换": "toggle", "取反": "toggle"}
    return table.get(a, a)


def tasmota_control(ip: str, action: str, *, relay: int = 1, timeout: float = 3.0, port: int = 80) -> dict:
    if not is_lan_ip(ip):
        raise SmartHomeError("Tasmota 只能控制局域网设备")
    act = _norm_action(action)
    cmd_on = {"turn_on": "ON", "turn_off": "OFF", "toggle": "TOGGLE"}.get(act)
    if not cmd_on:
        raise SmartHomeError(f"不支持的 Tasmota 动作：{action}")
    power = "Power" if int(relay) <= 1 else f"Power{int(relay)}"
    host = ip if int(port) == 80 else f"{ip}:{int(port)}"
    url = f"http://{host}/cm?cmnd={urllib.parse.quote(power + ' ' + cmd_on)}"
    st, body, _ = http_request(url, timeout=timeout)
    if st == 0:
        raise SmartHomeError(f"无法连接 Tasmota 设备 {ip}（HTTP 无响应）")
    j = _json_or_none(body)
    if isinstance(j, dict) and "WARNING" in j:
        raise SmartHomeError(f"Tasmota 返回警告：{j.get('WARNING')}")
    return {"status": st, "response": j if isinstance(j, dict) else body[:200].decode("utf-8", "replace")}


def shelly_control(ip: str, action: str, *, gen: int = 1, channel: int = 0, timeout: float = 3.0, port: int = 80) -> dict:
    if not is_lan_ip(ip):
        raise SmartHomeError("Shelly 只能控制局域网设备")
    act = _norm_action(action)
    host = ip if int(port) == 80 else f"{ip}:{int(port)}"
    if gen == 2:
        if act == "toggle":
            url = f"http://{host}/rpc/Switch.Toggle?id={int(channel)}"
        else:
            on = "true" if act == "turn_on" else "false" if act == "turn_off" else None
            if on is None:
                raise SmartHomeError(f"不支持的 Shelly 动作：{action}")
            url = f"http://{host}/rpc/Switch.Set?id={int(channel)}&on={on}"
    else:
        turn = {"turn_on": "on", "turn_off": "off", "toggle": "toggle"}.get(act)
        if not turn:
            raise SmartHomeError(f"不支持的 Shelly 动作：{action}")
        url = f"http://{host}/relay/{int(channel)}?turn={turn}"
    st, body, _ = http_request(url, timeout=timeout)
    if st == 0:
        raise SmartHomeError(f"无法连接 Shelly 设备 {ip}（HTTP 无响应）")
    return {"status": st, "response": _json_or_none(body) if _json_or_none(body) is not None else body[:200].decode("utf-8", "replace")}


# ---------------------------------------------------------------------------- HA 服务映射与控制
def ha_service_for(entity_id: str, action: str, **params) -> tuple[str, str, dict]:
    """把统一动作映射为 HA 的 (domain, service, service_data)。支持直接传 'light.turn_on' 形式。"""
    domain = str(entity_id or "").split(".", 1)[0]
    raw = str(action or "").strip().lower()
    if "." in raw and not raw.startswith("turn_") and raw not in ("set_temp", "brightness_pct"):
        d, s = raw.split(".", 1)
        data = {k: v for k, v in params.items() if v is not None}
        return d, s, data
    act = _norm_action(raw)
    data: dict = {"entity_id": entity_id}
    if act == "turn_on":
        if domain == "light":
            for k, hk in (("brightness", "brightness"), ("brightness_pct", "brightness_pct")):
                if params.get(k) is not None:
                    if k == "brightness_pct":
                        data["brightness"] = max(0, min(255, int(round(_num(params[k]) * 255 / 100))))
                    else:
                        data["brightness"] = int(_num(params[k]))
            if params.get("color_temp") is not None:
                data["color_temp"] = int(_num(params["color_temp"]))
            if params.get("color_temp_kelvin") is not None:
                data["color_temp_kelvin"] = int(_num(params["color_temp_kelvin"]))
        if domain == "media_player" and params.get("volume_level") is not None:
            data["volume_level"] = _num(params["volume_level"])
        return domain, "turn_on", data
    if act == "turn_off":
        return domain, "turn_off", data
    if act == "toggle":
        return domain, "toggle", data
    if raw in ("brightness_pct", "brightness", "set_brightness"):
        if params.get("brightness_pct") is not None:
            data["brightness"] = max(0, min(255, int(round(_num(params["brightness_pct"]) * 255 / 100))))
        elif params.get("brightness") is not None:
            data["brightness"] = max(0, min(255, int(_num(params["brightness"]))))
        data.pop("entity_id", None)
        return "light", "turn_on", {"entity_id": entity_id, **data}
    if raw in ("set_temp", "temperature", "set_temperature"):
        if params.get("temperature") is not None:
            data["temperature"] = _num(params["temperature"])
        return "climate", "set_temperature", data
    if raw in ("open", "close", "stop"):
        mapping = {"open": ("cover", "open_cover"), "close": ("cover", "close_cover"), "stop": ("cover", "stop_cover")}
        d, s = mapping[raw]
        return d, s, data
    if raw == "set_position":
        if params.get("position") is not None:
            data["position"] = int(_num(params["position"]))
        return "cover", "set_cover_position", data
    if raw == "lock":
        return "lock", "lock", data
    if raw == "unlock":
        return "lock", "unlock", data
    if raw in ("play", "pause", "next", "previous", "stop_media"):
        mapping = {"play": "media_play", "pause": "media_pause", "next": "media_next_track",
                   "previous": "media_previous_track", "stop_media": "media_stop"}
        return "media_player", mapping[raw], data
    if raw in ("set_volume", "volume"):
        if params.get("volume_level") is not None:
            data["volume_level"] = _num(params["volume_level"])
        return "media_player", "volume_set", data
    if raw == "set_speed":
        if params.get("percentage") is not None:
            data["percentage"] = int(_num(params["percentage"]))
        return "fan", "set_percentage", data
    # 兜底：动作本身就是 service 名（如 set_hvac_mode / set_preset_mode），参数透传
    if act and re.match(r"^[a-z0-9_]+$", act):
        data = {"entity_id": entity_id, **{k: v for k, v in params.items() if v is not None}}
        return domain, act, data
    raise SmartHomeError(f"不支持的动作：{action}")


def ha_control(config: Optional[dict], entity_id: str, action: str, **params) -> dict:
    cli = HomeAssistantClient.from_config(config)
    domain, service, data = ha_service_for(entity_id, action, **params)
    res = cli.call_service(domain, service, data)
    return {"domain": domain, "service": service, "data": data, "response": res}


# ---------------------------------------------------------------------------- 设备注册表
def _smarthome_cfg(config: Optional[dict]) -> dict:
    cfg = (config or {}).get("smarthome") if isinstance(config, dict) else {}
    return cfg if isinstance(cfg, dict) else {}


def registry_path(config: Optional[dict] = None) -> Path:
    cfg = _smarthome_cfg(config)
    override = cfg.get("registry_file")
    if override:
        p = Path(str(override)).expanduser()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return p
    from . import storage as st
    return st.resolve_file(config, "data/smarthome_devices.json", purpose="smarthome")


def load_registry(config: Optional[dict] = None) -> list[dict]:
    p = registry_path(config)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict):
            data = data.get("devices") or []
        return [d for d in data if isinstance(d, dict) and d.get("id")]
    except Exception:
        return []


def save_registry(config: Optional[dict], devices: list[dict]) -> Path:
    p = registry_path(config)
    payload = {"version": 1, "updated": time.strftime("%Y-%m-%d %H:%M:%S"), "devices": devices}
    try:
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return p


def _manual_devices(config: Optional[dict]) -> list[dict]:
    out: list[dict] = []
    raw = _smarthome_cfg(config).get("devices")
    if not isinstance(raw, list):
        return out
    for d in raw:
        if not isinstance(d, dict):
            continue
        ip = str(d.get("ip") or "").strip()
        did = str(d.get("id") or "").strip()
        if not did:
            if not ip:
                continue
            src = str(d.get("source") or "tasmota").strip().lower()
            did = f"{src}:{ip}"
        out.append({
            "id": did, "name": str(d.get("name") or did), "kind": str(d.get("kind") or "switch"),
            "source": str(d.get("source") or did.split(":", 1)[0]), "ip": ip, "port": int(d.get("port") or 0),
            "mac": str(d.get("mac") or ""), "vendor": str(d.get("vendor") or ""), "model": str(d.get("model") or ""),
            "controllable": bool(d.get("controllable", True)), "capabilities": list(d.get("capabilities") or []),
            "state": dict(d.get("state") or {}), "gen": d.get("gen"), "relay": d.get("relay", d.get("channel")),
        })
    return out


def merge_devices(existing: list[dict], new_devices: list[dict]) -> list[dict]:
    """按 id（其次 ip+source）合并；新信息覆盖旧字段，保留 first_seen，写入 last_seen。"""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    by_id: dict[str, dict] = {}
    order: list[str] = []
    def _key(d: dict) -> str:
        return str(d.get("id") or f"{d.get('source', '')}:{d.get('ip', '')}:{d.get('mac', '')}")
    for d in list(existing or []) + list(new_devices or []):
        if not isinstance(d, dict):
            continue
        k = _key(d)
        if k not in by_id:
            item = dict(d)
            item["id"] = k
            item.setdefault("first_seen", item.get("last_seen") or now)
            item["last_seen"] = now
            by_id[k] = item
            order.append(k)
        else:
            cur = by_id[k]
            # 同一 IP 不同 source（如 arp + scan/shelly）合并为更具体的设备
            for kk, vv in d.items():
                if vv not in (None, "", [], {}):
                    cur[kk] = vv
            cur["last_seen"] = now
    # 同一 IP 去重：优先保留可控/非 arp 的设备
    by_ip: dict[str, dict] = {}
    result: list[dict] = []
    for k in order:
        d = by_id[k]
        ip = d.get("ip") or ""
        if ip and ip in by_ip:
            prev = by_ip[ip]
            prev_score = (1 if prev.get("controllable") else 0, 0 if prev.get("source") == "arp" else 1)
            cur_score = (1 if d.get("controllable") else 0, 0 if d.get("source") == "arp" else 1)
            if cur_score > prev_score:
                # 用当前替换上一个，但保留旧 id 关联（名字/厂商补齐）
                for kk in ("mac", "vendor", "name"):
                    if not d.get(kk) and prev.get(kk):
                        d[kk] = prev[kk]
                result[result.index(prev)] = d
                by_ip[ip] = d
            continue
        by_ip[ip] = d
        result.append(d)
    return result


def discover_all(config: Optional[dict] = None, *, timeout: float = 2.0, scan: bool = False,
                 subnet: Optional[str] = None, include_ha: bool = True, include_hue: bool = True,
                 include_ssdp: bool = True, include_mdns: bool = True, include_arp: bool = True,
                 ports: Optional[list[int]] = None, save: bool = True) -> dict:
    """一次完整局域网发现（ARP + SSDP + mDNS + 可选子网扫描 + HA + Hue + 手动设备），合并写入注册表。"""
    cfg = _smarthome_cfg(config)
    errors: list[str] = []
    found: list[dict] = []

    def _guard(fn, label):
        try:
            r = fn()
            if isinstance(r, list) and r:
                found.extend(r)
            return r
        except Exception as exc:
            errors.append(f"{label}: {type(exc).__name__}: {exc}")
            return []

    if include_arp:
        _guard(arp_devices, "arp")
    if include_ssdp:
        try:
            found.extend(ssdp_discover(timeout=min(2.0, max(0.4, timeout))))
        except Exception as exc:
            errors.append(f"ssdp: {type(exc).__name__}: {exc}")
    if include_mdns:
        try:
            found.extend(mdns_discover(timeout=min(1.5, max(0.4, timeout))))
        except Exception as exc:
            errors.append(f"mdns: {type(exc).__name__}: {exc}")
    if include_ha and (cfg.get("ha_url") or os.environ.get("AMIKA_HA_URL")):
        r = ha_discover(config, timeout=float(cfg.get("ha_timeout") or 5.0))
        found.extend(r.get("devices") or [])
        if r.get("error"):
            errors.append("ha: " + str(r["error"]))
    if include_hue and cfg.get("hue"):
        r = hue_discover(config, timeout=min(3.0, max(0.5, timeout)))
        found.extend(r.get("devices") or [])
        if r.get("error"):
            errors.append("hue: " + str(r["error"]))
    if scan:
        try:
            scan_ports = ports or [int(p) for p in ((cfg.get("scan") or {}).get("ports") or DEFAULT_PORTS)]
            scan_timeout = float((cfg.get("scan") or {}).get("timeout") or 0.25)
            found.extend(scan_subnet(subnet, ports=scan_ports, timeout=scan_timeout))
        except Exception as exc:
            errors.append(f"scan: {exc}")
    found.extend(_manual_devices(config))
    merged = merge_devices(load_registry(config), found)
    if save:
        try:
            save_registry(config, merged)
        except Exception as exc:
            errors.append(f"save: {exc}")
    return {"ok": True, "count": len(merged), "new_count": len([d for d in found]),
            "devices": merged, "errors": errors, "scanned": bool(scan)}


def list_devices(config: Optional[dict] = None) -> list[dict]:
    """注册表 + config 手动设备（不联网），按可控优先、名称排序。"""
    devs = merge_devices(load_registry(config), _manual_devices(config))
    return sorted(devs, key=lambda d: (0 if d.get("controllable") else 1, str(d.get("name") or "")))


# ---------------------------------------------------------------------------- 统一控制入口
def find_device(config: Optional[dict], target: str) -> Optional[dict]:
    raw = str(target or "").strip()
    if not raw:
        return None
    low = raw.lower()
    devs = list_devices(config)
    for d in devs:
        if str(d.get("id") or "").lower() == low or str(d.get("entity_id") or "").lower() == low:
            return d
    for d in devs:
        if str(d.get("name") or "").lower() == low:
            return d
    for d in devs:
        if str(d.get("ip") or "") == raw:
            return d
    hits = [d for d in devs if low in str(d.get("name") or "").lower() or low in str(d.get("id") or "").lower()
            or low in str(d.get("entity_id") or "").lower() or (d.get("ip") and low in str(d.get("ip")))]
    if hits:
        hits.sort(key=lambda d: (0 if d.get("controllable") else 1, len(str(d.get("name") or ""))))
        return hits[0]
    return None


def control_device(config: Optional[dict], target: str, action: str, **params) -> dict:
    """统一控制入口：target 可以是注册表/手动设备名、id、HA entity_id 或设备名片段。返回 {ok,...}。"""
    try:
        raw = str(target or "").strip()
        dev = find_device(config, raw)
        did = str(dev.get("id") if dev else raw)
        act = _norm_action(action)
        # 直接把 entity_id 当作目标
        if not dev and raw.startswith("ha:") is False and re.match(r"^[a-z_]+\.[a-z0-9_]+$", raw):
            dev = {"id": "ha:" + raw, "name": raw, "source": "ha", "entity_id": raw, "controllable": True}
            did = dev["id"]
        if not dev:
            return {"ok": False, "action": act, "error": f"未找到设备：{raw}（可先运行 `amika-ng smarthome discover --scan` 或 `list`）"}
        entity = str(dev.get("entity_id") or (did[3:] if did.startswith("ha:") else ""))
        if did.startswith("ha:") or dev.get("source") == "ha":
            if not entity and "." in did:
                entity = did.split(":", 1)[1]
            if not entity:
                return {"ok": False, "device": dev, "action": act, "error": "HA 设备缺少 entity_id"}
            res = ha_control(config, entity, act, **params)
            return {"ok": True, "device": dev, "action": act, "result": res}
        if dev.get("source") == "ha-local" or did.startswith("ha-local:"):
            return {"ok": False, "device": dev, "action": act,
                    "error": "这是发现的 Home Assistant 服务器；请先在 config.json 配置 smarthome.ha_url 与 smarthome.ha_token 后运行 `smarthome ha sync`"}
        if did.startswith("hue:") or dev.get("source") == "hue":
            if did.startswith("hue:") and not dev.get("light_id") and not str(dev.get("ip") or ""):
                # 若注册表里是 Hue 桥本身，不能直接当灯控制
                if not dev.get("light_id") and str(dev.get("kind")) == "bridge":
                    return {"ok": False, "device": dev, "action": act, "error": "这是 Hue 桥；请配置 smarthome.hue 并运行 `smarthome ha sync` / discover 导入灯泡"}
                lid = did.split(":", 1)[1]
            else:
                lid = str(dev.get("light_id") or did.split(":", 1)[1])
            res = hue_control(config, lid, act, **params)
            return {"ok": True, "device": dev, "action": act, "result": res}
        if did.startswith("tasmota:") or dev.get("source") == "tasmota":
            ip = str(dev.get("ip") or did.split(":", 1)[1])
            relay = int(params.get("relay") or dev.get("relay") or 1)
            port = int(dev.get("port") or 80)
            res = tasmota_control(ip, act, relay=relay, port=port)
            return {"ok": True, "device": dev, "action": act, "result": res}
        if did.startswith("shelly:") or dev.get("source") == "shelly":
            ip = str(dev.get("ip") or did.split(":", 1)[1])
            gen = int(dev.get("gen") or 1)
            channel = int(params.get("channel", params.get("relay", dev.get("relay") or 0)) or 0)
            port = int(dev.get("port") or 80)
            res = shelly_control(ip, act, gen=gen, channel=channel, port=port)
            return {"ok": True, "device": dev, "action": act, "result": res}
        if did.startswith("yeelight:") or dev.get("source") == "yeelight":
            ip = str(dev.get("ip") or did.split(":", 1)[1])
            res = yeelight_control(ip, act, brightness=params.get("brightness"),
                                   brightness_pct=params.get("brightness_pct"))
            return {"ok": True, "device": dev, "action": act, "result": res}
        if dev.get("controllable") and dev.get("ip"):
            # 手动配置的可控 HTTP 设备：按 source 推断
            src = str(dev.get("source") or "").lower()
            if src in ("tasmota", "shelly"):
                return control_device(config, did, act, **params)
        return {"ok": False, "device": dev, "action": act,
                "error": f"该设备（来源 {dev.get('source')}）不支持直接控制；请通过 Home Assistant 接入"}
    except SmartHomeError as exc:
        return {"ok": False, "action": _norm_action(action), "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "action": _norm_action(action), "error": f"{type(exc).__name__}: {exc}"}


def ha_status(config: Optional[dict] = None) -> dict:
    """检查 HA 连接：地址/版本/实体数量与可控数量（失败返回 ok=False + error）。"""
    try:
        cli = HomeAssistantClient.from_config(config)
        cfg = cli.config()
        states = cli.states()
        devs = normalize_ha_states(states)
        return {"ok": True, "url": cli.base_url, "location_name": cfg.get("location_name") or "",
                "version": cfg.get("version") or "", "entities": len(states),
                "controllable": len([d for d in devs if d.get("controllable")])}
    except SmartHomeError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------- 文本输出
_KIND_ICON = {"light": "灯", "switch": "插", "fan": "扇", "climate": "温", "cover": "帘", "lock": "锁",
              "media": "影", "camera": "摄", "hub": "枢", "bridge": "桥", "router": "由", "printer": "印",
              "sensor": "感", "vacuum": "扫", "homekit": "HK", "xiaomi": "米"}


def format_devices(devices: Optional[list[dict]] = None) -> str:
    devices = list_devices(None) if devices is None else devices
    if not devices:
        return ("未找到智能家居设备。\n"
                "  · 扫描局域网：amika-ng smarthome discover --scan\n"
                "  · 接入 Home Assistant：在 config.json 配置 smarthome.ha_url 与 ha_token 后运行 amika-ng smarthome ha sync\n"
                "  · 手动添加 Tasmota/Shelly 设备：config.json → smarthome.devices")
    lines = [f"AmikaNG 智能家居设备（{len(devices)} 个，★=可直接控制）："]
    for d in devices:
        icon = _KIND_ICON.get(str(d.get("kind") or ""), "•")
        star = "★" if d.get("controllable") else " "
        ip = f"  {d.get('ip')}" if d.get("ip") else ""
        st = d.get("state") or {}
        extra = ""
        if "on" in st and st.get("on") is not None:
            extra = "  [开]" if st.get("on") else "  [关]"
        elif st.get("state") is not None:
            extra = f"  [{st.get('state')}]"
        lines.append(f"  {star} {icon} {d.get('name')}{ip}{extra}")
        lines.append(f"      id={d.get('id')}  来源={d.get('source')}  类型={d.get('kind')}"
                     + (f"  型号={d.get('model')}" if d.get("model") else ""))
    lines.append("  控制：amika-ng smarthome control <设备名或id> on|off|toggle [--brightness N]")
    return "\n".join(lines)


def format_discovery(result: dict) -> str:
    lines = [f"局域网发现完成：共 {result.get('count', 0)} 个设备（本次发现 {result.get('new_count', 0)} 条）"]
    if result.get("devices"):
        lines.append(format_devices(result["devices"]))
    if result.get("errors"):
        lines.append("提示/错误：")
        for e in result["errors"]:
            lines.append("  · " + str(e))
    return "\n".join(lines)


def summary(config: Optional[dict] = None) -> dict:
    devs = list_devices(config)
    return {
        "enabled": bool(_smarthome_cfg(config).get("enabled", True)),
        "count": len(devs),
        "controllable": len([d for d in devs if d.get("controllable")]),
        "sources": sorted({str(d.get("source") or "") for d in devs}),
        "ha_configured": bool(_smarthome_cfg(config).get("ha_url") or os.environ.get("AMIKA_HA_URL")),
        "registry": str(registry_path(config)),
    }