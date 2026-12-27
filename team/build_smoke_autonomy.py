"""自治层冒烟：动作解析→建任务/私信→开会→权限拦截。不写真实业务任务，跑完自己清理。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
import autonomy as A  # noqa: E402

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")

text = (
    "【墨岩｜CTO】我先派两件活。\n"
    "[[task:登录页超时重试 | owner=tingyun | priority=2 | mode=code | detail=给 login 页加 3 次重试]]\n"
    "[[task:语料去重体检 | owner=yanzhou | priority=3 | detail=跑 mrd:corpus 看去重率]]\n"
    "[[dm:白露:登录页改完你验一下]]\n"
)
notes = A.act(text, "moyan", None, repo=TEAM)
print("动作结果：")
for n in notes:
    print("  -", n)

# 权限拦截：守拙没有 dispatch，替他派活应被拒
denied = A.act("[[task:帮忙买咖啡 | owner=tingyun]]", "shouzhuo", None)
print("权限拦截：", denied)

b = json.loads((TEAM / "board.json").read_text(encoding="utf-8"))
new = [t for t in b["tasks"] if t.get("by") == "moyan" and t["title"] in ("登录页超时重试", "语料去重体检")]
print("看板新增：", [(t["id"], t["owner"], t["mode"], t["status"]) for t in new])
for t in new:  # 清理，别把冒烟任务当真活跑
    b["tasks"] = [x for x in b["tasks"] if x["id"] != t["id"]]
(TEAM / "board.json").write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
print("已清理冒烟任务")

print("私信：", A.inbox_peek("bailu", limit=2))

mp = A.meet("冒烟会：入库前要不要强制单测", ["bailu", "shouzhuo"], "moyan")
print("会议纪要：", mp.name, "字节", mp.stat().st_size)