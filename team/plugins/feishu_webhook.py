"""飞书群自定义机器人（webhook）通道。

为什么走这条：本租户（飞书个人版 / 豆包账号）对自建应用调 OpenAPI 一律返回
21001 Access denied due to platform policy（已用正确 App Secret 实测），
所以「应用机器人入群」走不通；群自定义机器人是在群设置里单独加的，
每个机器人可以有自己的名字和头像，群里看起来就是一个独立的「AI 同事」。

机器人清单保存在 team\\data\\feishu_bots.json：
    {"bots": [{"member": "青龙·CTO", "name": "青龙CTO",
               "url": "https://open.feishu.cn/open-apis/bot/v2/hook/xxxx",
               "avatar_note": "可选，仅备注"}]}

用法：
    from plugins import feishu_webhook as fw
    fw.send("内容")                     # 用第一个/默认机器人
    fw.send("内容", member="青龙·CTO")   # 指定某个 AI 同事身份
    fw.send_card("标题", "正文", member=...)  # 卡片形式，带标题栏
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STORE = DATA / "feishu_bots.json"


def _load() -> list[dict]:
    try:
        raw = json.loads(STORE.read_text(encoding="utf-8-sig"))
    except Exception:
        raw = {}
    bots = raw.get("bots") or []
    if not bots:
        # 兜底：用注册表里那条单 webhook
        try:
            reg = json.loads((Path(__file__).resolve().parent / "registry.json").read_text(encoding="utf-8-sig"))
            url = (((reg.get("plugins") or {}).get("im_bot") or {}).get("config") or {}).get("webhook") or ""
            if url:
                bots = [{"member": "青龙研发组", "name": "青龙研发组", "url": url}]
        except Exception:
            pass
    return [b for b in bots if b.get("url")]


def list_bots() -> list[dict]:
    return _load()


def _pick(member: str | None) -> dict:
    bots = _load()
    if not bots:
        raise RuntimeError("还没有飞书群机器人 webhook，请先填 team\\data\\feishu_bots.json")
    if member:
        for b in bots:
            if member in (b.get("member"), b.get("name")) or member in str(b.get("member", "")):
                return b
        raise KeyError(f"没有名为 {member} 的机器人；现有：{[b.get('member') for b in bots]}")
    return bots[0]


def _post(url: str, payload: dict, timeout: int = 15) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        txt = r.read().decode("utf-8", "replace")
    out = {"ok": False, "ms": int((time.time() - t0) * 1000), "raw": txt[:600], "bot": url.split("/hook/")[-1][:8] + "…"}
    try:
        j = json.loads(txt)
        code = j.get("code", j.get("StatusCode", -1))
        out["ok"] = code == 0
        out["code"] = code
        out["msg"] = j.get("msg", j.get("StatusMessage", ""))
    except Exception:
        out["msg"] = "非 JSON 响应"
    return out


def send(text: str, member: str | None = None) -> dict:
    b = _pick(member)
    r = _post(b["url"], {"msg_type": "text", "content": {"text": text}})
    r["as"] = b.get("member") or b.get("name")
    return r


def send_card(title: str, text: str, member: str | None = None, color: str = "blue") -> dict:
    b = _pick(member)
    payload = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {"template": color, "title": {"tag": "plain_text", "content": title}},
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": text}}],
        },
    }
    r = _post(b["url"], payload)
    r["as"] = b.get("member") or b.get("name")
    return r


def _save(bots: list[dict]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps({"bots": bots}, ensure_ascii=False, indent=2), encoding="utf-8")


def add_bot(member: str, url: str, name: str | None = None) -> dict:
    if "/hook/" not in url:
        raise ValueError("webhook 形状不对，应形如 https://open.feishu.cn/open-apis/bot/v2/hook/<id>")
    bots = [b for b in _load() if (b.get("member") or b.get("name")) != member]
    bots.append({"member": member, "name": name or member, "url": url.strip()})
    _save(bots)
    return {"added": member, "total": len(bots)}


def remove_bot(member: str) -> dict:
    bots = _load()
    keep = [b for b in bots if (b.get("member") or b.get("name")) != member]
    _save(keep)
    return {"removed": member if len(keep) != len(bots) else None, "total": len(keep)}


def broadcast(text: str) -> list[dict]:
    """同一个消息按各自身份发一遍（每个机器人一条），方便演示「AI 同事」在群里说话。"""
    return [send(text, member=b.get("member") or b.get("name")) for b in _load()]


if __name__ == "__main__":
    for b in list_bots():
        print(b.get("member"), b.get("name"), b.get("url", "")[:48] + "…")
    if not list_bots():
        print("（空）还没有 webhook")