import sys
from pathlib import Path

sys.path.insert(0, ".")
import orchestrator as O

F = "`" * 3
txt = (
    "我先读完关键驱动文件再落脚本，不猜接口。\n\n"
    + F + "text\n"
    + "[[read:tools/p1/train.py]]\n"
    + "[[read:tools/p1/build_capability_corpus.py]]\n"
    + "[[read:experiments/eval_capability_p1.py]]\n"
    + "[[read:data/selfmodel/meta.json]]\n"
    + F + "\n"
)
repo = Path(O.CODE_ROOT).resolve()
obs = O.repo_observe(txt, repo, tag="probe3", member="xuanpu")
print("obs len =", len(obs or ""))
print((obs or "(EMPTY)")[:800])
print("---- 文件是否存在 ----")
for p in ("tools/p1/train.py", "tools/p1/build_capability_corpus.py",
          "experiments/eval_capability_p1.py", "data/selfmodel/meta.json"):
    print(p, (repo / p).exists())