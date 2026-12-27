# -*- coding: utf-8 -*-
"""把本地 DeepSeek 接成主力通道（不是托底），替换已废的 deepseek-web 网页通道。

用户口径（2026-12-26）：「本地 deepseek 不是用来托底的」——所以要当正式员工的主模型用，
不是等云端全挂了才顶上的 tail。

做的事（幂等）：
  1. config.json 增加 provider `deepseek-local`（OpenAI 兼容，http://127.0.0.1:8091/v1）；
  2. 不动 router.tail_backends（那是托底链，本 provider 不属于它）；
  3. roster.json 里主模型用 deepseek-web-* 的成员，主模型改成 `deepseek-local`，
     并把 fallbacks 里的 deepseek-web-* 摘掉（那条通道当前不通），其余兜底保留；
  4. 每人 model_note 追加一句来源说明，避免以后有人以为是网页版。
"""
import json
import os
import shutil
import time

CFG = os.path.expanduser(r"~\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
ROSTER = os.path.expanduser(r"~\DoubaoWork\AmikaTest\team\roster.json")

PROVIDER = {
    "name": "deepseek-local",
    "type": "openai",
    "enabled": True,
    "base_url": "http://127.0.0.1:8091/v1",
    "models": ["deepseek-local"],
}
NEW_MODEL = "deepseek-local"


def patch_config() -> None:
    cfg = json.load(open(CFG, encoding="utf-8"))
    shutil.copy2(CFG, CFG + ".bak-deepseek-local-" + time.strftime("%Y%m%d-%H%M%S"))
    provs = cfg.setdefault("providers", [])
    hit = [p for p in provs if p.get("name") == "deepseek-local"]
    if hit:
        hit[0].update(PROVIDER)
        print("provider 已存在 → 更新")
    else:
        provs.append(dict(PROVIDER))
        print("provider 已添加")
    print("tail_backends 保持不变 =", cfg.get("router", {}).get("tail_backends"))
    json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("config saved")


def patch_roster() -> None:
    r = json.load(open(ROSTER, encoding="utf-8"))
    shutil.copy2(ROSTER, ROSTER + ".bak-deepseek-local-" + time.strftime("%Y%m%d-%H%M%S"))
    changed = []
    for m in r.get("members", []):
        old = str(m.get("model") or "")
        if "deepseek-web" not in old:
            continue
        m["model"] = NEW_MODEL
        # 主模型已是本地 DeepSeek，兜底里摘掉不通的网页通道，其余兜底（glm/copilot 等）保留
        m["model_fallbacks"] = [x for x in (m.get("model_fallbacks") or []) if "deepseek-web" not in str(x)]
        note = str(m.get("model_note") or "")
        if "本地" not in note:
            m["model_note"] = (note + " " if note else "") + (
                "主模型改为本机 DeepSeek-R1-Distill-Qwen-1.5B（Q4_K_M，CPU，端口 8091）："
                "原 deepseek-web 网页通道要过验证码且会因出口 IP 变动被踢，已弃用。")
        changed.append((m.get("id"), old, m["model"], m["model_fallbacks"]))
    r["updated"] = time.strftime("%Y-%m-%d %H:%M")
    json.dump(r, open(ROSTER, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for c in changed:
        print("remap:", c[0], c[1], "->", c[2], "| fallbacks", c[3])
    print("共改", len(changed), "人")


if __name__ == "__main__":
    patch_config()
    patch_roster()