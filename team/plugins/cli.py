"""青龙研发组插件层命令行。

  python team\\plugins\\cli.py list
  python team\\plugins\\cli.py on|off <plugin>
  python team\\plugins\\cli.py test              # 五个插件全量自检
  python team\\plugins\\cli.py search "<query>" [--read]
  python team\\plugins\\cli.py fetch "<url>"
  python team\\plugins\\cli.py sub "<任务>" [--children 3]
  python team\\plugins\\cli.py host "<cmd>" [--host local|gateway|vm]
  python team\\plugins\\cli.py side "<岔问题>" --source <文件或文本>
  python team\\plugins\\cli.py report             # 打印日报
  python team\\plugins\\cli.py send "<text>"       # 发到群里
  python team\\plugins\\cli.py push               # 日报推到群里
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):  # 允许 python cli.py 直跑
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from plugins import imbot, subagent, browser  # type: ignore
    from plugins import registry as reg
    from plugins import hostagent, sidechat, websearch, net, feishu_webhook  # type: ignore
else:
    from . import imbot, hostagent, registry as reg, sidechat, subagent, websearch, browser, net, feishu_webhook  # type: ignore


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qinglong-plugins")
    ap.add_argument("cmd")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("arg2", nargs="?")
    ap.add_argument("arg3", nargs="?")
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--children", type=int, default=3)
    ap.add_argument("--host", default="")
    ap.add_argument("--source", default="")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--action", default="text")
    ap.add_argument("--selector", default="")
    ap.add_argument("--value", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "list":
        for p in reg.status():
            flag = "ON " if p["enabled"] else "OFF"
            tag = "实验" if p["experimental"] else "正式"
            print(f"[{flag}][{tag}] {p['key']:<12} {p['name']} — {p['desc'][:60]}")
        return 0

    if a.cmd in ("on", "off"):
        if not a.arg:
            print("用法：cli.py on|off <plugin>")
            return 2
        reg.set_enabled(a.arg, a.cmd == "on")
        print(f"{a.arg} -> {'on' if a.cmd == 'on' else 'off'}")
        return 0

    if a.cmd == "search":
        hits = websearch.search_and_read(a.arg or "") if a.read else websearch.search(a.arg or "")
        print(json.dumps(hits, ensure_ascii=False, indent=1))
        return 0

    if a.cmd == "fetch":
        print(json.dumps(websearch.fetch(a.arg or ""), ensure_ascii=False, indent=1))
        return 0

    if a.cmd == "sub":
        res = subagent.run(a.arg or "", tag="cli-sub")
        print(subagent.digest(res))
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1

    if a.cmd == "host":
        print(json.dumps(hostagent.run(a.arg or "", host=a.host or None), ensure_ascii=False, indent=1))
        return 0

    if a.cmd == "side":
        src = a.source
        if src and Path(src).exists():
            src = Path(src).read_text(encoding="utf-8", errors="replace")
        res = sidechat.branch(src or "（无上下文）", a.arg or "", tag="cli-side")
        print(res["answer"])
        print("落盘：", res["path"])
        return 0

    if a.cmd == "report":
        print(imbot.daily_report())
        return 0

    if a.cmd == "push":
        print(json.dumps(imbot.push_daily(), ensure_ascii=False))
        return 0

    if a.cmd == "send":
        print(json.dumps(imbot.send(a.arg or ""), ensure_ascii=False))
        return 0

    if a.cmd == "bot":
        # 群自定义机器人（webhook）：让每个 AI 同事用自己的名字头像在群里说话
        act = (a.arg or "list").lower()
        if act == "list":
            bots = feishu_webhook.list_bots()
            if not bots:
                print("（空）还没有 webhook；把 URL 填进 team\\data\\feishu_bots.json")
            for b in bots:
                print(f"- {b.get('member') or b.get('name')}  {b.get('url','')[:52]}…")
            return 0
        if act == "send":
            print(json.dumps(feishu_webhook.send(a.arg3 or "", member=a.arg2 or a.selector or None), ensure_ascii=False))
            return 0
        if act == "all":
            print(json.dumps(feishu_webhook.broadcast(a.arg3 or a.arg2 or ""), ensure_ascii=False))
            return 0
        if act == "add":
            print(json.dumps(feishu_webhook.add_bot(a.arg2 or "", a.arg3 or ""), ensure_ascii=False))
            return 0
        if act == "del":
            print(json.dumps(feishu_webhook.remove_bot(a.arg2 or ""), ensure_ascii=False))
            return 0
        if act == "push":
            txt = imbot.daily_report()
            print(json.dumps(feishu_webhook.broadcast(txt), ensure_ascii=False))
            return 0
        print("用法：cli.py bot list | bot send '<成员>' '<文本>' | bot all '<文本>'")
        return 2

    if a.cmd == "net":
        act = (a.arg or "check").lower()
        if act == "check":
            print(net.table(net.probe()))
            return 0
        if act == "proxy":
            print(net.discover_proxy(force=True) or "未发现可用代理")
            return 0
        if act == "get":
            print(json.dumps(net.probe(a.arg2 and [a.arg2] or None), ensure_ascii=False, indent=1))
            return 0
        if act == "route":
            print(f"{a.arg2 or ''} -> {net.route_for(a.arg2 or '')}")
            return 0
        print("用法：cli.py net check | proxy | route <url> | get [url]")
        return 2

    if a.cmd == "browser":
        act = (a.arg or "text").lower()
        url = a.arg2 or ""
        if act in ("text", "read", "shot", "screenshot"):
            res = browser.browse(url or "about:blank", shot=act in ("shot", "screenshot"))
            if res.get("screenshot"):
                print("截图：", res["screenshot"])
            print(res.get("title") or "")
            print(res.get("text") or res.get("error") or "")
            return 0 if res.get("ok") else 1
        if act == "open":
            port = a.port or 9222
            print(json.dumps(browser.launch(port=port, url=url or "about:blank"), ensure_ascii=False))
            return 0
        if act == "attach":
            port = a.port or 9222
            print(json.dumps(browser.attach(port, url, action=a.action, selector=a.selector,
                                            value=a.value), ensure_ascii=False, indent=1))
            return 0
        if act == "kill":
            print(json.dumps(browser.kill(a.port or 9222), ensure_ascii=False))
            return 0
        print("用法：cli.py browser text|shot <url> | browser open <url> [--port 9222] | "
              "browser attach --action text|shot|click|type|js [--port] [--selector] [--value]")
        return 2

    if a.cmd == "test":
        ok = []
        try:
            hits = websearch.search("OpenAI", max_results=2)
            ok.append(f"websearch: {len(hits)} 条 → {hits[0]['title'][:30]}")
        except Exception as exc:  # noqa: BLE001
            ok.append(f"websearch 失败: {exc}")
        try:
            r = hostagent.run("python --version", host="local")
            ok.append(f"host(local): code={r['code']} out={r['out'].strip()[:30]}")
        except Exception as exc:  # noqa: BLE001
            ok.append(f"host 失败: {exc}")
        try:
            r = hostagent.run("v1/status", host="gateway")
            ok.append(f"host(gateway): ok={r['data'].get('ok')}")
        except Exception as exc:  # noqa: BLE001
            ok.append(f"host(gateway) 失败: {exc}")
        try:
            res = subagent.run("用一句话说明：为什么本地小模型要配一条升云通道？", tag="cli-test")
            ok.append(f"subagent: ok={res['ok']}/{len(res['children'])} "
                      f"→ {(res['children'][0].get('text') or '')[:40]}")
        except Exception as exc:  # noqa: BLE001
            ok.append(f"subagent 失败: {exc}")
        try:
            res = sidechat.branch("青龙研发组本地跑 3B 两槽，云端是 Copilot 与沐晨云栈。",
                                  "本地槽位为什么定成两个而不是三个？", tag="cli-test")
            ok.append(f"sidechat: {res['seconds']}s 落 {Path(res['path']).name}")
        except Exception as exc:  # noqa: BLE001
            ok.append(f"sidechat 失败: {exc}")
        try:
            r = imbot.send("插件层自检：websearch / host / subagent / sidechat 已接入，本条由 im_bot 发出。")
            ok.append(f"im_bot: ok={r.get('ok')} id={r.get('message_id')}")
        except Exception as exc:  # noqa: BLE001
            ok.append(f"im_bot 失败: {exc}")
        ok.append(browser.selftest())
        try:
            nt = net.probe()
            ok.append(f"net: 代理={nt['proxy'] or '无'} 通 {nt['ok_count']}/{nt['total']}")
        except Exception as exc:  # noqa: BLE001
            ok.append(f"net 失败: {exc}")
        print("\n".join(ok))
        return 0

    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

