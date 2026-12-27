"""老板的语音台：按一下说话 → 离线转写 → 派活 → 用人声回你。

用法：
  python voice_console.py               对默认成员（墨岩）说话
  python voice_console.py --to bailu    指定跟谁说话
  python voice_console.py --text "…"    不打字也能测一句（跳过录音）

命令（对话中直接输入）：
  /to <id>     换人
  /who         看当前是谁
  /lang        看本机离线语音模型
  /quit        退出
"""
from __future__ import annotations

import argparse
import sys
import time

import lang as L
import voice as V

DEFAULT = "moyan"


def say_reply(member: str, text: str) -> None:
    """把回复念出来：中文过长时只念前 2 段，避免一次念 5 分钟。"""
    import academic

    body = text.strip()
    if not body:
        return
    chunks = [c for c in body.replace("\n\n", "\n").split("\n") if c.strip()]
    spoken = " ".join(chunks[:3])[:400]
    code = L.detect(spoken)
    if code == "zh":
        spoken = academic.read_aloud(spoken)
    p = V.synth(member, spoken, lang=code)
    V.play(p)
    print(f"🔊 已用 {member} 的嗓音念出（{p.name}）")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", default=DEFAULT)
    ap.add_argument("--text", default="")
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--no-tts", action="store_true")
    ap.add_argument("--model", default="glm-5.3-flash",
                    help="通道：默认 glm-5.3-flash（实测 26s）；本地 deepseek-local-1 在 29 人排队时会被拖住")
    a = ap.parse_args(argv)

    import orchestrator as O

    member = a.to
    model = a.model
    print(f"当前对话对象：{O.MEMBERS[member]['name']}（{O.MEMBERS[member]['post']}）")
    print("直接回车开始说话；输入 /to <id> 换人，/quit 退出。")

    def turn(user_text: str) -> None:
        nonlocal member
        t0 = time.time()
        print(f"\n你：{user_text}")
        try:
            # 语音对话要有上限：通道拥堵时宁可说"慢"，也不能让老板等 20 分钟
            kw = {"model": model} if model else {}
            reply = O.dispatch_guarded(member, user_text, tag="voice", max_tokens=900,
                                       wall=150, **kw)
        except Exception as exc:  # noqa: BLE001
            print(f"[派活失败/超时] {exc}（当前通道拥堵，稍后再试或 /to 换人）")
            return
        print(f"{O.MEMBERS[member]['name']}：{reply}\n（{time.time() - t0:.1f}s）")
        if not a.no_tts:
            try:
                say_reply(member, reply)
            except Exception as exc:  # noqa: BLE001
                print(f"[朗读失败] {exc}")

    if a.text:
        turn(a.text)
        return 0

    while True:
        try:
            line = input("\n[回车说话] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.startswith("/model "):
            model = line[7:].strip()
            print(f"→ 通道：{model or '自动'}")
            continue
        if line.startswith("/to "):
            mid = line[4:].strip()
            if mid in O.MEMBERS:
                member = mid
                print(f"→ 现在跟 {O.MEMBERS[mid]['name']} 说话")
            else:
                print("没有这个人：" + mid)
            continue
        if line in ("/quit", "/exit", "q"):
            break
        if line == "/who":
            print(f"{member} · {O.MEMBERS[member]['name']}")
            continue
        if line == "/lang":
            print("离线模型：" + ", ".join(sorted(p.name for p in V.MODELS.glob("vosk-*"))))
            continue
        user_text = line
        if not line:
            try:
                wav = V.record(a.seconds)
                user_text = V.transcribe(wav, "auto")
                print(f"（听到：{user_text or '没听清'}）")
            except Exception as exc:  # noqa: BLE001
                print(f"[录音/转写失败] {exc}")
                continue
        if not user_text or len(user_text.strip()) < 2:
            print("没听清，再来一次。")
            continue
        turn(user_text.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))