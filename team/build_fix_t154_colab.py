"""把 T154 从"按小时租机"改成"Colab Pro $9.99/月"，并挂上已写好的试跑脚本。"""

import json
from pathlib import Path

p = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json")
b = json.loads(p.read_text(encoding="utf-8"))

detail = (
    "【口径已定，2026-12-24】上云只用 Colab Pro（$9.99/月），不按小时租 GPU、不叠加按量计费。\n"
    "目标：在 Colab 里跑通一条 LongCat-Video 480p 文生视频，拿到真实运行时型、显存峰值、耗时与样片。\n"
    "已有工具：仓库 scripts/colab_longcat_480p.py（负责人只需在 Colab 里执行，不要在本地跑——本机无 GPU）。\n"
    "步骤：① 打开 colab.research.google.com，运行时选 GPU（L4/A100 均可，先报实际拿到什么卡）；"
    "② !git clone 仓库或直接上传该脚本；③ 挂载 Drive（样片要持久化）；"
    "④ !python colab_longcat_480p.py --resolution 480 --yes；首次若参数名不符，先跑 --help 对齐再改脚本；"
    "⑤ 把 report.json 与样片拷回 AmikaTest/team/artifacts/longcat/ 并写一条 T154 结论。\n"
    "止损：显存不够（OOM）就先 480p+--use_fp8，再不行上 Avatar 的 --use_int8，还不行就写清“Pro 档跑不动”并停，"
    "不许临时改订阅档位或买按量算力。"
)

for t in b["tasks"]:
    if t["id"] == "T154":
        t["title"] = "S2 Colab Pro 试跑：一条 480p 文生视频（$9.99/月档，不租机）"
        t["detail"] = detail
        t["owner"] = "changeng"
        t["mode"] = "text"
        t["priority"] = 2
        t["status"] = "pending"
        print("T154 已改为 Colab Pro 路线")
p.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")