# -*- coding: utf-8 -*-
"""0.33.0 Amika sand3d-lite：面向 LLM 的短程序 3D 建模。

参考 Sandflow sand3d 的“按名字引用部件、确定性网格、多格式导出”思想，
用纯标准库独立实现（无需 Blender）：box / cylinder / sphere 基元，group 组合，
move / rotate 变换，joint 关节声明，导出 OBJ / STL / GLB / URDF / USDA / IFC。
"""
from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

Vec = tuple[float, float, float]


def _add(a: Vec, b: Vec) -> Vec: return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def _sub(a: Vec, b: Vec) -> Vec: return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _dot(a: Vec, b: Vec) -> float: return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _norm(a: Vec) -> Vec:
    n = math.sqrt(_dot(a, a)) or 1.0
    return (a[0] / n, a[1] / n, a[2] / n)


def _rot(p: Vec, rot: Vec) -> Vec:
    x, y, z = p
    rx, ry, rz = (math.radians(v) for v in rot)
    # X then Y then Z
    c, s = math.cos(rx), math.sin(rx); y, z = y * c - z * s, y * s + z * c
    c, s = math.cos(ry), math.sin(ry); x, z = x * c + z * s, -x * s + z * c
    c, s = math.cos(rz), math.sin(rz); x, y = x * c - y * s, x * s + y * c
    return (x, y, z)


@dataclass
class Mesh:
    name: str
    verts: list[Vec]
    tris: list[tuple[int, int, int]]
    color: tuple[float, float, float] = (0.7, 0.7, 0.7)
    pose: Vec = (0.0, 0.0, 0.0)
    rot: Vec = (0.0, 0.0, 0.0)
    parent: Optional[str] = None
    kind: str = "part"

    def transformed(self) -> tuple[list[Vec], list[tuple[int, int, int]]]:
        return ([_add(_rot(v, self.rot), self.pose) for v in self.verts], list(self.tris))

    def moved(self, dx: float = 0, dy: float = 0, dz: float = 0) -> "Mesh":
        m = Mesh(self.name, list(self.verts), list(self.tris), self.color,
                 (self.pose[0] + dx, self.pose[1] + dy, self.pose[2] + dz), self.rot, self.parent, self.kind)
        return m


def _prim(name: str, kind: str, color=(0.7, 0.7, 0.7), parent=None) -> Mesh:
    v: list[Vec] = []; t: list[tuple[int, int, int]] = []
    if kind == "box":
        v = [(-.5, -.5, -.5), (.5, -.5, -.5), (.5, .5, -.5), (-.5, .5, -.5),
             (-.5, -.5, .5), (.5, -.5, .5), (.5, .5, .5), (-.5, .5, .5)]
        t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    elif kind == "cylinder":
        n = 24
        for i in range(n):
            a = 2 * math.pi * i / n
            v.append((math.cos(a) / 2, math.sin(a) / 2, -.5)); v.append((math.cos(a) / 2, math.sin(a) / 2, .5))
        for i in range(n):
            j = (i + 1) % n
            t += [(2 * i, 2 * j, 2 * j + 1), (2 * i, 2 * j + 1, 2 * i + 1)]
        v += [(0, 0, -.5), (0, 0, .5)]; bot, top = len(v) - 2, len(v) - 1
        for i in range(n):
            j = (i + 1) % n
            t += [(bot, 2 * j, 2 * i), (top, 2 * i + 1, 2 * j + 1)]
    elif kind == "sphere":
        seg, rings = 16, 10
        for r in range(rings + 1):
            phi = math.pi * r / rings - math.pi / 2
            for s in range(seg):
                th = 2 * math.pi * s / seg
                v.append((math.cos(phi) * math.cos(th) / 2, math.cos(phi) * math.sin(th) / 2, math.sin(phi) / 2))
        for r in range(rings):
            for s in range(seg):
                a = r * seg + s; b = r * seg + (s + 1) % seg
                c = (r + 1) * seg + s; d = (r + 1) * seg + (s + 1) % seg
                t += [(a, b, c), (b, d, c)]
    else:
        raise ValueError(f"未知基元: {kind}")
    return Mesh(name, v, t, color, parent=parent, kind=kind)


class Builder:
    """短程序建模 API（确定性，长度单位米）。"""

    def __init__(self):
        self.parts: dict[str, Mesh] = {}
        self.order: list[str] = []
        self.joints_list: list[dict] = []
        self.assembly_name = "assembly"

    def _add(self, m: Mesh) -> Mesh:
        if m.name in self.parts:
            raise ValueError(f"部件重名: {m.name}")
        self.parts[m.name] = m; self.order.append(m.name); return m

    def box(self, name: str, size=(1, 1, 1), at=(0, 0, 0), rot=(0, 0, 0),
            color=(0.7, 0.7, 0.7), parent: Optional[str] = None) -> Mesh:
        m = self._add(_prim(name, "box", color, parent))
        m.verts = [(x * size[0], y * size[1], z * size[2]) for x, y, z in m.verts]
        m.pose, m.rot = tuple(at), tuple(rot); return m

    def cylinder(self, name: str, radius=0.5, height=1.0, at=(0, 0, 0), rot=(0, 0, 0),
                 color=(0.7, 0.7, 0.7), parent: Optional[str] = None) -> Mesh:
        m = self._add(_prim(name, "cylinder", color, parent))
        m.verts = [(x * radius * 2, y * radius * 2, z * height) for x, y, z in m.verts]
        m.pose, m.rot = tuple(at), tuple(rot); return m

    def sphere(self, name: str, radius=0.5, at=(0, 0, 0), color=(0.7, 0.7, 0.7),
               parent: Optional[str] = None) -> Mesh:
        m = self._add(_prim(name, "sphere", color, parent))
        m.verts = [(x * radius * 2, y * radius * 2, z * radius * 2) for x, y, z in m.verts]
        m.pose = tuple(at); return m

    def move(self, part: Mesh, dx=0, dy=0, dz=0) -> Mesh:
        part.pose = (part.pose[0] + dx, part.pose[1] + dy, part.pose[2] + dz); return part

    def place(self, part: Mesh, at=(0, 0, 0), rot: Optional[tuple] = None) -> Mesh:
        part.pose = tuple(at)
        if rot is not None: part.rot = tuple(rot)
        return part

    def group(self, name: str, *members: Mesh) -> dict[str, Any]:
        ids = []
        for m in members:
            if isinstance(m, dict):
                ids += m.get("members", [])
            elif isinstance(m, Mesh) and m.name in self.parts:
                ids.append(m.name)
        return {"name": name, "members": ids, "kind": "group"}

    def join(self, parent: Mesh, child: Mesh) -> Mesh:
        child.parent = parent.name; return child

    def joint(self, name: str, child: Any, parent: Any, kind: str = "revolute",
              axis: str = "+Z", range: Optional[tuple[float, float]] = None) -> dict[str, Any]:
        cname = child if isinstance(child, str) else child.get("name") if isinstance(child, dict) else child.name
        pname = parent if isinstance(parent, str) else parent.get("name") if isinstance(parent, dict) else parent.name
        rec = {"name": name, "child": cname, "parent": pname, "kind": kind, "axis": axis,
               "range": list(range) if range else ([0.0, 0.0] if kind == "fixed" else None)}
        self.joints_list.append(rec); return rec

    def assembly(self, name: str, *_args, **kw) -> "Assembly":
        self.assembly_name = name
        return Assembly(name, self)

    def summary(self) -> dict[str, Any]:
        tris = 0; verts = 0
        for n in self.order:
            m = self.parts[n]; verts += len(m.verts); tris += len(m.tris)
        return {"ok": True, "assembly": self.assembly_name, "parts": len(self.order),
                "names": list(self.order), "joints": len(self.joints_list),
                "vertices": verts, "triangles": tris}


class Assembly:
    def __init__(self, name: str, b: Builder):
        self.name = name; self.b = b

    def summary(self) -> dict[str, Any]:
        return self.b.summary()

    def children(self, parent: Optional[str] = None, pose: bool = True) -> Iterable[tuple[Mesh, list[Vec], list[tuple[int, int, int]]]]:
        for n in self.b.order:
            m = self.b.parts[n]
            if m.parent != parent:
                continue
            v, t = m.transformed()
            yield (m, v, t)
            yield from self.children(n, pose)

    def export(self, path: str | Path) -> dict[str, Any]:
        p = Path(path); ext = p.suffix.lower(); p.parent.mkdir(parents=True, exist_ok=True)
        if ext == ".obj": _export_obj(self, p)
        elif ext == ".stl": _export_stl(self, p)
        elif ext == ".glb": _export_glb(self, p)
        elif ext == ".urdf": _export_urdf(self, p)
        elif ext == ".usda": _export_usda(self, p)
        elif ext == ".ifc": _export_ifc(self, p)
        else: raise ValueError("支持导出 .obj/.stl/.glb/.urdf/.usda/.ifc")
        return {"ok": True, "path": str(p), "format": ext[1:], "bytes": p.stat().st_size}


def _export_obj(a: Assembly, path: Path):
    lines = ["# Amika sand3d-lite OBJ (metres, Y up)", f"o {a.name}"]
    off = 1
    for m, v, tris in a.children():
        lines.append(f"g {m.name}")
        for x, y, z in v: lines.append(f"v {x:.6f} {z:.6f} {-y:.6f}")
        for i, j, k in tris: lines.append(f"f {off+i} {off+j} {off+k}")
        off += len(v)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _export_stl(a: Assembly, path: Path):
    tris_out = []
    for m, v, tris in a.children():
        for i, j, k in tris:
            p = [v[i], v[j], v[k]]
            # OBJ 是 Y up；STL 常用 Z up，转换 (x,z,-y)
            q = [(x, z, -y) for x, y, z in p]
            nrm = _norm(_cross(_sub(q[1], q[0]), _sub(q[2], q[0])))
            tris_out.append((nrm, q))
    with path.open("wb") as f:
        f.write(b"AmikaNG sand3d-lite STL".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris_out)))
        for nrm, q in tris_out:
            f.write(struct.pack("<12fH", *nrm, *q[0], *q[1], *q[2], 0))


def _export_glb(a: Assembly, path: Path):
    # 坐标转换 (x,z,-y) 到 glTF Y-up
    blob = bytearray(); views = []; accessors = []; meshes = []; nodes = []
    for m, v, tris in a.children():
        q = [(x, z, -y) for x, y, z in v]
        start = len(blob)
        for pnt in q: blob += struct.pack("<3f", *pnt)
        idx_start = len(blob)
        for tri in tris: blob += struct.pack("<3H", *tri)
        blob += b"\x00" * ((4 - len(blob) % 4) % 4)
        views.append({"buffer": 0, "byteOffset": start, "byteLength": len(q) * 12, "target": 34962})
        views.append({"buffer": 0, "byteOffset": idx_start, "byteLength": len(tris) * 6, "target": 34963})
        accessors.append({"bufferView": len(views) - 2, "componentType": 5126, "count": len(q), "type": "VEC3",
                          "min": [min(p[i] for p in q) for i in range(3)], "max": [max(p[i] for p in q) for i in range(3)]})
        accessors.append({"bufferView": len(views) - 1, "componentType": 5123, "count": len(tris) * 3, "type": "SCALAR"})
        meshes.append({"name": m.name, "primitives": [{"attributes": {"POSITION": len(accessors) - 2},
                                                       "indices": len(accessors) - 1, "mode": 4}]})
        nodes.append({"name": m.name, "mesh": len(meshes) - 1})
    doc = {"asset": {"version": "2.0", "generator": "AmikaNG sand3d-lite 0.33.0"},
           "scene": 0, "scenes": [{"name": a.name, "nodes": [i for i, n in enumerate(nodes) if a.b.parts[n["name"]].parent is None]}],
           "nodes": nodes, "meshes": meshes, "accessors": accessors, "bufferViews": views,
           "buffers": [{"byteLength": len(blob)}],
           "extras": {"joints": a.b.joints_list, "units": "metres"}}
    js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    js += b" " * ((4 - len(js) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(blob)
    with path.open("wb") as f:
        f.write(b"glTF" + struct.pack("<II", 2, total))
        f.write(struct.pack("<I", len(js)) + b"JSON" + js)
        f.write(struct.pack("<I", len(blob)) + b"BIN\x00" + bytes(blob))


def _axis_vec(axis: str) -> str:
    return {"+X": "1 0 0", "-X": "-1 0 0", "+Y": "0 1 0", "-Y": "0 -1 0", "+Z": "0 0 1", "-Z": "0 0 -1"}.get(axis, "0 0 1")


def _export_urdf(a: Assembly, path: Path):
    parts = a.b.parts; out = ['<?xml version="1.0"?>', f'<robot name="{a.name}">']
    for n in a.b.order:
        m = parts[n]
        out.append(f'  <link name="{n}"><inertial><mass value="1.0"/><inertia ixx="0.01" ixy="0" ixz="0" iyy="0.01" iyz="0" izz="0.01"/></inertial>'
                   f'<visual><geometry><mesh filename="{n}.stl"/></geometry></visual></link>')
    jointed = set()
    for j in a.b.joints_list:
        jointed.add(j["child"])
        typ = {"revolute": "revolute", "continuous": "continuous", "prismatic": "prismatic", "fixed": "fixed"}.get(j["kind"], "fixed")
        lim = ""
        if j["range"] and typ in ("revolute", "prismatic"):
            lim = f'<limit lower="{j["range"][0]}" upper="{j["range"][1]}" effort="10" velocity="1"/>'
        out.append(f'  <joint name="{j["name"]}" type="{typ}"><parent link="{j["parent"]}"/><child link="{j["child"]}"/>'
                   f'<axis xyz="{_axis_vec(j["axis"])}"/>{lim}</joint>')
    roots = [n for n in a.b.order if n not in jointed and parts[n].parent is None]
    for i, n in enumerate(roots[1:], 1):
        m = parts[n]
        out.append(f'  <joint name="root_fix_{i}" type="fixed"><parent link="{roots[0]}"/><child link="{n}"/>'
                   f'<origin xyz="{m.pose[0]} {m.pose[1]} {m.pose[2]}"/></joint>')
    out.append("</robot>")
    path.write_text("\n".join(out), encoding="utf-8")


def _export_usda(a: Assembly, path: Path):
    lines = ["#usda 1.0", "(", f'    defaultPrim = "{a.name}"', ')', f'def Xform "{a.name}"', "{"]
    for n in a.b.order:
        m = a.b.parts[n]
        lines += [f'    def Xform "{n}" {{ double3 xformOp:translate = {tuple(float(x) for x in m.pose)}',
                  '        uniform token[] xformOpOrder = ["xformOp:translate"]', '        def Mesh "mesh" { int[] faceVertexCounts = [3] }', '    }']
    lines += ["}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def _export_ifc(a: Assembly, path: Path):
    # IFC4 文本骨架：项目/装配/零件代理，便于 BIM 工具导入后再细分
    L = ["ISO-10303-21;", "HEADER;", "FILE_DESCRIPTION(('Amika sand3d-lite'),'2;1');",
         f"FILE_NAME('{a.name}.ifc','2026-01-01T00:00:00',('AmikaNG'),('AmikaNG'),'sand3d-lite','','');",
         "FILE_SCHEMA(('IFC4'));", "ENDSEC;", "DATA;",
         "#1=IFCPROJECT('0000000000000000000001',$,'Amika',$,$,$,$,$,$);"]
    idx = 2
    for n in a.b.order:
        m = a.b.parts[n]; x, y, z = m.pose
        L.append(f"#{idx}=IFCCARTESIANPOINT(({x},{y},{z}));")
        L.append(f"#{idx+1}=IFCPRODUCTDEFINITIONSHAPE($,$,(#{idx+2}));")
        L.append(f"#{idx+2}=IFCSHAPEREPRESENTATION($,'Body','Tessellation',());")
        L.append(f"#{idx+3}=IFCBUILDINGELEMENTPROXY('{n}',$,'{n}',$,$,#{idx},{idx+1},$,$);")
        idx += 4
    L += ["ENDSEC;", "END-ISO-10303-21;", ""]
    path.write_text("\n".join(L), encoding="utf-8")


def build_from_spec(spec: dict[str, Any], out: Optional[str | Path] = None) -> dict[str, Any]:
    """JSON 规格 -> 3D 模型。spec: {name, parts:[{type,name,size/radius/height,at,rot,parent}], joints:[...]}"""
    b = Builder()
    for p in spec.get("parts") or []:
        typ = p.get("type", "box"); kw = {k: v for k, v in p.items() if k not in ("type", "name")}
        for k in ("at", "rot", "size", "range"):
            if k in kw and isinstance(kw[k], list): kw[k] = tuple(kw[k])
        getattr(b, typ)(str(p.get("name") or typ), **kw)
    for j in spec.get("joints") or []:
        r = j.get("range"); jj = dict(j)
        if isinstance(r, list): jj["range"] = tuple(r)
        b.joint(**jj)
    asm = b.assembly(str(spec.get("name") or "assembly"))
    res = asm.summary()
    if out: res["export"] = asm.export(out)
    return res


def demo_washer() -> Builder:
    b = Builder()
    cab = b.box("cabinet", (0.6, 0.6, 0.85), at=(0, 0, 0.425), color=(0.9, 0.9, 0.92))
    front = b.cylinder("front_panel", 0.28, 0.04, at=(0, -0.31, 0.42), rot=(90, 0, 0), color=(0.85, 0.87, 0.9))
    drum = b.cylinder("drum", 0.23, 0.5, at=(0, 0.0, 0.42), rot=(90, 0, 0), color=(0.45, 0.5, 0.55))
    ring = b.cylinder("door_ring", 0.25, 0.05, at=(0, -0.34, 0.42), rot=(90, 0, 0), color=(0.2, 0.22, 0.25))
    glass = b.sphere("door_glass", 0.19, at=(0, -0.36, 0.42), color=(0.5, 0.7, 0.85))
    handle = b.box("handle", (0.05, 0.04, 0.12), at=(0.22, -0.4, 0.42), color=(0.15, 0.15, 0.17))
    drawer = b.box("detergent_drawer", (0.32, 0.1, 0.08), at=(-0.12, -0.31, 0.78), color=(0.6, 0.65, 0.7))
    dial = b.cylinder("dial", 0.045, 0.05, at=(0.2, -0.34, 0.78), rot=(90, 0, 0), color=(0.15, 0.15, 0.17))
    for child in (front, drum, ring, glass, handle, drawer, dial): b.join(cab, child)
    door = b.group("door", ring, glass, handle)
    hinge = b.box("hinge", (0.03, 0.03, 0.1), at=(0.3, -0.34, 0.42), parent="cabinet")
    b.joint("door_hinge", door, hinge, axis="-Z", range=(0, 143))
    b.joint("drum_spin", drum, front, kind="continuous")
    b.joint("drawer_slide", drawer, cab, kind="prismatic", axis="+X", range=(0, 200))
    b.joint("dial_turn", dial, cab, kind="continuous")
    return b


def render_demo(out: str | Path) -> dict[str, Any]:
    asm = demo_washer().assembly("washing_machine")
    return {"ok": True, **asm.summary(), "export": asm.export(out)}
