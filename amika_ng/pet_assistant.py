"""龙女桌宠的 AI 助手内核（全部在 AmikaNG 单进程内运行，零外部子进程启动逻辑）。

能力：
  * 对话：ProviderRouter.chat（本地 llama.dll / llama-server / Copilot / OpenAI 兼容后端，按 config 选择），
    带龙女「艾米卡」人设 + 长期记忆检索 + 最近多轮上下文；
  * 工具 Agent：AgentRunner + 40+ 内置工具（时间/计算/文件/记忆/视觉/TTS/长文/编程技能/图像/语音/设计/故事/CAD…）；
  * 动作直令：一句话让龙女做动作（挥手/跳舞/转圈/坐下/打盹/吃东西…）；
  * 视觉：VisionModule.grab_screen() + describe()（看屏幕）；
  * 记忆：MemoryStore.add_memory / search（「记住…」「你记得…」）；
  * 语音输入：自研 WASAPI 采集 + 麦克风增强（降噪/AGC/高通/限幅）→ 写 16k 单声道 WAV → voice_studio.transcribe；
  * 语音播报：voice_studio.synthesize → interpret.tts.play_wav（包络电平回调驱动口型同步）。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Callable, Optional

from .live2d import ACTIONS, ACTION_LABELS

PERSONA = (
    "你是 Amika（艾米卡），AmikaNG 的 3D 桌面 AI 助手：东方青龙化身的真人感小龙女，"
    "墨蓝长发、青玉分叉龙角、龙鳍耳、青龙长尾，身着玄青金纹汉风长裙，无翼；"
    "形象接近真人，性格温婉、聪慧、可靠，说话简短自然，偶尔用「～」「呀」「啦」；"
    "回答用用户的语言，尽量控制在 120 字以内的口语化短句，方便在桌宠气泡里显示。"
)

# 动作直令：正则 → 动作 id
ACTION_PATTERNS: list[tuple[str, str]] = [
    (r"(挥挥手?|招招手?|打个?招呼)", "wave"),
    (r"(跳支?舞|跳个舞|跳舞|来支舞)", "dance"),
    (r"(跳一下|跳一跳|蹦一下|蹦一蹦)", "jump"),
    (r"(转个圈|转圈圈?|旋转一下)", "spin"),
    (r"(鞠个?躬|行个?礼)", "bow"),
    (r"(点点头?|点头)", "nod"),
    (r"(摇摇头?|摇头)", "shake"),
    (r"(伸个?懒腰|伸懒腰)", "stretch"),
    (r"(害羞一下|害羞|脸红)", "shy"),
    (r"(坐下来|坐一下|坐下|坐着)", "sit"),
    (r"(打个?盹|睡一会儿?|睡觉|睡一下|困了)", "sleep"),
    (r"(吃点东西|吃东西|吃一口|尝尝|开吃)", "eat"),
    (r"(摇尾巴|摇摇尾巴|甩甩尾巴)", "tail_wag"),
    (r"(飞起来|飞一下|起飞|飞一圈)", "fly"),
    (r"(走两步|走一走|走走|散个?步)", "walk"),
    (r"(思考一下|想一想|想想看|让我想想)", "think"),
    (r"(东张西望|张望一下|看看四周)", "look"),
]
_ACTION_RE = [(re.compile(p), a) for p, a in ACTION_PATTERNS]
_REMEMBER_RE = re.compile(r"^(?:请|帮我)?(?:记住|记一下|记下来|别忘了)[:：,，\s]*(.+)$", re.S)
_RECALL_RE = re.compile(r"(还记得|你记得|回忆一下|回忆|想起什么|之前说过|我说过什么)")
_LOOK_RE = re.compile(r"(看[一看下]?屏幕|看看屏幕|看一下屏幕|看屏幕|屏幕上有?什么|我在干什么|看看我在做什么|截个?屏|帮我看看屏幕|看看我的电脑|看下屏幕)")
_CAMERA_RE = re.compile(r"(看[一看下]?摄像头|看看摄像头|看一下摄像头|摄像头里|摄像头里有什么|打开摄像头|抬头看看|前面有什么|看看外面|看看周围|你看到什么)")
_VOICE_RE = re.compile(r"(语音输入|听我说|用语音说|我要说话)")


class PetAssistantError(Exception):
    pass


def detect_action_command(text: str) -> Optional[str]:
    """若文本是「让龙女做动作」的直令，返回动作 id；否则 None。"""
    t = str(text or "").strip()
    if not t or len(t) > 24:
        return None
    for rx, act in _ACTION_RE:
        if rx.search(t):
            return act
    return None


class PetAssistant:
    """桌宠 AI 助手（线程安全：内部串行锁保证同一时刻只处理一个请求）。"""

    def __init__(self, config: dict, *, companion=None, router=None, memory=None,
                 auto_speak: Optional[bool] = None, lang: Optional[str] = None, brain=None,
                 superbody=None):
        self.config = config or {}
        self.companion = companion
        self._router = router
        self._memory = memory
        self._brain = brain
        self._superbody = superbody
        self._brain_checked = brain is not None
        self._evolve_thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._history: list[tuple[str, str]] = []
        self._attachments: list[str] = []
        self.max_history = int(((config or {}).get("live2d") or {}).get("max_history") or 12)
        pcfg = (self.config.get("pet") or {}) if isinstance(self.config, dict) else {}
        self.auto_speak = bool(pcfg.get("auto_speak", True)) if auto_speak is None else bool(auto_speak)
        self.lang = lang or str((self.config.get("interpret") or {}).get("target_lang") or "zh-CN")
        self.persona = str(pcfg.get("persona") or PERSONA)
        self._owns_router = router is None
        self._owns_memory = memory is None
        self._deep_mode: Optional[str] = None
        self.last_error = ""
        self.on_realtime_result: Optional[Callable[[dict], None]] = None
        self._last_asr: Optional[dict] = None
        self._last_tts: Optional[dict] = None

    # ------------------------------------------------------------------ 懒加载组件
    @property
    def router(self):
        if self._router is None:
            from .hardware import detect_hardware
            from .router import ProviderRouter
            self._router = ProviderRouter.from_config(self.config, hardware=detect_hardware())
        return self._router

    @property
    def memory(self):
        if self._memory is None:
            from .config import resolve_config_path
            from .selfmodel.memory_store import MemoryStore
            db = resolve_config_path(self.config, "data/amika_ng.db")
            db.parent.mkdir(parents=True, exist_ok=True)
            self._memory = MemoryStore(str(db))
        return self._memory

    @property
    def brain(self):
        """互补大脑（自研模型 ↔ 本地大模型）。仅在配置显式包含 selfmodel 段时启用；
        没有配置该段（例如旧测试传入 {}）时返回 None，行为与旧版完全一致（直接走 router）。"""
        if not self._brain_checked:
            self._brain_checked = True
            sc = self.config.get("selfmodel") if isinstance(self.config, dict) else None
            if isinstance(sc, dict) and sc.get("enabled", True) is not False:
                try:
                    from .selfmodel.brain import AmikaBrain
                    self._brain = AmikaBrain(self.config, router=self.router)
                except Exception as exc:
                    self.last_error = f"brain: {type(exc).__name__}: {exc}"
                    self._brain = None
        return self._brain

    @property
    def superbody(self):
        """0.26.0：超级多模态统一层（超模型大脑 + 身体 + 摄像头 + 记忆 + 自研语音）。"""
        if self._superbody is None:
            from .superbody import SuperMultimodal
            self._superbody = SuperMultimodal(self.config, assistant=self, companion=self.companion,
                                              router=self._router)
        return self._superbody

    def status(self) -> dict:
        st = {
            "router_loaded": self._router is not None,
            "memory_loaded": self._memory is not None,
            "history": len(self._history),
            "auto_speak": self.auto_speak,
            "lang": self.lang,
            "actions": [a for a in ACTIONS if a != "idle"],
            "tools": 40,
            "last_error": self.last_error or None,
        }
        if self._superbody is not None:
            try:
                sb = self._superbody.status()
                st["superbody"] = {"enabled": sb.get("enabled"), "capabilities": sb.get("capabilities")}
            except Exception as exc:
                st["superbody"] = {"error": f"{type(exc).__name__}: {exc}"}
        if self._brain is not None:
            try:
                st["selfmodel"] = self._brain.status()
            except Exception as exc:
                st["selfmodel"] = {"error": f"{type(exc).__name__}: {exc}"}
        return st

    def close(self) -> None:
        try:
            if self._superbody is not None:
                self._superbody.close()
        except Exception:
            pass
        try:
            if self._owns_router and self._router is not None:
                self._router.close()
        except Exception:
            pass
        try:
            if self._owns_memory and self._memory is not None:
                self._memory.close()
        except Exception:
            pass
        try:
            if self._brain is not None:
                self._brain.backend.close()
        except Exception:
            pass
        self._router = None
        self._memory = None

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()
            self._attachments.clear()

    # ------------------------------------------------------------------ 主入口
    def handle(self, text: str, mode: str = "chat") -> dict:
        """处理一条用户输入；返回 {ok, kind, text, tools_used?, model?, error?}。"""
        raw = str(text or "").strip()
        if not raw:
            return {"ok": False, "kind": "empty", "text": "（没有输入内容）"}
        with self._lock:
            try:
                m = str(mode or "chat").lower()
                if raw.lower().startswith("/agent ") or raw == "/agent":
                    return self._agent(raw[7:].strip())
                if m == "agent":
                    return self._agent(raw)
                if raw.startswith("/"):
                    for cmd in ("/camera", "/cam", "/看摄像头"):
                        if raw.lower().startswith(cmd):
                            return self._look(raw[len(cmd):].strip() or None, source="camera")
                    for cmd in ("/look", "/screen", "/看屏幕"):
                        if raw.lower().startswith(cmd):
                            return self._look(raw[len(cmd):].strip() or None)
                # 0) 自研模型 / 自进化 / 独立科研 直令
                low = raw.lower()
                # 0.24.0：正常模式深度思考（/深度思考 <问题>；开/关/自动/状态）
                if low in ("/深度思考", "/think", "/思考状态") or low.startswith(("/深度思考 ", "/think ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    from . import deepthink as _dt
                    cmd = arg.lower()
                    if cmd in ("开", "开启", "on", "deep", "总是"):
                        self._deep_mode = "deep"
                        return {"ok": True, "kind": "thinking", "text": _dt.format_deep_think_status(
                            _dt.deep_think_status(self.config, mode_override=self._deep_mode))}
                    if cmd in ("关", "关闭", "off", "quick"):
                        self._deep_mode = "off"
                        return {"ok": True, "kind": "thinking", "text": _dt.format_deep_think_status(
                            _dt.deep_think_status(self.config, mode_override=self._deep_mode))}
                    if cmd in ("自动", "auto"):
                        self._deep_mode = "auto"
                        return {"ok": True, "kind": "thinking", "text": _dt.format_deep_think_status(
                            _dt.deep_think_status(self.config, mode_override=self._deep_mode))}
                    if not arg or cmd in ("状态", "status") or low == "/思考状态":
                        txt = _dt.format_deep_think_status(
                            _dt.deep_think_status(self.config, mode_override=self._deep_mode))
                        self._say(txt.splitlines()[0], duration=4.0)
                        return {"ok": True, "kind": "thinking", "text": txt}
                    return self._chat(arg, deep=True)
                if low == "/evolve" or low.startswith("/evolve ") or raw.startswith("/进化"):
                    arg = raw.split(" ", 1)[1] if " " in raw else (raw[3:] if raw.startswith("/进化") else "")
                    return self._evolve(arg.strip())
                for cmd in ("/research", "/研究"):
                    if low.startswith(cmd):
                        return self._research_command(raw[len(cmd):].strip())
                for cmd in ("/paper", "/论文"):
                    if low.startswith(cmd):
                        return self._paper_command(raw[len(cmd):].strip())
                for cmd in ("/draft", "/初稿"):
                    if low.startswith(cmd):
                        return self._draft_command(raw[len(cmd):].strip())
                for cmd in ("/agenda", "/议程"):
                    if low.startswith(cmd):
                        return self._agenda_command(raw[len(cmd):].strip())
                # 0.5) 文件上传：/上传 /upload /附件  或直接发一个存在的本地文件/目录路径、http(s) 直链、data URL
                for cmd in ("/upload", "/上传", "/附件"):
                    if low.startswith(cmd):
                        return self._upload_command(raw[len(cmd):].strip())
                try:
                    from .attachments import maybe_source
                    if maybe_source(raw):
                        return self._upload_command(raw)
                except Exception:
                    pass
                # 0.6) 0.20.0：全平台 NPU（含手机 NPU）与自研 NPU-IR
                if low in ("/npu", "/npu matrix", "/npu 矩阵") or low.startswith("/npu "):
                    from . import npu as _npu
                    text = _npu.format_matrix() if ("matrix" in low or "矩阵" in low) else _npu.format_detected()
                    self._say(text.splitlines()[0], duration=3.0)
                    return {"ok": True, "kind": "npu", "text": text}
                # 0.6) 0.20.0：跨平台信息
                if low in ("/平台", "/platform"):
                    from . import platforms as _pl
                    text = _pl.format_platform() + "\n可用 `amika-ng platform matrix` 看能力矩阵，`amika-ng platform guide` 看安装方式。"
                    self._say(text.splitlines()[0], duration=3.0)
                    return {"ok": True, "kind": "platform", "text": text}
                # 0.6) 0.20.0：手机 / iOS 访问方式（移动端 Web/PWA + a-Shell + 原生 .ipa 说明）
                if low in ("/手机", "/ios", "/iphone", "/ipad", "/web", "/pwa"):
                    text = ("iPhone / iPad / 手机访问 AmikaNG：\n"
                            "  1) 电脑上运行：amika-ng web --lan   （自动打印局域网地址与口令）\n"
                            "  2) iPhone/iPad 用 Safari 打开该地址，底部「分享」→「添加到主屏幕」→ 桌面 AmikaNG 图标（全屏 PWA）；\n"
                            "     Android 用 Chrome 打开 → 菜单「安装应用/添加到主屏幕」。\n"
                            "  3) 支持对话（/平台 /npu /软件 /生成 /生意 /技能 …）与相册/文件上传（进入附件库）。\n"
                            "  4) 不借助电脑：App Store 安装 a-Shell，解压 universal.tar.gz 后运行 packaging/ios/install-ios.sh，\n"
                            "     再执行 amika-ng ui --console 或 amika-ng web（Safari 打开 127.0.0.1:8765）。\n"
                            "  iOS 限制：不能装 .deb/.rpm，也没有 Termux；原生 .ipa 需 macOS + Xcode + Apple 开发者账号（packaging/ios/build_ios.sh）。")
                    self._say("手机访问：amika-ng web --lan", duration=3.0)
                    return {"ok": True, "kind": "mobile", "text": text}
                # 0.6) 0.20.0：自研数字人（/数字人 /角色）与智能家居（/家居 /home）
                if low in ("/数字人", "/角色", "/avatar", "/dh") or low.startswith(("/数字人 ", "/角色 ", "/avatar ", "/dh ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._digitalhuman_command(arg)
                if low == "/家居" or low == "/home" or low.startswith("/家居 ") or low.startswith("/home "):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._home_command(arg)
                # 0.6) 0.20.0：自维护 / 安全审计 / 自动升级
                if low in ("/维护", "/maintain", "/体检") or low.startswith(("/维护 ", "/maintain ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._maint_command("maintain", arg)
                if low in ("/安全", "/security") or low.startswith(("/安全 ", "/security ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._maint_command("security", arg)
                # 0.24.0：独立救援内核 / 宿主机防御 / 病毒生存模式
                if low in ("/救援", "/rescue", "/内核") or low.startswith(("/救援 ", "/rescue ", "/内核 ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._host_command("rescue", arg)
                if low in ("/宿主机安全", "/hostsec", "/防御") or low.startswith(("/宿主机安全 ", "/hostsec ", "/防御 ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._host_command("hostsec", arg)
                if low in ("/生存", "/病毒", "/survival") or low.startswith(("/生存 ", "/病毒 ", "/survival ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._host_command("survival", arg)
                if low in ("/升级", "/update") or low.startswith(("/升级 ", "/update ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._maint_command("update", arg)
                # 0.6) 0.20.0：上网学习 + 自写代码
                if low in ("/学习", "/selfcode", "/自学") or low.startswith(("/学习 ", "/selfcode ", "/自学 ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._selfcode_command("learn", arg)
                if low in ("/自写", "/写代码", "/编程") or low.startswith(("/自写 ", "/写代码 ", "/编程 ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._selfcode_command("write", arg)
                # 0.21.0：系统控制中心（/电脑 /系统 /pc）
                if low in ("/电脑", "/系统", "/控制", "/pc") or low.startswith(("/电脑 ", "/系统 ", "/pc ", "/控制 ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._pc_command(arg)
                # 0.21.0：自研 LaTeX 排版（/公式 /排版 /latex）
                if low in ("/公式", "/排版", "/latex", "/排版引擎") or low.startswith(("/公式 ", "/排版 ", "/latex ", "/排版引擎 ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    mode = "compile" if (low.startswith("/排版") or low.startswith("/排版引擎")) else (
                        "compile" if ("\\section" in arg or "\\begin{" in arg or "\n" in arg or arg.startswith("# ")) else "math")
                    return self._latex_command(arg, mode=mode)
                # 0.6) 0.15.0：本机软件（/软件 /打开 /安装）、自研内容生成（/生成）、商业（/生意 /账本 /记账）、DSH 技能市场（/技能 /学）
                if low == "/技能覆盖" or raw == "/技能覆盖":
                    return self._hub_command("")
                for cmd in ("/apps", "/软件"):
                    if low == cmd or low.startswith(cmd + " ") or raw.startswith(cmd + " ") or low == cmd:
                        return self._apps_command(raw[len(cmd):].strip())
                for cmd in ("/open", "/打开"):
                    if low.startswith(cmd + " ") or low == cmd:
                        return self._open_command(raw[len(cmd):].strip())
                for cmd in ("/install", "/安装"):
                    if low.startswith(cmd) or raw.startswith(cmd):
                        return self._install_command(raw[len(cmd):].strip())
                for cmd in ("/make", "/生成", "/制作"):
                    if low.startswith(cmd) or raw.startswith(cmd):
                        return self._make_command(raw[len(cmd):].strip())
                for cmd in ("/business", "/生意"):
                    if low.startswith(cmd) or raw.startswith(cmd):
                        return self._business_command(raw[len(cmd):].strip())
                for cmd in ("/主动生意", "/autobiz"):
                    if low.startswith(cmd) or raw.startswith(cmd):
                        return self._business_proactive_command(raw[len(cmd):].strip())
                for cmd in ("/识图", "/看图", "/image"):
                    if low.startswith(cmd) or raw.startswith(cmd):
                        return self._image_command(raw[len(cmd):].strip())
                if low in ("/语音", "/音色", "/voicebank", "/timbre", "/声音") or low.startswith(("/语音 ", "/音色 ", "/voicebank ", "/timbre ", "/声音 ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._voice_command(arg)
                if low in ("/方言", "/语种", "/lingua") or low.startswith(("/方言 ", "/语种 ", "/lingua ")):
                    arg = raw.split(" ", 1)[1].strip() if " " in raw else ""
                    return self._lingua_command(arg)
                if low in ("/语言", "/lang", "/多语言"):
                    return self._lang_command(raw[len("/语言"):].strip() if raw.startswith("/语言") else raw.split(None, 1)[1].strip() if len(raw.split(None, 1)) > 1 else "")
                for cmd in ("/ledger", "/账本"):
                    if low.startswith(cmd) or raw.startswith(cmd):
                        return self._ledger_command(raw[len(cmd):].strip())
                for cmd in ("/记账", "/收支"):
                    if low.startswith(cmd) or raw.startswith(cmd):
                        return self._ledger_command(raw[len(cmd):].strip(), prefix=True)
                for cmd in ("/learn", "/学"):
                    if low.startswith(cmd + " ") or low == cmd:
                        return self._learn_command(raw[len(cmd):].strip())
                for cmd in ("/hub", "/技能", "/市场", "/插件"):
                    if low == cmd or low.startswith(cmd + " ") or low.startswith(cmd + " ") or raw.startswith(cmd + " "):
                        return self._hub_command(raw[len(cmd):].strip())
                if low in ("/brain", "/selfmodel", "/自研模型"):
                    return self._brain_status_command()
                if low in ("/superbody", "/超级多模态", "/超模型状态"):
                    st = self.superbody.status()
                    comps = st.get("components") or {}
                    text = ("超级多模态 Amika-Super：" + "；".join(
                        f"{k}={'✓' if (v or {}).get('present', (v or {}).get('self_available', False)) else '✗'}"
                        for k, v in comps.items()) + f"；能力中枢 {st.get('capability_hub', {}).get('available', 0)}/"
                        f"{st.get('capability_hub', {}).get('total', 0)} 项")
                    return {"ok": True, "kind": "status", "text": text, "status": st}
                if low == "/能力" or low == "/capabilities":
                    hub = self.superbody.hub
                    st = hub.status()
                    lines = [f"超级能力中枢：{st['available']}/{st['total']} 项可用"]
                    for cat, n in (st.get("categories") or {}).items():
                        lines.append(f"· {cat}：{n} 项")
                    lines.append("用法：/能力 <能力名> {JSON参数}，例如 /能力 business.calc {\"action\":\"breakeven\",\"fixed_costs\":1000,\"price\":50,\"unit_cost\":20}")
                    return {"ok": True, "kind": "capabilities", "text": "\n".join(lines), "status": st}
                if low.startswith("/能力 ") or low.startswith("/capabilities "):
                    from .selfmodel.capabilities import _jsonable
                    rest = raw.split(None, 1)[1].strip()
                    parts = rest.split(None, 1)
                    cap_name = parts[0]
                    try:
                        cap_args = json.loads(parts[1]) if len(parts) > 1 else {}
                        if not isinstance(cap_args, dict):
                            raise ValueError("参数必须是 JSON 对象")
                    except Exception as exc:
                        return {"ok": False, "kind": "capabilities", "text": f"参数 JSON 解析失败：{exc}"}
                    res = self.superbody.invoke_capability(cap_name, cap_args)
                    preview = json.dumps(_jsonable(res), ensure_ascii=False, default=str)
                    if len(preview) > 1800:
                        preview = preview[:1800] + "…"
                    return {"ok": bool(res.get("ok")), "kind": "capabilities",
                            "text": f"能力 {cap_name}：\n{preview}", "result": res}
                if low in ("/停止说话", "/别说了", "/停止播报", "/stop speaking"):
                    self.stop_speaking()
                    return {"ok": True, "kind": "voice", "text": "好的，我停下了。"}
                if low in ("/realtime stop", "/停止实时语音", "/停止实时", "/结束实时语音"):
                    self.superbody.stop_realtime()
                    return {"ok": True, "kind": "realtime", "text": "已停止实时语音对话。",
                            "realtime": self.superbody.realtime_status()}
                if low in ("/realtime", "/实时语音", "/开始实时语音", "/连续语音"):
                    secs = float((self.config.get("superbody") or {}).get("realtime_seconds")
                                 or (self.config.get("live2d") or {}).get("voice_seconds") or 5.0)
                    started = self.superbody.start_realtime(
                        seconds=secs, max_turns=0, speak=bool(self.auto_speak),
                        on_result=self._realtime_result_cb, history=self._history[-self.max_history:],
                        lang=self.lang)
                    return {"ok": bool(started), "kind": "realtime",
                            "text": ("实时语音对话已开启：我会持续听、用自研语音链路理解和回答；说 /realtime stop 可停止。"
                                     if started else "实时语音对话已经在运行中。"),
                            "realtime": self.superbody.realtime_status()}
                # 0.9) 0.23.1：自然语言融合控制（换形象 / 表情 / 状态），无需记斜杠命令
                nat = self._natural_avatar_command(raw)
                if nat is not None:
                    return nat
                # 0.26.0：摄像头视觉（通过摄像头看到外面）
                if _CAMERA_RE.search(raw) and len(raw) < 40:
                    return self._look(None, source="camera")
                # 1) 动作直令
                act = detect_action_command(raw)
                if act:
                    self._do_action(act)
                    line = self._action_line(act)
                    self._say(line, duration=2.8)
                    return {"ok": True, "kind": "action", "text": line, "action": act}
                # 2) 记住
                mr = _REMEMBER_RE.match(raw)
                if mr:
                    return self._remember(mr.group(1).strip())
                # 3) 回忆
                if _RECALL_RE.search(raw) and len(raw) < 30:
                    return self._recall(raw)
                # 4) 看屏幕
                if _LOOK_RE.search(raw):
                    return self._look(None)
                # 5) 普通对话
                return self._chat(raw)
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                msg = f"呜…出了点小问题：{type(exc).__name__}: {exc}"
                self._say(msg[:120], duration=6.0)
                return {"ok": False, "kind": "error", "text": msg, "error": self.last_error}

    # ------------------------------------------------------------------ 0.21.0 系统控制中心
    def _pc_command(self, arg: str = "") -> dict:
        from . import syscontrol as sc
        raw = str(arg or "").strip()
        cfg = self.config
        usage = ("电脑控制用法：/电脑（系统信息）· /电脑 进程 [数量] · /电脑 打开 <路径或网址> · /电脑 启动 <应用名>\n"
                 "  /电脑 剪贴板 · /电脑 复制 <文字> · /电脑 音量 get|0-100|加|减|静音|取消静音\n"
                 "  /电脑 亮度 [0-100] · /电脑 锁屏 · /电脑 睡眠 确认 · /电脑 关机 确认 · /电脑 重启 确认\n"
                 "  /电脑 服务 状态 <服务名> · /电脑 服务 重启 <服务名> 确认 · /电脑 命令 <命令> 确认（需配置 allow_shell=true）")
        if not raw:
            res = sc.perform("info", {}, config=cfg)
            text = sc.format_result("info", res) + "\n" + usage
            self._say("这是当前电脑系统信息", duration=3.0)
            return {"ok": bool(res.get("ok")), "kind": "sysctrl", "text": text, "result": res}
        parts = raw.split(None, 1)
        cmd = parts[0].strip().lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        res: dict = {"ok": False, "error": "未知电脑控制命令"}
        if cmd in ("信息", "状态", "info"):
            res = sc.perform("info", {}, config=cfg)
        elif cmd in ("进程", "进程列表", "processes", "ps"):
            limit = 20
            if rest.isdigit():
                limit = int(rest)
            res = sc.perform("list_processes", {"limit": limit}, config=cfg)
        elif cmd in ("打开", "open"):
            res = sc.perform("open", {"target": rest}, config=cfg) if rest else {"ok": False, "error": "请提供路径或网址"}
        elif cmd in ("启动", "launch", "运行程序"):
            res = sc.perform("launch", {"name": rest}, config=cfg) if rest else {"ok": False, "error": "请提供应用名"}
        elif cmd in ("剪贴板", "clipboard", "读取剪贴板"):
            res = sc.perform("clipboard", {"op": "get"}, config=cfg)
        elif cmd in ("复制", "copy"):
            res = sc.perform("clipboard", {"op": "set", "text": rest}, config=cfg) if rest else {"ok": False, "error": "请提供要复制的文字"}
        elif cmd in ("音量", "volume"):
            token = rest.lower()
            if not token or token in ("get", "查", "查询", "状态"):
                res = sc.perform("volume", {"op": "get"}, config=cfg)
            elif token.isdigit():
                res = sc.perform("volume", {"op": "set", "level": int(token)}, config=cfg)
            elif token in ("加", "增大", "up", "大一点"):
                res = sc.perform("volume", {"op": "up"}, config=cfg)
            elif token in ("减", "减小", "down", "小一点"):
                res = sc.perform("volume", {"op": "down"}, config=cfg)
            elif token in ("静音", "mute"):
                res = sc.perform("volume", {"op": "mute"}, config=cfg)
            elif token in ("取消静音", "unmute"):
                res = sc.perform("volume", {"op": "unmute"}, config=cfg)
            else:
                res = {"ok": False, "error": "音量参数支持 get / 0-100 / 加 / 减 / 静音 / 取消静音"}
        elif cmd in ("亮度", "brightness"):
            token = rest.lower()
            if not token or token in ("get", "查", "查询"):
                res = sc.perform("brightness", {"op": "get"}, config=cfg)
            elif token.isdigit():
                res = sc.perform("brightness", {"op": "set", "level": int(token)}, config=cfg)
            else:
                res = {"ok": False, "error": "亮度参数支持 get / 0-100"}
        elif cmd in ("锁屏", "lock"):
            res = sc.perform("power", {"op": "lock"}, config=cfg)
        elif cmd in ("睡眠", "sleep", "休眠", "hibernate", "关机", "shutdown", "重启", "restart", "注销", "logout"):
            table = {"睡眠": "sleep", "sleep": "sleep", "休眠": "hibernate", "hibernate": "hibernate",
                     "关机": "shutdown", "shutdown": "shutdown", "重启": "restart", "restart": "restart",
                     "注销": "logout", "logout": "logout"}
            ok_confirm = "确认" in rest
            res = sc.perform("power", {"op": table[cmd], "confirm": ok_confirm}, config=cfg)
            if not ok_confirm and not res.get("ok"):
                res["error"] = res.get("error", "") + "（请在命令后加“确认”，如 /电脑 关机 确认）"
        elif cmd in ("服务", "service"):
            sp = rest.split()
            act = sp[0] if sp else "list"
            name = sp[1] if len(sp) > 1 else None
            ok_confirm = "确认" in sp
            res = sc.perform("service", {"op": act, "name": name, "confirm": ok_confirm}, config=cfg)
        elif cmd in ("命令", "cmd", "run", "执行"):
            ok_confirm = "确认" in rest
            command = rest.replace("确认", "", 1).strip()
            res = sc.perform("run_command", {"command": command, "confirm": ok_confirm}, config=cfg)
        else:
            res = {"ok": False, "error": f"未知电脑控制命令: {cmd}"}
        if res.get("ok"):
            text = sc.format_result(cmd if cmd in sc.ACTIONS else self._pc_action_name(cmd, res), res)
        else:
            text = "❌ " + str(res.get("error") or res.get("stderr") or "操作失败") + "\n" + usage
        self._say(text.splitlines()[0][:90], duration=3.2)
        return {"ok": bool(res.get("ok")), "kind": "sysctrl", "text": text, "result": res}

    # ------------------------------------------------------------------ 0.21.0 自研 LaTeX 排版
    def _latex_command(self, arg: str = "", mode: str = "math") -> dict:
        """自研 LaTeX 排版：/公式 渲染 SVG；/排版 编译文档 HTML；/latex demo 生成演示。"""
        from . import latex_engine as LE
        raw = str(arg or "").strip()
        lx_cfg = dict((self.config or {}).get("latex") or {})
        out_dir = Path(str(lx_cfg.get("out_dir") or "data/latex")).expanduser()
        font_size = float(lx_cfg.get("font_size") or 20)
        usage = ("LaTeX 排版用法（纯标准库自研引擎，无需 TeX Live）：\n"
                 "  /公式 <LaTeX 数学>       例：/公式 \\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}\n"
                 "  /排版 <文件路径或 LaTeX/Markdown 文本>   编译为 HTML（支持数学公式）\n"
                 "  /latex demo              生成演示公式 SVG 与演示文档")
        if not raw:
            self._say("LaTeX 排版引擎就绪", duration=3.0)
            return {"ok": True, "kind": "latex", "text": usage}
        if raw.lower() in ("demo", "演示"):
            res = LE.demo(out_dir)
            text = f"✅ 已生成 LaTeX 排版演示：\n  公式 SVG: {res['formula_svg']}\n  文档 HTML: {res['document_html']}"
            self._say("LaTeX 演示已生成", duration=3.0)
            return {"ok": True, "kind": "latex", "text": text, "result": res}
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if mode == "math":
            svg = LE.render_math_svg(raw, font_size=font_size)
            out = out_dir / f"formula_{stamp}.svg"
            out.write_text(svg, encoding="utf-8")
            dims = LE.math_dimensions(raw, font_size=font_size)
            text = f"✅ 公式已渲染为矢量 SVG: {out}\n  尺寸 {dims['width']}×{dims['height']}，{len(svg)} 字符（纯标准库自研排版）"
            self._say("公式排版完成", duration=3.0)
            return {"ok": True, "kind": "latex", "text": text, "result": {"out_path": str(out), "chars": len(svg)}}
        src = raw
        p = None
        if len(raw) < 240 and "\n" not in raw:
            try:
                cand = Path(raw).expanduser()
                if cand.is_file():
                    p = cand
            except OSError:
                p = None
        if p is not None:
            src = p.read_text(encoding="utf-8", errors="replace")
        out = out_dir / f"document_{stamp}.html"
        res = LE.compile_document(src, out_path=str(out), font_size=font_size)
        text = LE.format_compile_result(res)
        self._say("文档编译完成", duration=3.0)
        return {"ok": True, "kind": "latex", "text": text, "result": res}

    @staticmethod
    def _pc_action_name(cmd: str, res: dict) -> str:
        table = {"信息": "info", "状态": "info", "info": "info", "进程": "list_processes", "进程列表": "list_processes",
                 "processes": "list_processes", "ps": "list_processes", "打开": "open", "open": "open",
                 "启动": "launch", "launch": "launch", "运行程序": "launch", "剪贴板": "clipboard",
                 "clipboard": "clipboard", "读取剪贴板": "clipboard", "复制": "clipboard", "copy": "clipboard",
                 "音量": "volume", "volume": "volume", "亮度": "brightness", "brightness": "brightness",
                 "锁屏": "power", "lock": "power", "睡眠": "power", "sleep": "power", "休眠": "power",
                 "hibernate": "power", "关机": "power", "shutdown": "power", "重启": "power", "restart": "power",
                 "注销": "power", "logout": "power", "服务": "service", "service": "service",
                 "命令": "run_command", "cmd": "run_command", "run": "run_command", "执行": "run_command"}
        return table.get(str(cmd).lower(), table.get(str(res.get("action") or "").lower(), str(cmd)))

    # ------------------------------------------------------------------ 0.20.0 上网学习 / 自写代码
    def _selfcode_command(self, kind: str, arg: str = "") -> dict:
        from . import selfcode as sc
        raw = str(arg or "").strip()
        cfg = self.config
        if kind == "learn":
            if not raw:
                text = "用法：/学习 <网址或主题>，例如 /学习 https://docs.python.org/3/library/json.html 或 /学习 python json 读写\n本地经验库：" + json.dumps(sc.summary(cfg)["lessons"], ensure_ascii=False) + " 条"
                self._say("请告诉我学习网址或主题", duration=3.0)
                return {"ok": False, "kind": "selfcode", "text": text}
            if raw.startswith(("http://", "https://")):
                res = sc.learn_from_web(urls=[raw], config=cfg)
            else:
                res = sc.learn_from_web(query=raw, config=cfg)
            text = sc.format_learn(res)
            ok = bool(res.get("ok"))
        else:
            if not raw:
                text = "用法：/自写 <任务>，例如 /自写 写一个排序和去重工具 /自写 python json 配置读写工具 --run\n生成的代码保存在 data/selfcode/generated 沙箱目录，不会自动改动核心源码。"
                self._say("请描述要自写的任务", duration=3.0)
                return {"ok": False, "kind": "selfcode", "text": text}
            run_test = any(k in raw for k in ("--run", "运行", "测试"))
            task = raw.replace("--run", "").strip()
            res = sc.self_code(task, query=task, config=cfg, run_test=run_test, max_pages=2, timeout=8.0)
            text = sc.format_write(res)
            ok = bool(res.get("ok"))
        self._say(text.splitlines()[0][:90], duration=3.2)
        return {"ok": ok, "kind": "selfcode", "text": text, "result": res}

    # ------------------------------------------------------------------ 0.20.0 自维护 / 安全 / 自动升级
    def _maint_command(self, kind: str, arg: str = "") -> dict:
        from . import selfmaint as sm
        cfg = self.config
        raw = str(arg or "").strip()
        low = raw.lower()
        try:
            if kind == "maintain":
                if low in ("auto", "自动", "闭环", "自检"):
                    res = sm.self_maintenance_cycle(cfg, check_updates=True)
                    text = (f"自维护闭环：{'通过' if res.get('ok') else '有需处理项'}（v{res.get('version')}）\n"
                            + "\n".join("  · " + r for r in res.get("recommendations") or []))
                elif low.startswith(("清理", "clean")):
                    res = sm.clean_temp(cfg, days=7, dry_run=False)
                    text = f"临时文件清理完成：{res.get('removed')} 个文件，释放 {res.get('freed')}"
                elif low.startswith(("备份", "backup")):
                    res = sm.backup_app(cfg)
                    text = (f"备份完成：{res.get('path')}（{res.get('size')}）" if res.get("ok") else f"备份失败：{res.get('error')}")
                else:
                    res = sm.maintenance_report(cfg)
                    text = sm.format_environment(res)
                ok = bool(res.get("ok", True))
            elif kind == "security":
                if low.startswith(("完整性", "integrity")):
                    res = sm.verify_integrity(cfg)
                    text = f"完整性校验：{'通过' if res.get('ok') else '发现变更'}（{res.get('files')} 个文件）"
                elif low.startswith(("加固", "harden")):
                    res = sm.harden(cfg, apply=False)
                    text = "加固预览（运行 amika-ng security harden --apply 执行）：\n" + "\n".join("  · " + a for a in res.get("actions") or [])
                    ok = True
                elif low.startswith(("扫描", "scan")):
                    res = sm.scan_path(None)
                    text = f"特征扫描：{res.get('scanned')} 个文件，发现 {len(res.get('findings') or [])} 条（高危 {res.get('high')}）"
                    ok = bool(res.get("ok"))
                else:
                    res = sm.security_audit(cfg, full_scan=False)
                    text = sm.format_security(res)
                    ok = bool(res.get("ok"))
            else:  # update
                if low.startswith(("应用", "apply")):
                    res = sm.auto_upgrade(cfg, apply=True)
                    text = sm.format_update(res) if res.get("ok") else f"升级失败：{res.get('error')}"
                    ok = bool(res.get("ok"))
                elif low.startswith(("下载", "download")):
                    res = sm.download_update(cfg)
                    text = (f"更新包已下载并校验：{res.get('path')}" if res.get("ok") else f"下载失败：{res.get('error')}")
                    ok = bool(res.get("ok"))
                elif low.startswith(("回滚", "rollback")):
                    res = sm.rollback_update(cfg)
                    text = res.get("message") if res.get("ok") else f"回滚失败：{res.get('error')}"
                    ok = bool(res.get("ok"))
                elif low.startswith(("状态", "status")):
                    res = sm.update_status(cfg)
                    text = f"当前版本 {res.get('current')} · 更新源 {res.get('feed_url') or '未配置'}"
                    ok = True
                else:
                    res = sm.check_update(cfg)
                    text = sm.format_update(res) if res.get("ok") else (
                        f"{res.get('error')}\n可在 config.json → update.feed_url 配置更新清单（JSON：version/url/sha256/notes）。")
                    ok = bool(res.get("ok"))
        except Exception as exc:
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            text = f"执行失败：{res['error']}"
            ok = False
        self._say(text.splitlines()[0][:90], duration=3.2)
        return {"ok": ok, "kind": "selfmaint", "text": text, "result": res}

    # ------------------------------------------------------------------ 0.24.0 救援内核 / 宿主机防御 / 病毒生存
    def _host_command(self, kind: str, arg: str = "") -> dict:
        """对话内控制：/救援 /宿主机安全 /生存（默认只读/预览，危险操作需显式 --apply --confirm）。"""
        cfg = self.config
        raw = str(arg or "").strip()
        low = raw.lower()
        tokens = low.split()
        do_apply = "--apply" in tokens
        do_confirm = "--confirm" in tokens
        ok = True
        try:
            if kind == "rescue":
                from . import rescue as rs
                if low in ("", "状态", "status"):
                    res = rs.rescue_status(cfg)
                    text = rs.format_rescue_status(res)
                    ok = bool(res.get("ok"))
                elif low.startswith(("内核", "kernel", "检测", "inspect")):
                    res = rs.locate_kernel(cfg)
                    if res.get("ok"):
                        text = (f"救援内核已就绪：Linux {res.get('version')}（{res.get('arch') or '未识别'}）\n"
                                f"镜像：{res.get('image')}\n配置：{res.get('config')}")
                    else:
                        text = f"救援内核未就绪：{res.get('note') or res.get('error')}"
                elif low.startswith(("生成", "initramfs", "构建")) and "脚本" not in low:
                    res = rs.build_initramfs(cfg)
                    text = (f"救援 initramfs 已生成：{res.get('output')}（{res.get('bytes')} 字节）\n"
                            f"sha256：{res.get('sha256')}\n下一步还需真实 Linux {rs.RESCUE_KERNEL_VERSION} 内核镜像") if res.get("ok") else f"生成失败：{res.get('error')}"
                    ok = bool(res.get("ok"))
                elif low.startswith(("脚本", "script", "构建内核")):
                    outp = Path(__file__).resolve().parent.parent / "scripts" / "build_rescue_kernel.sh"
                    res = rs.build_kernel_script(outp)
                    text = f"Linux {rs.RESCUE_KERNEL_VERSION} 救援内核构建脚本已保存：{res.get('path')}\n需在 Linux 构建机运行（WSL 也可）"
                    ok = bool(res.get("ok"))
                elif low.startswith(("启动项", "boot", "安装")):
                    res = rs.install_boot_entry(cfg, apply=False)
                    text = ("启动项预览（未改动引导；实机安装用 amika-ng rescue install-boot --apply）：\n"
                            + res.get("grub_snippet", ""))
                else:
                    res = rs.rescue_plan()
                    text = (f"AmikaNG 独立救援流程（Linux {rs.RESCUE_KERNEL_VERSION}）：\n"
                            + "\n".join("  · " + s for s in res.get("boot_strategy") or [])
                            + "\n  " + res.get("isolation_limits", ""))
            elif kind == "hostsec":
                from . import hostguard as hgd
                if low in ("", "检查", "audit", "审计"):
                    res = hgd.audit_host(cfg)
                    text = hgd.format_audit(res)
                    ok = bool(res.get("ok"))
                elif low.startswith(("基线", "baseline")):
                    res = hgd.baseline_host(cfg, force="--force" in tokens)
                    text = f"宿主机完整性基线：{res.get('files')} 个关键文件（{res.get('path')}）" if res.get("ok") else f"失败：{res.get('error')}"
                elif low.startswith(("完整性", "integrity")):
                    res = hgd.check_host_integrity(cfg)
                    if res.get("error"):
                        text = res["error"]; ok = False
                    else:
                        text = f"宿主机关键文件完整性：{'通过' if res.get('ok') else '发现变更'}（修改 {len(res.get('changed') or [])}，缺失 {len(res.get('missing') or [])}）"
                        ok = bool(res.get("ok"))
                elif low.startswith(("日志", "chain", "链")):
                    res = hgd.verify_audit_log(cfg)
                    text = f"安全审计哈希链：{'通过' if res.get('ok') else '失败'}（{res.get('entries')} 条）" + (f" — {res.get('error')}" if res.get("error") else "")
                    ok = bool(res.get("ok"))
                elif low.startswith(("封禁", "block")):
                    parts = raw.split()
                    ip = parts[1] if len(parts) > 1 else "--apply"
                    res = hgd.block_ip(ip, cfg, apply=do_apply, confirm=do_confirm, reason="assistant")
                    text = f"封禁 {res.get('ip')}：" + (res.get("note") or ("已执行" if res.get("ok") else "失败"))
                    ok = bool(res.get("ok"))
                elif low.startswith(("反制", "自保", "active_defense", "defend")):
                    parts = raw.split()
                    ip = parts[1] if len(parts) > 1 else "--apply"
                    res = hgd.active_defense(ip, cfg, apply=do_apply, confirm=do_confirm, reason="assistant")
                    text = f"自保反制 {res.get('ip')}：" + str(res.get("note") or ("已执行" if res.get("ok") else "失败"))
                    ok = bool(res.get("ok"))
                elif low.startswith(("报告", "report")):
                    res = hgd.incident_report(cfg)
                    text = f"安全事件报告已生成：{res.get('path')}（评分 {res.get('audit', {}).get('score')}/100）"
                elif low.startswith(("状态", "status")):
                    res = hgd.hostguard_status(cfg)
                    la = res.get("last_audit") or {}
                    text = (f"宿主机防御状态：最近评分 {la.get('score')}/100（{la.get('grade')}）｜完整性基线：{'已有' if res.get('baseline') else '未建'}"
                            f"｜审计链：{'通过' if (res.get('audit_chain') or {}).get('ok') else '异常'}｜隔离文件：{res.get('quarantine_count')}\n"
                            f"策略：{res.get('policy', {}).get('mode')}（仅本机反制自保，不攻击外部主机）")
                else:
                    res = hgd.collect_posture()
                    ls = res.get("listeners") or []
                    text = (f"宿主机姿态：{res.get('os')} · 监听 {len(ls)} 个端口（暴露 {sum(1 for x in ls if x.get('exposed'))}）"
                            f" · 防火墙 {'已启用' if (res.get('firewall') or {}).get('active') else '未启用'} · "
                            f"可疑进程 {len(res.get('suspicious_processes') or [])} · 爆破源 {len(res.get('auth_failures') or [])}")
            else:  # survival
                from . import survival as sv
                if low in ("", "状态", "status"):
                    res = sv.survival_status(cfg)
                    text = sv.format_survival(res)
                elif low.startswith(("评估", "检查", "cycle")):
                    res = sv.survival_cycle(cfg, apply=do_apply, confirm=do_confirm)
                    text = sv.format_survival(res)
                    ok = bool(res.get("ok"))
                elif low.startswith(("安全模式", "safe-mode", "safe")):
                    on = not (len(tokens) > 1 and tokens[1] in ("off", "关", "退出", "关闭"))
                    res = sv.exit_safe_mode(cfg, apply=do_apply) if not on else sv.enter_safe_mode(cfg, apply=do_apply)
                    text = res.get("note") or ("已开启安全模式" if res.get("active") else "已退出安全模式")
                    ok = bool(res.get("ok"))
                elif low.startswith(("金副本", "golden")):
                    res = sv.golden_copy(cfg, apply=do_apply)
                    text = (res.get("note") or f"金副本已创建：{res.get('changed') or res.get('golden')}") if res.get("ok") else f"失败：{res.get('error')}"
                    ok = bool(res.get("ok"))
                elif low.startswith(("自愈", "heal", "恢复自身")):
                    res = sv.self_heal(cfg, apply=do_apply, confirm=do_confirm)
                    text = res.get("note") or f"自愈完成：{len(res.get('restored') or [])} 个文件"
                    ok = bool(res.get("ok"))
                else:
                    res = sv.verify_self(cfg)
                    text = f"自身金副本校验：{'通过' if res.get('ok') else '异常'}" + (f" — {res.get('error')}" if res.get("error") else "")
                    ok = bool(res.get("ok"))
        except Exception as exc:
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            text = f"执行失败：{res['error']}"; ok = False
        self._say(text.splitlines()[0][:90], duration=3.2)
        return {"ok": ok, "kind": kind, "text": text, "result": res}

    # ------------------------------------------------------------------ 0.20.0 智能家居（类 HA 局域网发现与控制）
    def _home_command(self, arg: str = "") -> dict:
        from . import smarthome as sh
        raw = str(arg or "").strip()
        low = raw.lower()
        cfg = self.config
        if not raw or low in ("设备", "list", "状态", "status"):
            devs = sh.list_devices(cfg)
            summ = sh.summary(cfg)
            text = sh.format_devices(devs) + f"\n  共 {summ['count']} 个设备（可直接控制 {summ['controllable']} 个）· 来源 {','.join(summ['sources']) or '无'}"
            text += ("\n  可执行：/家居 扫描  ·  /家居 深扫  ·  /家居 开 <设备>  ·  /家居 关 <设备>  ·  /家居 切换 <设备>  ·  /家居 HA 状态|同步")
            self._say(text.splitlines()[0], duration=3.0)
            return {"ok": True, "kind": "smarthome", "text": text}
        if low.startswith(("扫描", "发现", "discover", "scan")):
            deep = any(k in low for k in ("深", "deep", "all"))
            res = sh.discover_all(cfg, timeout=1.5, scan=deep)
            text = sh.format_discovery(res)
            self._say(text.splitlines()[0], duration=3.0)
            return {"ok": True, "kind": "smarthome", "text": text}
        if low.startswith(("ha", "同步", "sync")):
            if any(k in low for k in ("同步", "sync")):
                r = sh.ha_discover(cfg)
                if r.get("error"):
                    text = f"Home Assistant 同步失败：{r['error']}\n请在 config.json 的 smarthome 段配置 ha_url 与 ha_token。"
                    self._say(text.splitlines()[0], duration=3.5)
                    return {"ok": False, "kind": "smarthome", "text": text, "error": r["error"]}
                merged = sh.merge_devices(sh.load_registry(cfg), r["devices"])
                sh.save_registry(cfg, merged)
                text = sh.format_discovery({"count": len(merged), "new_count": len(r["devices"]), "devices": merged, "errors": []})
                self._say(text.splitlines()[0], duration=3.0)
                return {"ok": True, "kind": "smarthome", "text": text}
            st = sh.ha_status(cfg)
            text = (f"Home Assistant：{st.get('location_name') or ''} v{st.get('version') or ''}\n  实体 {st.get('entities')} 个，可控 {st.get('controllable')} 个"
                    if st.get("ok") else f"Home Assistant 未连接：{st.get('error')}")
            self._say(text.splitlines()[0], duration=3.0)
            return {"ok": bool(st.get("ok")), "kind": "smarthome", "text": text}
        parts = raw.split(None, 1)
        act_map = {"开": "turn_on", "打开": "turn_on", "on": "turn_on", "启动": "turn_on",
                   "关": "turn_off", "关闭": "turn_off", "off": "turn_off",
                   "切换": "toggle", "toggle": "toggle"}
        if parts[0].lower() in act_map:
            if len(parts) < 2:
                text = f"请告诉我要{parts[0]}哪个设备，例如：/家居 {parts[0]} 客厅插座"
                self._say(text, duration=3.0)
                return {"ok": False, "kind": "smarthome", "text": text}
            res = sh.control_device(cfg, parts[1].strip(), act_map[parts[0].lower()])
            if res.get("ok"):
                dev = res.get("device") or {}
                text = f"已执行：{dev.get('name') or parts[1]} → {act_map[parts[0].lower()]}"
                self._say(text, duration=2.8)
                return {"ok": True, "kind": "smarthome", "text": text, "result": res}
            text = f"控制失败：{res.get('error')}"
            self._say(text[:100], duration=4.0)
            return {"ok": False, "kind": "smarthome", "text": text, "error": res.get("error")}
        # 其余当作设备名查询
        dev = sh.find_device(cfg, raw)
        if dev:
            text = sh.format_devices([dev])
            self._say(f"找到设备：{dev.get('name')}", duration=2.8)
            return {"ok": True, "kind": "smarthome", "text": text}
        text = f"未找到设备「{raw}」。\n" + sh.format_devices(sh.list_devices(cfg))
        self._say("未找到匹配设备", duration=2.8)
        return {"ok": False, "kind": "smarthome", "text": text}

    # ------------------------------------------------------------------ 0.15.0 本机软件 / 内容生成 / 商业 / 技能市场
    def _apps_command(self, arg: str = "") -> dict:
        """列出本机已安装软件（可按关键词过滤），提示可自动安装的缺失软件。"""
        from . import localapps as la
        try:
            apps = la.discover_apps(config=self.config)
            q = str(arg or "").strip().lower()
            if q:
                apps = [a for a in apps if q in (str(a.get("name")) + " " + str(a.get("id")) + " " + str(a.get("exe"))).lower()]
            if apps:
                text = f"本机已探测到 {len(apps)} 个软件（显示前 {min(len(apps), 24)} 个）：\n" + la.format_apps(apps[:24], limit=24)
            else:
                text = (f"本机没有找到「{arg}」相关的已装软件。" if q else "没有探测到软件。")
            missing = la.missing_summary(self.config, limit=10)
            text += "\n\n" + missing
        except Exception as exc:
            text = f"软件探测失败：{type(exc).__name__}: {exc}"
        self._say(text[:120], duration=4.0)
        return {"ok": True, "kind": "apps", "text": text}

    def _open_command(self, arg: str = "") -> dict:
        """用本机软件打开文件 / 启动软件；没装时告诉用户 /安装 或自动安装建议。"""
        from . import localapps as la
        target = str(arg or "").strip().strip('"').strip("'")
        if not target:
            text = "用法：/打开 <软件名 或 文件/目录路径>，例如 /打开 excel、/打开 D:\\报表.xlsx"
            self._say(text[:120], duration=3.0)
            return {"ok": False, "kind": "apps", "text": text}
        try:
            p = Path(target).expanduser()
            if p.exists():
                res = la.open_target(str(p), config=self.config)
                text = f"已用默认程序打开：{p}" if res.get("ok") else f"打开失败：{res.get('error')}"
            else:
                res = la.launch_app(target, config=self.config)
                if res.get("ok"):
                    text = f"已启动 {res.get('name')}（pid {res.get('pid')}）"
                else:
                    entry = la.find_catalog(target)
                    text = str(res.get("error"))
                    if entry and entry.get("winget"):
                        text += f"\n本机未安装 {entry['name']}，可对我说「/安装 {entry['name']}」自动安装后使用。"
            self._say(text[:120], duration=4.0)
            return {"ok": bool(res.get("ok")), "kind": "apps", "text": text}
        except Exception as exc:
            text = f"操作失败：{type(exc).__name__}: {exc}"
            return {"ok": False, "kind": "apps", "text": text}

    def _install_command(self, arg: str = "") -> dict:
        """自动安装缺失软件（winget/choco），装完复查。"""
        from . import localapps as la
        name = str(arg or "").strip()
        if not name:
            text = "用法：/安装 <软件名>，例如 /安装 7-Zip、/安装 LibreOffice、/安装 ffmpeg。\n" + la.missing_summary(self.config, limit=10)
            self._say(text[:120], duration=3.0)
            return {"ok": False, "kind": "install", "text": text}
        self._set_state("thinking")
        try:
            res = la.install_app(name, config=self.config)
        finally:
            self._set_state("idle")
        if res.get("ok"):
            text = (f"✅ {res.get('name')} 已安装：{res.get('exe')}" if not res.get("already_installed")
                    else f"{res.get('name')} 本机已经装好了：{res.get('exe')}")
        else:
            text = f"❌ 安装 {name} 未成功：{res.get('error')}"
            if res.get("hint"):
                text += f"\n{res['hint']}"
        self._say(text[:120], duration=4.0)
        return {"ok": bool(res.get("ok")), "kind": "install", "text": text, "result": res}

    def _make_command(self, arg: str = "") -> dict:
        """一句话生成 DOCX/XLSX/PPTX/PDF/SVG/MD/HTML（自研 maker 直写）。"""
        from . import maker
        raw = str(arg or "").strip()
        if not raw:
            text = "用法：/生成 <类型> <需求>，例如 /生成 pptx 给我做一个咖啡店创业路演 10 页；类型：docx/xlsx/pptx/pdf/svg/md/html"
            self._say(text[:120], duration=3.0)
            return {"ok": False, "kind": "maker", "text": text}
        parts = raw.split(None, 1)
        alias = {"文档": "docx", "word": "docx", "表格": "xlsx", "excel": "xlsx", "幻灯片": "pptx", "ppt": "pptx",
                 "演示": "pptx", "图表": "svg", "chart": "svg"}
        kind = parts[0].strip().lower()
        kind = alias.get(kind, kind)
        prompt = parts[1].strip() if len(parts) > 1 else ""
        try:
            kind = maker.normalize_kind(kind)
        except Exception:
            prompt = raw
            kind = "docx"
        if not prompt:
            text = "请再说一下要生成什么内容，例如：/生成 docx 一周工作总结"
            return {"ok": False, "kind": "maker", "text": text}
        self._set_state("thinking")
        try:
            res = maker.make_from_prompt(kind, prompt, self.router, config=self.config)
            text = maker.format_reply(res) + "\n可继续说「/打开 " + res["path"] + "」用本机软件打开查看。"
            self._say("文件已经生成好啦：" + Path(res["path"]).name, duration=4.0)
            return {"ok": True, "kind": "maker", "text": text, "result": {k: v for k, v in res.items() if k != "opened"}}
        except Exception as exc:
            text = f"生成失败：{type(exc).__name__}: {exc}"
            self._say(text[:120], duration=4.0)
            return {"ok": False, "kind": "maker", "text": text}
        finally:
            self._set_state("idle")

    def _business_command(self, arg: str = "") -> dict:
        """商业顾问：给可执行方案（定价/获客/现金流/BP/合同等），或返回经营手册要点。"""
        from . import business as biz
        raw = str(arg or "").strip()
        if raw.lower() in ("主动", "主动经营", "proactive", "自动", "autopilot"):
            return self._business_proactive_command(raw)
        if not raw:
            themes = " / ".join(biz.PLAYBOOKS.keys())
            text = ("我是生意顾问。你可以直接说需求，例如：/生意 在喀山开一家奶茶店，启动资金 15 万，帮我算盈亏平衡和定价；"
                    "或 /账本 看经营报表、/记账 支出 300 原料。\n经营手册主题：" + themes)
            self._say("想做点什么生意？说来听听～", duration=3.5)
            return {"ok": False, "kind": "business", "text": text}
        g = biz.guide(raw)
        guide_hint = biz.guide_text(g) if "topic" in g else ""
        sys_msg = ("你是资深商业顾问。用中文给出务实、可执行的经营建议：先给结论和关键数字（如有测算需求，写出公式与结果），"
                   "再列 3-6 条行动清单，最后指出 1-2 个主要风险或待确认信息。不要空话套话，不要编造用户没提供的数据，缺失数字用【需补充】标注。")
        user = raw
        if guide_hint:
            user += "\n\n（可参考的经营手册要点）\n" + guide_hint[:1200]
        try:
            res = self.router.chat([{"role": "system", "content": sys_msg}, {"role": "user", "content": user}],
                                   max_tokens=700, temperature=0.5)
            text = str(getattr(res, "content", "") or "").strip()
        except Exception as exc:
            text = ""
            if guide_hint:
                text = guide_hint
            else:
                text = f"商业顾问暂时不可用（{type(exc).__name__}）：{exc}。可以先用 /生意 定价 查看经营手册。"
        if not text:
            text = guide_hint or "（模型没有返回内容）"
        self._say(text[:120], duration=5.0)
        return {"ok": True, "kind": "business", "text": text}

    def _business_proactive_command(self, arg: str = "") -> dict:
        """主动做生意：扫描经营台账，生成机会/风险行动清单、营销/催收/回访文案草稿与日报。"""
        from . import business_proactive as bp
        raw = str(arg or "").strip().lower()
        try:
            if raw in ("scan", "扫描"):
                plan = bp.scan(self.config)
                text = bp.format_plan(plan)
                self._say("正在扫描经营台账里的机会和风险～", duration=4.0)
                return {"ok": True, "kind": "business_proactive", "text": text, "plan": plan}
            plan = bp.build_daily_plan(self.config, write=True)
            text = bp.format_plan(plan)
            self._say("经营日报和行动草稿已生成～", duration=4.0)
            return {"ok": True, "kind": "business_proactive", "text": text, "plan": plan}
        except Exception as exc:
            return {"ok": False, "kind": "business_proactive", "text": f"主动经营执行失败：{type(exc).__name__}: {exc}"}

    def _image_command(self, arg: str = "") -> dict:
        """自研图文视觉引擎：/识图 <路径|URL|data:image/...base64,...>"""
        from . import vision_engine as ve
        raw = str(arg or "").strip()
        if not raw:
            return {"ok": False, "kind": "vision", "text": "用法：/识图 <图片路径 或 URL 或 data:image/...>（支持 PNG/BMP/JPEG/GIF/PPM，识别空白图/文字图/绘画插画/照片）"}
        try:
            base_dir = None
            try:
                from .config import config_base_dir
                base_dir = str(config_base_dir(self.config))
            except Exception:
                base_dir = None
            res = ve.analyze_image(raw, base_dir=base_dir)
            text = ve.format_analysis(res)
            self._say("我看完这张图片啦～", duration=4.0)
            return {"ok": bool(res.get("ok")), "kind": "vision", "text": text, "detail": res}
        except Exception as exc:
            return {"ok": False, "kind": "vision", "text": f"图片识别失败：{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------ 0.25.0 自研音色库 / 多语言方言增强
    def _voice_command(self, arg: str = "") -> dict:
        from . import voicebank as vb
        raw = str(arg or "").strip()
        low = raw.lower()
        if not raw or low in ("列表", "list", "状态", "status", "帮助", "help"):
            text = vb.voicebank_status(self.config)
            lines = [f"自研音色库：{text['count']} 个（内置 {text['builtin']}，编译 {text['compiled']}），当前 {text['current_name']}"]
            lines.append(vb.format_voices(config=self.config))
            return {"ok": True, "kind": "voicebank", "text": "\n".join(lines)}
        if low.startswith(("切换 ", "use ", "选择 ", "换 ")):
            name = raw.split(" ", 1)[1].strip()
            try:
                v = vb.set_default_voice(name, self.config)
            except Exception as exc:
                return {"ok": False, "kind": "voicebank", "text": f"切换音色失败：{exc}", "error": str(exc)}
            # 同步到运行时配置，后续 TTS 立即生效
            self.config.setdefault("voicebank", {})["voice"] = v["id"]
            self.config.setdefault("interpret", {}).setdefault("tts", {})["voice"] = v["id"]
            line = f"已切换音色：{v.get('name', v['id'])}（{v['id']}）"
            self._say(line, duration=2.8)
            return {"ok": True, "kind": "voicebank", "text": line, "voice": v["id"]}
        if low.startswith(("导入", "import ", "导入语音包 ")):
            path = raw
            for p in ("导入语音包", "导入", "import"):
                if path.lower().startswith(p):
                    path = path[len(p):].strip()
                    break
            if not path:
                return {"ok": False, "kind": "voicebank", "text": "用法：/音色 导入 <zip或目录路径>"}
            try:
                res = vb.import_pack(path, config=self.config)
            except Exception as exc:
                return {"ok": False, "kind": "voicebank", "text": f"导入失败：{exc}", "error": str(exc)}
            lines = [f"语音包导入完成：{res.get('pack')}，元数据名称 {res.get('names_found')} 个，生成音色 {len(res.get('created') or [])} 个"]
            for v in res.get("created") or []:
                lines.append(f"  - {v['id']} · {v['name']}")
            if res.get("opaque_dat"):
                lines.append(f"  说明：{res['opaque_dat']} 个第三方专有 .dat 未解码/未复制，仅用听感分类映射自研参数。")
            return {"ok": True, "kind": "voicebank", "text": "\n".join(lines), "result": res}
        if low.startswith(("试听", "speak ", "说 ")):
            text = raw
            for p in ("试听", "speak", "说"):
                if text.lower().startswith(p):
                    text = text[len(p):].strip()
                    break
            if not text:
                text = "你好，我是东方青龙小龙女，这是 AmikaNG 自研音色。"
            cur = vb.default_voice(self.config) or vb.resolve_voice("longnv", self.config)
            try:
                from . import voice_studio as vs
                info = vs.synthesize(text, voice=cur["id"], backend="local", config=self.config)
            except Exception as exc:
                return {"ok": False, "kind": "voicebank", "text": f"试听合成失败：{exc}", "error": str(exc)}
            return {"ok": True, "kind": "voicebank",
                    "text": f"已用音色「{cur.get('name', cur['id'])}」合成：{info.get('audio')}，可点击播放。", "audio": info.get("audio")}
        if low.startswith(("编译", "compile ")):
            return {"ok": True, "kind": "voicebank",
                    "text": "参考音频编译请在命令行执行：amika-ng voicebank compile <参考.wav> --name 我的音色"}
        if low.startswith(("删除 ", "remove ", "delete ")):
            import os as _os
            from pathlib import Path as _P
            name = raw.split(" ", 1)[1].strip()
            v = vb.resolve_voice(name, self.config)
            if not v or v.get("builtin"):
                return {"ok": False, "kind": "voicebank", "text": "只能删除自己编译的音色，内置音色不可删除。"}
            try:
                _os.unlink(v.get("file"))
            except Exception as exc:
                return {"ok": False, "kind": "voicebank", "text": f"删除失败：{exc}"}
            return {"ok": True, "kind": "voicebank", "text": f"已删除自研音色：{v.get('name', name)}"}
        # 其余参数视为音色名切换
        return self._voice_command("切换 " + raw)

    def _lingua_command(self, arg: str = "") -> dict:
        from . import lingua_boost as lb
        raw = str(arg or "").strip()
        low = raw.lower()
        if not raw or low in ("状态", "status", "帮助", "help"):
            st = lb.lingua_status()
            lines = [f"多语言与方言增强：支持 {st['languages']} 个语种 + {st['dialects']} 类中国方言"]
            lines.append("方言：" + "、".join(d["name"] for d in st["dialect_list"]))
            lines.extend("  - " + s for s in st["strategies"])
            lines.append("边界：" + st["accuracy_boundary"])
            return {"ok": True, "kind": "lingua", "text": "\n".join(lines), "status": st}
        if low.startswith(("识别", "detect")):
            txt = raw
            for p in ("识别", "detect"):
                if txt.lower().startswith(p):
                    txt = txt[len(p):].strip()
                    break
            res = lb.detect_language(txt)
            text = f"语种：{res.get('lang_name')}（{res.get('lang')}），置信度 {res.get('confidence')}；方言：{res.get('dialect_name') or '无'}"
            return {"ok": True, "kind": "lingua", "text": text, "result": res}
        if low.startswith(("方言", "dialect")):
            txt = raw
            for p in ("方言", "dialect"):
                if txt.lower().startswith(p):
                    txt = txt[len(p):].strip()
                    break
            res = lb.enhance_transcript(txt, config=self.config)
            text = f"识别为 {res.get('dialect_name') or '普通话/未命中方言'}，置信度 {res.get('confidence')}；规范化：{res.get('text')}"
            if res.get("applied"):
                text += "\n应用规则：" + "；".join(res["applied"])
            return {"ok": True, "kind": "lingua", "text": text, "result": res}
        # 直接对一句话做增强
        res = lb.enhance_transcript(raw, config=self.config)
        text = f"增强结果：{res.get('text')}\n语种：{res.get('lang_name')}；方言：{res.get('dialect_name') or '无'}；置信度：{res.get('confidence')}；需复核：{res.get('needs_review')}"
        return {"ok": True, "kind": "lingua", "text": text, "result": res}

    def _lang_command(self, arg: str = "") -> dict:
        """多语言文本识别与统计：/语言 <任意语言文本>"""
        from . import multilang as ml
        raw = str(arg or "").strip()
        if not raw:
            return {"ok": False, "kind": "multilang", "text": "用法：/语言 <任意语言文本>（识别语种/文字系统/字符统计/分句）"}
        st = ml.text_stats(raw)
        text = ml.format_stats(raw)
        return {"ok": True, "kind": "multilang", "text": text, "detail": {k: v for k, v in st.items() if k != "normalized"}}

    def _ledger_command(self, arg: str = "", prefix: bool = False) -> dict:
        """经营台账：/账本 看报表；/记账 支出 300 原料 进货；/记账 收入 1200 销售 现金"""
        from . import business as biz
        cur = biz.business_cfg(self.config).get("currency") or "¥"
        raw = str(arg or "").strip()
        led = None
        try:
            led = biz.ledger_from_config(self.config)
            if not raw:
                rep = led.report()
                text = led.report_text(rep, cur) + "\n\n记账：/记账 收入 1200 销售 卖货备注 ｜ /记账 支出 300 原料 进货"
                return {"ok": True, "kind": "ledger", "text": text}
            words = raw.replace("，", " ").split()
            kind = words[0]
            if kind not in ("收入", "支出", "income", "expense"):
                if prefix:
                    text = "用法：/记账 收入|支出 <金额> [分类] [备注]"
                    return {"ok": False, "kind": "ledger", "text": text}
                return self._ledger_extra(led, raw, cur)
            if len(words) < 2:
                text = "用法：/记账 收入|支出 <金额> [分类] [备注]"
                return {"ok": False, "kind": "ledger", "text": text}
            amount = float(words[1])
            category = words[2] if len(words) > 2 else ("其他收入" if kind in ("收入", "income") else "其他支出")
            note = " ".join(words[3:]) if len(words) > 3 else ""
            res = led.add_transaction(kind, amount, category=category, note=note)
            rep = led.report()
            text = (f"✅ 已记一笔{biz.guide and ('收入' if res['kind'] == 'income' else '支出')}：{category} {cur}{res['amount']:,.2f}"
                    f"\n当前累计：销售额 {cur}{rep['sales_revenue']:,.2f}，费用 {cur}{rep['expenses']:,.2f}，净利润 {cur}{rep['net_profit']:,.2f}")
            self._say(text.split("\n")[0], duration=3.5)
            return {"ok": True, "kind": "ledger", "text": text, "result": res}
        except Exception as exc:
            return {"ok": False, "kind": "ledger", "text": f"账本操作失败：{type(exc).__name__}: {exc}"}
        finally:
            if led is not None:
                led.close()

    def _ledger_extra(self, led, raw: str, cur: str) -> dict:
        """台账的其他快捷指令：商品 / 客户 / 开单 / 补货。"""
        words = raw.replace("，", " ").split()
        head = words[0]
        try:
            if head in ("商品", "库存"):
                prods = led.list_products()
                text = "商品库存：\n" + ("\n".join(f"  {p['sku']} {p['name']} 售价 {cur}{p['price']:.2f} 成本 {cur}{p['unit_cost']:.2f} 库存 {p['stock']:g}" for p in prods) or "（暂无）")
                return {"ok": True, "kind": "ledger", "text": text}
            if head in ("客户",):
                cs = led.list_customers()
                text = "客户：\n" + ("\n".join(f"  #{c['id']} {c['name']} {c.get('phone') or ''}" for c in cs) or "（暂无）")
                return {"ok": True, "kind": "ledger", "text": text}
            if head in ("开单", "销售") and len(words) >= 3:
                customer = words[1]
                items = []
                for tok in words[2:]:
                    k, _, q = tok.partition(":")
                    items.append((k, float(q or 1), None))
                res = led.add_order(customer, items)
                text = f"✅ 开单成功：订单#{res['order_id']} {res['customer']} 合计 {cur}{res['total']:,.2f}（成本 {cur}{res['cost']:,.2f}，毛利 {cur}{res['gross_profit']:,.2f}）"
                return {"ok": True, "kind": "ledger", "text": text, "result": res}
            text = ("台账用法：/账本 看报表；/记账 收入|支出 金额 分类 备注；/账本 商品；/账本 客户；/账本 开单 客户 SKU:数量；/账本 补货 SKU 数量")
            return {"ok": False, "kind": "ledger", "text": text}
        except Exception as exc:
            return {"ok": False, "kind": "ledger", "text": f"账本操作失败：{type(exc).__name__}: {exc}"}

    def _hub_command(self, arg: str = "") -> dict:
        """DSH 插件市场：/技能 <关键词> 搜索；无参数看 11 大类原生覆盖对照。"""
        from . import plugin_hub as hub
        q = str(arg or "").strip()
        try:
            if not q:
                text = hub.format_cover(hub.cover(self.config))
                self._say("DSH 市场的 11 大类能力我都有对应的自研模块哦。", duration=4.0)
                return {"ok": True, "kind": "hub", "text": text}
            res = hub.search(q, limit=5, sort="relevance", config=self.config)
            text = hub.format_results(res)
            if res.get("results"):
                adv = hub.native_advice(res["results"][0])
                text += f"\n\nAmikaNG 自研对应：{adv.get('native')}\n技能型插件可说「/学 {res['results'][0]['slug']}」吸收进自研技能库。"
            else:
                text += "\n没有搜到相关 DSH 插件；可以直接问我怎么做，我用自研能力处理。"
            self._say(text.split("\n")[0], duration=4.0)
            return {"ok": True, "kind": "hub", "text": text}
        except Exception as exc:
            text = f"DSH 技能市场不可用：{type(exc).__name__}: {exc}"
            return {"ok": False, "kind": "hub", "text": text}

    def _learn_command(self, arg: str = "") -> dict:
        """吸收 DSH 技能型插件（SKILL.md）进 AmikaNG 自研技能库。"""
        from . import plugin_hub as hub
        slug = str(arg or "").strip()
        if not slug:
            text = "用法：/学 <DSH 插件名>，例如 /学 bloomtutor。先用 /技能 <关键词> 搜索。"
            return {"ok": False, "kind": "hub", "text": text}
        try:
            out = hub.import_skill(slug, config=self.config)
            text = ("✅ 已吸收技能「" + str(out.get("slug")) + "」进自研技能库：" + str(out.get("path"))
                    + "\n无需 Node/DSH，对话与工具 Agent 遇到匹配任务会自动按该技能流程执行。")
            self._say("学会啦！", duration=3.0)
            return {"ok": True, "kind": "hub", "text": text, "result": out}
        except Exception as exc:
            text = f"吸收失败：{type(exc).__name__}: {exc}"
            return {"ok": False, "kind": "hub", "text": text}

    def _realtime_result_cb(self, res: dict) -> None:
        """实时语音每轮结果回调：更新桌宠气泡并转发给宿主（桌宠聊天面板）。"""
        try:
            text = str((res or {}).get("text") or "").strip()
            if text:
                self._say(text, duration=max(3.0, min(12.0, len(text) * 0.12)))
        except Exception:
            pass
        cb = self.on_realtime_result
        if callable(cb):
            try:
                cb(res)
            except Exception:
                pass

    # ------------------------------------------------------------------ 对话
    def _chat(self, text: str, *, deep: Optional[bool] = None) -> dict:
        from . import deepthink as _dt
        att_ctx = ""
        if self._attachments:
            try:
                from .attachments import build_context
                att_ctx, _used = build_context(self.config, self._attachments)
            except Exception:
                att_ctx = ""
        use_deep = self._dt_should_deep(_dt, text, deep)
        self._set_state("thinking")
        model = ""
        source = "router"
        reply = ""
        deep_res: Optional[dict] = None
        sb_out: Optional[dict] = None
        _sbc = self.config.get("superbody") if isinstance(self.config, dict) else None
        _sb_enabled = _sbc.get("enabled", True) if isinstance(_sbc, dict) else True
        sb = self._superbody if self._superbody is not None else (self.superbody if _sb_enabled else None)
        if use_deep:
            base: list[dict] = [{"role": "system", "content": self.persona}]
            mem_text = self._memory_hint(text)
            if mem_text:
                base.append({"role": "system", "content": f"你记得的与用户相关的长期记忆：\n{mem_text}"})
            if att_ctx:
                base.append({"role": "system", "content": (
                    "用户刚上传的附件内容如下（回答时请结合这些内容，并注明出自哪个附件）：\n" + att_ctx)})
            for role, content in self._history[-self.max_history:]:
                base.append({"role": role, "content": content})
            brain = self.brain
            backend = brain if brain is not None else self.router
            deep_res = _dt.run_deep_think(text, config=self.config, backend=backend, base_messages=base)
            if deep_res.get("ok"):
                reply = str(deep_res.get("answer") or "").strip()
                model = str(deep_res.get("model") or "")
                source = "deepthink"
            else:
                self.last_error = f"deepthink: {deep_res.get('error')}"
        if not reply and sb is not None:
            sb_out = sb.chat(text, persona=self.persona, history=self._history[-self.max_history:],
                             max_tokens=512, temperature=0.7, context=att_ctx, lang=self.lang,
                             use_memory=True, persist=True, speak=False, react=True)
            if not sb_out.get("ok"):
                raise RuntimeError(str(sb_out.get("error") or sb_out.get("text") or "超级多模态大脑调用失败"))
            reply = str(sb_out.get("text") or "").strip() or "（模型没有返回内容）"
            model = str(sb_out.get("model") or "")
            raw = sb_out.get("raw") or {}
            source = str(sb_out.get("source") or raw.get("source") or "amika_super")
            if source in ("amika-super-1", "Amika-Super"):
                source = "amika_super"
        if not reply:
            # 0.28.0：不再回退本地大模型/路由器；自研 Amika-Super 自身托底
            raise RuntimeError("自研超模型未返回内容，且已禁用本地模型托底")
        # 自动收集对话数据（供自进化续训）：只收集大模型/远端的回答（质量更高），自研模型自己的回答不重复收集
        if source not in ("amika_self", "deepthink"):
            self._collect_dialogue(text, reply, source="router")
        elif source == "deepthink":
            self._collect_dialogue(text, reply, source="deepthink")
        self._history.append(("user", text))
        self._history.append(("assistant", reply))
        self._history = self._history[-self.max_history * 2:]
        self._set_state("idle")
        self._say(reply, duration=max(4.0, min(14.0, len(reply) * 0.16)))
        out = {"ok": True, "kind": "chat", "text": reply, "model": model, "source": source,
               "deep_think": bool(source == "deepthink")}
        if sb_out is not None:
            out["superbody"] = True
            out["multimodal"] = bool(sb_out.get("multimodal"))
            out["modalities"] = sb_out.get("modalities")
            out["memory_hits"] = sb_out.get("memory_hits") or []
            out["perception"] = sb_out.get("perception")
            out["body"] = sb_out.get("body")
        if deep_res is not None:
            out["thinking_stages"] = [s.get("stage") for s in (deep_res.get("stages") or [])]
            out["thinking_summary"] = deep_res.get("summary")
        return out

    def _dt_should_deep(self, dt, text: str, deep: Optional[bool]) -> bool:
        if deep is not None:
            return bool(deep)
        try:
            return bool(dt.should_deep_think(text, self.config, mode_override=self._deep_mode))
        except Exception:
            return False

    # ------------------------------------------------------------------ 自研模型 / 自进化 / 独立科研 直令
    def _collect_dialogue(self, user_text: str, reply: str, *, source: str = "router") -> bool:
        sc = self.config.get("selfmodel") if isinstance(self.config, dict) else None
        if not isinstance(sc, dict) or sc.get("collect_data", True) is False:
            return False
        try:
            from .selfmodel import corpus as sm_corpus, train as sm_train
            paths = sm_train.model_paths(self.config)
            return sm_corpus.collect_dialogue(paths["conversations"], user_text, reply, source=source)
        except Exception:
            return False

    def maybe_auto_evolve(self) -> Optional[threading.Thread]:
        """对话数据攒够 auto_evolve_every 条后，后台续训自研模型（验证集变差会自动回滚）。"""
        sc = self.config.get("selfmodel") if isinstance(self.config, dict) else None
        if not isinstance(sc, dict) or sc.get("enabled", True) is False or sc.get("auto_evolve", True) is False:
            return None
        if self._evolve_thread is not None and self._evolve_thread.is_alive():
            return None
        try:
            from .selfmodel import corpus as sm_corpus, evolve as sm_evolve, train as sm_train
            if not sm_train.model_exists(self.config):
                return None
            paths = sm_train.model_paths(self.config)
            total = sm_corpus.count_conversations(paths["conversations"])
            state_path = paths["dir"] / "evolve_state.json"
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except Exception:
                state = {}
            last = int(state.get("last_count") or 0)
            every = max(1, int(sc.get("auto_evolve_every") or 10))
            if total - last < every:
                return None
            steps = int(sc.get("auto_evolve_steps") or sc.get("evolve_steps") or 30)

            def _run():
                try:
                    rec = sm_evolve.evolve_data(self.config, steps=steps, verbose=False)
                    state_path.write_text(json.dumps({"last_count": total, "last_ts": time.time(), "last_status": rec.get("status")}, ensure_ascii=False), encoding="utf-8")
                    if self._brain is not None:
                        self._brain.reload()
                except Exception as exc:
                    self.last_error = f"auto_evolve: {type(exc).__name__}: {exc}"

            t = threading.Thread(target=_run, name="amika-selfmodel-evolve", daemon=True)
            t.start()
            self._evolve_thread = t
            return t
        except Exception:
            return None

    def _evolve(self, arg: str) -> dict:
        from .selfmodel import evolve as sm_evolve, train as sm_train
        sc = dict(self.config.get("selfmodel") or {})
        steps = int(sc.get("evolve_steps") or 30)
        a = str(arg or "").strip()
        low = a.lower()
        kind = "evolve"
        if low.startswith("code"):
            goal = a[4:].strip()
            if not goal:
                text = "用法：/evolve code <改进目标>，例如：/evolve code 给自研模型增加词表统计命令"
                self._say(text[:120], duration=5.0)
                return {"ok": False, "kind": kind, "text": text}
            rec = sm_evolve.evolve_code(self.config, goal, router=self.router, apply=False, test=False, verbose=False)
            rec.pop("sandbox_tail", None)
            text = (f"代码进化提案：状态={rec.get('status')}；{rec.get('summary') or rec.get('error') or '（无摘要）'}。"
                    f"提案已保存到 {rec.get('proposal_path') or '（无）'}，尚未应用到代码；"
                    f"确认后可用 `amika-ng selfmodel evolve-code --apply --test` 在沙盒跑测试并应用。")
            if rec.get("errors"):
                text += " 校验问题：" + "；".join(rec["errors"])
            self._say(text[:200], duration=10.0)
            return {"ok": True, "kind": kind, "text": text, "result": rec}
        if low in ("status", "状态", "历史", "history"):
            hist = sm_evolve.read_history(sm_train.model_paths(self.config)["dir"], limit=5)
            lines = [f"- {h.get('time')} {h.get('kind')}/{h.get('status')} prev={h.get('prev_val')} new={h.get('new_val')} "
                     f"{h.get('summary') or h.get('goal') or ''}" for h in hist]
            text = "自进化历史：\n" + ("\n".join(lines) if lines else "（还没有进化记录）")
            self._say(text[:200], duration=8.0)
            return {"ok": True, "kind": kind, "text": text, "history": hist}
        if low in ("research", "科研", "自科研", "研究"):
            rec = sm_evolve.self_research_evolve(self.config, router=self.router, steps=steps, verbose=False)
            study = rec.get("self_research") or {}
            text = (f"自科研进化：{rec.get('status')}（val {rec.get('prev_val')} → {rec.get('new_val')}）；"
                    f"失败样本 {study.get('failures', 0)} 条，合成新对话 {study.get('pairs', 0)} 条。")
        else:
            rec = sm_evolve.evolve_data(self.config, steps=steps, verbose=False)
            text = f"数据自进化：{rec.get('status')}（val {rec.get('prev_val')} → {rec.get('new_val')}，steps={rec.get('steps')}）"
        if self._brain is not None:
            try:
                self._brain.reload()
            except Exception:
                pass
        self._say(text[:200], duration=8.0)
        return {"ok": True, "kind": kind, "text": text, "result": rec}

    def _research_command(self, question: str) -> dict:
        rc = dict(self.config.get("research") or {})
        if rc.get("enabled", True) is False:
            text = "独立科研模块在配置里被禁用了（research.enabled=false）。"
        elif not question:
            text = "用法：/research <研究问题>，例如：/research 短视频使用时长对大学生注意力的影响"
        else:
            self._set_state("thinking")
            self._do_action("think", 2.0)
            try:
                from .research.pipeline import research_brief
                text = research_brief(self.config, question, router=self._router, online=bool(rc.get("online_search", True)))
            except Exception as exc:
                text = f"研究任务出错：{type(exc).__name__}: {exc}"
            self._set_state("idle")
        self._say(text[:200], duration=10.0)
        return {"ok": True, "kind": "research", "text": text}

    def _paper_command(self, arg: str) -> dict:
        a = str(arg or "").strip()
        if not a:
            text = "用法：/paper <论文文件路径或论文文本>"
        else:
            self._set_state("thinking")
            try:
                from .research.paper import analyze_paper
                from .research.pipeline import read_paper_file
                src_text = read_paper_file(a) if os.path.exists(a) else a
                an = analyze_paper(src_text, router=self._router)
                lines = ["【论文精读】标题：" + (os.path.basename(a) if os.path.exists(a) else "（粘贴文本）")]
                if an.get("summary"):
                    lines.append("摘要：" + an["summary"])
                if an.get("contributions"):
                    lines.append("贡献：" + "；".join(an["contributions"][:3]))
                if an.get("method"):
                    lines.append("方法：" + an["method"])
                if an.get("findings"):
                    lines.append("发现：" + "；".join(an["findings"][:3]))
                if an.get("limitations"):
                    lines.append("局限：" + "；".join(an["limitations"][:3]))
                if an.get("keywords"):
                    lines.append("关键词：" + "、".join(an["keywords"][:8]))
                text = "\n".join(lines)
            except Exception as exc:
                text = f"论文精读失败：{type(exc).__name__}: {exc}"
            self._set_state("idle")
        self._say(text[:200], duration=10.0)
        return {"ok": True, "kind": "paper", "text": text}

    def _draft_command(self, pid: str = "") -> dict:
        """从科研台账生成 IMRaD 论文初稿 + LaTeX/BibTeX/自查清单，落到 reports/<项目>-manuscript/。"""
        try:
            from .research import load_project, export_manuscript
            from .research.pipeline import reports_dir
            proj = load_project(self.config, pid or "")
            out = reports_dir(self.config) / f"{proj.id}-manuscript"
            res = export_manuscript(proj, out, router=self._router)
            proj.add_report(res["files"]["markdown"], title="论文初稿（IMRaD）", kind="manuscript")
            proj.save()
            chk = res["checklist"]
            text = (f"【论文初稿】{res['title']}（{res['words']} 词）已生成：\n"
                    f"- Markdown：{res['files']['markdown']}\n- LaTeX：{res['files']['latex']}\n"
                    f"- BibTeX：{res['files']['bibtex']}\n- 投稿自查：{chk['score']}/100，{chk['verdict']}"
                    + (f"（待补：{'；'.join(chk['missing'][:4])}）" if chk.get("missing") else ""))
        except Exception as exc:
            text = f"论文初稿生成失败：{type(exc).__name__}: {exc}"
        self._say(text[:200], duration=10.0)
        return {"ok": True, "kind": "draft", "text": text}

    def _agenda_command(self, pid: str = "") -> dict:
        """根据科研台账的证据缺口生成下一步研究议程。"""
        try:
            from .research import load_project, next_questions, agenda_markdown
            proj = load_project(self.config, pid or "")
            text = agenda_markdown(next_questions(proj))
        except Exception as exc:
            text = f"研究议程生成失败：{type(exc).__name__}: {exc}"
        self._say(text[:200], duration=10.0)
        return {"ok": True, "kind": "agenda", "text": text}

    def _upload_command(self, arg: str = "") -> dict:
        """上传本地文件/目录/图片/文档/音视频/压缩包，或 http(s) 直链 / data URL → 附件库；随后对话自动带入附件内容。"""
        from . import attachments as att
        raw = str(arg or "").strip().strip('"').strip("'")
        # 支持一次传多个：用 ; 或换行分隔（Windows 路径里的盘符冒号不受影响）
        targets = [t.strip().strip('"').strip("'") for t in re.split(r"[\n;]+", raw) if t.strip()] if raw else []
        if not targets:
            text = ("用法：/上传 <文件或目录路径 / http(s) 直链 / data URL>（可一次传多个，用 ; 或换行分隔）。\n"
                    "支持：图片 png/jpg/webp/bmp/gif、文档 txt/md/csv/json/pdf/docx/xlsx/pptx/epub/html、"
                    "音频 mp3/wav/m4a/flac/ogg、视频 mp4/mkv/webm、压缩包 zip/rar/7z，以及其它任意文件；"
                    "OneDrive/坚果云/Google Drive 等已同步到本地的云盘目录可直接填其路径；"
                    "网盘分享页（百度网盘/夸克/阿里云盘等）请先在网盘里下载或生成直链。")
            self._say(text[:160], duration=8.0)
            return {"ok": False, "kind": "upload", "text": text}
        try:
            records = [att.ingest(self.config, t) for t in targets]
            ok_recs = [r for r in records if r.get("ok")]
            for r in ok_recs:
                rid = r.get("id")
                if rid and rid not in self._attachments:
                    self._attachments.append(rid)
            self._attachments = self._attachments[-5:]     # 最近 5 个附件进入对话上下文
            lines = [att.format_reply(r) for r in records]
            head = f"已上传 {len(ok_recs)}/{len(records)} 个文件：" if len(records) > 1 else ""
            tail = "\n接下来直接向我提问即可，我会结合附件内容回答。" if ok_recs else ""
            text = head + "\n".join(lines) + tail
        except Exception as exc:
            text = f"上传失败：{type(exc).__name__}: {exc}"
            return {"ok": False, "kind": "upload", "text": text, "error": str(exc)}
        self._say(text[:200], duration=8.0)
        return {"ok": True, "kind": "upload", "text": text, "attachments": [r.get("id") for r in ok_recs]}

    def _brain_status_command(self) -> dict:
        b = self.brain
        if b is None:
            text = "自研模型未启用（配置中缺少 selfmodel 段或被禁用）。"
        else:
            st = b.status()
            be = st.get("backend") or {}
            if st.get("self_ready"):
                text = (f"自研模型：已加载 {be.get('model_id')}（{be.get('params')} 参数，词表 {be.get('vocab_size')}，"
                        f"训练步数 {be.get('steps')}，验证损失 {be.get('val_loss')}）；模式={st.get('mode')}；统计={st.get('stats')}")
            else:
                text = f"自研模型：未训练/未加载（{be.get('last_error') or '缺少模型文件'}）。可运行 `amika-ng selfmodel train` 或说 /evolve。"
        return {"ok": True, "kind": "status", "text": text}

    def _memory_hint(self, query: str) -> str:
        try:
            hits = self.memory.search(query, k=4)
        except Exception:
            return ""
        lines = []
        for h in hits or []:
            c = str(h.get("content") or "").strip()
            if c:
                lines.append("- " + c[:160])
        return "\n".join(lines[:4])

    # ------------------------------------------------------------------ 工具 Agent
    def _agent(self, task: str) -> dict:
        t = str(task or "").strip()
        if not t:
            msg = "要交给我什么任务呢？例如：/agent 帮我总结桌面上最近修改的文件"
            return {"ok": False, "kind": "agent", "text": msg}
        self._set_state("thinking")
        self._do_action("think", 2.0)
        from .agent import AgentRunner, build_registry
        router = self.router
        registry = build_registry(self.config, router=router)
        runner = AgentRunner(self.config, router, registry=registry)
        res = runner.run(t)
        self._set_state("idle")
        if getattr(res, "ok", False):
            reply = str(getattr(res, "answer", "") or "").strip() or "（任务完成，但没有返回内容）"
        else:
            reply = f"任务没完成：{getattr(res, 'error', '未知错误')}"
        tools = list(getattr(res, "tools_used", []) or [])
        self._history.append(("user", f"/agent {t}"))
        self._history.append(("assistant", reply))
        self._history = self._history[-self.max_history * 2:]
        self._say(reply[:260], duration=max(4.0, min(16.0, len(reply) * 0.12)))
        return {"ok": bool(getattr(res, "ok", False)), "kind": "agent", "text": reply, "tools_used": tools,
                "model": str(getattr(res, "model", "") or "")}

    # ------------------------------------------------------------------ 记忆
    def _remember(self, content: str) -> dict:
        if not content:
            return {"ok": False, "kind": "remember", "text": "要记住什么呢？"}
        self.memory.add_memory(content, title=content[:24], kind="note", source="pet_assistant")
        reply = f"记住啦：{content}"
        self._say(reply[:100], duration=4.0)
        return {"ok": True, "kind": "remember", "text": reply}

    def _recall(self, query: str) -> dict:
        hits = []
        try:
            hits = self.memory.search(query, k=5)
        except Exception as exc:
            self.last_error = str(exc)
        if not hits:
            reply = "我翻了翻记忆…暂时没想起相关的事呢，你可以说「记住……」告诉我～"
        else:
            items = [f"· {str(h.get('content') or '').strip()[:100]}" for h in hits[:3] if h.get("content")]
            reply = "我记得这些：\n" + "\n".join(items)
        self._say(reply[:160], duration=max(4.0, min(12.0, len(reply) * 0.15)))
        return {"ok": True, "kind": "recall", "text": reply, "count": len(hits)}

    # ------------------------------------------------------------------ 看屏幕
    def _look(self, question: Optional[str], source: str = "screen") -> dict:
        """通过超级多模态层看屏幕或摄像头，并注入超模型大脑回答。"""
        is_cam = str(source or "screen").lower() in ("camera", "cam", "摄像头")
        self._set_state("thinking")
        self._do_action("look" if is_cam else "think", 1.6)
        try:
            res = self.superbody.look(question, source=("camera" if is_cam else "screen"), speak=False)
        except Exception as exc:
            res = {"ok": False, "kind": "look", "text": f"{'摄像头' if is_cam else '屏幕'}画面查看失败：{type(exc).__name__}: {exc}"}
        reply = str(res.get("text") or "")
        self._set_state("idle")
        if reply:
            if res.get("ok"):
                self._history.append(("user", f"/{'camera' if is_cam else 'screen'} {question or ''}".strip()))
                self._history.append(("assistant", reply))
                self._history = self._history[-self.max_history * 2:]
            self._say(reply[:200], duration=max(4.0, min(14.0, len(reply) * 0.14)))
        out = dict(res)
        out["kind"] = "look"
        out["superbody"] = True
        out["vision_source"] = "camera" if is_cam else "screen"
        return out

    # ------------------------------------------------------------------ 语音输入
    def record_wav(self, seconds: Optional[float] = None) -> str:
        """录一段麦克风（自研 WASAPI + 增强）→ 16k 单声道 WAV 路径。"""
        from .interpret.capture import (CaptureError, capture_blocks, ensure_com_initialized,
                                        list_input_devices, select_device)
        from .selfmodel.audio_enhance import build_enhancer
        acfg = dict((self.config.get("interpret") or {}).get("audio") or {})
        backend = acfg.get("backend") or "auto"
        dur = float(seconds or ((self.config.get("live2d") or {}).get("voice_seconds") or 5.0))
        ensure_com_initialized()
        dev = select_device(list_input_devices(backend), acfg.get("mic") or "auto", "input")
        if dev is None:
            raise PetAssistantError("未找到可用麦克风")
        sr = int(acfg.get("sample_rate") or 16000)
        block_ms = int(acfg.get("block_ms") or 100)
        stop = threading.Event()
        chunks: list[bytes] = []
        started = time.time()
        try:
            for pcm in capture_blocks(dev, stop, block_ms=block_ms, native_rate=sr):
                chunks.append(pcm)
                if time.time() - started >= dur:
                    stop.set()
                    break
        except CaptureError as exc:
            raise PetAssistantError(f"麦克风采集失败：{exc}") from exc
        raw = b"".join(chunks)
        if not raw:
            raise PetAssistantError("没有采集到音频")
        enhancer = build_enhancer(self.config, source="mic")
        if enhancer is not None:
            try:
                raw = enhancer.process(raw)
            except Exception:
                pass
        wav_dir = os.path.join(tempfile.gettempdir(), "amika_pet_voice")
        os.makedirs(wav_dir, exist_ok=True)
        path = os.path.join(wav_dir, f"mic_{int(time.time() * 1000)}.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(raw)
        return path

    def record_and_transcribe(self, seconds: Optional[float] = None) -> str:
        """录音 → 超级多模态统一语音链路（自研 ASR 优先，Whisper 回退）。"""
        path = self.record_wav(seconds)
        try:
            info = self.superbody.transcribe(path, language=None)
        except Exception as exc:
            raise PetAssistantError(f"语音识别失败：{exc}") from exc
        if not info.get("ok"):
            raise PetAssistantError(f"语音识别失败：{info.get('error') or '未知错误'}")
        self._last_asr = info
        text = str(info.get("text") or "").strip()
        if not text:
            raise PetAssistantError("没有识别出语音内容")
        return text

    # ------------------------------------------------------------------ 语音播报 + 口型
    def speak(self, text: str) -> bool:
        """合成并播放语音（自研 TTS 优先 + 包络驱动身体口型）。返回是否成功播报。"""
        t = str(text or "").strip()
        if not t:
            return False
        try:
            from . import digitalhuman_toolbox as _dh
            _dh.CURRENT.set_emotion(_dh._sentiment(t))   # 小龙女说话时带情绪表情
        except Exception:
            _dh = None
        try:
            info = self.superbody.say(t[:400], lang=self.lang, block=True)
            try:
                if _dh is not None:
                    _dh.CURRENT.expression = {}
            except Exception:
                pass
            self._last_tts = info
            ok = bool(info.get("ok") and info.get("played"))
            if not ok:
                self.last_error = f"TTS: {info.get('error') or info.get('play_error') or '未播放'}"
            if self.companion is not None:
                try:
                    self.companion.set_level(0.0)
                except Exception:
                    pass
            self._set_state("idle")
            return ok
        except Exception as exc:
            self.last_error = f"TTS: {type(exc).__name__}: {exc}"
            if self.companion is not None:
                try:
                    self.companion.set_level(0.0)
                except Exception:
                    pass
            self._set_state("idle")
            return False

    def stop_speaking(self) -> None:
        try:
            ev = getattr(self, "_tts_stop", None)
            if ev is not None:
                ev.set()
            if self._superbody is not None:
                self._superbody.stop_speaking()
            from .interpret import tts as tts_mod
            tts_mod.stop_playback()
        except Exception:
            pass

    def speak_async(self, text: str, on_done: Optional[Callable[[bool], None]] = None) -> None:
        def _run():
            ok = self.speak(text)
            if on_done:
                try:
                    on_done(ok)
                except Exception:
                    pass
        threading.Thread(target=_run, name="amika-pet-tts", daemon=True).start()

    # ------------------------------------------------------------------ 小工具
    def _set_state(self, state: str) -> None:
        if self.companion is not None:
            try:
                self.companion.set_state(state)
            except Exception:
                pass

    def _do_action(self, action: str, duration: Optional[float] = None) -> None:
        if self.companion is not None:
            try:
                self.companion.state.set_expression("happy")
                self.companion.do_action(action, duration)
            except Exception:
                pass

    def _say(self, text: str, *, duration: float = 6.0) -> None:
        if self.companion is not None:
            try:
                self.companion.say(text, duration=duration)
                # 适配层若未自带融合（旧/第三方 companion），由助手补上同一次融合
                fusion = getattr(self.companion, "dh_fusion", None)
                if fusion is not None and not getattr(self.companion, "_fusion_auto_say", False):
                    fusion.apply_speech(text, duration=duration, source="assistant", already_said=True)
            except Exception:
                pass

    def _natural_avatar_command(self, text: str) -> Optional[dict]:
        """0.23.1：把融合化身控制内嵌为自然语言能力。"""
        raw = str(text or "").strip()
        if not raw or raw.startswith("/") or self.companion is None:
            return None
        try:
            from .dh_fusion import parse_natural_avatar_command
            cmd = parse_natural_avatar_command(raw)
        except Exception:
            return None
        if not cmd:
            return None
        comp = self.companion
        fusion = getattr(comp, "dh_fusion", None)
        intent = cmd.get("intent")
        if intent == "character":
            key = str(cmd.get("character") or "")
            ch = comp.set_digital_human_character(key) if comp is not None else None
            if ch is None and fusion is not None:
                ch = fusion.set_character(key)
            if ch is None:
                return {"ok": False, "kind": "avatar", "text": "没有找到这个角色；可用：龙女/艾米卡、职业助手/凌、小精灵/露娜。"}
            greeting = str(ch.get("greeting") or f"我是{ch.get('name')}～")
            try:
                comp.do_action("spin")
            except Exception:
                pass
            self._say(greeting, duration=5.0)
            return {"ok": True, "kind": "avatar", "character": ch,
                    "text": f"已融合切换：{ch['name']}（{ch['id']}）— {ch['style']}。\n{greeting}"}
        if intent == "emotion":
            from . import digitalhuman as _dh
            emo = str(cmd.get("emotion") or "neutral")
            ok = bool(fusion is not None and fusion.set_expression(emo))
            label = _dh.EMOTION_LABELS.get(emo, emo)
            if ok:
                self._say(f"好呀，{label}～", duration=2.2)
                fusion.set_expression(emo)  # 语音推断可能覆盖，显式指令优先
            return {"ok": ok, "kind": "avatar", "emotion": emo,
                    "text": f"表情已融合为「{label}」，桌面、Web 与数字人同步。" if ok else "当前没有可用的融合化身。"}
        if intent == "status":
            if fusion is not None:
                return {"ok": True, "kind": "avatar", "text": fusion.status_line()}
            from . import digitalhuman as _dh
            return {"ok": True, "kind": "avatar", "text": _dh.format_characters()}
        return None

    def _digitalhuman_command(self, arg: str) -> dict:
        """0.23.1：全端融合化身的快捷入口（不是唯一入口）。

        普通对话会自动同步情绪/口型/动作；也可以直接自然语言说：
          「换成职业形象」「回到小龙女」「笑一个」「害羞一下」「融合状态」
        斜杠命令保留为快捷方式：
          /数字人                查看角色库、预览与融合状态
          /数字人 切换 <角色>     切换角色（龙女/职业/精灵），桌面/Web/Tk 同步
          /数字人 表情 <情绪>     驱动表情（neutral/happy/sad/angry/surprised/shy/thinking）
          /数字人 动作 <动作>     驱动动作（wave/dance/spin/think/shy/shake/jump…）
          /数字人 说 <文本>       用融合口型 + 气泡说一句
          /数字人 状态            查看全端融合状态
        """
        from . import digitalhuman as _dh
        a = str(arg or "").strip()
        comp = self.companion
        fusion = getattr(comp, "dh_fusion", None) if comp is not None else None
        low = a.lower()
        if low.startswith(("切换 ", "switch ")):
            key = a.split(" ", 1)[1].strip()
            ch = comp.set_digital_human_character(key) if comp is not None else None
            if ch is None:
                names = "、".join(f"{c['id']}/{c['name']}" for c in _dh.CHARACTERS.values())
                text = f"未找到角色「{key}」。可用角色：{names}"
                self._say(f"没有找到角色 {key}", duration=3.0)
                return {"ok": False, "kind": "digitalhuman", "text": text}
            greeting = str(ch.get("greeting") or f"我是{ch.get('name')}～")
            if comp is not None:
                try:
                    comp.set_expression("happy")
                    comp.do_action("spin")
                except Exception:
                    pass
                self._say(greeting, duration=5.0)
            text = (f"已切换数字人角色：{ch['name']}（{ch['id']}）— {ch['style']}\n"
                    f"原 Live2D 桌面助手已同步新角色的语气、情绪与口型。\n{greeting}")
            return {"ok": True, "kind": "digitalhuman", "text": text}
        if low in ("状态", "status"):
            if fusion is not None:
                st = fusion.status_line()
                live = comp.status() if comp is not None else {}
                text = (st + f"\n桌面状态：{live.get('state', '—')}｜表情：{live.get('expression', '—')}"
                        f"｜动作：{live.get('action', '—')}｜窗口运行：{'是' if live.get('running') else '否'}")
            else:
                text = "当前不在桌面助手窗口内，数字人融合层未启用（默认随桌面助手自动启用）。"
            return {"ok": True, "kind": "digitalhuman", "text": text}
        if low.startswith(("表情 ", "emotion ")):
            emo = a.split(" ", 1)[1].strip().lower()
            ok = bool(fusion is not None and fusion.set_expression(emo))
            if ok:
                text = f"数字人表情已切换：{_dh.EMOTION_LABELS.get(emo, emo)}（{emo}）"
                self._say(text, duration=3.0)
            else:
                text = "可用情绪：" + "、".join(_dh.EMOTIONS)
            return {"ok": ok, "kind": "digitalhuman", "text": text}
        if low.startswith(("动作 ", "action ")):
            act = a.split(" ", 1)[1].strip().lower()
            ok = bool(comp is not None and comp.do_action(act))
            text = (f"数字人已执行动作：{act}" if ok else
                    "动作不可用；可用：wave/nod/shake/wave/dance/spin/think/shy/jump/bow/tail_wag/sit/sleep/eat 等")
            return {"ok": ok, "kind": "digitalhuman", "text": text}
        if low.startswith(("说 ", "say ")):
            line = a.split(" ", 1)[1].strip()
            if not line:
                return {"ok": False, "kind": "digitalhuman", "text": "用法：/数字人 说 <文本>"}
            self._say(line, duration=max(3.0, min(12.0, len(line) * 0.18)))
            return {"ok": True, "kind": "digitalhuman", "text": f"数字人（融合口型）说：{line}"}
        if low.startswith(("切换", "switch")):
            names = "\n".join(f"  · {c['id']} — {c['name']}（{c['title']}）" for c in _dh.CHARACTERS.values())
            text = "用法：/数字人 切换 <角色>\n" + names
            return {"ok": True, "kind": "digitalhuman", "text": text}
        text = _dh.format_characters() + "\n\n" + _dh.preview(self.config)
        if fusion is not None:
            text = fusion.status_line() + "\n\n" + text
        text += ("\n\n融合方式：普通回复自动同步情绪/口型/动作到桌面 3D、Web/PWA 与 Tk 窗口；"
                 "直接说「换成职业形象」「回到小龙女」「笑一个」「害羞一下」「融合状态」即可，"
                 "斜杠 /数字人 只是快捷入口。")
        self._say(text.splitlines()[0], duration=3.0)
        return {"ok": True, "kind": "digitalhuman", "text": text}

    def _action_line(self, action: str) -> str:
        lines = {
            "wave": "嗨～你好呀！", "jump": "嘿咻！跳一个～", "dance": "看我跳支舞～啦啦啦～",
            "spin": "转圈圈～晕乎乎的…", "bow": "小女子这厢有礼啦～", "nod": "嗯嗯！",
            "shake": "嗯…不是这样的啦～", "stretch": "唔——伸个懒腰，好舒服～",
            "shy": "哎呀…人家会害羞的啦～", "sit": "那我坐下来歇一会儿～",
            "sleep": "呼呼…打个盹儿…", "eat": "啊呜啊呜，好好吃！",
            "tail_wag": "尾巴摇起来啦～", "fly": "就算是没有翅膀的中国龙，也可以飞起来哦～",
            "walk": "走两步给你看看～", "think": "嗯…让我想一想…", "look": "咦？那边有什么？",
        }
        return lines.get(action, f"{ACTION_LABELS.get(action, action)}～")