import sys

sys.path.insert(0, ".")
import orchestrator as O

FENCE = "`" * 3
txt = (
    "先复现错误：\n"
    + FENCE + "shell\n"
    + 'cd C:\\Users\\Terry\\DoubaoWork\\chats\\2026-12-20\\new-chat\\AmikaNG; '
    + '& "C:\\Users\\Terry\\AppData\\Local\\Programs\\Python\\Python311\\python.exe" '
    + "-m pytest tests/test_p1_runtime_vocab_guard.py -q 2>&1 | Select-Object -First 20\n"
    + FENCE + "\n"
    + FENCE + "read\n"
    + "amika_ng/selfmodel/p1_runtime.py\n"
    + FENCE + "\n"
)
obs = O.repo_observe(txt, O.Path(O.CODE_ROOT).resolve(), tag="probe2", member="xuanpu")
print("obs len =", len(obs or ""))
print((obs or "(EMPTY)")[:900])