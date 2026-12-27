import json

p = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
d = json.load(open(p, encoding="utf-8"))
note = (
    "== 已落盘并推送 b3abc9a ==\n"
    "砚舟 3 轮 9 次全部 blocked（拒写，理由均是「快照不完整 / 无可操作的仓库文件」），"
    "改由主控接管实现：AdamW.state_dict/load_state_dict + train_from_config(resume=True) + "
    "optimizer.npz + rng/步数/config 写入 meta + tests/test_train_resume.py（3 passed）。"
)
for t in d["tasks"]:
    if t["id"] == "T150":
        t["status"] = "done"
        t["finished"] = "2026-12-24 14:29"
        t["result"] = note
        print("T150 done")
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)