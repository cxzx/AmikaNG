"""给 Amika 网关加/改一个 OpenAI 兼容 provider，并实测它能不能真出字。

用户买了第三方中转（如沐晨云栈）的卡密时，用它把 `base_url + api_key + model`
写进 config.json，重启网关，然后拉 /v1/models 并打一次 chat/completions 验证。

    python scripts/add_provider.py --name deepseekmc --base-url https://muchenyun.cn/v1 \
        --api-key sk-xxx --model deepseek-v4.1-flash-1214 --model deepseek-v4-pro [--no-restart]

退出码：0 全部通过；3 配置写入但网关没起来；4 模型没出现；5 调用失败。
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CP = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp")
CONFIG = CP / "config.json"
GW = "http://127.0.0.1:5800"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def read_cfg() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8-sig"))


def write_cfg(data: dict) -> None:
    bak = CONFIG.with_suffix(f".json.bak-{time.strftime('%H%M%S')}")
    shutil.copyfile(CONFIG, bak)
    CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"配置已写入（备份 {bak.name}）")


def restart_gateway() -> bool:
    log("重启网关…")
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
         "Where-Object { $_.CommandLine -like '*gateway_launcher*' } | "
         "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
        capture_output=True, text=True)
    time.sleep(3)
    subprocess.Popen(["cmd", "/c", "start_gateway.cmd"], cwd=str(CP),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False)
    for i in range(40):
        time.sleep(3)
        try:
            with urllib.request.urlopen(GW + "/v1/models", timeout=5) as r:
                if r.status == 200:
                    log(f"网关已就绪（约 {(i + 1) * 3}s）")
                    return True
        except Exception:  # noqa: BLE001
            continue
    return False


def models() -> list[str]:
    req = urllib.request.Request(GW + "/v1/models", headers={"Authorization": "Bearer amika-local"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return [m["id"] for m in json.loads(r.read().decode())["data"]]


def chat(model: str, prompt: str = "只回答三个字：通道通了", timeout: float = 180) -> str:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 64}).encode("utf-8")
    req = urllib.request.Request(GW + "/v1/chat/completions", data=body,
                                 headers={"Authorization": "Bearer amika-local",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode())
    return str(data["choices"][0]["message"]["content"]).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True, help="provider id，如 deepseekmc")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--model", action="append", required=True, help="可重复；第一个作为默认 model")
    ap.add_argument("--type", default="openai")
    ap.add_argument("--no-restart", action="store_true")
    a = ap.parse_args()

    data = read_cfg()
    providers = data.get("providers")
    if not isinstance(providers, list):
        raise SystemExit("config.providers 不是列表，先人工确认结构")

    entry = {
        "name": a.name,
        "type": a.type,
        "enabled": True,
        "base_url": a.base_url.rstrip("/"),
        "api_key": a.api_key,
        "model": a.model[0],
        "models": a.model,
        "timeout_s": 180,
    }
    replaced = False
    for i, it in enumerate(providers):
        if isinstance(it, dict) and str(it.get("name") or "") == a.name:
            providers[i] = {**it, **entry}
            replaced = True
            break
    if not replaced:
        providers.append(entry)
    write_cfg(data)
    log(("已更新 provider " if replaced else "已新增 provider ") + a.name
        + " models=" + ",".join(a.model))

    if a.no_restart:
        log("按参数跳过重启")
        return 0

    if not restart_gateway():
        return 3
    ids = models()
    missing = [m for m in a.model if m not in ids]
    if missing:
        log("模型未出现在 /v1/models：" + ",".join(missing))
        log("当前模型：" + ", ".join(ids))
        return 4
    log("模型已在网关中：" + ", ".join(a.model))
    try:
        answer = chat(a.model[0])
        log(f"实测 {a.model[0]} >>> {answer[:120]}")
    except Exception as exc:  # noqa: BLE001
        log(f"调用失败 {type(exc).__name__}: {exc}")
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())