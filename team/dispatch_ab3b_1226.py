# -*- coding: utf-8 -*-
"""补派：3B A/B 判定 + 槽位收敛到 2 槽（本地内存只够 2 个 3B 槽）。"""
import json
import os
import shutil
import time

BOARD = os.path.expanduser(r"~\DoubaoWork\AmikaTest\team\board.json")

TASKS = [
    {
        "title": "3B 与 1.5B 同题 A/B：质量、tok/s、内存峰值，定谁当本地主力",
        "owner": "xuanpu",
        "priority": 1,
        "mode": "code",
        "detail": (
            "【背景】`D:\\AmikaNG\\models\\qwen2.5-3b-instruct-q4_k_m.gguf`（2.0GB）下载中；"
            "1.5B 实测：修好模板后 43 字结论题 14.6–15.2s 出干净答案，但 3440 字符任务型 prompt 只会复述、不执行。"
            "7B（4.68GB）已判不可行：可用内存 4.8GB、CPU 4 核、显存 3GB。\n\n"
            "【要做】\n"
            "1) 3B 下完后用 `local_model/serve_local_llm.py` 起临时实例（--port 8096 --n-gpu-layers 0），"
            "先跑 5 条冒烟：短问答、50 字结论、清单生成、摘要、拒答；\n"
            "2) 同一批 20 条真实任务（从 board 已完成单里抽）分别打 1.5B 与 3B，记录：耗时、输出字数、"
            "指令遵循（是否越权回答/复述题目）、事实正确（是否编造路径/命令）、可执行性；\n"
            "3) 记录两模型的 RSS 与系统可用内存最低点，验证「3B 只能 2 槽」是否成立；\n"
            "4) 给出结论：本地主力选 1.5B 还是 3B、几槽、哪些任务类型允许本地。\n\n"
            "【验收】`team/outbox/T605_ab_3b.md` + `team/ops/ab_3b_15b.py`（可复跑）。"
            "不得只看 3 条样本；编造事实的样本单独列。"
        ),
    },
    {
        "title": "槽位收敛到 2 槽 + 停 8090 qwen，回收约 1.8GB 内存",
        "owner": "yanzhou",
        "priority": 2,
        "mode": "code",
        "detail": (
            "【实测】当前三个 1.5B 槽共约 4.0GB 工作集（1403/1321/1321MB），8090 qwen 另占 503MB；"
            "系统可用内存仅 4.8GB。若换 3B（每槽约 2.1GB），三槽要 6.3GB → 必然换页。\n\n"
            "【要做】\n"
            "1) 核 8090 qwen 还有谁在用：查 `runtime/amika_cp/config.json` 的 tail_backends 与 roster 引用，"
            "确认不影响兜底链后停掉，并在守护里注释说明；\n"
            "2) 把 `local_model/deepseek_pool_supervisor.py` 的 SLOTS 改为 2 槽（8091/8092），"
            "8093 留作 A/B 或热备但默认不拉起；\n"
            "3) 改完实测：可用内存、两槽并发 P95 延迟；\n"
            "4) 把守护写进开机自启（VBS 或计划任务），重启后能自动起。\n\n"
            "【验收】`team/outbox/T606_mem_2slots.md`：改前/改后内存与延迟对照 + 自启验证步骤。"
        ),
    },
]


def main() -> None:
    with open(BOARD, encoding="utf-8") as f:
        board = json.load(f)
    shutil.copy2(BOARD, BOARD + ".bak-ab3b-" + time.strftime("%Y%m%d-%H%M%S"))
    nid = int(board.get("next_id") or 1)
    created = time.strftime("%Y-%m-%d %H:%M")
    for t in TASKS:
        board["tasks"].append({
            "id": "T%d" % nid, "title": t["title"], "owner": t["owner"],
            "status": "pending", "priority": t["priority"], "mode": t["mode"],
            "scope": "amika-ng", "detail": t["detail"], "created": created, "by": "main",
        })
        print("dispatch T%d -> %s : %s" % (nid, t["owner"], t["title"]))
        nid += 1
    board["next_id"] = nid
    board["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(BOARD, "w", encoding="utf-8") as f:
        json.dump(board, f, ensure_ascii=False, indent=1)
    print("board saved, next_id =", nid)


if __name__ == "__main__":
    main()