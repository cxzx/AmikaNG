"""跨平台图形/终端助手界面（0.20.0）—— 纯 Python 标准库 tkinter（无 Tk 时自动回退终端）。

Windows 优先用原生 3D 龙女桌宠（pet_app）；Linux 各发行版 / macOS（Intel+Apple Silicon）/
Android Termux 用本模块：
  * run_gui()     —— Tkinter 桌面窗口：自绘龙女头像（眨眼/说话口型/摸头脸红）、对话记录、
                     输入框、发送、上传（tkinter.filedialog 跨平台文件选择）、快捷指令按钮；
                     对话逻辑复用 PetAssistant（/软件 /生成 /生意 /账本 /技能 等全部指令）。
  * run_console() —— 终端交互对话（SSH / 无显示环境 / Termux 默认）。
"""
from __future__ import annotations

import queue
import random
import sys
import threading
from typing import Optional

def palette_for(config: Optional[dict] = None) -> dict:
    """0.23.1：跨平台窗口配色直接取自数字人角色库，和桌面 3D / Web 共用同一东方青龙形象。"""
    from . import digitalhuman as _dh
    ch = _dh.get_character(None, config or {})
    return {
        "bg": "#081018", "panel": ch.get("bg_top", "#10202c"), "line": "#24506a",
        "text": "#e8f6f6", "muted": "#8fb3c4",
        "accent": ch.get("accent", "#4fd1c5"),
        "hair": ch.get("hair", "#121e2c"), "hair_dark": ch.get("hair_dark", "#0a121c"),
        "horn": ch.get("horn", "#70cac4"), "horn_dark": ch.get("horn_dark", "#2f8a86"),
        "skin": ch.get("skin", "#f7e0cd"), "blush": ch.get("blush", "#ee9696"),
        "eye": ch.get("eye", "#2e949c"), "dress": ch.get("dress", "#165474"),
        "dress_dark": ch.get("dress_dark", "#0c2e48"),
    }


PALETTE = palette_for()


class _Companion:
    """PetAssistant 的伴生接口适配（0.23.1）：Tk / 终端也使用与桌面 3D 相同的融合状态机。"""

    _fusion_auto_say = True

    def __init__(self, say_cb=None, state_cb=None, action_cb=None, level_cb=None, config=None):
        from .live2d import CompanionState
        from .dh_fusion import DigitalHumanFusion
        self._say_cb = say_cb
        self._state_cb = state_cb
        self._action_cb = action_cb
        self._level_cb = level_cb
        self.config = config or {}
        self.state = CompanionState()
        self.dh_fusion = DigitalHumanFusion(config=self.config, state=self.state, companion=self)

    def set_state(self, state):
        self.state.set_state(state)
        if self.dh_fusion is not None and state in ("thinking", "error"):
            self.dh_fusion.set_expression("thinking" if state == "thinking" else "sad")
        if self._state_cb:
            self._state_cb(state)

    def set_expression(self, expression):
        self.state.set_expression(expression)

    def do_action(self, action, duration=None):
        ok = self.state.do_action(action, duration)
        if ok and self._action_cb:
            self._action_cb(action)
        return ok

    def say(self, text, *, duration=5.0, source=""):
        self.state.say(text, duration=duration, source=source)
        if self._say_cb:
            self._say_cb(text)
        if self.dh_fusion is not None and not getattr(self.dh_fusion, "_applying", False):
            self.dh_fusion.apply_speech(text, duration=duration, source=source, already_said=True)

    def set_level(self, level):
        if self.dh_fusion is not None:
            self.dh_fusion.note_external_level(level)
        self.state.set_level(level)
        if self._level_cb:
            self._level_cb(level)

    def tick(self, dt):
        self.state.tick(dt)
        if self.dh_fusion is not None:
            self.dh_fusion.tick(dt)

    def set_digital_human_character(self, key):
        return self.dh_fusion.set_character(key) if self.dh_fusion is not None else None

    def status(self):
        """0.23.1：与 Live2DCompanion.status() 对齐，供 /数字人 状态 与 Web 状态使用。"""
        st = self.state.snapshot()
        st.update({"running": False, "window": "crossui", "fusion": "live2d-desktop+digitalhuman"})
        if self.dh_fusion is not None:
            st["digital_human"] = self.dh_fusion.snapshot(include_state=False)
            st["unified_avatar"] = True
        return st


def _build_assistant(config: dict, companion):
    """构造 PetAssistant；AI 后端未配置也能启动（/软件 /生成 /生意 等指令不依赖模型）。"""
    from .pet_assistant import PetAssistant
    return PetAssistant(config, companion=companion, auto_speak=False)


def _offline_reply(text: str, config: dict) -> str:
    """无 AI 后端时的兜底：说明现状并给出可用本地指令。"""
    from . import platforms as pl
    p = pl.detect_platform()
    return (f"（当前未接入大模型后端，纯本地模式运行于 {p['os_label']} / {p['arch']}）\n"
            "我仍可以直接执行这些本地能力：\n"
            "  /软件      查看本机已装软件     /打开 <名或路径>  启动软件或打开文件\n"
            "  /生成 docx|xlsx|pptx|pdf|svg|md|html <需求>      生成文件\n"
            "  /生意 <需求>  商业顾问        /账本  /记账 收入|支出 金额 分类 备注\n"
            "  /技能 <关键词> 搜索 DSH 技能   /技能覆盖  查看 11 大类自研能力\n"
            "  /平台      查看当前系统与安装方式      /手机  手机/iPhone/iPad 访问方式（Web/PWA）\n"
            "配置 config.json 的 AI 接口或启用自研 Amika-Super 后即可自由对话。")


# ---------------------------------------------------------------------------- Tkinter 图形窗口
def run_gui(config: dict, *, config_path: Optional[str] = None) -> int:
    """启动跨平台 Tkinter 助手窗口（需要系统有 Tk 且有图形显示）。"""
    import tkinter as tk
    from tkinter import filedialog
    from . import platforms as pl
    from . import __version__

    from . import digitalhuman as _dh
    plat = pl.detect_platform()
    if not plat.get("has_display") and not plat.get("has_tk"):
        raise RuntimeError("没有图形显示环境或 Tkinter 未安装")
    PALETTE.update(palette_for(config))
    _ch = _dh.get_character(None, config)
    root = tk.Tk()
    root.title(f"AmikaNG {__version__} · 跨平台桌面助手")
    root.geometry("880x600")
    root.minsize(720, 500)
    root.configure(bg=PALETTE["bg"])

    # 顶部标题栏
    top = tk.Frame(root, bg=PALETTE["panel"], height=46)
    top.pack(fill="x")
    tk.Label(top, text=f"  Amika · {_ch.get('name', '艾米卡')}  ·  {_ch.get('title', '东方青龙 AI 助手')}", bg=PALETTE["panel"], fg=PALETTE["text"],
             font=("Sans", 13, "bold")).pack(side="left", pady=8)
    tk.Label(top, text=f"{plat['os_label']} · {plat['arch']} · {plat['distro_name']}  ",
             bg=PALETTE["panel"], fg=PALETTE["muted"], font=("Sans", 10)).pack(side="right", pady=10)

    body = tk.Frame(root, bg=PALETTE["bg"])
    body.pack(fill="both", expand=True)
    left = tk.Frame(body, bg=PALETTE["bg"], width=300)
    left.pack(side="left", fill="y", padx=(12, 4), pady=10)
    left.pack_propagate(False)
    right = tk.Frame(body, bg=PALETTE["bg"])
    right.pack(side="left", fill="both", expand=True, padx=(4, 12), pady=10)

    # ---- 左侧：龙女头像（Canvas 自绘）
    canvas = tk.Canvas(left, width=276, height=310, bg=PALETTE["panel"], highlightthickness=0)
    canvas.pack(fill="x")
    bubble = tk.Label(left, text=str(_ch.get("greeting") or "你好呀～我是 Amika（艾米卡），有什么可以帮你？")[:90], bg=PALETTE["panel"],
                      fg=PALETTE["text"], wraplength=256, justify="left", font=("Sans", 10),
                      padx=10, pady=8, anchor="w")
    bubble.pack(fill="x", pady=(8, 0))
    status_var = tk.StringVar(value="就绪 · 本地能力可用")
    tk.Label(left, textvariable=status_var, bg=PALETTE["bg"], fg=PALETTE["muted"],
             font=("Sans", 9), anchor="w").pack(fill="x", pady=(6, 0))

    state = {"blink": False, "talking": 0.0, "blush": False, "smile": 0.0, "state": "idle",
             "emo": "neutral", "mouth": 0.0}

    def draw_dragon():
        c = canvas
        c.delete("all")
        w, h = 276, 310
        cx = w // 2
        # 装饰光环
        for r, col in ((118, PALETTE["line"]), (104, PALETTE["panel"])):
            c.create_oval(cx - r, 86 - r // 2, cx + r, 86 + r // 2, outline=col, width=2)
        # 长发后层
        c.create_polygon(cx - 74, 120, cx - 92, 250, cx - 52, 276, cx - 22, 220, cx + 22, 220,
                         cx + 52, 276, cx + 92, 250, cx + 74, 120, fill=PALETTE["hair_dark"], smooth=True)
        # 肩膀/衣服
        c.create_polygon(cx - 88, 310, cx - 72, 246, cx - 30, 232, cx + 30, 232, cx + 72, 246,
                         cx + 88, 310, fill=PALETTE["dress"], smooth=True)
        c.create_polygon(cx - 26, 232, cx, 268, cx + 26, 232, fill=PALETTE["skin"], smooth=True)
        # 龙角（东方青龙：青玉分叉）
        for sign in (-1, 1):
            bx = cx + sign * 44
            c.create_polygon(bx, 98, bx + sign * 26, 34, bx + sign * 12, 30, bx + sign * 6, 58,
                             bx + sign * 2, 42, bx - sign * 8, 76, fill=PALETTE["horn"], outline=PALETTE["horn_dark"])
            c.create_polygon(bx + sign * 4, 84, bx + sign * 20, 44, bx + sign * 12, 38, bx + sign * 6, 66,
                             fill=PALETTE["horn_dark"], outline="")
        # 龙鳍耳
        for sign in (-1, 1):
            ex = cx + sign * 80
            c.create_polygon(ex, 150, ex + sign * 30, 126, ex + sign * 20, 160, ex + sign * 30, 182,
                             ex + sign * 6, 180, fill=PALETTE["horn"], outline=PALETTE["horn_dark"])
            c.create_line(ex + sign * 4, 152, ex + sign * 20, 142, fill="#e6fffb", width=2)
        # 脸
        c.create_oval(cx - 66, 108, cx + 66, 242, fill=PALETTE["skin"], outline="#d9a98f", width=2)
        # 东方青龙额印（青玉龙鳞菱形 + 云纹）
        c.create_polygon(cx, 112, cx + 7, 121, cx, 130, cx - 7, 121, fill=PALETTE["horn"], outline="#e6fffb")
        for sign in (-1, 1):
            c.create_arc(cx + sign * 13 - 9, 114, cx + sign * 13 + 9, 127, start=30 if sign > 0 else 150,
                         extent=110, style="arc", outline=PALETTE["accent"], width=1)
        # 刘海（中分露额）
        c.create_polygon(cx - 72, 150, cx - 60, 86, cx - 18, 74, cx, 96, cx + 18, 74, cx + 60, 86,
                         cx + 72, 150, cx + 46, 128, cx + 30, 150, cx + 10, 122, cx, 146, cx - 10, 122,
                         cx - 30, 150, cx - 46, 128, fill=PALETTE["hair"], smooth=True, outline=PALETTE["hair_dark"])
        # 眼睛：青玉色丹凤眼（眼宽收窄、外眼角上挑）
        eye_dy = 154
        emo = state.get("emo", "neutral")
        for sign in (-1, 1):
            ex = cx + sign * 26
            if state["blink"] or emo == "happy":
                c.create_line(ex - 13, eye_dy, ex + 13, eye_dy - sign * 3, fill="#3a2a32", width=3)
            else:
                c.create_polygon(ex - 13, eye_dy, ex, eye_dy - 8, ex + 13, eye_dy - 4, ex, eye_dy + 7,
                                 fill="#ffffff", outline=PALETTE["hair_dark"], width=2, smooth=True)
                c.create_oval(ex - 6, eye_dy - 6, ex + 6, eye_dy + 5, fill=PALETTE["eye"], outline="")
                c.create_oval(ex - 2, eye_dy - 3, ex + 2, eye_dy + 2, fill="#10202e", outline="")
                c.create_oval(ex + 2, eye_dy - 5, ex + 5, eye_dy - 2, fill="#ffffff", outline="")
            # 上挑眼线
            c.create_line(ex - 14, eye_dy - 2, ex + sign * 5, eye_dy - 9, ex + sign * 19, eye_dy - 14,
                          fill=PALETTE["hair_dark"], width=2, smooth=True)
            # 远山眉
            c.create_line(ex - 12, eye_dy - 17, ex, eye_dy - 21, ex + 13, eye_dy - 19,
                          fill=PALETTE["hair_dark"], width=2, smooth=True)
        # 腮红（害羞/开心/摸头）
        if state["blush"] or emo in ("shy", "happy"):
            for sign in (-1, 1):
                c.create_oval(cx + sign * 42 - 12, 188, cx + sign * 42 + 12, 198, fill=PALETTE["blush"], outline="")
        # 写实鼻梁 / 嘴唇（口型由融合状态机 mouth_smooth 连续驱动）
        c.create_line(cx - 3, 174, cx - 4, 186, cx + 2, 188, fill="#cf9b83", width=2, smooth=True)
        mouth = max(0.0, min(1.0, float(state.get("mouth", 0.0))))
        mo = 2 + int(10 * mouth) + (2 if state["talking"] > 0 else 0)
        if mouth > 0.08 or state["talking"] > 0:
            c.create_oval(cx - 9, 196, cx + 9, 196 + mo, fill="#a94a58", outline="#c26a70")
        elif emo == "happy" or state["smile"] > 0.2:
            c.create_arc(cx - 15, 190, cx + 15, 208, start=200, extent=140, style="arc", outline="#b2555b", width=2)
        elif emo == "sad":
            c.create_arc(cx - 13, 200, cx + 13, 212, start=20, extent=140, style="arc", outline="#b2555b", width=2)
        elif emo == "angry":
            c.create_line(cx - 10, 200, cx + 10, 200, fill="#b2555b", width=2)
        elif emo == "surprised":
            c.create_oval(cx - 6, 195, cx + 6, 208, fill="#a94a58", outline="#c26a70")
        else:
            c.create_arc(cx - 13, 192, cx + 13, 204, start=205, extent=130, style="arc", outline="#b2555b", width=2)
        # 青龙长尾（无翼，青玉尾鳍）
        c.create_line(cx + 70, 282, cx + 108, 270, cx + 118, 244, smooth=True, fill=PALETTE["horn_dark"], width=7)
        c.create_polygon(cx + 112, 234, cx + 126, 244, cx + 110, 256, fill=PALETTE["horn"], outline=PALETTE["horn_dark"])
        c.create_text(18, 18, text="Amika", anchor="w", fill=PALETTE["muted"], font=("Sans", 9, "bold"))

    def tick():
        state["blink"] = random.random() < 0.06
        if state["talking"] > 0:
            state["talking"] -= 1
        if state["smile"] > 0:
            state["smile"] = max(0, state["smile"] - 0.2)
        try:
            companion.tick(0.16)
            st_live = companion.state
            state["emo"] = st_live.expression
            state["mouth"] = st_live.mouth_smooth
            state["blush"] = state["blush"] or st_live.expression == "shy"
        except Exception:
            pass
        draw_dragon()
        root.after(160, tick)

    def on_mouth(_evt=None):
        state["blush"] = True
        state["smile"] = 1.4
        bubble.configure(text="嘿嘿，摸头好舒服～")

    canvas.bind("<Button-1>", on_mouth)

    # ---- 右侧：对话区
    chat = tk.Text(right, bg=PALETTE["panel"], fg=PALETTE["text"], insertbackground=PALETTE["text"],
                   relief="flat", wrap="word", font=("Sans", 10), state="disabled", padx=10, pady=10)
    chat.pack(fill="both", expand=True)
    chat.tag_configure("user", foreground="#8be9fd")
    chat.tag_configure("bot", foreground=PALETTE["text"])
    chat.tag_configure("sys", foreground=PALETTE["muted"])

    def append(role: str, text: str):
        tag = {"user": "user", "bot": "bot", "sys": "sys"}.get(role, "bot")
        prefix = {"user": "你：", "bot": "Amika：", "sys": ""}.get(role, "")
        chat.configure(state="normal")
        chat.insert("end", prefix + text + "\n\n", tag)
        chat.see("end")
        chat.configure(state="disabled")

    q: "queue.Queue" = queue.Queue()
    companion = _Companion(
        say_cb=lambda t: q.put(("say", t)),
        state_cb=lambda s: q.put(("state", s)),
        config=config,
    )
    try:
        assistant = _build_assistant(config, companion)
        sys_text = "跨平台助手已就绪（Tk 窗口）。输入消息，或用下方快捷按钮。"
    except Exception as exc:  # 极端情况下仍提供兜底界面
        assistant = None
        sys_text = f"助手内核初始化失败（{type(exc).__name__}: {exc}）"
    append("sys", sys_text)

    busy = {"v": False}

    def reply_for(text: str) -> str:
        if assistant is None:
            return _offline_reply(text, config)
        try:
            res = assistant.handle(text)
            out = str((res or {}).get("text") or "").strip()
            if out:
                return out
        except Exception as exc:
            return f"处理失败（{type(exc).__name__}: {exc}）。" + "\n" + _offline_reply(text, config)
        return _offline_reply(text, config)

    def worker(text: str):
        out = reply_for(text)
        q.put(("reply", out))

    def send(text: Optional[str] = None):
        raw = (text if text is not None else entry.get()).strip()
        if not raw or busy["v"]:
            return
        if text is None:
            entry.delete(0, "end")
        append("user", raw)
        busy["v"] = True
        status_var.set("思考中…")
        threading.Thread(target=worker, args=(raw,), daemon=True).start()

    def upload():
        try:
            paths = filedialog.askopenfilenames(title="选择要上传的文件（支持任意格式）")
        except Exception:
            paths = ()
        if paths:
            send("/上传 " + " ".join(paths))

    def pump():
        try:
            while True:
                kind, payload = q.get_nowait()
                if kind == "reply":
                    busy["v"] = False
                    status_var.set("就绪 · 本地能力可用")
                    append("bot", payload)
                    bubble.configure(text=payload[:120])
                    state["talking"] = 14
                elif kind == "say":
                    bubble.configure(text=str(payload)[:120])
                    state["talking"] = 12
                elif kind == "state":
                    status_var.set(f"状态：{payload}")
        except queue.Empty:
            pass
        root.after(80, pump)

    # 底部输入区
    bottom = tk.Frame(right, bg=PALETTE["bg"])
    bottom.pack(fill="x", pady=(8, 0))
    entry = tk.Entry(bottom, bg=PALETTE["panel"], fg=PALETTE["text"], insertbackground=PALETTE["text"],
                     relief="flat", font=("Sans", 11))
    entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 6))
    entry.bind("<Return>", lambda e: send())
    tk.Button(bottom, text="发送", command=lambda: send(), bg=PALETTE["accent"], fg="#08222a",
              relief="flat", font=("Sans", 10, "bold"), padx=16, pady=6).pack(side="left")
    tk.Button(bottom, text="上传…", command=upload, bg=PALETTE["line"], fg=PALETTE["text"],
              relief="flat", font=("Sans", 10), padx=10, pady=6).pack(side="left", padx=(6, 0))

    quick = tk.Frame(right, bg=PALETTE["bg"])
    quick.pack(fill="x", pady=(6, 0))
    for label, cmd in (("本机软件", "/软件"), ("生成文档", "/生成 docx 一周工作总结"), ("做生意", "/生意 奶茶店定价建议"),
                       ("账本", "/账本"), ("技能覆盖", "/技能覆盖"), ("平台信息", "/平台")):
        tk.Button(quick, text=label, command=lambda c=cmd: send(c), bg=PALETTE["panel"], fg=PALETTE["muted"],
                  relief="flat", font=("Sans", 9), padx=8, pady=4).pack(side="left", padx=(0, 6))

    tick()
    pump()
    entry.focus_set()

    def on_close():
        try:
            if assistant is not None and hasattr(assistant, "close"):
                assistant.close()
        except Exception:
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()
    return 0


# ---------------------------------------------------------------------------- 终端交互
def run_console(config: dict, *, config_path: Optional[str] = None) -> int:
    """终端交互对话：Linux 服务器 / SSH / Android Termux 通用。"""
    from . import platforms as pl
    from . import __version__

    print(f"AmikaNG {__version__} · 终端助手（{pl.platform_tag()}）")
    print("输入 /help 查看指令，/平台 查看安装指南，/exit 退出。")
    companion = _Companion(say_cb=None, config=config)
    try:
        assistant = _build_assistant(config, companion)
    except Exception as exc:
        print(f"[warn] 助手内核初始化失败：{exc}")
        assistant = None
    while True:
        try:
            line = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line.lower() in ("/exit", "/quit", "exit", "quit", "退出"):
            break
        if line in ("/平台", "/platform"):
            print(pl.format_platform())
            continue
        if assistant is None:
            print(_offline_reply(line, config))
            continue
        try:
            res = assistant.handle(line)
            text = str((res or {}).get("text") or "").strip()
            print(text or _offline_reply(line, config))
            print()
        except Exception as exc:
            print(f"处理失败（{type(exc).__name__}: {exc}）")
    return 0