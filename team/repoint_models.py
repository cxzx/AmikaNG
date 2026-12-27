"""把成员模型从实测已挂的通道挪开。

2026-12-25 实测（probe_channels.py）：
  deepseek-v4-pro        OK
  deepseek-v4.1-flash    OK
  glm-5.3 / flash        503（上游整条挂）
  claude-* / gpt-6.2-sol 503（Copilot 消费者版，香港出口不在支持区）

claude/gpt 不是"暂时抽风"，是渠道本身不可用；继续拿来当主模型，成员每次都要
白等 3 个必死候选才轮到兜底。
"""
import json
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROSTER = ROOT / "roster.json"
BAK = ROOT / f"roster.json.bak-models-{time.strftime('%Y%m%d-%H%M%S')}"

DEAD_PREFIX = ("claude-", "gpt-")
PRIMARY = "deepseek-v4-pro"
SECOND = "deepseek-v4.1-flash-1214"


def main():
    r = json.loads(ROSTER.read_text(encoding="utf-8"))
    shutil.copy2(ROSTER, BAK)
    changed = []
    for m in r["members"]:
        old_model, old_code = m.get("model"), m.get("code_model")
        if str(m.get("model", "")).startswith(DEAD_PREFIX):
            m["model"] = PRIMARY
        if str(m.get("code_model", "")).startswith(DEAD_PREFIX):
            m["code_model"] = PRIMARY
        fb = [x for x in (m.get("model_fallbacks") or []) if not str(x).startswith(DEAD_PREFIX)]
        fb = [x for x in dict.fromkeys([PRIMARY, SECOND] + fb) if x]
        m["model_fallbacks"] = fb[:4]
        if (old_model, old_code) != (m.get("model"), m.get("code_model")):
            changed.append((m["id"], old_model, old_code, m["model"], m["code_model"]))
    r["updated"] = time.strftime("%F %T")
    r.setdefault("perm_grants", []).append({
        "ts": time.strftime("%F %T"),
        "by": "main",
        "action": "model_repoint",
        "targets": [c[0] for c in changed],
        "note": "claude/gpt 经 Copilot 整条 503、glm 上游 503；主模型与代码模型改投 deepseek，链尾保留兜底",
    })
    ROSTER.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"备份: {BAK.name}\n改动 {len(changed)} 人")
    for mid, om, oc, nm, nc in changed:
        print(f"  {mid:10s} {om}({oc}) -> {nm}({nc})")
    print("\n=== 改后全员 ===")
    for m in r["members"]:
        print(f"{m['id']:10s} model={m['model']:24s} code={m.get('code_model',''):24s} fb={','.join(m['model_fallbacks'])}")


if __name__ == "__main__":
    main()