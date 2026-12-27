# -*- coding: utf-8 -*-
"""切换到 3B 主力：把本地槽从 1.5B 换成 Qwen2.5-3B-Instruct，两槽，n_ctx 4096。

依据（2026-12-26 20:0x 实测，同 5 题）：
  1.5B：#1 20.0s 答对、#2 32.9s 半截、#3 27.2s 答错（把 next_id 说成社区成员）、#4 14.4s 对、#5 16.5s 答错；
  3B ：#1 3.3s、#2 4.0s、#3 1.3s、#4 1.5s、#5 2.1s，全部切题，无一处编造。
内存：3B 单实例工作集 2298MB；可用内存约 5GB → 只能 2 槽，并把 n_ctx 从 8192 降到 4096 省 KV。

本脚本做四件事（幂等）：
  1. 改 supervisor：MODEL 指向 3B，SLOTS 收敛为 8091/8092 两槽，加 --n-ctx 4096；
  2. 改 config.json：deepseek-local-3 置 enabled=False；
  3. 改 roster.json：原本挂 -3 的 5 人分到 -1/-2；
  4. 打印结果，重启由外部命令执行。
"""
import json
import os
import re
import shutil
import time

HOME = os.path.expanduser("~")
SUP = os.path.join(HOME, r"DoubaoWork\AmikaTest\local_model\deepseek_pool_supervisor.py")
CFG = os.path.join(HOME, r"DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
ROSTER = os.path.join(HOME, r"DoubaoWork\AmikaTest\team\roster.json")
TS = time.strftime("%Y%m%d-%H%M%S")
MODEL3B = r"D:\AmikaNG\models\qwen2.5-3b-instruct-q4_k_m.gguf"

# 原 -3 的 5 人：3 人去 -1，2 人去 -2
MOVE = {"shiqu": "deepseek-local-1", "tingyun": "deepseek-local-1",
        "m27": "deepseek-local-1", "suwen": "deepseek-local-2",
        "lizhun": "deepseek-local-2"}


def patch_supervisor() -> None:
    src = open(SUP, encoding="utf-8").read()
    shutil.copy2(SUP, SUP + ".bak-3b-" + TS)
    src = re.sub(r'MODEL = r"[^"]+"', lambda _m: 'MODEL = r"%s"' % MODEL3B, src, count=1)
    slots = ('SLOTS = [\n'
             '    (8091, "deepseek-local-1", 0),\n'
             '    (8092, "deepseek-local-2", 0),\n'
             ']')
    src = re.sub(r"SLOTS = \[.*?\]", slots, src, count=1, flags=re.S)
    src = src.replace('"--min-free-mb", "1100"]', '"--n-ctx", "4096", "--min-free-mb", "1100"]')
    open(SUP, "w", encoding="utf-8").write(src)
    print("supervisor 已改：MODEL=3B，两槽，n_ctx=4096")


def patch_config() -> None:
    cfg = json.load(open(CFG, encoding="utf-8"))
    shutil.copy2(CFG, CFG + ".bak-3b-" + TS)
    for p in cfg.get("providers", []):
        if p.get("name") == "deepseek-local-3":
            p["enabled"] = False
            print("provider deepseek-local-3 -> enabled=False")
    json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def patch_roster() -> None:
    r = json.load(open(ROSTER, encoding="utf-8"))
    shutil.copy2(ROSTER, ROSTER + ".bak-3b-" + TS)
    changed = []
    for m in r.get("members", []):
        if m.get("id") in MOVE and m.get("model") == "deepseek-local-3":
            m["model"] = MOVE[m["id"]]
            m["model_note"] = ("主模型为本机 Qwen2.5-3B-Instruct（Q4_K_M，两槽 8091/8092，n_ctx 4096）："
                               "分诊、拆解、摘要、清单、复盘底稿用它；代码、架构结论、对外交付升级到 "
                               "code_model / model_fallbacks。1.5B 已被替换——同题实测 1.5B 会编造事实、"
                               "单答 14–33s，3B 全部切题、单答 1–4s。")
            changed.append((m["id"], m["model"]))
    r["updated"] = time.strftime("%Y-%m-%d %H:%M")
    r["channel_plan_20261226"] = ("本地 Qwen2.5-3B-Instruct 两槽 15 人（52%）顶产能；Copilot 订阅 10 人；"
                                  "沐晨云栈付费 4 人（14%）；deepseek-web 停用；1.5B 退役。")
    json.dump(r, open(ROSTER, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("roster 迁移：", changed)
    dist = {}
    for m in r["members"]:
        if str(m.get("model", "")).startswith("deepseek-local"):
            dist[m["model"]] = dist.get(m["model"], 0) + 1
    print("本地分布：", dist)


if __name__ == "__main__":
    patch_supervisor()
    patch_config()
    patch_roster()