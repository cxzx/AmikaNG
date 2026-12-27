import pathlib

p = pathlib.Path(__file__).with_name("orchestrator.py")
s = p.read_text(encoding="utf-8")
if "GLOBAL_FALLBACK_MODELS =" in s:
    print("已存在，跳过")
else:
    anchor = "SHELL_TAIL = 1600"
    add = (
        "# 实测活着的通道（2026-12-25 probe_channels.py）：deepseek 两个都 OK；\n"
        "# glm 整条 502/503、claude/gpt 走 Copilot 被区域限制整条 503。\n"
        'GLOBAL_FALLBACK_MODELS = ["deepseek-v4-pro", "deepseek-v4.1-flash-1214"]\n\n'
    )
    s = s.replace(anchor, add + anchor, 1)
    p.write_text(s, encoding="utf-8")
    print("已插入全局兜底常量")