# -*- coding: utf-8 -*-
"""重派 T223，并把 T221 收窄成"只交一个脚本"，避免成员被大任务卡死。"""
import json
import time
from pathlib import Path

B = Path(__file__).resolve().parent / "board.json"
b = json.loads(B.read_text(encoding="utf-8"))

for t in b["tasks"]:
    if t["id"] == "T221":
        t["detail"] = (
            "【范围收窄：本轮只交一个脚本文件，不要跑训练】\n"
            "背景：capability_tiny 495 题 92.12%，换数据 cap_v2 只剩 21.21%，是记忆不是泛化。"
            "闭集路由的留能力实验（experiments/p0_heldout_loo_results.json）已证明闭集分类器遇到"
            "新能力结构性为 0%，所以泛化只能用语言模型测。\n"
            "本轮唯一交付物：新建 experiments/p0_lm_heldout.py，功能如下：\n"
            "1) 读 amika_ng/selfmodel/capabilities.py 的 165 项能力，seed=42 抽 33 项做 held-out；\n"
            "2) 调 tools/p1/build_capability_corpus.py 的构建函数重建语料，把 held-out 那 33 项的"
            "语料整项剔除，训练/验证按 90/10 切；\n"
            "3) 加载现有 P1 检查点（data/selfmodel 或 p1_out 下最新的 .npz/.pt），只做评测不做训练："
            "在 held-out 的 33×3=99 题上跑生成式评测，写入 experiments/p0_lm_heldout_results.json；\n"
            "4) 输出必须分三档：见过能力×见过问法、见过能力×新问法、没见过能力×新问法；"
            "每档给 n、pass、rate，并在 note 里写清'哪一档才是能对外说的'。\n"
            "5) 脚本要能在 Python311 下 import 通过（不要求你跑完整评测，跑不动就在 docstring 说明）。\n"
            "验收：文件真的落盘 + python -c 'import ast;ast.parse(open(路径).read())' 语法通过。"
            "不许只写计划、不许回复'我将要'。"
        )
        t["updated"] = time.strftime("%F %T")

B.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
print("T221 已收窄")