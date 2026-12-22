"""CAD 图纸模块（0.9.0）：吸收 NewbimAI-CADViewer 能力——本地 DWG/DXF 读图、图层/图块/文字统计、测量、对比与导出。

上游参考：https://github.com/NewbimAI/NewbimAI-CADViewer （AGPL-3.0-only）
随技能库收编：`coding_skills_pack/skills/cad/NewbimAI-CADViewer-Skill/`（SKILL.md、references、scripts、skill.json）。
三种工作模式（自动降级，图纸不出本机）：
  1. 原生 Python（零依赖）：DXF 只读解析（图层/图块/实体/文字/范围）、图层/图块/文字统计、近似实体比对、
     几何测量（距离/连续长度/面积/角度/半径）、导出 SVG/JSON/DXF 副本；
  2. 上游 Node Skill 桥接（可选）：配置 cad_viewer.repo_path 指向 CADViewer 仓库且本机有 Node 20+ 时，
     直接调用上游 `Skill/NewbimAI-CADViewer-Skill/scripts/cad.mjs`，复用其同源统计、图纸对比、导 PNG/PDF、
     自定义对象解析（需 cadcraft / udo-cli），获得完整 DWG 支持；
  3. 本机 CADViewer 服务（可选）：POST {base_url}/api/open、/api/compare 与 GET /api/health，便于联动 WebGL 界面。
原生 DWG 读取不随包提供转换器（cadcraft-cli 为上游外部二进制，未打包）；DWG 请配置上游仓库或用系统里已有的
CADViewer 服务/转换器完成。
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import xml.sax.saxutils as sax
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from .config import resolve_config_path

DEFAULT_CAD_VIEWER_CONFIG = {
    "enabled": True,
    "base_url": "http://127.0.0.1:3717",
    "repo_path": "",
    "output_dir": "data/cad_viewer",
    "timeout_s": 120,
    "max_entities": 200000,
}

# ACI 基础色（1~9）+ 灰阶（8/9/250~255）；其余按 HSV 近似
_ACI_BASIC = {1: "#FF0000", 2: "#FFFF00", 3: "#00FF00", 4: "#00FFFF", 5: "#0000FF",
              6: "#FF00FF", 7: "#1F1F1F", 8: "#808080", 9: "#C0C0C0", 250: "#333333",
              251: "#5B5B5B", 252: "#848484", 253: "#ADADAD", 254: "#D6D6D6", 255: "#FFFFFF"}
_VOID_PREFIXES = ("TCH_", "天正", "ACAD_PROXY_ENTITY")


class CADViewerError(Exception):
    pass


def cad_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_CAD_VIEWER_CONFIG)
    raw = (config or {}).get("cad_viewer") if isinstance(config, dict) else None
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def _require_enabled(config: Optional[dict]) -> dict:
    cfg = cad_cfg(config)
    if not cfg.get("enabled", True):
        raise CADViewerError("CAD 模块已禁用（cad_viewer.enabled=false）")
    return cfg


def output_dir(config: Optional[dict] = None, override: Optional[str | os.PathLike] = None) -> Path:
    cfg = cad_cfg(config or {})
    raw = override or cfg.get("output_dir") or "data/cad_viewer"
    if config:
        try:
            p = resolve_config_path(config, raw)
        except Exception:
            p = Path(str(raw)).expanduser().resolve()
    else:
        p = Path(str(raw)).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def skill_dir() -> Path:
    """随程序收编的 CADViewer Skill 文档/脚本目录。"""
    return Path(__file__).resolve().parent / "coding_skills_pack" / "skills" / "cad" / "NewbimAI-CADViewer-Skill"


def repo_path(config: Optional[dict]) -> Optional[Path]:
    raw = str(cad_cfg(config).get("repo_path") or "").strip()
    if not raw:
        return None
    try:
        p = resolve_config_path(config or {}, raw)
    except Exception:
        p = Path(raw).expanduser().resolve()
    return p if (p / "server" / "scanner.js").is_file() else None


def node_exe() -> str:
    return shutil.which("node") or ""


def node_skill_entry(config: Optional[dict]) -> Optional[Path]:
    repo = repo_path(config)
    if not repo:
        return None
    p = repo / "Skill" / "NewbimAI-CADViewer-Skill" / "scripts" / "cad.mjs"
    return p if p.is_file() else None


def _node_available(config: Optional[dict]) -> bool:
    return bool(node_exe() and node_skill_entry(config))


def _node_version() -> str:
    exe = node_exe()
    if not exe:
        return ""
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def run_node_skill(args: list[str], config: Optional[dict], *, timeout: Optional[float] = None) -> Any:
    """调用上游 Node CADViewer Skill CLI（stdout 为单个 JSON）。"""
    cfg = cad_cfg(config or {})
    entry = node_skill_entry(config)
    if not node_exe() or entry is None:
        raise CADViewerError("调用上游 CADViewer Node Skill 需要配置 cad_viewer.repo_path（指向 CADViewer 仓库）并安装 Node.js 20+")
    env = os.environ.copy()
    env["CADVIEWER_ROOT"] = str(repo_path(config))
    try:
        proc = subprocess.run([node_exe(), str(entry), *[str(a) for a in args]], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env,
                              timeout=float(timeout or cfg.get("timeout_s") or 120))
    except subprocess.TimeoutExpired as exc:
        raise CADViewerError(f"CADViewer Node Skill 超时（{exc.timeout}s）") from exc
    except Exception as exc:
        raise CADViewerError(f"无法启动 CADViewer Node Skill：{type(exc).__name__}: {exc}") from exc
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        detail = ""
        err = (proc.stderr or "").strip()
        try:
            detail = str(json.loads(err).get("error") or err)
        except Exception:
            detail = err
        raise CADViewerError(f"CADViewer Node Skill 失败（exit {proc.returncode}）：{detail[:500] or out[:300]}")
    if not out:
        return {"ok": True, "exit": proc.returncode}
    try:
        return json.loads(out)
    except Exception as exc:
        raise CADViewerError(f"CADViewer Node Skill 输出不是 JSON：{out[:200]!r}") from exc


# --------------------------------------------------------------------------- 本机 CADViewer 服务
def service_health(config: Optional[dict], *, timeout: float = 3.0) -> dict:
    cfg = cad_cfg(config or {})
    base = str(cfg.get("base_url") or "http://127.0.0.1:3717").rstrip("/")
    req = urllib.request.Request(base + "/api/health", headers={"User-Agent": "AmikaNG-cad/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(2_000_000).decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            data = {"raw": data}
        return {"ok": True, "url": base, **data}
    except Exception as exc:
        return {"ok": False, "url": base, "error": f"{type(exc).__name__}: {exc}"}


def service_request(method: str, path: str, payload: Optional[dict], config: Optional[dict], *,
                    timeout: Optional[float] = None) -> dict:
    cfg = cad_cfg(config or {})
    base = str(cfg.get("base_url") or "http://127.0.0.1:3717").rstrip("/")
    url = base + path
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method.upper(),
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": "AmikaNG-cad/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=float(timeout or cfg.get("timeout_s") or 120)) as resp:
            raw = resp.read(64_000_000)
            ctype = resp.headers.get("Content-Type", "")
        if "json" in ctype.lower() or raw[:1] in (b"{", b"["):
            return json.loads(raw.decode("utf-8", errors="replace"))
        return {"ok": True, "bytes": len(raw), "content_type": ctype}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise CADViewerError(f"CADViewer 服务返回 HTTP {exc.code}：{detail or exc.reason}") from exc
    except Exception as exc:
        raise CADViewerError(f"无法访问 CADViewer 服务（{base}）：{type(exc).__name__}: {exc}") from exc


def service_open(path: str | os.PathLike, config: Optional[dict] = None) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise CADViewerError(f"图纸文件不存在：{path}")
    res = service_request("POST", "/api/open", {"path": str(p)}, config)
    if isinstance(res, dict):
        res.setdefault("mode", "service")
        res.setdefault("url", str(cad_cfg(config or {}).get("base_url") or "http://127.0.0.1:3717").rstrip("/"))
    return res


def service_compare(base_id: str, target_id: str, config: Optional[dict] = None,
                    options: Optional[dict] = None) -> dict:
    return service_request("POST", "/api/compare", {"base": base_id, "target": target_id,
                                                    "options": options or {}}, config)


# --------------------------------------------------------------------------- C++/DXF 文本解码与解析
def _decode_dxf_bytes(raw: bytes) -> str:
    if raw[:4] == b"AC10" or raw[:22].startswith(b"AutoCAD Binary DXF"):
        raise CADViewerError("二进制 DXF/DWG 无法由 Amika 原生解析器读取：请配置 cad_viewer.repo_path（调用上游 CADViewer Node Skill）"
                             "或启动本机 CADViewer 服务")
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _iter_pairs(text: str):
    lines = text.splitlines()
    n = len(lines)
    i = 0
    while i + 1 < n:
        code_s = lines[i].strip()
        if not code_s:
            i += 1
            continue
        try:
            code = int(code_s)
        except ValueError:
            i += 1
            continue
        yield code, lines[i + 1].strip()
        i += 2


def _first(fields: list[tuple[int, str]], code: int, default: str = "") -> str:
    for c, v in fields:
        if c == code:
            return v
    return default


def _all(fields: list[tuple[int, str]], code: int) -> list[str]:
    return [v for c, v in fields if c == code]


def _fnum(val: str, default: float = 0.0) -> float:
    try:
        return float(str(val).strip())
    except Exception:
        return default


def _inumeric(val: str, default: int = 0) -> int:
    try:
        return int(float(str(val).strip()))
    except Exception:
        return default


def aci_to_hex(aci: int) -> str:
    a = abs(int(aci or 7))
    if a in _ACI_BASIC:
        return _ACI_BASIC[a]
    if a <= 0 or a > 255:
        return "#1F1F1F"
    if a >= 250:
        g = int(70 + (a - 250) * 37)
        g = max(0, min(255, g))
        return f"#{g:02X}{g:02X}{g:02X}"
    # 近似 AutoCAD 索引色：色相环 + 亮度分层
    idx = (a - 10) % 240
    hue = (idx * 15) % 360
    band = idx % 4
    val = (0.55, 0.78, 1.0, 0.72)[band]
    s = 0.85
    c = val * s
    x = c * (1 - abs(((hue / 60.0) % 2) - 1))
    m = val - c
    seg = int(hue // 60)
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][seg % 6]
    return f"#{int((r + m) * 255):02X}{int((g + m) * 255):02X}{int((b + m) * 255):02X}"


def _clean_mtext(text: str) -> str:
    s = str(text or "")
    s = re.sub(r"\\P", "\n", s)
    s = re.sub(r"\\[AaCcFfHhQqTtWwp][^;]*;", "", s)
    s = re.sub(r"\\[LlOoKkNn~]", "", s)
    s = s.replace("{", "").replace("}", "")
    return s.strip()


def _records(pairs: list[tuple[int, str]]):
    cur_type: Optional[str] = None
    cur: list[tuple[int, str]] = []
    for code, val in pairs:
        if code == 0:
            if cur_type is not None:
                yield cur_type, cur
            cur_type = val
            cur = []
        elif cur_type is not None:
            cur.append((code, val))
    if cur_type is not None:
        yield cur_type, cur


def _parse_polyline(typ: str, fields: list[tuple[int, str]], verts: list[tuple[float, float]], closed: bool) -> dict:
    layer = _first(fields, 8, "0")
    color = _inumeric(_first(fields, 62, "256"), 256)
    return {"type": typ, "layer": layer, "handle": _first(fields, 5, ""), "color": color,
            "points": verts, "closed": closed}


def _parse_entity(typ: str, fields: list[tuple[int, str]], *, verts: Optional[list[tuple[float, float]]] = None) -> dict:
    t = typ.upper()
    layer = _first(fields, 8, "0")
    common: dict[str, Any] = {"type": t, "layer": layer, "handle": _first(fields, 5, ""),
                              "color": _inumeric(_first(fields, 62, "256"), 256)}
    if "33" in [str(c) for c, _ in fields]:
        common["color"] = _inumeric(_first(fields, 62, "256"), 256)
    if t == "LINE":
        common.update({"points": [[_fnum(_first(fields, 10)), _fnum(_first(fields, 20))],
                                  [_fnum(_first(fields, 11)), _fnum(_first(fields, 21))]]})
    elif t == "LWPOLYLINE":
        xs = [_fnum(v) for v in _all(fields, 10)]
        ys = [_fnum(v) for v in _all(fields, 20)]
        pts = [[x, ys[i] if i < len(ys) else 0.0] for i, x in enumerate(xs)]
        flags = _inumeric(_first(fields, 70, "0"), 0)
        common.update({"points": pts, "closed": bool(flags & 1)})
    elif t == "POLYLINE":
        common.update({"points": [[x, y] for x, y in (verts or [])],
                       "closed": bool(_inumeric(_first(fields, 70, "0"), 0) & 1)})
    elif t in ("CIRCLE", "ARC"):
        common.update({"center": [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))],
                       "radius": _fnum(_first(fields, 40))})
        if t == "ARC":
            common.update({"start_angle": _fnum(_first(fields, 50)), "end_angle": _fnum(_first(fields, 51))})
    elif t == "ELLIPSE":
        common.update({"center": [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))],
                       "major": [_fnum(_first(fields, 11)), _fnum(_first(fields, 21))],
                       "ratio": _fnum(_first(fields, 40), 1.0)})
    elif t == "POINT":
        common["point"] = [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))]
    elif t in ("TEXT", "ATTDEF", "ATTRIB"):
        common.update({"text": _first(fields, 1), "insert": [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))],
                       "height": _fnum(_first(fields, 40), 2.5), "rotation": _fnum(_first(fields, 50))})
    elif t == "MTEXT":
        text = "".join(_all(fields, 3)) + _first(fields, 1)
        common.update({"text": _clean_mtext(text), "insert": [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))],
                       "height": _fnum(_first(fields, 40), 2.5), "rotation": _fnum(_first(fields, 50))})
    elif t == "INSERT":
        common.update({"block": _first(fields, 2), "insert": [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))],
                       "scale": [_fnum(_first(fields, 41), 1.0), _fnum(_first(fields, 42), 1.0)],
                       "rotation": _fnum(_first(fields, 50))})
    elif t == "DIMENSION":
        common.update({"block": _first(fields, 2), "insert": [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))]})
    elif t in ("SOLID", "TRACE", "3DFACE"):
        xs = [_fnum(_first(fields, 10)), _fnum(_first(fields, 11)), _fnum(_first(fields, 12)), _fnum(_first(fields, 13))]
        ys = [_fnum(_first(fields, 20)), _fnum(_first(fields, 21)), _fnum(_first(fields, 22)), _fnum(_first(fields, 23))]
        common.update({"points": [[x, y] for x, y in zip(xs, ys)]})
    elif t in ("SPLINE", "LEADER"):
        pts = []
        xs = [_fnum(v) for v in _all(fields, 10)]
        ys = [_fnum(v) for v in _all(fields, 20)]
        for i, x in enumerate(xs):
            if i < len(ys):
                pts.append([x, ys[i]])
        common["points"] = pts
    return common


def _entity_bbox(ent: dict) -> Optional[tuple[float, float, float, float]]:
    pts: list[tuple[float, float]] = []
    t = ent.get("type")
    if t in ("LINE",):
        pts = [tuple(p) for p in ent.get("points") or []]
    elif t in ("LWPOLYLINE", "POLYLINE", "SOLID", "TRACE", "3DFACE", "SPLINE", "LEADER"):
        pts = [tuple(p) for p in ent.get("points") or []]
    elif t in ("CIRCLE", "ARC"):
        cx, cy = ent.get("center") or (0, 0)
        r = float(ent.get("radius") or 0)
        pts = [(cx - r, cy - r), (cx + r, cy + r)]
    elif t == "ELLIPSE":
        cx, cy = ent.get("center") or (0, 0)
        mx, my = ent.get("major") or (0, 0)
        r = math.hypot(mx, my)
        pts = [(cx - r, cy - r), (cx + r, cy + r)]
    elif t in ("TEXT", "MTEXT", "ATTDEF", "ATTRIB", "INSERT", "DIMENSION"):
        p = ent.get("insert") or [0, 0]
        pts = [(float(p[0]), float(p[1]))]
    elif t == "POINT":
        p = ent.get("point") or [0, 0]
        pts = [(float(p[0]), float(p[1]))]
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def parse_dxf_text(text: str, path: str = "") -> dict:
    """解析 ASCII DXF 文本：返回 {version, insunits, layers, blocks, entities, texts, extents, warnings}。"""
    pairs = list(_iter_pairs(text))
    sections: dict[str, list[tuple[int, str]]] = {}
    i = 0
    n = len(pairs)
    while i < n:
        code, val = pairs[i]
        if code == 0 and val.upper() == "SECTION" and i + 1 < n and pairs[i + 1][0] == 2:
            sec = pairs[i + 1][1].upper()
            i += 2
            start = i
            while i < n and not (pairs[i][0] == 0 and pairs[i][1].upper() == "ENDSEC"):
                i += 1
            sections[sec] = pairs[start:i]
            i += 1
        else:
            i += 1
    header_pairs = sections.get("HEADER", [])
    version = ""
    insunits = 0
    for idx, (c, v) in enumerate(header_pairs):
        if c == 9 and v == "$ACADVER" and idx + 1 < len(header_pairs):
            version = header_pairs[idx + 1][1]
        elif c == 9 and v == "$INSUNITS" and idx + 1 < len(header_pairs):
            insunits = _inumeric(header_pairs[idx + 1][1], 0)
    layers_table: dict[str, dict] = {}
    tables_pairs = sections.get("TABLES", [])
    for typ, fields in _records(tables_pairs):
        if typ.upper() == "LAYER":
            name = _first(fields, 2)
            if not name:
                continue
            raw_color = _inumeric(_first(fields, 62, "7"), 7)
            flags = _inumeric(_first(fields, 70, "0"), 0)
            layers_table[name] = {
                "name": name, "color": abs(raw_color) if raw_color else 7,
                "colorHex": aci_to_hex(raw_color if raw_color else 7), "off": raw_color < 0,
                "frozen": bool(flags & 1), "locked": bool(flags & 4),
                "linetype": _first(fields, 6, "CONTINUOUS"), "entityCount": 0,
            }
    blocks: dict[str, dict] = {}
    blocks_pairs = sections.get("BLOCKS", [])
    recs = list(_records(blocks_pairs))
    bi = 0
    while bi < len(recs):
        typ, fields = recs[bi]
        if typ.upper() == "BLOCK":
            bname = _first(fields, 2)
            b_layer = _first(fields, 8, "0")
            base = [_fnum(_first(fields, 10)), _fnum(_first(fields, 20))]
            counts: Counter = Counter()
            nested = 0
            total = 0
            bi += 1
            while bi < len(recs) and recs[bi][0].upper() != "ENDBLK":
                t2, f2 = recs[bi]
                t2u = t2.upper()
                if t2u == "POLYLINE":
                    bi += 1
                    while bi < len(recs) and recs[bi][0].upper() == "VERTEX":
                        bi += 1
                    if bi < len(recs) and recs[bi][0].upper() == "SEQEND":
                        bi += 1
                    counts["POLYLINE"] += 1
                    total += 1
                    continue
                if t2u in ("SEQEND", "VERTEX", "ATTDEF", "ATTRIB"):
                    pass
                elif t2u == "INSERT":
                    nested += 1
                    counts[t2u] += 1
                    total += 1
                elif t2u:
                    counts[t2u] += 1
                    total += 1
                bi += 1
            if bi < len(recs) and recs[bi][0].upper() == "ENDBLK":
                bi += 1
            if bname:
                kind = ""
                if bname.startswith("*"):
                    ch = bname[1:2].upper() if len(bname) > 1 else ""
                    kind = {"U": "dynamic", "T": "table", "D": "dimension", "X": "hatch"}.get(ch, "anonymous")
                elif bname.upper().startswith("A$"):
                    kind = "unknown"
                blocks[bname] = {"name": bname, "layer": b_layer, "base": base, "entityCount": total,
                                 "entityTypes": dict(counts), "nestedRefCount": nested,
                                 "anonymous": bname.startswith("*"), "anonymousKind": kind,
                                 "originBlock": "", "refCount": 0, "lineLike": total == 0 or all(
                                     k in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE") for k in counts)}
        else:
            bi += 1
    entities: list[dict] = []
    max_entities = 200000
    ent_recs = list(_records(sections.get("ENTITIES", [])))
    ei = 0
    truncated = False
    while ei < len(ent_recs):
        typ, fields = ent_recs[ei]
        tu = typ.upper()
        if tu in ("VERTEX", "SEQEND", "ATTRIB"):
            ei += 1
            continue
        if tu == "POLYLINE":
            verts: list[tuple[float, float]] = []
            ei += 1
            while ei < len(ent_recs) and ent_recs[ei][0].upper() == "VERTEX":
                vf = ent_recs[ei][1]
                x, y = _fnum(_first(vf, 10)), _fnum(_first(vf, 20))
                verts.append((x, y))
                ei += 1
            if ei < len(ent_recs) and ent_recs[ei][0].upper() == "SEQEND":
                ei += 1
            ent = _parse_polyline("POLYLINE", fields, verts, bool(_inumeric(_first(fields, 70, "0"), 0) & 1))
        else:
            ent = _parse_entity(tu, fields)
            ei += 1
        if len(entities) >= max_entities:
            truncated = True
            break
        entities.append(ent)
    warnings: list[str] = []
    if truncated:
        warnings.append(f"实体数超过上限 {max_entities}，统计仅包含前 {max_entities} 个实体")
    texts: list[dict] = []
    by_type: Counter = Counter()
    block_refs: Counter = Counter()
    nested_refs: Counter = Counter()
    for ent in entities:
        t = ent.get("type") or ""
        by_type[t] += 1
        layer = ent.get("layer") or "0"
        if layer not in layers_table:
            layers_table[layer] = {"name": layer, "color": 7, "colorHex": "#1F1F1F", "off": False,
                                   "frozen": False, "locked": False, "linetype": "CONTINUOUS", "entityCount": 0}
        layers_table[layer]["entityCount"] += 1
        if t in ("TEXT", "MTEXT", "ATTDEF", "ATTRIB"):
            p = ent.get("insert") or [0, 0]
            texts.append({"text": ent.get("text") or "", "type": t, "layer": layer, "x": p[0], "y": p[1],
                          "height": ent.get("height") or 0, "rotation": ent.get("rotation") or 0})
        elif t == "INSERT":
            b = ent.get("block") or ""
            if b:
                block_refs[b] += 1
                if b in blocks:
                    blocks[b]["refCount"] += 1
    for b in blocks.values():
        # 块定义内部的嵌套 INSERT 指向其他块 → 累计 nestedRefCount（按引用目标）
        for k in b.get("entityTypes") or {}:
            pass
    extents: Optional[dict] = None
    for ent in entities:
        bb = _entity_bbox(ent)
        if not bb:
            continue
        if extents is None:
            extents = {"minX": bb[0], "minY": bb[1], "maxX": bb[2], "maxY": bb[3]}
        else:
            extents["minX"] = min(extents["minX"], bb[0])
            extents["minY"] = min(extents["minY"], bb[1])
            extents["maxX"] = max(extents["maxX"], bb[2])
            extents["maxY"] = max(extents["maxY"], bb[3])
    if extents:
        extents["width"] = extents["maxX"] - extents["minX"]
        extents["height"] = extents["maxY"] - extents["minY"]
    udo_evidence = sorted({x for x in list(layers_table) + list(blocks) + [str(e.get("type")) for e in entities]
                           if any(str(x).upper().startswith(p.upper()) for p in _VOID_PREFIXES)})[:8]
    return {
        "path": path, "format": "DXF", "version": version, "insunits": insunits,
        "layers": list(layers_table.values()), "blocks": list(blocks.values()), "entities": entities,
        "texts": texts, "extents": extents, "truncated": truncated, "warnings": warnings,
        "counts": {"total": len(entities), "byType": dict(by_type.most_common()), "inserts": by_type.get("INSERT", 0)},
        "udo": {"level": "objects" if udo_evidence else "none", "evidence": udo_evidence},
    }


def read_dxf(path: str | os.PathLike) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise CADViewerError(f"图纸文件不存在：{path}")
    try:
        raw = p.read_bytes()
    except Exception as exc:
        raise CADViewerError(f"读取图纸失败：{exc}") from exc
    text = _decode_dxf_bytes(raw)
    if not text.lstrip().upper().startswith("0\nSECTION") and "SECTION" not in text[:600].upper():
        raise CADViewerError("不是有效的 ASCII DXF 文件（可能为 DWG/二进制 DXF 或已损坏）")
    try:
        data = parse_dxf_text(text, str(p))
    except CADViewerError:
        raise
    except Exception as exc:
        raise CADViewerError(f"解析 DXF 失败：{type(exc).__name__}: {exc}") from exc
    data["sizeBytes"] = len(raw)
    data["name"] = p.name
    return data


# --------------------------------------------------------------------------- 统计视图
def _dxf_path(path: str | os.PathLike) -> Path:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise CADViewerError(f"图纸文件不存在：{path}")
    return p


def _require_dxf_native(path: str | os.PathLike) -> Path:
    p = _dxf_path(path)
    if p.suffix.lower() != ".dxf":
        raise CADViewerError("原生 Python 解析器仅支持 ASCII DXF；DWG 请配置 cad_viewer.repo_path（Node Skill）或启动 CADViewer 服务")
    return p


def summary(path: str | os.PathLike, config: Optional[dict] = None) -> dict:
    cfg = _require_enabled(config)
    p = _dxf_path(path)
    if p.suffix.lower() == ".dwg":
        if _node_available(config):
            return {"ok": True, "engine": "node-cadviewer", "data": run_node_skill(["summary", str(p)], config)}
        health = service_health(config)
        if health.get("ok"):
            res = service_open(p, config)
            return {"ok": True, "engine": "cadviewer-service", "service": res}
        raise CADViewerError("DWG 读取需要配置 cad_viewer.repo_path（含 Node.js 20+ 与 cadcraft）或启动本机 CADViewer 服务；"
                             "也可先把 DWG 转成 ASCII DXF")
    d = read_dxf(p)
    blocks_sorted = sorted(d["blocks"], key=lambda b: (-b.get("refCount", 0), b["name"]))
    texts = d["texts"]
    tl = Counter(t["layer"] for t in texts)
    return {
        "ok": True, "engine": "amika-native-dxf", "path": d["path"], "name": d["name"], "format": "DXF",
        "version": d.get("version") or "", "insunits": d.get("insunits") or 0,
        "sizeBytes": d.get("sizeBytes", 0),
        "entities": d["counts"],
        "layers": {"total": len(d["layers"]), "withEntities": sum(1 for x in d["layers"] if x["entityCount"] > 0),
                   "top": [{"name": x["name"], "entityCount": x["entityCount"], "colorHex": x["colorHex"],
                            "frozen": x["frozen"], "off": x["off"]} for x in sorted(d["layers"], key=lambda x: -x["entityCount"])[:12]]},
        "blocks": {"total": len(d["blocks"]), "top": [{"name": b["name"], "refCount": b["refCount"],
                                                       "entityCount": b["entityCount"], "anonymous": b["anonymous"],
                                                       "anonymousKind": b["anonymousKind"]} for b in blocks_sorted[:12]]},
        "text": {"total": len(texts), "byLayer": dict(tl.most_common()),
                 "samples": [t["text"] for t in texts if t["text"].strip()][:8]},
        "extents": d["extents"],
        "udo": d["udo"],
        "warnings": d["warnings"] + ["Amika 原生 DXF 统计为只读解析，口径与 CADViewer 界面可能略有差异；需要同源头数请配置 cad_viewer.repo_path 使用上游 Node Skill"],
    }


def layers(path: str | os.PathLike, *, include_all: bool = False, config: Optional[dict] = None) -> dict:
    cfg = _require_enabled(config)
    p = _dxf_path(path)
    if p.suffix.lower() == ".dwg":
        if _node_available(config):
            data = run_node_skill(["layers", str(p)] + (["--all"] if include_all else []), config)
            return {"ok": True, "engine": "node-cadviewer", "layers": data if isinstance(data, list) else data.get("layers", data)}
        raise CADViewerError("DWG 图层统计需要配置 cad_viewer.repo_path（Node Skill）")
    d = read_dxf(_require_dxf_native(p))
    rows = sorted(d["layers"], key=lambda x: (-x["entityCount"], x["name"]))
    if not include_all:
        rows = [r for r in rows if r["entityCount"] > 0]
    return {"ok": True, "engine": "amika-native-dxf", "common": "未包含实体的图层已隐藏（--all 显示全部）",
            "count": len(rows), "layers": rows, "totalLayers": len(d["layers"])}


def blocks(path: str | os.PathLike, *, min_ref: int = 0, limit: int = 200, config: Optional[dict] = None) -> dict:
    cfg = _require_enabled(config)
    p = _dxf_path(path)
    if p.suffix.lower() == ".dwg":
        if _node_available(config):
            data = run_node_skill(["blocks", str(p), "--min-ref", str(min_ref), "--limit", str(limit)], config)
            return {"ok": True, "engine": "node-cadviewer", "blocks": data if isinstance(data, list) else data.get("blocks", data)}
        raise CADViewerError("DWG 图块统计需要配置 cad_viewer.repo_path（Node Skill）")
    d = read_dxf(_require_dxf_native(p))
    rows = [b for b in d["blocks"] if b["refCount"] >= int(min_ref or 0)]
    rows.sort(key=lambda b: (-b["refCount"], -b["entityCount"], b["name"]))
    return {"ok": True, "engine": "amika-native-dxf", "total": len(rows), "blocks": rows[:max(1, int(limit or 200))],
            "note": "匿名块（*U/*T/*D/*X/A$…）保留原始名称并标注 anonymousKind；上游 Node Skill 可聚合并溯源到原块"}


def text_info(path: str | os.PathLike, *, find: str = "", layer: str = "", limit: int = 100,
              config: Optional[dict] = None) -> dict:
    cfg = _require_enabled(config)
    p = _dxf_path(path)
    if p.suffix.lower() == ".dwg":
        if _node_available(config):
            args = ["text", str(p)]
            if find:
                args += ["--find", find]
            if layer:
                args += ["--layer", layer]
            args += ["--limit", str(limit)]
            data = run_node_skill(args, config)
            return {"ok": True, "engine": "node-cadviewer", **data} if isinstance(data, dict) else {"ok": True, "data": data}
        raise CADViewerError("DWG 文字统计需要配置 cad_viewer.repo_path（Node Skill）")
    d = read_dxf(_require_dxf_native(p))
    rows = d["texts"]
    by_layer: Counter = Counter(t["layer"] for t in rows)
    matched = rows
    if layer:
        matched = [t for t in matched if t["layer"] == layer]
    if find:
        needle = find.lower()
        matched = [t for t in matched if needle in (t["text"] or "").lower()]
    samples = [{"text": t["text"], "layer": t["layer"], "x": t["x"], "y": t["y"], "height": t["height"], "type": t["type"]}
               for t in matched[:max(1, int(limit or 100))]]
    return {"ok": True, "engine": "amika-native-dxf", "total": len(rows), "matched": len(matched),
            "unique": len({t["text"] for t in rows if t["text"]}), "byLayer": dict(by_layer.most_common()),
            "samples": samples}


def get_stats(path: str | os.PathLike, config: Optional[dict] = None) -> dict:
    cfg = _require_enabled(config)
    p = _dxf_path(path)
    if p.suffix.lower() == ".dwg":
        if _node_available(config):
            return {"ok": True, "engine": "node-cadviewer", "data": run_node_skill(["stats", str(p)], config)}
        raise CADViewerError("DWG 原始统计需要配置 cad_viewer.repo_path（Node Skill）")
    d = read_dxf(_require_dxf_native(p))
    return {"ok": True, "engine": "amika-native-dxf", "name": d["name"], "format": "DXF", "version": d.get("version") or "",
            "insunits": d.get("insunits") or 0, "sizeBytes": d.get("sizeBytes", 0),
            "layers": d["layers"], "blocks": d["blocks"], "entities": d["counts"], "extents": d["extents"],
            "text": {"total": len(d["texts"]), "unique": len({t["text"] for t in d["texts"]})},
            "udo": d["udo"], "warnings": d["warnings"], "truncated": d.get("truncated", False)}


def readout(path: str | os.PathLike, *, limit: int = 500, config: Optional[dict] = None) -> dict:
    cfg = _require_enabled(config)
    p = _dxf_path(path)
    if p.suffix.lower() == ".dwg":
        if _node_available(config):
            return {"ok": True, "engine": "node-cadviewer", "data": run_node_skill(["readout", str(p), "--limit", str(limit)], config)}
        raise CADViewerError("DWG 全量读出需要配置 cad_viewer.repo_path（Node Skill）")
    d = read_dxf(_require_dxf_native(p))
    lim = max(1, int(limit or 500))
    return {"ok": True, "engine": "amika-native-dxf", "path": d["path"], "name": d["name"], "format": "DXF",
            "version": d.get("version") or "", "insunits": d.get("insunits") or 0, "sizeBytes": d.get("sizeBytes", 0),
            "summary": {"entities": d["counts"]["total"], "layers": len(d["layers"]), "blocks": len(d["blocks"]),
                        "text": len(d["texts"]), "extents": d["extents"]},
            "layers": sorted(d["layers"], key=lambda x: (-x["entityCount"], x["name"])),
            "blocks": sorted(d["blocks"], key=lambda b: (-b["refCount"], b["name"])),
            "text": {"total": len(d["texts"]), "unique": len({t["text"] for t in d["texts"]}),
                     "samples": [t for t in d["texts"][:lim]]},
            "entities": {"total": len(d["entities"]), "shown": min(lim, len(d["entities"])),
                         "byType": d["counts"]["byType"], "items": d["entities"][:lim]},
            "udo": d["udo"], "warnings": d["warnings"], "truncated": len(d["entities"]) > lim or d.get("truncated", False)}


# --------------------------------------------------------------------------- 测量
def parse_points(points: Any) -> list[tuple[float, float]]:
    if isinstance(points, (list, tuple)):
        out = []
        for p in points:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                out.append((float(p[0]), float(p[1])))
            elif isinstance(p, str):
                out.extend(parse_points(p))
            else:
                raise CADViewerError("点坐标应为 [x, y] 或 \"x,y;x,y\"")
        return out
    s = str(points or "").strip()
    out = []
    for part in re.split(r"[;\n]+", s):
        part = part.strip()
        if not part:
            continue
        xy = re.split(r"[,，\s]+", part)
        if len(xy) < 2:
            raise CADViewerError(f"无法解析坐标：{part!r}（示例 \"0,0;3000,4000\"）")
        try:
            out.append((float(xy[0]), float(xy[1])))
        except ValueError as exc:
            raise CADViewerError(f"坐标不是数字：{part!r}") from exc
    return out


def measure(kind: str, points: Any) -> dict:
    """图纸单位测量：distance / length / area / angle / radius。"""
    k = str(kind or "").strip().lower()
    pts = parse_points(points)
    if k == "distance":
        if len(pts) < 2:
            raise CADViewerError("distance 需要两个点")
        (x1, y1), (x2, y2) = pts[0], pts[1]
        dx, dy = x2 - x1, y2 - y1
        dist = math.hypot(dx, dy)
        az = (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0
        return {"ok": True, "kind": "distance", "points": [list(pts[0]), list(pts[1])], "distance": round(dist, 6),
                "dx": round(dx, 6), "dy": round(dy, 6), "azimuth_deg": round(az, 4)}
    if k == "length":
        if len(pts) < 2:
            raise CADViewerError("length 至少需要两个点")
        segs = []
        total = 0.0
        for a, b in zip(pts, pts[1:]):
            d = math.hypot(b[0] - a[0], b[1] - a[1])
            segs.append({"from": list(a), "to": list(b), "length": round(d, 6)})
            total += d
        return {"ok": True, "kind": "length", "segments": len(segs), "total_length": round(total, 6), "parts": segs}
    if k == "area":
        if len(pts) < 3:
            raise CADViewerError("area 至少需要三个点")
        poly = list(pts)
        closed = poly[0] == poly[-1]
        if closed:
            poly = poly[:-1]
        n = len(poly)
        s = 0.0
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            s += x1 * y2 - x2 * y1
        area = abs(s) / 2.0
        per = 0.0
        for i in range(n):
            a, b = poly[i], poly[(i + 1) % n]
            per += math.hypot(b[0] - a[0], b[1] - a[1])
        cx = sum(p[0] for p in poly) / n
        cy = sum(p[1] for p in poly) / n
        return {"ok": True, "kind": "area", "area": round(area, 6), "perimeter": round(per, 6),
                "vertices": n, "closed": closed, "centroid": [round(cx, 6), round(cy, 6)]}
    if k == "angle":
        if len(pts) < 3:
            raise CADViewerError("angle 需要三个点：a → 顶点 → c")
        a, v, c = pts[0], pts[1], pts[2]
        v1 = (a[0] - v[0], a[1] - v[1])
        v2 = (c[0] - v[0], c[1] - v[1])
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 == 0 or n2 == 0:
            raise CADViewerError("角度的两条边长度不能为 0")
        cosv = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
        ang = math.degrees(math.acos(cosv))
        return {"ok": True, "kind": "angle", "a": list(a), "vertex": list(v), "c": list(c),
                "angle_deg": round(ang, 4), "radians": round(math.radians(ang), 6)}
    if k == "radius":
        if len(pts) < 3:
            raise CADViewerError("radius 需要圆周上的三个点")
        (x1, y1), (x2, y2), (x3, y3) = pts[0], pts[1], pts[2]
        a = math.hypot(x2 - x3, y2 - y3)
        b = math.hypot(x1 - x3, y1 - y3)
        c = math.hypot(x1 - x2, y1 - y2)
        k_area = abs((x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1)) / 2.0
        if k_area < 1e-12:
            raise CADViewerError("三点共线，无法确定圆")
        r = (a * b * c) / (4.0 * k_area)
        d = 2.0 * ((x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2)))
        ux = ((x1 * x1 + y1 * y1) * (y2 - y3) + (x2 * x2 + y2 * y2) * (y3 - y1) + (x3 * x3 + y3 * y3) * (y1 - y2)) / d
        uy = ((x1 * x1 + y1 * y1) * (x3 - x2) + (x2 * x2 + y2 * y2) * (x1 - x3) + (x3 * x3 + y3 * y3) * (x2 - x1)) / d
        return {"ok": True, "kind": "radius", "radius": round(r, 6), "diameter": round(2 * r, 6),
                "center": [round(ux, 6), round(uy, 6)]}
    raise CADViewerError(f"不支持的测量类型：{kind}（distance/length/area/angle/radius）")


# --------------------------------------------------------------------------- 图纸对比（原生近似；上游 Node/服务优先）
def _q(v: float, tol: float) -> int:
    return int(round(float(v) / max(tol, 1e-9)))


def _entity_sig(ent: dict, tol: float) -> Optional[tuple]:
    t = ent.get("type") or ""
    layer = ent.get("layer") or "0"
    color = int(ent.get("color") or 256)
    if t == "LINE":
        pts = ent.get("points") or []
        if len(pts) >= 2:
            a = (_q(pts[0][0], tol), _q(pts[0][1], tol))
            b = (_q(pts[1][0], tol), _q(pts[1][1], tol))
            return (t, layer, color, min(a, b), max(a, b))
    elif t in ("LWPOLYLINE", "POLYLINE", "SOLID", "TRACE", "3DFACE"):
        pts = [(_q(p[0], tol), _q(p[1], tol)) for p in (ent.get("points") or [])]
        if not pts:
            return None
        if not ent.get("closed") and len(pts) >= 2 and pts[0] > pts[-1]:
            pts = list(reversed(pts))
        return (t, layer, color, tuple(pts), bool(ent.get("closed")))
    elif t in ("CIRCLE", "ARC"):
        c = ent.get("center") or [0, 0]
        base = (t, layer, color, (_q(c[0], tol), _q(c[1], tol)), _q(ent.get("radius") or 0, tol))
        if t == "ARC":
            return base + (_q(ent.get("start_angle") or 0, 0.01), _q(ent.get("end_angle") or 0, 0.01))
        return base
    elif t in ("TEXT", "MTEXT"):
        p = ent.get("insert") or [0, 0]
        return (t, layer, (ent.get("text") or "").strip(), (_q(p[0], tol), _q(p[1], tol)), _q(ent.get("height") or 0, tol))
    elif t == "INSERT":
        p = ent.get("insert") or [0, 0]
        return (t, layer, ent.get("block") or "", (_q(p[0], tol), _q(p[1], tol)))
    return None


def _sig_brief(ent: dict) -> dict:
    out = {"type": ent.get("type"), "layer": ent.get("layer"), "handle": ent.get("handle") or ""}
    for k in ("points", "center", "radius", "text", "insert", "block", "start_angle", "end_angle", "closed"):
        if k in ent:
            out[k] = ent[k]
    bb = _entity_bbox(ent)
    if bb:
        out["bbox"] = [round(bb[0], 4), round(bb[1], 4), round(bb[2], 4), round(bb[3], 4)]
    return out


def compare_dxf_native(base_path: str | os.PathLike, target_path: str | os.PathLike, *,
                       tolerance: float = 0.001, max_changes: int = 5000) -> dict:
    b = read_dxf(_require_dxf_native(base_path))
    t = read_dxf(_require_dxf_native(target_path))
    tol = max(0.0, float(tolerance if tolerance is not None else 0.001))
    buckets_b: dict[tuple, list[dict]] = {}
    buckets_t: dict[tuple, list[dict]] = {}
    not_compared = 0
    for src, dst in ((b, buckets_b), (t, buckets_t)):
        for ent in src["entities"]:
            sig = _entity_sig(ent, tol)
            if sig is None:
                not_compared += 1
            else:
                dst.setdefault(sig, []).append(ent)
    added: list[dict] = []
    removed: list[dict] = []
    unchanged = 0
    for sig, items in buckets_t.items():
        other = buckets_b.get(sig) or []
        common = min(len(items), len(other))
        unchanged += common
        for e in items[common:]:
            added.append(e)
    for sig, items in buckets_b.items():
        other = buckets_t.get(sig) or []
        common = min(len(items), len(other))
        for e in items[common:]:
            removed.append(e)
    modified = 0
    changes: list[dict] = []
    # 同类型/同图层的剩余项按出现顺序配对为“修改”
    rem_pool = list(removed)
    leftover_added: list[dict] = []
    rem_by_type: dict[tuple, list[int]] = {}
    for idx, e in enumerate(rem_pool):
        rem_by_type.setdefault((e.get("type"), e.get("layer")), []).append(idx)
    used_rem: set[int] = set()
    for e in added:
        key = (e.get("type"), e.get("layer"))
        cand = rem_by_type.get(key) or []
        pick = next((i for i in cand if i not in used_rem), None)
        if pick is None:
            leftover_added.append(e)
        else:
            used_rem.add(pick)
            modified += 1
            changes.append({"kind": "modified", "type": e.get("type"), "layer": e.get("layer"),
                            "before": _sig_brief(rem_pool[pick]), "after": _sig_brief(e)})
    for i, e in enumerate(rem_pool):
        if i not in used_rem:
            changes.append({"kind": "removed", "type": e.get("type"), "layer": e.get("layer"), "entity": _sig_brief(e)})
    for e in leftover_added:
        changes.append({"kind": "added", "type": e.get("type"), "layer": e.get("layer"), "entity": _sig_brief(e)})
    truncated = len(changes) > max_changes
    changes = changes[:max(1, int(max_changes or 5000))]
    counts = Counter(c["kind"] for c in changes[:max_changes] if not truncated)
    if truncated:
        # 计数仍反映完整差异数
        counts = Counter({"added": len(leftover_added), "removed": sum(1 for i in range(len(rem_pool)) if i not in used_rem),
                          "modified": modified})
    warnings = []
    if not_compared:
        warnings.append(f"{not_compared} 个不支持的实体未参与比较（不会默认视为未变）")
    warnings.append("原生对比为近似引擎（按类型/图层/颜色/容差几何签名）；需要 CADViewer 同源口径请配置 cad_viewer.repo_path 或启动服务")
    bbox = None
    for e in added + [rem_pool[i] for i in range(len(rem_pool)) if i not in used_rem]:
        bb = _entity_bbox(e)
        if not bb:
            continue
        if bbox is None:
            bbox = [bb[0], bb[1], bb[2], bb[3]]
        else:
            bbox = [min(bbox[0], bb[0]), min(bbox[1], bb[1]), max(bbox[2], bb[2]), max(bbox[3], bb[3])]
    return {"ok": True, "engine": "amika-native-approx", "base": {"name": b["name"], "path": b["path"]},
            "target": {"name": t["name"], "path": t["path"]}, "options": {"tolerance": tol},
            "summary": {"added": counts.get("added", 0), "removed": counts.get("removed", 0),
                        "modified": counts.get("modified", 0), "unchanged": unchanged,
                        "notCompared": not_compared, "changeSets": 1 if changes else 0, "truncated": truncated},
            "changeSets": [{"name": "变更集 1", "bbox": bbox, "count": len(changes)}] if changes else [],
            "changes": changes, "warnings": warnings}


def compare(base_path: str | os.PathLike, target_path: str | os.PathLike, config: Optional[dict] = None, *,
            tolerance: float = 0.001, max_changes: int = 5000) -> dict:
    cfg = _require_enabled(config)
    bp, tp = _dxf_path(base_path), _dxf_path(target_path)
    if _node_available(config):
        args = ["compare", str(bp), str(tp), "--tolerance", str(tolerance), "--max-changes", str(max_changes)]
        return {"ok": True, "engine": "node-cadviewer", "data": run_node_skill(args, config)}
    health = service_health(config)
    if health.get("ok"):
        b = service_open(bp, config)
        t = service_open(tp, config)
        bid, tid = b.get("id"), t.get("id")
        if bid and tid:
            res = service_compare(bid, tid, config, {"tolerance": tolerance, "maxChanges": max_changes})
            return {"ok": True, "engine": "cadviewer-service", "data": res}
    if bp.suffix.lower() != ".dxf" or tp.suffix.lower() != ".dxf":
        raise CADViewerError("DWG 图纸对比需要配置 cad_viewer.repo_path（上游 Node Skill）或启动 CADViewer 服务")
    return compare_dxf_native(bp, tp, tolerance=tolerance, max_changes=max_changes)


# --------------------------------------------------------------------------- 导出
def render_svg(drawing: dict, *, width_px: int = 1280) -> str:
    ext = drawing.get("extents") or {}
    minx = float(ext.get("minX", 0) or 0)
    miny = float(ext.get("minY", 0) or 0)
    maxx = float(ext.get("maxX", minx + 100) or (minx + 100))
    maxy = float(ext.get("maxY", miny + 100) or (miny + 100))
    if maxx <= minx:
        maxx = minx + 100.0
    if maxy <= miny:
        maxy = miny + 100.0
    w = max(1e-6, maxx - minx)
    h = max(1e-6, maxy - miny)
    pad = max(w, h) * 0.03 + 1e-6
    vx, vy = minx - pad, miny - pad
    vw, vh = w + pad * 2, h + pad * 2
    out_w = max(160, min(4096, int(width_px)))
    out_h = max(80, int(round(out_w * vh / vw)))
    layer_color = {l["name"]: l.get("colorHex") or "#1F1F1F" for l in drawing.get("layers") or []}

    def sx(x: float) -> float:
        return x

    def sy(y: float) -> float:
        return vy + (maxy - y)  # 翻转 Y：SVG 向下，世界坐标最高点贴近 viewBox 顶部

    def color_for(ent: dict) -> str:
        c = int(ent.get("color") or 256)
        if c in (256, 0):
            return layer_color.get(ent.get("layer") or "0", "#1F1F1F")
        return aci_to_hex(c)

    els: list[str] = [f'<rect x="{vx:.4f}" y="{vy:.4f}" width="{vw:.4f}" height="{vh:.4f}" fill="#FFFFFF"/>']
    for ent in drawing.get("entities") or []:
        t = ent.get("type")
        col = color_for(ent)
        stroke = f'stroke="{col}" stroke-width="{max(vw, vh)/900:.4f}" fill="none" stroke-linecap="round" stroke-linejoin="round"'
        try:
            if t == "LINE" and len(ent.get("points") or []) >= 2:
                a, b = ent["points"][0], ent["points"][1]
                els.append(f'<line x1="{sx(a[0]):.4f}" y1="{sy(a[1]):.4f}" x2="{sx(b[0]):.4f}" y2="{sy(b[1]):.4f}" {stroke}/>')
            elif t in ("LWPOLYLINE", "POLYLINE", "SOLID", "TRACE", "3DFACE", "SPLINE", "LEADER") and ent.get("points"):
                pts = " ".join(f"{sx(p[0]):.4f},{sy(p[1]):.4f}" for p in ent["points"])
                if ent.get("closed") or t in ("SOLID", "TRACE", "3DFACE"):
                    els.append(f'<polygon points="{pts}" {stroke}/>')
                else:
                    els.append(f'<polyline points="{pts}" {stroke}/>')
            elif t == "CIRCLE":
                c = ent["center"]
                r = ent.get("radius") or 0
                els.append(f'<circle cx="{sx(c[0]):.4f}" cy="{sy(c[1]):.4f}" r="{r:.4f}" {stroke}/>')
            elif t == "ARC":
                c = ent["center"]
                r = max(0.0, ent.get("radius") or 0)
                a0 = math.radians(ent.get("start_angle") or 0)
                a1 = math.radians(ent.get("end_angle") or 0)
                if a1 <= a0:
                    a1 += 2 * math.pi
                steps = 24
                pts = []
                for k in range(steps + 1):
                    ang = a0 + (a1 - a0) * k / steps
                    pts.append((c[0] + r * math.cos(ang), c[1] + r * math.sin(ang)))
                pstr = " ".join(f"{sx(p[0]):.4f},{sy(p[1]):.4f}" for p in pts)
                els.append(f'<polyline points="{pstr}" {stroke}/>')
            elif t == "ELLIPSE":
                c = ent["center"]
                r = math.hypot(*ent.get("major") or [0, 0])
                els.append(f'<ellipse cx="{sx(c[0]):.4f}" cy="{sy(c[1]):.4f}" rx="{r:.4f}" ry="{r*abs(ent.get("ratio") or 1):.4f}" {stroke}/>')
            elif t in ("TEXT", "MTEXT", "ATTDEF", "ATTRIB") and (ent.get("text") or "").strip():
                p = ent.get("insert") or [0, 0]
                hh = max(1.0, float(ent.get("height") or 2.5))
                txt = sax.escape(str(ent.get("text"))[:300])
                rot = -float(ent.get("rotation") or 0)
                tr = f' transform="rotate({rot:.2f} {sx(p[0]):.4f} {sy(p[1]):.4f})"' if abs(rot) > 0.01 else ""
                els.append(f'<text x="{sx(p[0]):.4f}" y="{sy(p[1]):.4f}" font-size="{hh:.4f}" fill="{col}" '
                           f'font-family="Arial, \'Noto Sans SC\', sans-serif"{tr}>{txt}</text>')
            elif t == "INSERT":
                p = ent.get("insert") or [0, 0]
                r = max(vw, vh) / 300
                els.append(f'<circle cx="{sx(p[0]):.4f}" cy="{sy(p[1]):.4f}" r="{r:.4f}" fill="none" stroke="{col}" stroke-width="{r/3:.4f}"/>')
            elif t == "POINT" and ent.get("point"):
                p = ent["point"]
                r = max(vw, vh) / 400
                els.append(f'<circle cx="{sx(p[0]):.4f}" cy="{sy(p[1]):.4f}" r="{r:.4f}" fill="{col}"/>')
        except Exception:
            continue
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{out_w}" height="{out_h}" '
            f'viewBox="{vx:.4f} {vy:.4f} {vw:.4f} {vh:.4f}">\n'
            + "\n".join(els) + "\n</svg>\n")


def export_drawing(path: str | os.PathLike, fmt: str = "json", *, out: Optional[str | os.PathLike] = None,
                   config: Optional[dict] = None) -> dict:
    """导出：dxf（副本）/ json（readout）/ svg（原生渲染）；png/pdf/其它交上游 Node Skill。"""
    cfg = _require_enabled(config)
    f = str(fmt or "json").lower().lstrip(".")
    p = _dxf_path(path)
    out_dir = output_dir(config)
    if f in ("png", "pdf"):
        if _node_available(config):
            args = ["export", str(p), "--to", f]
            if out:
                args += ["--out", str(Path(out).expanduser().resolve())]
            data = run_node_skill(args, config)
            return {"ok": True, "engine": "node-cadviewer", "format": f, "data": data}
        if p.suffix.lower() == ".dwg":
            raise CADViewerError(f"DWG 导出 {f} 需要配置 cad_viewer.repo_path（Node Skill）或启动 CADViewer 服务")
        raise CADViewerError(f"原生模块不支持导出 {f}；请配置 cad_viewer.repo_path 使用上游 Node Skill，或改用 svg/json/dxf")
    if f not in ("dxf", "json", "svg"):
        raise CADViewerError(f"不支持的导出格式：{fmt}（dxf/json/svg，png/pdf 走 Node Skill）")
    suffix = "." + f
    if out:
        target = Path(out).expanduser().resolve()
        if target.is_dir():
            target = target / (p.stem + suffix)
        target.parent.mkdir(parents=True, exist_ok=True)
    else:
        target = out_dir / (p.stem + suffix)
    if f == "dxf":
        shutil.copy2(p, target)
        return {"ok": True, "engine": "amika-native", "format": "dxf", "out": str(target), "bytes": target.stat().st_size,
                "note": "DXF 原样复制；DWG 无法原生导出为 DXF"}
    if f == "json":
        data = readout(p, config=config)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "engine": "amika-native", "format": "json", "out": str(target),
                "bytes": target.stat().st_size, "summary": data.get("summary") or data.get("entities")}
    d = read_dxf(_require_dxf_native(p))
    svg = render_svg(d)
    target.write_text(svg, encoding="utf-8")
    return {"ok": True, "engine": "amika-native", "format": "svg", "out": str(target),
            "bytes": target.stat().st_size, "entities": d["counts"]["total"], "extents": d["extents"]}


# --------------------------------------------------------------------------- 打开图纸 / 状态
def open_drawing(path: str | os.PathLike, config: Optional[dict] = None) -> dict:
    """打开图纸：服务可用时 POST /api/open；上游 Node Skill 可用时调用其 open（自动起服务）；否则 DXF 返回原生命名预览。"""
    cfg = _require_enabled(config)
    p = _dxf_path(path)
    health = service_health(config)
    if health.get("ok"):
        res = service_open(p, config)
        res["urlMarkdown"] = f"[{p.name}]({res.get('url') or cfg.get('base_url')})"
        return {"ok": True, "engine": "cadviewer-service", **res}
    if _node_available(config):
        data = run_node_skill(["open", str(p)], config)
        return {"ok": True, "engine": "node-cadviewer", "data": data}
    if p.suffix.lower() == ".dwg":
        raise CADViewerError("打开 DWG 需要启动 CADViewer 服务（http://127.0.0.1:3717）或配置 cad_viewer.repo_path（上游 Node Skill）")
    out_dir = output_dir(config)
    svg_path = out_dir / (p.stem + "_preview.svg")
    d = read_dxf(p)
    svg_path.write_text(render_svg(d), encoding="utf-8")
    return {"ok": True, "engine": "amika-native-dxf", "mode": "static-preview",
            "note": "未检测到本机 CADViewer 服务；已用原生解析器生成静态 SVG 预览与统计，交互式看图请启动 CADViewer 服务",
            "preview": str(svg_path), "summary": summary(p, config)}


def status(config: Optional[dict] = None) -> dict:
    cfg = cad_cfg(config or {})
    sd = skill_dir()
    h = service_health(config)
    repo = repo_path(config)
    node_ver = _node_version()
    checks = {
        "bundled_skill": (sd / "SKILL.md").is_file(),
        "node_runtime": bool(node_ver),
        "upstream_repo": bool(repo),
        "service_reachable": bool(h.get("ok")),
    }
    degraded = [k for k, v in checks.items() if not v]
    cadcraft = ""
    udo = ""
    if repo:
        hits = list((repo / "bin" / "cadcraft").rglob("cadcraft-cli.exe")) if (repo / "bin" / "cadcraft").is_dir() else []
        cadcraft = str(hits[0]) if hits else ""
        udo_hits = list((repo / "bin" / "udo-cli").glob("udo-cli*")) if (repo / "bin" / "udo-cli").is_dir() else []
        udo = str(udo_hits[0]) if udo_hits else ""
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "skill_dir": str(sd), "skill_exists": (sd / "SKILL.md").is_file(),
        "skill_files": sorted(x.name for x in sd.iterdir()) if sd.is_dir() else [],
        "base_url": cfg.get("base_url"), "repo_path": str(repo) if repo else str(cfg.get("repo_path") or ""),
        "repo_ready": bool(repo), "node_version": node_ver, "node_ready": bool(node_ver and node_skill_entry(config)),
        "node_skill_entry": str(node_skill_entry(config)) if node_skill_entry(config) else "",
        "output_dir": str(output_dir(config)),
        "native_capabilities": ["dxf-summary", "dxf-readout", "layers", "blocks", "text", "stats",
                                "measure", "compare-dxf-approx", "export-svg/json/dxf"],
        "node_capabilities": ["dwg", "compare", "export-png/pdf/svg/dxf/json", "udo"] if (node_ver and repo) else [],
        "service": h, "capabilities": {
            "native_dxf": True, "dwg": bool((_node_available(config)) or h.get("ok")),
            "pdf_png_export": bool(_node_available(config)), "udo": bool(udo or (_node_available(config))),
        },
        "cadcraft": cadcraft, "udo_cli": udo, "checks": checks, "degraded": degraded,
        "upstream": "NewbimAI/NewbimAI-CADViewer (AGPL-3.0-only)",
    }


def doctor(config: Optional[dict] = None) -> dict:
    st = status(config)
    out: dict[str, Any] = {"ok": not any(k not in ("node_runtime", "upstream_repo", "service_reachable")
                                         for k, v in st["checks"].items() if not v),
                           "degraded": st["degraded"], "checks": [], "versions": {},
                           "hint": "原生模式可直接读 DXF；DWG/PDF/PNG/精确对比请安装 Node.js 20+ 并配置 cad_viewer.repo_path 指向 CADViewer 仓库（另需 cadcraft-cli 便携版）。"}
    for k, v in st["checks"].items():
        out["checks"].append({"check": k, "ok": bool(v)})
    if _node_available(config):
        try:
            nres = run_node_skill(["doctor"], config)
            out["node_doctor"] = nres
        except Exception as exc:
            out["node_doctor_error"] = str(exc)
    return out