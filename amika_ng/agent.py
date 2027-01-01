"""工具 Agent：让本地/远端大模型调用 AmikaNG 内置工具完成实际任务。

不依赖各模型的 function-calling 差异：统一使用 ReAct-JSON 协议，模型每轮只输出一个 JSON：
  {"tool": "工具名", "arguments": {...}}   或   {"final": "最终回答"}
支持：
  * 时间 / 计算器 / 安全表达式求值；
  * 受限工作区文件读写（防路径穿越）/ 列目录 / 全文搜索；
  * 长期记忆 remember / recall（SQLite MemoryStore）；
  * 视觉看屏幕/摄像头（vision.describe）；
  * 语音朗读（自研 Windows 原生 TTS / Piper）；
  * 可选 shell（默认关闭，需 config agent.allow_shell=true 或 --shell）。
"""
from __future__ import annotations

import ast
import datetime as _dt
import json
import math
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .config import resolve_config_path

DEFAULT_AGENT = {
    "max_steps": 6,
    "workspace": "data/agent_workspace",
    "allow_shell": False,
    "max_file_bytes": 200_000,
    "max_output_chars": 6000,
    "temperature": 0.1,
}


class AgentError(Exception):
    pass


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    handler: Callable[[dict], Any]
    dangerous: bool = False

    def schema(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class AgentResult:
    ok: bool = True
    answer: str = ""
    steps: list = field(default_factory=list)
    tools_used: list = field(default_factory=list)
    error: str = ""
    model: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "answer": self.answer, "steps": self.steps,
                "tools_used": self.tools_used, "error": self.error, "model": self.model}


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, name: str, description: str, parameters: dict,
                 handler: Callable[[dict], Any], *, dangerous: bool = False) -> None:
        self._tools[name] = Tool(name, description, parameters, handler, dangerous)

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def list(self) -> list[dict]:
        return [self._tools[n].schema() for n in sorted(self._tools)]

    def __contains__(self, name: str) -> bool:
        return name in self._tools


# --------------------------------------------------------------------------- 安全表达式
_SAFE_FUNCS = {
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "log": math.log, "log10": math.log10, "exp": math.exp, "floor": math.floor,
    "ceil": math.ceil, "abs": abs, "round": round, "pow": pow,
}
_SAFE_NAMES = {"pi": math.pi, "e": math.e, "tau": math.tau}


def safe_calculate(expression: str) -> float | int:
    expr = str(expression or "").strip()
    if not expr or len(expr) > 300:
        raise AgentError("表达式为空或过长")
    expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise AgentError(f"表达式语法错误：{exc}") from exc

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Add): return a + b
            if isinstance(node.op, ast.Sub): return a - b
            if isinstance(node.op, ast.Mult): return a * b
            if isinstance(node.op, ast.Div): return a / b
            if isinstance(node.op, ast.FloorDiv): return a // b
            if isinstance(node.op, ast.Mod): return a % b
            if isinstance(node.op, ast.Pow):
                if abs(b) > 1000:
                    raise AgentError("指数过大")
                return a ** b
            raise AgentError("不支持的运算符")
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand)
            if isinstance(node.op, ast.USub): return -v
            if isinstance(node.op, ast.UAdd): return +v
            raise AgentError("不支持的一元运算")
        if isinstance(node, ast.Name) and node.id in _SAFE_NAMES:
            return _SAFE_NAMES[node.id]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
            if node.keywords:
                raise AgentError("数学函数不支持关键字参数")
            args = [ev(a) for a in node.args]
            return _SAFE_FUNCS[node.func.id](*args)
        raise AgentError("表达式包含不允许的内容")

    try:
        val = ev(tree)
    except AgentError:
        raise
    except Exception as exc:
        raise AgentError(f"计算失败：{exc}") from exc
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        raise AgentError("计算结果不是有限数值")
    return val


# --------------------------------------------------------------------------- JSON 提取
def extract_json_object(text: str) -> Optional[dict]:
    """从模型输出（可能含 ```json 代码块 / 前后说明 / 思考标签）里提取第一个 JSON 对象。"""
    if not text:
        return None
    s = str(text)
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S | re.I)
    s = re.sub(r"<\|[^|]+\|>", "", s)
    # 先尝试整段
    try:
        obj = json.loads(s.strip())
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # 扫描平衡花括号
    for start in [m.start() for m in re.finditer(r"\{", s)]:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(s)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    chunk = s[start:i + 1]
                    try:
                        obj = json.loads(chunk)
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        break
    return None


# --------------------------------------------------------------------------- Agent
class AgentRunner:
    def __init__(self, config: dict, router, *, registry: Optional[ToolRegistry] = None,
                 on_step: Optional[Callable[[dict], None]] = None):
        self.config = config or {}
        self.router = router
        self.cfg = dict(DEFAULT_AGENT)
        self.cfg.update({k: v for k, v in ((self.config.get("agent") or {})).items() if v is not None})
        ws = self.cfg.get("workspace") or "data/agent_workspace"
        try:
            self.workspace = resolve_config_path(self.config, ws)
        except Exception:
            self.workspace = Path(ws).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.on_step = on_step
        self.registry = registry if registry is not None else build_registry(self.config, router=router)
        self._mem_store = None

    # ------------------------------------------------------------------ 路径与记忆
    def _memory(self):
        if self._mem_store is None:
            from .selfmodel.memory_store import MemoryStore
            mcfg = self.config.get("memory") or {}
            db = mcfg.get("db_path") or "data/amika_ng.db"
            try:
                dbp = resolve_config_path(self.config, db)
            except Exception:
                dbp = Path(db).resolve()
            self._mem_store = MemoryStore(dbp)
        return self._mem_store

    def close(self) -> None:
        if self._mem_store is not None:
            try:
                self._mem_store.close()
            except Exception:
                pass
            self._mem_store = None

    # ------------------------------------------------------------------ 提示词与执行
    def _system_prompt(self, task: str = "") -> str:
        tools = json.dumps(self.registry.list(), ensure_ascii=False)
        now = _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        base = (
            "你是 AmikaNG 的工具代理（Tool Agent），可以使用本机工具完成任务。\n"
            f"当前本地时间：{now}；工作区：{self.workspace}\n"
            f"可用工具（JSON Schema）：\n{tools}\n\n"
            "输出规则（必须严格遵守）：\n"
            "1) 每次只输出一个 JSON 对象，不要输出解释、Markdown 代码块或多余文字。\n"
            "2) 需要调用工具时输出：{\"tool\": \"工具名\", \"arguments\": {...}}\n"
            "3) 已经得到答案时输出：{\"final\": \"给用户的最终回答\"}\n"
            "4) 工具报错时根据错误信息修正参数，或换一种方式完成；最多调用若干步。\n"
            "5) 不确定的事实不要编造；优先通过工具核实。"
        )
        if task:
            try:
                from .coding_skills import library_from_config
                plan = library_from_config(self.config).build_block(task, self.config)
                block = plan.get("block") or ""
                if block:
                    base += ("\n\n" + block + "\n\n"
                             "编程任务补充规则：上面的技能流程与工具同等重要；可用 coding_skills_list / "
                             "coding_skill_search 查找其他技能，用 coding_skill_get 读取全文，"
                             "用 coding_project_setup 在项目里初始化 docs/agents 配置。")
            except Exception:
                pass
        return base

    def _emit(self, step: dict) -> None:
        if self.on_step is not None:
            try:
                self.on_step(step)
            except Exception:
                pass

    def _execute_tool(self, name: str, arguments: dict) -> Any:
        tool = self.registry.get(name)
        if tool is None:
            return {"error": f"未知工具：{name}", "available": self.registry.names()}
        if tool.dangerous and not self.cfg.get("allow_shell") and name == "shell":
            return {"error": "shell 工具默认关闭；请在 config.json 设置 agent.allow_shell=true 或启动时加 --shell"}
        args = arguments if isinstance(arguments, dict) else {}
        try:
            result = tool.handler(args)
            return result
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def run(self, task: str, *, model: Optional[str] = None, max_steps: Optional[int] = None) -> AgentResult:
        task = str(task or "").strip()
        if not task:
            return AgentResult(ok=False, error="任务内容为空")
        steps_limit = int(max_steps or self.cfg.get("max_steps") or 6)
        messages = [
            {"role": "system", "content": self._system_prompt(task)},
            {"role": "user", "content": task},
        ]
        result = AgentResult()
        max_out = int(self.cfg.get("max_output_chars") or 6000)
        for step_idx in range(1, steps_limit + 1):
            try:
                chat = self.router.chat(
                    messages, model=model, temperature=float(self.cfg.get("temperature", 0.1)),
                    max_tokens=int((self.config.get("agent") or {}).get("max_tokens") or 1024),
                )
            except Exception as exc:
                result.ok = False
                result.error = f"模型调用失败：{type(exc).__name__}: {exc}"
                self._emit({"type": "error", "step": step_idx, "error": result.error})
                return result
            content = str(getattr(chat, "content", "") or "").strip()
            result.model = str(getattr(chat, "model", "") or result.model)
            parsed = extract_json_object(content)
            if parsed is None:
                # 不是 JSON：当作最终回答（对不支持 JSON 协议的模型也能工作），但要检查是否只有文本
                result.answer = content
                result.steps.append({"step": step_idx, "type": "final_text", "content": content})
                self._emit({"type": "final", "step": step_idx, "content": content})
                break
            if "final" in parsed and not parsed.get("tool"):
                answer = str(parsed.get("final") or "")
                result.answer = answer
                result.steps.append({"step": step_idx, "type": "final", "content": answer})
                self._emit({"type": "final", "step": step_idx, "content": answer})
                break
            if "tool" in parsed:
                name = str(parsed.get("tool") or "")
                arguments = parsed.get("arguments") if isinstance(parsed.get("arguments"), dict) else {}
                tr = self._execute_tool(name, arguments)
                obs = json.dumps(tr, ensure_ascii=False, default=str)
                if len(obs) > max_out:
                    obs = obs[:max_out] + "…[已截断]"
                step = {"step": step_idx, "type": "tool", "tool": name, "arguments": arguments,
                        "result_preview": obs[:500]}
                result.steps.append(step)
                result.tools_used.append(name)
                self._emit(step)
                messages.append({"role": "assistant", "content": content})
                messages.append({"role": "user",
                                 "content": f"工具 {name} 的返回结果：\n{obs}\n\n请继续：需要下一步就输出下一个 JSON 工具调用，否则输出 {{\"final\": ...}}。"})
                continue
            # 未知 JSON：把内容作为最终答案
            result.answer = content
            result.steps.append({"step": step_idx, "type": "final_text", "content": content})
            self._emit({"type": "final", "step": step_idx, "content": content})
            break
        else:
            result.ok = False
            result.error = f"超过最大步数（{steps_limit}）仍未得到最终答案"
            self._emit({"type": "error", "error": result.error})
        return result


# --------------------------------------------------------------------------- 内置工具
def build_registry(config: dict, *, router=None) -> ToolRegistry:
    reg = ToolRegistry()
    cfg = dict(DEFAULT_AGENT)
    cfg.update({k: v for k, v in ((config or {}).get("agent") or {}).items() if v is not None})
    try:
        workspace = resolve_config_path(config, cfg.get("workspace") or "data/agent_workspace")
    except Exception:
        workspace = Path(cfg.get("workspace") or "data/agent_workspace").expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    max_bytes = int(cfg.get("max_file_bytes") or 200_000)

    def _path(raw: str) -> Path:
        p = Path(str(raw or ".")).expanduser()
        if not p.is_absolute():
            p = workspace / p
        resolved = p.resolve()
        try:
            resolved.relative_to(workspace.resolve())
        except ValueError as exc:
            raise AgentError(f"拒绝访问工作区之外的路径：{raw}") from exc
        return resolved

    def tool_time(args):
        tz = args.get("timezone")
        now = _dt.datetime.now().astimezone()
        out = {"local": now.strftime("%Y-%m-%d %H:%M:%S %Z"), "iso": now.isoformat(),
               "weekday": now.strftime("%A"), "unix": int(now.timestamp())}
        if tz:
            try:
                from zoneinfo import ZoneInfo
                z = _dt.datetime.now(ZoneInfo(str(tz)))
                out["timezone"] = str(tz)
                out["time"] = z.strftime("%Y-%m-%d %H:%M:%S %Z")
            except Exception as exc:
                out["timezone_error"] = str(exc)
        return out

    def tool_calc(args):
        expr = args.get("expression") or args.get("expr") or ""
        val = safe_calculate(expr)
        if isinstance(val, float):
            val = round(val, 10)
        return {"expression": expr, "result": val}

    def tool_read_file(args):
        p = _path(args.get("path") or "")
        if not p.is_file():
            raise AgentError(f"文件不存在：{args.get('path')}")
        size = p.stat().st_size
        if size > max_bytes:
            raise AgentError(f"文件过大（{size} 字节 > {max_bytes}），拒绝读取")
        return {"path": str(p), "size": size, "content": p.read_text(encoding="utf-8", errors="replace")}

    def tool_write_file(args):
        p = _path(args.get("path") or "")
        content = str(args.get("content") or "")
        if len(content.encode("utf-8")) > max_bytes:
            raise AgentError(f"内容过大（超过 {max_bytes} 字节）")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"path": str(p), "bytes": len(content.encode("utf-8")), "ok": True}

    def tool_list_dir(args):
        p = _path(args.get("path") or ".")
        if not p.is_dir():
            raise AgentError(f"目录不存在：{args.get('path')}")
        items = []
        for i, child in enumerate(sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))):
            if i >= 300:
                break
            items.append({"name": child.name, "type": "dir" if child.is_dir() else "file",
                          "size": child.stat().st_size if child.is_file() else 0})
        return {"path": str(p), "entries": items, "count": len(items)}

    def tool_search_files(args):
        query = str(args.get("query") or "").strip()
        if not query:
            raise AgentError("query 为空")
        limit = min(100, max(1, int(args.get("limit") or 20)))
        hits = []
        total_read = 0
        for p in sorted(workspace.rglob("*")):
            if not p.is_file() or p.stat().st_size > max_bytes:
                continue
            if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".wav", ".mp3", ".onnx", ".gguf", ".exe", ".dll", ".zip"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            total_read += 1
            if total_read > 500 or len(hits) >= limit:
                break
            for lineno, line in enumerate(text.splitlines(), 1):
                if query.lower() in line.lower():
                    hits.append({"path": str(p.relative_to(workspace)), "line": lineno, "text": line.strip()[:240]})
                    if len(hits) >= limit:
                        break
            if len(hits) >= limit:
                break
        return {"query": query, "hits": hits, "count": len(hits)}

    def _mem():
        from .selfmodel.memory_store import MemoryStore
        mc = (config or {}).get("memory") or {}
        db = mc.get("db_path") or "data/amika_ng.db"
        try:
            dbp = resolve_config_path(config, db)
        except Exception:
            dbp = Path(db).resolve()
        return MemoryStore(dbp)

    def tool_remember(args):
        content = str(args.get("content") or "").strip()
        if not content:
            raise AgentError("content 为空")
        store = _mem()
        try:
            mem = store.add_memory(content, title=str(args.get("title") or ""),
                                   kind=str(args.get("kind") or "agent"),
                                   tags=args.get("tags") if isinstance(args.get("tags"), list) else None)
            return {"ok": True, "id": mem.get("id") if isinstance(mem, dict) else mem}
        finally:
            store.close()

    def tool_recall(args):
        query = str(args.get("query") or "").strip()
        k = min(20, max(1, int(args.get("k") or 5)))
        store = _mem()
        try:
            rows = store.search(query, k=k) if query else store.list_memories(limit=k)
            out = []
            for r in rows or []:
                if isinstance(r, dict):
                    out.append({"id": r.get("id"), "content": str(r.get("content") or "")[:500],
                                "title": r.get("title") or "", "score": r.get("score") or r.get("_score")})
            return {"query": query, "results": out, "count": len(out)}
        finally:
            store.close()

    vision_mod = None

    def tool_vision(args):
        nonlocal vision_mod
        if vision_mod is None:
            from .vision import VisionModule
            vision_mod = VisionModule(config, router=router)
        source = str(args.get("source") or "screen")
        desc = vision_mod.describe(source=source, image_path=args.get("image_path"))
        return {k: v for k, v in desc.items() if k in ("ok", "source", "text", "stats", "motion")}

    def tool_image_analyze(args):
        try:
            from . import vision_engine as ve
            src = args.get("image_path") or args.get("image") or args.get("source")
            if not src:
                return {"ok": False, "error": "image_path/image 为空"}
            cfg = config if isinstance(config, dict) else {}
            base_dir = None
            try:
                from .config import config_base_dir
                base_dir = str(config_base_dir(cfg))
            except Exception:
                base_dir = None
            ocr_langs = (cfg.get("vision") or {}).get("ocr_langs") if isinstance(cfg.get("vision"), dict) else None
            return ve.analyze_image(str(src), base_dir=base_dir, ocr=args.get("ocr"), ocr_langs=ocr_langs)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_speak(args):
        text = str(args.get("text") or "").strip()
        if not text:
            raise AgentError("text 为空")
        lang = str(args.get("lang") or (config.get("interpret") or {}).get("target_lang") or "zh-CN")
        from .interpret.tts_native import WindowsNativeTts
        from .interpret.tts import normalize_lang
        cache = None
        try:
            tcfg = (config.get("interpret") or {}).get("tts") or {}
            if tcfg.get("cache_dir"):
                cache = resolve_config_path(config, tcfg["cache_dir"])
        except Exception:
            cache = None
        tts = WindowsNativeTts(cache_dir=cache)
        try:
            path = tts.synthesize(text, lang)
            if args.get("play"):
                tts.speak(text, lang)
            return {"ok": True, "engine": "windows", "lang": normalize_lang(lang),
                    "text": text, "audio": str(path), "bytes": path.stat().st_size}
        finally:
            tts.close()

    def _longdoc_store():
        from . import longdoc as ld
        return ld, ld.store_from_config(config)

    def tool_longdoc_status(args):
        try:
            ld, store = _longdoc_store()
            st = store.status()
            return {"ok": True, "doc_count": st["doc_count"], "chunk_count": st["chunk_count"],
                    "chars": st["chars"], "root": st["root"],
                    "docs": [{k: d.get(k) for k in ("doc_id", "title", "chars", "chunk_count", "pages")}
                             for d in st["docs"]]}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_longdoc_import(args):
        try:
            ld, store = _longdoc_store()
            p = _path(args.get("path") or "")
            if not p.is_file():
                raise AgentError(f"文件不存在：{args.get('path')}（仅可导入 Agent 工作区内文件）")
            meta = store.import_file(p, title=args.get("title"))
            return {"ok": True, **meta}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_longdoc_search(args):
        try:
            ld, store = _longdoc_store()
            query = str(args.get("query") or "").strip()
            if not query:
                raise AgentError("query 为空")
            doc_id = args.get("doc_id")
            k = min(20, max(1, int(args.get("top_k") or 5)))
            rows = store.search(query, doc_ids=[doc_id] if doc_id else None, top_k=k,
                                 mode=str(args.get("mode") or "").strip() or None)
            return {"ok": True, "query": query, "count": len(rows),
                    "results": [{kk: r.get(kk) for kk in ("doc_id", "title", "chunk_index", "page", "section", "score")}
                                | {"text": (r.get("text") or "")[:600]} for r in rows]}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_longdoc_ask(args):
        try:
            ld, store = _longdoc_store()
            q = str(args.get("question") or "").strip()
            if not q:
                raise AgentError("question 为空")
            doc_id = args.get("doc_id")
            k = min(15, max(1, int(args.get("top_k") or 5)))
            res = ld.answer(q, store, llm=router, doc_ids=[doc_id] if doc_id else None, top_k=k)
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_longdoc_summarize(args):
        try:
            ld, store = _longdoc_store()
            doc_id = str(args.get("doc_id") or "").strip()
            if not doc_id:
                raise AgentError("doc_id 为空")
            res = ld.summarize(doc_id, store, llm=router, max_chars=int(args.get("max_chars") or 3000))
            res = dict(res)
            res.pop("map_summaries", None)
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_longdoc_write(args):
        try:
            ld, store = _longdoc_store()
            topic = str(args.get("topic") or "").strip()
            if not topic:
                raise AgentError("topic 为空")
            doc_id = args.get("doc_id")
            res = ld.write_document(topic, llm=router, store=store,
                                    doc_ids=[doc_id] if doc_id else None,
                                    sections=int(args.get("sections") or 5),
                                    target_chars=int(args.get("target_chars") or 3000))
            out_path = args.get("out_path")
            if out_path:
                p = _path(str(out_path))
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(res.get("markdown", ""), encoding="utf-8")
                res["saved_to"] = str(p)
            res = {k: v for k, v in res.items() if k != "sections"}
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_shell(args):
        command = str(args.get("command") or "").strip()
        if not command:
            raise AgentError("command 为空")
        timeout = min(60.0, max(1.0, float(args.get("timeout_s") or 20.0)))
        kwargs = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            proc = subprocess.run(command, shell=True, cwd=str(workspace), capture_output=True,
                                  timeout=timeout, text=True, encoding="utf-8", errors="replace", **kwargs)
        except subprocess.TimeoutExpired as exc:
            raise AgentError(f"命令执行超时（{timeout}s）") from exc
        return {"returncode": proc.returncode, "stdout": proc.stdout[-4000:], "stderr": proc.stderr[-2000:]}

    def tool_write_code(args):
        task = str(args.get("task") or "").strip()
        if not task:
            raise AgentError("task 为空")
        language = str(args.get("language") or "python").strip().lower()
        from . import selfcode as sc
        code = sc.compose_code(task, language=language, name=str(args.get("name") or ""))
        return {"ok": True, "task": task, "language": language, "code": code}

    def tool_weather_now(args):
        from .selfmodel import realtime
        city = str(args.get("city") or "").strip()
        return {"ok": True, **realtime.weather_query(city)}

    def tool_computer_use(args):
        from . import frontier_agents as fa
        text = str(args.get("text") or "").strip()
        if not text:
            raise AgentError("text 为空")
        return fa.run_screen_agent(text, execute=bool(args.get("execute", False)),
                                   approved=bool(args.get("approved", False)),
                                   pause_file=args.get("pause_file") or None)

    def tool_industry_brief(args):
        from .selfmodel import industry_experts as ie
        query = str(args.get("query") or "").strip()
        if not query:
            raise AgentError("query 为空")
        return ie.expert_brief(query, country=str(args.get("country") or ""))

    def tool_multimodal_industry(args):
        from .selfmodel import multimodal_industry as mi
        query = str(args.get("query") or "").strip()
        if not query:
            query = "分析图像/语音中的行业信息"
        images = args.get("images") or []
        audios = args.get("audios") or []
        if isinstance(images, str):
            images = [images]
        if isinstance(audios, str):
            audios = [audios]
        return mi.fuse_expert_brief(query, images=images, audios=audios,
                                    country=str(args.get("country") or ""))

    reg.register("get_time", "获取当前本地时间（可选 IANA 时区）",
                 {"type": "object", "properties": {"timezone": {"type": "string"}}}, tool_time)
    reg.register("weather_now", "查询城市实时天气（Open-Meteo，无密钥；失败时不编造温度）",
                 {"type": "object", "properties": {"city": {"type": "string", "description": "城市名，如 喀山/北京"}}}, tool_weather_now)
    reg.register("write_code", "按任务写代码（自研 selfcode 模板合成 + AST 语法校验，支持 python/bash/javascript）",
                 {"type": "object", "properties": {"task": {"type": "string"},
                                                    "language": {"type": "string", "enum": ["python", "bash", "javascript"]},
                                                    "name": {"type": "string"}}, "required": ["task"]}, tool_write_code)
    reg.register("computer_use", "操作本机电脑：点击/双击/右键/拖动/滚动/输入文字/按键/打开应用/等待/停止；默认预演，真实输入需 execute=true，启动应用需 approved=true",
                 {"type": "object", "properties": {"text": {"type": "string"},
                                                    "execute": {"type": "boolean"},
                                                    "approved": {"type": "boolean"},
                                                    "pause_file": {"type": "string"}}, "required": ["text"]}, tool_computer_use)
    reg.register("industry_brief", "青龙全球行业专家：按问题路由 30 个行业，输出价值链/KPI/风险/合规/分析步骤（不编造实时数据）",
                 {"type": "object", "properties": {"query": {"type": "string"},
                                                    "country": {"type": "string"}}, "required": ["query"]}, tool_industry_brief)
    reg.register("multimodal_industry", "多模态行业分析：融合图像视觉/ OCR、语音转写与行业专家路由",
                 {"type": "object", "properties": {"query": {"type": "string"},
                                                    "images": {"type": "array", "items": {"type": "string"}},
                                                    "audios": {"type": "array", "items": {"type": "string"}},
                                                    "country": {"type": "string"}}}, tool_multimodal_industry)
    reg.register("calculate", "计算数学表达式，支持 sqrt/sin/cos/log/pi 等",
                 {"type": "object", "properties": {"expression": {"type": "string"}},
                  "required": ["expression"]}, tool_calc)
    reg.register("read_file", "读取工作区内的文本文件",
                 {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}, tool_read_file)
    reg.register("write_file", "写入/覆盖工作区内的文本文件",
                 {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                  "required": ["path", "content"]}, tool_write_file)
    reg.register("list_dir", "列出工作区内目录内容",
                 {"type": "object", "properties": {"path": {"type": "string"}}}, tool_list_dir)
    reg.register("search_files", "在工作区文本文件中搜索关键词",
                 {"type": "object", "properties": {"query": {"type": "string"},
                                                    "limit": {"type": "integer"}}, "required": ["query"]}, tool_search_files)
    reg.register("remember", "把一条信息写入 AmikaNG 长期记忆库",
                 {"type": "object", "properties": {"content": {"type": "string"}, "title": {"type": "string"},
                                                    "kind": {"type": "string"}}, "required": ["content"]}, tool_remember)
    reg.register("recall", "从长期记忆库检索相关记忆",
                 {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer"}}}, tool_recall)
    reg.register("vision_describe", "查看当前屏幕或摄像头画面并给出描述",
                 {"type": "object", "properties": {"source": {"type": "string", "enum": ["screen", "camera"]},
                                                    "image_path": {"type": "string"}}}, tool_vision)
    reg.register("image_analyze", "自研图文视觉分析：识别空白图/文字图/绘画插画/照片，支持 PNG/BMP/JPEG/GIF/PPM、多语言文字区域检测与可选 OCR",
                 {"type": "object", "properties": {"image_path": {"type": "string", "description": "本地路径/URL/data URL/base64"},
                                                    "ocr": {"type": "boolean"}, "ocr_langs": {"type": "array", "items": {"type": "string"}}},
                  "required": ["image_path"]}, tool_image_analyze)
    reg.register("speak", "使用自研 Windows 原生 TTS 合成并可选播放语音",
                 {"type": "object", "properties": {"text": {"type": "string"}, "lang": {"type": "string"},
                                                    "play": {"type": "boolean"}}, "required": ["text"]}, tool_speak)
    reg.register("longdoc_status", "查看本地长文库状态（已导入文档数、块数、字数）",
                 {"type": "object", "properties": {}}, tool_longdoc_status)
    reg.register("longdoc_import", "把工作区内的文档（pdf/docx/txt/md/html/epub）导入长文库并分块索引",
                 {"type": "object", "properties": {"path": {"type": "string"}, "title": {"type": "string"}},
                  "required": ["path"]}, tool_longdoc_import)
    reg.register("longdoc_search", "在已导入的长文库中检索相关原文块（hybrid=BM25+向量 / bm25 / vector）",
                 {"type": "object", "properties": {"query": {"type": "string"}, "doc_id": {"type": "string"},
                                                    "top_k": {"type": "integer"},
                                                    "mode": {"type": "string", "enum": ["hybrid", "bm25", "vector"]}},
                  "required": ["query"]}, tool_longdoc_search)
    reg.register("longdoc_ask", "基于已导入的长文档检索并回答问题，返回带编号引用的答案",
                 {"type": "object", "properties": {"question": {"type": "string"}, "doc_id": {"type": "string"},
                                                    "top_k": {"type": "integer"}}, "required": ["question"]}, tool_longdoc_ask)
    reg.register("longdoc_summarize", "对已导入的长文档做分段摘要（map-reduce）",
                 {"type": "object", "properties": {"doc_id": {"type": "string"},
                                                    "max_chars": {"type": "integer"}}, "required": ["doc_id"]}, tool_longdoc_summarize)
    reg.register("longdoc_write", "按大纲分段生成长文，可引用已导入文档，可保存为 Markdown 到工作区",
                 {"type": "object", "properties": {"topic": {"type": "string"}, "sections": {"type": "integer"},
                                                    "target_chars": {"type": "integer"}, "doc_id": {"type": "string"},
                                                    "out_path": {"type": "string"}}, "required": ["topic"]}, tool_longdoc_write)
    def _coding_library():
        from . import coding_skills as cs
        return cs, cs.library_from_config(config)

    def tool_coding_skills_list(args):
        try:
            cs, lib = _coding_library()
            cat = args.get("category")
            q = str(args.get("query") or "").strip()
            skills = lib.search(q, 20) if q else [s.to_dict() for s in lib.list_skills(cat)]
            return {"ok": True, "count": len(skills), "categories": lib.categories(), "skills": skills}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_coding_skill_get(args):
        try:
            cs, lib = _coding_library()
            name = str(args.get("name") or "").strip()
            if not name:
                raise AgentError("name 为空")
            include_refs = bool(args.get("include_refs", False))
            max_chars = min(24000, max(1000, int(args.get("max_chars") or 8000)))
            return {"ok": True, **lib.render(name, include_refs=include_refs, max_chars=max_chars)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_coding_skill_search(args):
        try:
            cs, lib = _coding_library()
            query = str(args.get("query") or "").strip()
            if not query:
                raise AgentError("query 为空")
            k = min(20, max(1, int(args.get("top_k") or 5)))
            return {"ok": True, "query": query, "results": lib.search(query, k)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_coding_project_setup(args):
        try:
            cs, lib = _coding_library()
            p = _path(args.get("path") or ".")
            tracker = str(args.get("tracker") or "local").strip().lower()
            labels = args.get("labels") if isinstance(args.get("labels"), dict) else None
            layout = str(args.get("layout") or "single")
            res = cs.setup_project(p, tracker=tracker, labels=labels, layout=layout, force=bool(args.get("force")))
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("coding_skills_list", "列出/检索内置的 Matt Pocock 编程技能库（tdd、diagnose、to-prd、to-issues 等）",
                 {"type": "object", "properties": {"category": {"type": "string"},
                                                    "query": {"type": "string"}}}, tool_coding_skills_list)
    reg.register("coding_skill_get", "读取某个编程技能的完整流程（工程师技能：tdd/diagnose/to-prd/to-issues/triage 等）",
                 {"type": "object", "properties": {"name": {"type": "string"},
                                                    "include_refs": {"type": "boolean"},
                                                    "max_chars": {"type": "integer"}}, "required": ["name"]},
                 tool_coding_skill_get)
    reg.register("coding_skill_search", "按任务描述检索最相关的编程技能（中英文关键词）",
                 {"type": "object", "properties": {"query": {"type": "string"},
                                                    "top_k": {"type": "integer"}}, "required": ["query"]},
                 tool_coding_skill_search)
    reg.register("coding_project_setup", "在当前工作区目录初始化编程技能所需配置：docs/agents/*.md 与 AGENTS.md 的 Agent skills 区块",
                 {"type": "object", "properties": {"path": {"type": "string"},
                                                    "tracker": {"type": "string", "enum": ["local", "github", "gitlab"]},
                                                    "layout": {"type": "string", "enum": ["single", "multi"]},
                                                    "labels": {"type": "object"},
                                                    "force": {"type": "boolean"}}}, tool_coding_project_setup)
    def tool_skill_registry_search(args):
        try:
            from . import coding_skills as cs
            q = str(args.get("query") or "").strip()
            if not q:
                raise AgentError("query 为空")
            return {"ok": True, **cs.registry_search(q, limit=int(args.get("limit") or 8))}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_skill_install(args):
        try:
            from . import coding_skills as cs
            source = str(args.get("source") or "").strip()
            if not source:
                raise AgentError("source 为空（owner/repo）")
            res = cs.install_skill(source, skill_id=str(args.get("skill_id") or ""), dest=args.get("dest") or None,
                                   force=bool(args.get("force")), config=config)
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_creative_status(args):
        try:
            from . import design_studio, image_gen, inkos_story, voice_studio
            mods = {}
            for nm, fn in (("image_gen", image_gen.status), ("voice_studio", voice_studio.status),
                           ("design_studio", design_studio.status), ("story", inkos_story.status)):
                try:
                    mods[nm] = fn(config)
                except Exception as exc:
                    mods[nm] = {"error": f"{type(exc).__name__}: {exc}"}
            return {"ok": True, "modules": mods}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_image_generate(args):
        try:
            from . import image_gen
            prompt = str(args.get("prompt") or "").strip()
            if not prompt:
                raise AgentError("prompt 为空")
            res = image_gen.generate_images(prompt, count=int(args.get("count") or args.get("n") or 1),
                                            size=args.get("size") or None, provider=args.get("provider") or None,
                                            model=args.get("model") or None, config=config,
                                            name=args.get("name") or None)
            return {"ok": True, **{k: v for k, v in res.items() if k != "prompt"}, "prompt": prompt}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_image_generate_batch(args):
        try:
            from . import image_gen
            prompts = args.get("prompts")
            if isinstance(prompts, str):
                prompts = [x.strip() for x in prompts.splitlines() if x.strip()]
            if not isinstance(prompts, list) or not prompts:
                raise AgentError("prompts 需要是非空字符串数组")
            res = image_gen.generate_batch([str(x) for x in prompts], config=config,
                                           provider=args.get("provider") or None,
                                           size=args.get("size") or None, model=args.get("model") or None)
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_image_edit(args):
        try:
            from . import image_gen
            prompt = str(args.get("prompt") or "").strip()
            image_path = str(args.get("image_path") or "").strip()
            if not prompt or not image_path:
                raise AgentError("prompt 与 image_path 均为必填")
            p = _path(image_path)
            res = image_gen.edit_image(prompt, p, count=int(args.get("count") or 1), size=args.get("size") or None,
                                       provider=args.get("provider") or None, model=args.get("model") or None,
                                       config=config)
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_voice_speak(args):
        try:
            from . import voice_studio
            text = str(args.get("text") or "").strip()
            if not text:
                raise AgentError("text 为空")
            out = args.get("out_path")
            out_path = str(_path(out)) if out else None
            info = voice_studio.synthesize(text, voice=args.get("voice") or None, model=args.get("model") or None,
                                           lang=str(args.get("lang") or "zh-CN"),
                                           backend=str(args.get("backend") or "auto"), out_path=out_path,
                                           config=config)
            return info
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_voice_transcribe(args):
        try:
            from . import voice_studio
            audio_path = str(args.get("audio_path") or "").strip()
            if not audio_path:
                raise AgentError("audio_path 为空")
            return voice_studio.transcribe(_path(audio_path), language=args.get("language") or None,
                                           backend=str(args.get("backend") or "auto"), config=config)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_design_guide(args):
        try:
            from . import design_studio
            kind = str(args.get("kind") or "web").strip().lower()
            max_chars = min(20000, max(1000, int(args.get("max_chars") or 14000)))
            res = design_studio.design_guide(kind, include_skill=bool(args.get("include_skill", True)), max_chars=max_chars)
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_design_scaffold(args):
        try:
            from . import design_studio
            name = str(args.get("name") or "").strip()
            if not name:
                raise AgentError("name 为空")
            res = design_studio.scaffold_project(name, kind=args.get("kind") or None,
                                                 width=int(args["width"]) if args.get("width") else None,
                                                 height=int(args["height"]) if args.get("height") else None,
                                                 title=args.get("title") or None, config=config,
                                                 force=bool(args.get("force")))
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_design_lint(args):
        try:
            from . import design_studio
            if args.get("project"):
                return design_studio.lint_project(str(args.get("project")), config=config)
            if args.get("path"):
                return design_studio.lint_html(_path(args.get("path")), kind=args.get("kind") or None)
            if args.get("html"):
                return design_studio.lint_html(str(args.get("html")), kind=args.get("kind") or None)
            raise AgentError("需要 project、path 或 html")
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def _story_cfg():
        cfg = dict(config or {})
        if router is not None:
            cfg["_router_override"] = router
        return cfg

    def tool_story_list(args):
        try:
            from . import inkos_story
            return {"ok": True, "projects": inkos_story.list_projects(config)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_story_create(args):
        try:
            from . import inkos_story
            res = inkos_story.create_project(
                str(args.get("title") or ""), genre=str(args.get("genre") or ""), premise=str(args.get("premise") or ""),
                target_chapters=int(args.get("target_chapters") or 10),
                target_chars=int(args["target_chars"]) if args.get("target_chars") else None,
                config=config, force=bool(args.get("force")))
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_story_outline(args):
        try:
            from . import inkos_story
            name = str(args.get("name") or "").strip()
            if not name:
                raise AgentError("name 为空")
            return inkos_story.plan_outline(name, chapters=int(args["chapters"]) if args.get("chapters") else None,
                                            config=_story_cfg(), force=bool(args.get("force")))
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_story_write(args):
        try:
            from . import inkos_story
            name = str(args.get("name") or "").strip()
            if not name:
                raise AgentError("name 为空")
            return inkos_story.write_chapter(name, int(args["number"]) if args.get("number") else None,
                                             instructions=str(args.get("instructions") or ""),
                                             config=_story_cfg(),
                                             word_count=int(args["word_count"]) if args.get("word_count") else None)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_story_review(args):
        try:
            from . import inkos_story
            name = str(args.get("name") or "").strip()
            if not name or not args.get("number"):
                raise AgentError("name 与 number 必填")
            return inkos_story.review_chapter(name, int(args["number"]), focus=str(args.get("focus") or ""),
                                              config=_story_cfg())
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_story_rewrite(args):
        try:
            from . import inkos_story
            name = str(args.get("name") or "").strip()
            if not name or not args.get("number"):
                raise AgentError("name 与 number 必填")
            return inkos_story.rewrite_chapter(name, int(args["number"]),
                                               instructions=str(args.get("instructions") or ""), config=_story_cfg(),
                                               word_count=int(args["word_count"]) if args.get("word_count") else None)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_story_export(args):
        try:
            from . import inkos_story
            name = str(args.get("name") or "").strip()
            if not name:
                raise AgentError("name 为空")
            out = str(_path(args["output"])) if args.get("output") else None
            return inkos_story.export_story(name, fmt=str(args.get("fmt") or "txt"), output=out,
                                            include_outline=bool(args.get("include_outline")), config=config)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("skill_registry_search", "在 skills.sh 注册表搜索可安装的第三方 Agent 技能（find-skills 能力）",
                 {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                  "required": ["query"]}, tool_skill_registry_search)
    reg.register("skill_install", "从 GitHub 仓库安装某个 Agent 技能（定位 SKILL.md 目录并下载到本机技能目录）",
                 {"type": "object", "properties": {"source": {"type": "string"}, "skill_id": {"type": "string"},
                                                    "force": {"type": "boolean"}}, "required": ["source"]},
                 tool_skill_install)
    reg.register("creative_status", "查看 0.9 创作能力包状态：图像生成、语音工作室、设计工作台、故事创作",
                 {"type": "object", "properties": {}}, tool_creative_status)
    reg.register("image_generate", "用配置的图像服务生成图片（OpenAI 兼容/Gemini/ComfyUI/mock），保存到本地并返回文件路径",
                 {"type": "object", "properties": {"prompt": {"type": "string"}, "n": {"type": "integer"},
                                                    "count": {"type": "integer"}, "size": {"type": "string"},
                                                    "provider": {"type": "string"}, "model": {"type": "string"},
                                                    "name": {"type": "string"}}, "required": ["prompt"]},
                 tool_image_generate)
    reg.register("image_generate_batch", "按多条提示词批量生成一组图片（每条一个提示词，单条失败不影响其他）",
                 {"type": "object", "properties": {"prompts": {"type": "array", "items": {"type": "string"}},
                                                    "size": {"type": "string"}, "provider": {"type": "string"},
                                                    "model": {"type": "string"}}, "required": ["prompts"]},
                 tool_image_generate_batch)
    reg.register("image_edit", "用工作区里的参考图片按提示词改图（OpenAI /images/edits 或 Gemini 参考图）",
                 {"type": "object", "properties": {"prompt": {"type": "string"}, "image_path": {"type": "string"},
                                                    "count": {"type": "integer"}, "size": {"type": "string"},
                                                    "provider": {"type": "string"}, "model": {"type": "string"}},
                  "required": ["prompt", "image_path"]}, tool_image_edit)
    reg.register("voice_speak", "语音合成/配音：优先用本地 VoiceStudio（克隆/设计声音），不可达自动回退自研 TTS",
                 {"type": "object", "properties": {"text": {"type": "string"}, "voice": {"type": "string"},
                                                    "lang": {"type": "string"}, "backend": {"type": "string",
                                                    "enum": ["auto", "voicestudio", "local"]},
                                                    "out_path": {"type": "string"}}, "required": ["text"]},
                 tool_voice_speak)
    reg.register("voice_transcribe", "转写工作区里的音频文件（wav/mp3 等）：优先 VoiceStudio，不可达回退 whisper.cpp",
                 {"type": "object", "properties": {"audio_path": {"type": "string"}, "language": {"type": "string"},
                                                    "backend": {"type": "string", "enum": ["auto", "voicestudio", "local"]}},
                  "required": ["audio_path"]}, tool_voice_transcribe)
    reg.register("design_guide", "读取随程序内置的 ui-design 设计规范（按界面类型：web/app/tablet/poster/bigscreen/diagram/slides 等）",
                 {"type": "object", "properties": {"kind": {"type": "string"}, "include_skill": {"type": "boolean"},
                                                    "max_chars": {"type": "integer"}}}, tool_design_guide)
    reg.register("design_scaffold", "创建 HTML/CSS 设计工程脚手架（tokens.css/app.css/index.html + 设计类型元数据）",
                 {"type": "object", "properties": {"name": {"type": "string"}, "kind": {"type": "string"},
                                                    "width": {"type": "integer"}, "height": {"type": "integer"},
                                                    "title": {"type": "string"}, "force": {"type": "boolean"}},
                  "required": ["name"]}, tool_design_scaffold)
    reg.register("design_lint", "对设计工程或 HTML 文件做静态检查（结构错误、可访问性、外链/隐私/占位图告警）",
                 {"type": "object", "properties": {"project": {"type": "string"}, "path": {"type": "string"},
                                                    "html": {"type": "string"}, "kind": {"type": "string"}}},
                 tool_design_lint)
    reg.register("story_list", "列出本地故事/小说创作项目及章节进度",
                 {"type": "object", "properties": {}}, tool_story_list)
    reg.register("story_create", "创建故事项目（标题/类型/梗概/目标章数），生成大纲、文风规则与章节目录",
                 {"type": "object", "properties": {"title": {"type": "string"}, "genre": {"type": "string"},
                                                    "premise": {"type": "string"}, "target_chapters": {"type": "integer"},
                                                    "target_chars": {"type": "integer"}, "force": {"type": "boolean"}},
                  "required": ["title"]}, tool_story_create)
    reg.register("story_outline", "调用当前大模型为故事项目生成/重生成 Markdown 分章大纲",
                 {"type": "object", "properties": {"name": {"type": "string"}, "chapters": {"type": "integer"},
                                                    "force": {"type": "boolean"}}, "required": ["name"]},
                 tool_story_outline)
    reg.register("story_write", "写下一章（或指定章号）：自动带入大纲、前情摘要、最近正文、文风规则调用大模型生成整章",
                 {"type": "object", "properties": {"name": {"type": "string"}, "number": {"type": "integer"},
                                                    "instructions": {"type": "string"}, "word_count": {"type": "integer"}},
                  "required": ["name"]}, tool_story_write)
    reg.register("story_review", "审稿指定章节：返回 0-100 评分与可执行修改意见，并保存到 reviews/",
                 {"type": "object", "properties": {"name": {"type": "string"}, "number": {"type": "integer"},
                                                    "focus": {"type": "string"}}, "required": ["name", "number"]},
                 tool_story_review)
    reg.register("story_rewrite", "按修改意见重写指定章节（原章节备份到 chapters/.backup/）",
                 {"type": "object", "properties": {"name": {"type": "string"}, "number": {"type": "integer"},
                                                    "instructions": {"type": "string"}, "word_count": {"type": "integer"}},
                  "required": ["name", "number"]}, tool_story_rewrite)
    reg.register("story_export", "把故事项目已写章节合并导出为 txt 或 md",
                 {"type": "object", "properties": {"name": {"type": "string"}, "fmt": {"type": "string", "enum": ["txt", "md"]},
                                                    "output": {"type": "string"}, "include_outline": {"type": "boolean"}},
                  "required": ["name"]}, tool_story_export)
    def tool_cad_status(args):
        try:
            from . import cad_viewer
            return {"ok": True, **cad_viewer.status(config)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_cad_read(args):
        try:
            from . import cad_viewer
            path = str(args.get("path") or "").strip()
            if not path:
                raise AgentError("path 为空")
            p = str(_path(path))
            action = str(args.get("action") or "summary").lower()
            if action == "summary":
                res = cad_viewer.summary(p, config)
            elif action == "readout":
                res = cad_viewer.readout(p, limit=int(args.get("limit") or 200), config=config)
            elif action == "layers":
                res = cad_viewer.layers(p, include_all=bool(args.get("all")), config=config)
            elif action == "blocks":
                res = cad_viewer.blocks(p, min_ref=int(args.get("min_ref") or 0), limit=int(args.get("limit") or 100), config=config)
            elif action == "text":
                res = cad_viewer.text_info(p, find=str(args.get("find") or ""), layer=str(args.get("layer") or ""),
                                           limit=int(args.get("limit") or 50), config=config)
            elif action == "stats":
                res = cad_viewer.get_stats(p, config)
            else:
                raise AgentError("action 仅支持 summary/readout/layers/blocks/text/stats")
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_cad_measure(args):
        try:
            from . import cad_viewer
            return cad_viewer.measure(str(args.get("kind") or ""), args.get("points"))
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_cad_compare(args):
        try:
            from . import cad_viewer
            b = str(args.get("base") or "").strip()
            t = str(args.get("target") or "").strip()
            if not b or not t:
                raise AgentError("base 与 target 必填（图纸路径）")
            return cad_viewer.compare(_path(b), _path(t), config,
                                      tolerance=float(args.get("tolerance") if args.get("tolerance") is not None else 0.001),
                                      max_changes=int(args.get("max_changes") or 200))
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_cad_export(args):
        try:
            from . import cad_viewer
            path = str(args.get("path") or "").strip()
            if not path:
                raise AgentError("path 为空")
            out = str(_path(args["out"])) if args.get("out") else None
            return cad_viewer.export_drawing(_path(path), fmt=str(args.get("format") or "json"), out=out, config=config)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("cad_status", "查看 CAD 图纸模块状态：原生 DXF 能力、本机 CADViewer 服务、Node Skill/上游仓库是否就绪",
                 {"type": "object", "properties": {}}, tool_cad_status)
    reg.register("cad_read", "读取工作区内的 DWG/DXF 图纸：概要/全量读出/图层/图块/文字/原始统计",
                 {"type": "object", "properties": {"path": {"type": "string"},
                                                    "action": {"type": "string", "enum": ["summary", "readout", "layers", "blocks", "text", "stats"]},
                                                    "find": {"type": "string"}, "layer": {"type": "string"},
                                                    "all": {"type": "boolean"}, "min_ref": {"type": "integer"},
                                                    "limit": {"type": "integer"}}, "required": ["path"]}, tool_cad_read)
    reg.register("cad_measure", "图纸单位几何测量：distance/length/area/angle/radius，points 为 \"x,y;x,y\" 坐标串",
                 {"type": "object", "properties": {"kind": {"type": "string", "enum": ["distance", "length", "area", "angle", "radius"]},
                                                    "points": {"type": "string"}}, "required": ["kind", "points"]},
                 tool_cad_measure)
    reg.register("cad_compare", "对比两份图纸（旧图 base → 新图 target）的实体级差异：新增/删除/修改",
                 {"type": "object", "properties": {"base": {"type": "string"}, "target": {"type": "string"},
                                                    "tolerance": {"type": "number"}, "max_changes": {"type": "integer"}},
                  "required": ["base", "target"]}, tool_cad_compare)
    reg.register("cad_export", "导出图纸：json（全量读出）/ svg（原生渲染）/ dxf（副本）；png/pdf 需配置上游 Node Skill",
                 {"type": "object", "properties": {"path": {"type": "string"},
                                                    "format": {"type": "string", "enum": ["json", "svg", "dxf", "png", "pdf"]},
                                                    "out": {"type": "string"}}, "required": ["path"]}, tool_cad_export)
    # ---------------------------------------------------------------- 0.15.0 本机软件 / 内容生成 / 商业 / DSH 技能市场
    def tool_apps_list(args):
        try:
            from . import localapps as la
            apps = la.discover_apps(config=config, refresh=bool(args.get("refresh")))
            q = str(args.get("filter") or "").strip().lower()
            if q:
                apps = [a for a in apps if q in (str(a.get("name")) + " " + str(a.get("id")) + " " + str(a.get("exe"))).lower()]
            if args.get("category"):
                apps = [a for a in apps if a.get("category") == args["category"]]
            limit = int(args.get("limit") or 40)
            return {"ok": True, "total": len(apps), "apps": apps[:limit], "missing_installable": la.missing_summary(config, limit=12)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_app_launch(args):
        try:
            from . import localapps as la
            name = str(args.get("name") or "").strip()
            if not name:
                raise AgentError("name 为空：要启动的软件名或可执行文件路径")
            files = args.get("files") if isinstance(args.get("files"), list) else None
            return la.launch_app(name, args=args.get("args") if isinstance(args.get("args"), list) else None,
                                 files=files, config=config, auto_install=bool(args.get("auto_install")))
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_app_install(args):
        try:
            from . import localapps as la
            name = str(args.get("name") or "").strip()
            if not name:
                raise AgentError("name 为空：要安装的软件名")
            return la.install_app(name, method=str(args.get("method") or "auto"), config=config)
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_make_document(args):
        try:
            from . import maker
            kind = str(args.get("kind") or "docx")
            prompt = str(args.get("prompt") or "").strip()
            out = str(_path(args["out"])) if args.get("out") else None
            if not prompt and not args.get("spec"):
                raise AgentError("prompt 为空：要生成什么内容")
            if args.get("spec") and isinstance(args["spec"], dict):
                res = maker.make_from_spec(kind, args["spec"], out=out, config=config)
            elif router is not None:
                res = maker.make_from_prompt(kind, prompt, router, out=out, config=config)
            else:
                res = maker.make(kind, prompt, out=out, config=config)
            res.pop("opened", None)
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_business_calc(args):
        try:
            from . import business as biz
            return {"ok": True, "result": biz.calc(str(args.get("mode") or ""), args.get("args") if isinstance(args.get("args"), dict) else {})}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_ledger(args):
        from . import business as biz
        led = None
        try:
            led = biz.ledger_from_config(config)
            a = args.get("args") if isinstance(args.get("args"), dict) else {}
            act = str(args.get("action") or "report").lower()
            if act == "report":
                return {"ok": True, "report": led.report(start=a.get("start"), end=a.get("end"))}
            if act == "products":
                return {"ok": True, "products": led.list_products()}
            if act == "customers":
                return {"ok": True, "customers": led.list_customers()}
            if act == "add_product":
                return {"ok": True, "id": led.add_product(a.get("sku"), a.get("name"), price=a.get("price", 0),
                                                          unit_cost=a.get("unit_cost", 0), stock=a.get("stock", 0))}
            if act == "add_customer":
                return {"ok": True, "id": led.add_customer(a.get("name"), phone=a.get("phone", ""), note=a.get("note", ""))}
            if act == "add_order":
                items = [(it.get("sku") or it.get("name"), it.get("qty", 1), it.get("price")) if isinstance(it, dict) else it for it in (a.get("items") or [])]
                return {"ok": True, **led.add_order(a.get("customer"), items, note=a.get("note", ""), paid=bool(a.get("paid", True)))}
            if act == "restock":
                return {"ok": True, **led.restock(a.get("sku"), a.get("qty"), unit_cost=a.get("unit_cost"))}
            if act == "add_transaction":
                return {"ok": True, **led.add_transaction(a.get("kind"), a.get("amount"), category=a.get("category", ""), note=a.get("note", ""))}
            if act == "pay":
                return {"ok": True, **led.mark_paid(int(a.get("order_id")))}
            raise AgentError("action 仅支持 report/products/customers/add_product/add_customer/add_order/restock/add_transaction/pay")
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            if led is not None:
                led.close()

    def tool_hub_search(args):
        try:
            from . import plugin_hub as hub
            res = hub.search(str(args.get("query") or ""), category=args.get("category"),
                             limit=int(args.get("limit") or 8), sort=str(args.get("sort") or "stars"), config=config)
            for r in res["results"]:
                r["native"] = hub.native_advice(r).get("native")
            return {"ok": True, **res}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_hub_cover(args):
        try:
            from . import plugin_hub as hub
            return {"ok": True, "categories": hub.cover(config)}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def tool_hub_import(args):
        try:
            from . import plugin_hub as hub
            slug = str(args.get("slug") or "").strip()
            if not slug:
                raise AgentError("slug 为空：要吸收的 DSH 插件名")
            return hub.import_skill(slug, config=config, force=bool(args.get("force")))
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("apps_list", "探测本机已安装软件（注册表/PATH/常见目录+内置目录），可按关键词或分类过滤，并列出可自动安装的缺失软件",
                 {"type": "object", "properties": {"filter": {"type": "string"}, "category": {"type": "string"},
                                                    "limit": {"type": "integer"}, "refresh": {"type": "boolean"}}},
                 tool_apps_list)
    reg.register("app_launch", "启动本机软件（可带参数与要打开的文件）；auto_install=true 时未安装会先自动安装",
                 {"type": "object", "properties": {"name": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}},
                                                    "files": {"type": "array", "items": {"type": "string"}},
                                                    "auto_install": {"type": "boolean"}}, "required": ["name"]}, tool_app_launch)
    reg.register("app_install", "自动安装本机缺失软件（winget/choco），装完复查是否可用",
                 {"type": "object", "properties": {"name": {"type": "string"}, "method": {"type": "string", "enum": ["auto", "winget", "choco"]}},
                  "required": ["name"]}, tool_app_install)
    reg.register("make_document", "自研内容生成：按一句话需求生成 docx/xlsx/pptx/pdf/svg/md/html 文件（不依赖 Office）",
                 {"type": "object", "properties": {"kind": {"type": "string", "enum": ["docx", "xlsx", "pptx", "pdf", "svg", "md", "html"]},
                                                    "prompt": {"type": "string"}, "out": {"type": "string"}},
                  "required": ["kind", "prompt"]}, tool_make_document)
    reg.register("business_calc", "商业测算：mode=breakeven/unit/pricing/cashflow/projection/market，args 传参数（如 price/unit_cost/units/fixed_costs）",
                 {"type": "object", "properties": {"mode": {"type": "string"}, "args": {"type": "object"}}, "required": ["mode"]}, tool_business_calc)
    reg.register("ledger", "生意经营台账：action=report/products/customers/add_product/add_customer/add_order/restock/add_transaction/pay",
                 {"type": "object", "properties": {"action": {"type": "string"}, "args": {"type": "object"}}, "required": ["action"]}, tool_ledger)
    def tool_business_proactive(args):
        try:
            from . import business_proactive as bp
            action = str(args.get("action") or "scan").strip().lower()
            if action in ("scan", "机会", "扫描"):
                return bp.scan(config)
            if action in ("plan", "日报", "计划"):
                return bp.build_daily_plan(config, write=bool(args.get("write", True)))
            if action in ("autopilot", "自动", "自动运营"):
                return bp.autopilot(config, execute=bool(args.get("execute")),
                                    confirm=bool(args.get("confirm")), write=bool(args.get("write", True)))
            return {"ok": False, "error": f"未知主动经营动作：{action}"}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("business_proactive",
                 "主动做生意：扫描经营台账（低库存/应收/毛利/营销/客户回访/现金流）→ 生成行动清单与文案草稿；"
                 "action=scan 只扫描，plan 生成日报，autopilot 自动生成并可按配置执行安全补货（execute+confirm 才可补货）",
                 {"type": "object", "properties": {"action": {"type": "string"}, "execute": {"type": "boolean"},
                                                    "confirm": {"type": "boolean"}, "write": {"type": "boolean"}}}, tool_business_proactive)
    reg.register("hub_search", "搜索 DSH 插件市场（dsh-plugin.org 目录）并给出 AmikaNG 原生对应能力",
                 {"type": "object", "properties": {"query": {"type": "string"}, "category": {"type": "string"},
                                                    "limit": {"type": "integer"}, "sort": {"type": "string"}}}, tool_hub_search)
    reg.register("hub_cover", "查看 DSH 插件市场 11 大类能力与 AmikaNG 自研原生模块的覆盖对照",
                 {"type": "object", "properties": {}}, tool_hub_cover)
    reg.register("hub_import", "把 DSH 市场里的技能型插件（含 SKILL.md）吸收进 AmikaNG 自研技能库（只取技能定义文本，不执行 JS）",
                 {"type": "object", "properties": {"slug": {"type": "string"}, "force": {"type": "boolean"}}, "required": ["slug"]}, tool_hub_import)
    def tool_system_control(args):
        try:
            from . import syscontrol
            action = str(args.get("action") or "").strip()
            if not action:
                raise AgentError("action 为空")
            params = args.get("params") if isinstance(args.get("params"), dict) else {}
            for k, v in args.items():
                if k not in ("action", "params", "dry_run") and v is not None:
                    params.setdefault(k, v)
            return syscontrol.perform(action, params, config=config, dry_run=bool(args.get("dry_run")))
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("system_control",
                 "控制电脑与操作系统（跨平台）：info=系统信息；list_processes=查看进程；kill_process=结束进程(confirm=true)；"
                 "run_command=执行系统命令(需配置 allow_shell=true 且 confirm=true)；open/launch=打开路径或应用；"
                 "clipboard=get/set 剪贴板；volume=get/set/mute/unmute/up/down；brightness=get/set；"
                 "power=lock/sleep/hibernate/shutdown/restart/logout(非锁屏需 confirm=true)；service=list/status/start/stop/restart(变更需 confirm=true)",
                 {"type": "object", "properties": {
                     "action": {"type": "string", "enum": ["info", "list_processes", "kill_process", "run_command",
                                                            "open", "launch", "clipboard", "volume", "brightness",
                                                            "power", "service"]},
                     "params": {"type": "object", "description": "动作参数，如 {op, level, pid, name, command, target, text, confirm, force, delay_s, limit, sort}"},
                     "confirm": {"type": "boolean"}, "dry_run": {"type": "boolean"}},
                  "required": ["action"]}, tool_system_control)
    def tool_latex_math(args):
        try:
            from . import latex_engine as LE
            tex = str(args.get("tex") or args.get("formula") or "").strip()
            if not tex:
                return {"ok": False, "error": "tex 公式为空"}
            lx = dict(config.get("latex") or {})
            out_dir = Path(str(args.get("out_dir") or lx.get("out_dir") or "data/latex")).expanduser()
            out_dir.mkdir(parents=True, exist_ok=True)
            out = Path(str(args.get("out"))).expanduser() if args.get("out") else out_dir / f"formula_{int(time.time())}.svg"
            if out.suffix.lower() != ".svg":
                out = out.with_suffix(".svg")
            out.parent.mkdir(parents=True, exist_ok=True)
            svg = LE.render_math_svg(tex, font_size=float(args.get("font_size") or lx.get("font_size") or 22))
            out.write_text(svg, encoding="utf-8")
            return {"ok": True, "out_path": str(out), "chars": len(svg),
                    "dimensions": LE.math_dimensions(tex, font_size=float(args.get("font_size") or 22))}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("latex_math", "自研 LaTeX 数学排版：把 LaTeX 公式渲染为矢量 SVG 文件（纯标准库，无需 TeX Live）",
                 {"type": "object", "properties": {"tex": {"type": "string", "description": "LaTeX 数学公式"},
                                                    "out": {"type": "string"}, "out_dir": {"type": "string"},
                                                    "font_size": {"type": "number"}}, "required": ["tex"]}, tool_latex_math)

    def tool_latex_compile(args):
        try:
            from . import latex_engine as LE
            lx = dict(config.get("latex") or {})
            src = args.get("source") or args.get("text") or ""
            if args.get("file"):
                p = Path(str(args.get("file"))).expanduser()
                src = p.read_text(encoding="utf-8", errors="replace")
            if not str(src).strip():
                return {"ok": False, "error": "source/file 为空"}
            out_dir = Path(str(args.get("out_dir") or lx.get("out_dir") or "data/latex")).expanduser()
            out = args.get("out") or str(out_dir / f"document_{int(time.time())}.html")
            res = LE.compile_document(str(src), out_path=str(out), title=args.get("title"),
                                      font_size=float(args.get("font_size") or lx.get("font_size") or 20))
            res.pop("html", None)
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    reg.register("latex_compile", "自研 LaTeX/Markdown 文档排版：把 LaTeX 子集或 Markdown+数学公式编译为独立 HTML（含矢量公式，无需 TeX Live）",
                 {"type": "object", "properties": {"source": {"type": "string"}, "file": {"type": "string"},
                                                    "out": {"type": "string"}, "out_dir": {"type": "string"},
                                                    "title": {"type": "string"}, "font_size": {"type": "number"}}}, tool_latex_compile)

    sc_cfg = dict(config.get("sciverse") or {})

    def _sc_timeout(args):
        try:
            t = float(args.get("timeout_s") or sc_cfg.get("timeout_s") or 30.0)
        except (TypeError, ValueError):
            t = 30.0
        return max(5.0, min(t, 120.0))

    def tool_sciverse_search(args):
        from . import sciverse as sv
        query = str(args.get("query") or "").strip()
        if not query:
            raise AgentError("query 为空")
        try:
            limit = int(args.get("limit") or args.get("top_k") or sc_cfg.get("default_limit") or 5)
        except (TypeError, ValueError):
            limit = 5
        limit = max(1, min(limit, 20))
        yf = args.get("year_from")
        yt = args.get("year_to")
        out = sv.evidence(
            query, limit=limit, read_top=bool(args.get("read_top", False)),
            max_content_chars=max(500, min(int(args.get("max_content_chars") or 1800), 4000)),
            collection=str(args.get("collection") or "papers"),
            year_from=int(yf) if yf not in (None, "") else None,
            year_to=int(yt) if yt not in (None, "") else None,
            mode=str(args.get("mode") or "auto"),
            max_snippet_chars=max(100, min(int(args.get("max_snippet_chars") or 600), 2000)),
            timeout=_sc_timeout(args), config=config)
        out["note"] = "证据来自 Sciverse 检索层；引用必须保留 doc_id/doi/unique_id，不得当作模型自身能力"
        return out

    def tool_sciverse_read(args):
        from . import sciverse as sv
        doc_id = str(args.get("doc_id") or "").strip()
        if not doc_id:
            raise AgentError("doc_id 为空（先调用 sciverse_search 获取）")
        return sv.read_content(
            doc_id, offset=max(0, int(args.get("offset") or 0)),
            limit=max(1, min(int(args.get("limit") or 1500), 4000)),
            timeout=_sc_timeout(args), config=config)

    def tool_sciverse_catalog(args):
        from . import sciverse as sv
        return sv.catalog(timeout=_sc_timeout(args), config=config)

    def tool_sciverse_meta_search(args):
        from . import sciverse as sv
        query = str(args.get("query") or "").strip()
        filters = args.get("filters") if isinstance(args.get("filters"), list) else None
        sort = args.get("sort") if isinstance(args.get("sort"), list) else None
        if not query and not filters and not sort:
            raise AgentError("meta_search 至少需要 query / filters / sort 之一")
        try:
            limit = int(args.get("limit") or args.get("page_size") or 10)
        except (TypeError, ValueError):
            limit = 10
        return sv.meta_search(
            query or None, filters=filters, sort=sort,
            page=max(1, int(args.get("page") or 1)),
            page_size=max(1, min(limit, 100)),
            timeout=_sc_timeout(args), config=config)

    def tool_sciverse_semantic_search(args):
        from . import sciverse as sv
        query = str(args.get("query") or "").strip()
        if not query:
            raise AgentError("query 为空")
        try:
            limit = int(args.get("limit") or args.get("top_k") or 10)
        except (TypeError, ValueError):
            limit = 10
        filters = args.get("filters") if isinstance(args.get("filters"), dict) else None
        out = sv.agentic_search(
            query, top_k=max(1, min(limit, 100)), filters=filters,
            sub_queries=max(0, min(int(args.get("sub_queries") or 0), 4)),
            timeout=_sc_timeout(args), config=config)
        out["note"] = "证据来自 Sciverse 语义片段检索；引用必须保留 doc_id/chunk_id/offset，不得当作模型自身能力"
        return out

    def tool_sciverse_resource(args):
        from pathlib import Path
        from . import sciverse as sv
        file_name = str(args.get("file_name") or "").strip()
        if not file_name:
            raise AgentError("file_name 为空（从 sciverse_read 返回的 Markdown 中获取相对路径）")
        ws = str((config.get("agent") or {}).get("workspace") or "data/agent_workspace")
        save_dir = Path(ws).expanduser() / "sciverse_resources"
        out = sv.resource(file_name, save_dir=str(save_dir), timeout=_sc_timeout(args),
                          config=config)
        out["note"] = "图表已下载到 Agent 工作区；仅按原文许可用于阅读/研究，不得作为独立素材再分发"
        return out

    def tool_sciverse_relations(args):
        from . import sciverse as sv
        unique_id = str(args.get("unique_id") or "").strip()
        if not unique_id:
            raise AgentError("unique_id 为空（先调用 sciverse_search 获取，不要传 doc_id）")
        return sv.paper_relations(
            unique_id, relation=str(args.get("relation") or "REFERENCES"),
            limit=max(1, min(int(args.get("limit") or 20), 50)),
            timeout=_sc_timeout(args), config=config)

    reg.register("sciverse_search",
                 "Sciverse 科研证据检索（论文/图书/专利；支持年份过滤、可选读取首篇全文切片）。返回标题/作者/年份/DOI/doc_id/unique_id/snippet，引用必须保留 doc_id 或 DOI；用于科研、文献综述、论文专利核查",
                 {"type": "object", "properties": {
                     "query": {"type": "string", "description": "研究问题、关键词、DOI 或论文标题"},
                     "limit": {"type": "integer", "description": "返回条数 1-20，默认5"},
                     "collection": {"type": "string", "enum": ["papers", "books", "patents", "authors", "sources"]},
                     "year_from": {"type": "integer"}, "year_to": {"type": "integer"},
                     "read_top": {"type": "boolean", "description": "是否读取第一篇可读全文的前若干字符作为证据"},
                     "max_content_chars": {"type": "integer"}, "mode": {"type": "string"}},
                  "required": ["query"]}, tool_sciverse_search)
    reg.register("sciverse_read",
                 "读取 Sciverse 文献原文切片（按字符 offset/limit 续读）。必须带 sciverse_search 返回的 doc_id；引用需给出 doc_id 与 offset 范围",
                 {"type": "object", "properties": {
                     "doc_id": {"type": "string"}, "offset": {"type": "integer"},
                     "limit": {"type": "integer", "description": "字符数，默认1500，最大4000"}},
                  "required": ["doc_id"]}, tool_sciverse_read)
    reg.register("sciverse_relations",
                 "查询 Sciverse 论文引用关系：CITATIONS 被引 / REFERENCES 参考文献 / RELATED_WORKS 相关工作，传 unique_id（不要传 doc_id）",
                 {"type": "object", "properties": {
                     "unique_id": {"type": "string"},
                     "relation": {"type": "string", "enum": ["CITATIONS", "REFERENCES", "RELATED_WORKS"]},
                     "limit": {"type": "integer"}}, "required": ["unique_id", "relation"]},
                 tool_sciverse_relations)
    reg.register("sciverse_catalog",
                 "查询 Sciverse meta-search 可用字段、筛选算子与排序能力（动态构造过滤器的前置步骤）",
                 {"type": "object", "properties": {"timeout_s": {"type": "number"}}},
                 tool_sciverse_catalog)
    reg.register("sciverse_meta_search",
                 "Sciverse 结构化元数据检索：按年份/期刊/引用数等字段过滤与排序论文。filters 形如 [{field,operator,value}]，sort 形如 [{field,order}]；字段先查 sciverse_catalog",
                 {"type": "object", "properties": {
                     "query": {"type": "string", "description": "可选；自然语言或标题/DOI"},
                     "filters": {"type": "array", "items": {"type": "object"},
                                 "description": "过滤条件数组 [{field, operator, value}]，算子用 FILTER_OP_EQ / FILTER_OP_IN / FILTER_OP_GTE / FILTER_OP_LTE"},
                     "sort": {"type": "array", "items": {"type": "object"},
                              "description": "排序 [{field, order}]，order 用 SORT_ORDER_ASC / SORT_ORDER_DESC"},
                     "page": {"type": "integer"}, "limit": {"type": "integer"}},
                  "required": []}, tool_sciverse_meta_search)
    reg.register("sciverse_semantic_search",
                 "Sciverse 语义片段检索（/agentic-search）：返回可引用的正文证据片段与 doc_id/chunk_id，用于需要原文片段的科研问答",
                 {"type": "object", "properties": {
                     "query": {"type": "string"},
                     "limit": {"type": "integer", "description": "返回条数 1-100，默认10"},
                     "filters": {"type": "object", "description": "可选过滤对象，如 lang/年份范围/topics"},
                     "sub_queries": {"type": "integer"}},
                  "required": ["query"]}, tool_sciverse_semantic_search)
    reg.register("sciverse_resource",
                 "下载 Sciverse 论文图表/附件：传入从 sciverse_read 原文 Markdown 中得到的相对 file_name；保存到 Agent 工作区 sciverse_resources",
                 {"type": "object", "properties": {
                     "file_name": {"type": "string", "description": "论文内相对路径，如 dt=xxx/p_yyy/f3.png"},
                     "timeout_s": {"type": "number"}}, "required": ["file_name"]},
                 tool_sciverse_resource)
    reg.register("shell", "在工作区执行系统命令（默认禁用，需显式开启）",
                 {"type": "object", "properties": {"command": {"type": "string"},
                                                    "timeout_s": {"type": "number"}}, "required": ["command"]},
                 tool_shell, dangerous=True)
    return reg


def run_agent(config: dict, router, task: str, *, model: Optional[str] = None,
              max_steps: Optional[int] = None,
              on_step: Optional[Callable[[dict], None]] = None) -> AgentResult:
    runner = AgentRunner(config, router, on_step=on_step)
    try:
        return runner.run(task, model=model, max_steps=max_steps)
    finally:
        runner.close()