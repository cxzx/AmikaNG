# -*- coding: utf-8 -*-
"""DSH NEXT 配置的幂等生成器（cordis.patch.yml）。

为什么要有它：之前 `~/.dsh/profiles/desktop/cordis.patch.yml` 是手工改的，
换机器 / 重装 DSH / DSH 自己重写 patch 层之后，"本地模型托底 + 默认 auto"
这两项会悄悄消失，而没人会发现——直到云端挂了、客户端却还指着一个死通道。
这个脚本把这两项收敛成"跑一次就到位、跑多少次结果都一样"的操作。

只改两处（其余注释与条目原样保留，不做 YAML 全量重写）：
  1. `llm-pi-ai-amika` 的 models 列表里必须有 `deepseek-local-1` 这一项；
  2. `agent-default-model` 的 `model` 必须是 `auto`。

用法：
    python gen_dsh_patch.py --check     # 只检查，不改（返回码 0=已就位 1=需要修）
    python gen_dsh_patch.py --apply     # 修（自动备份 .bak-<时间戳>）
    python gen_dsh_patch.py --apply --default-model deepseek-local-1   # 换默认模型
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_PATCH = Path.home() / ".dsh" / "profiles" / "desktop" / "cordis.patch.yml"
MODEL_ID = "deepseek-local-1"
MODEL_NAME = "本地 Qwen2.5-3B（离线托底 · CPU）"
CONTEXT_WINDOW = 4096
MAX_TOKENS = 320


def _model_block(indent: str) -> list[str]:
    return [
        f"{indent}- id: {MODEL_ID}",
        f"{indent}  name: {MODEL_NAME}",
        f"{indent}  contextWindow: {CONTEXT_WINDOW}",
        f"{indent}  maxTokens: {MAX_TOKENS}",
        f"{indent}  input:",
        f"{indent}    - text",
    ]


def _find_model_indent(lines: list[str], anchor: str) -> str:
    """从任意一个已有模型条目推断 models 列表的缩进。"""
    for line in lines:
        m = re.match(r"^(\s*)- id: " + re.escape(anchor) + r"\s*$", line)
        if m:
            return m.group(1)
    return "          "


def _replace_model_block(lines: list[str]) -> tuple[list[str], bool]:
    """把 local-qwen 那一块整段换成规范内容；不存在就地插入。"""
    start = None
    indent = ""
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)- id: " + re.escape(MODEL_ID) + r"\s*$", line)
        if m:
            start = i
            indent = m.group(1)
            break

    if start is not None:
        end = start + 1
        while end < len(lines):
            nxt = lines[end]
            if re.match(r"^" + re.escape(indent) + r"- id: ", nxt) and end != start:
                break
            if nxt.strip() and not nxt.startswith(indent + " ") and not nxt.startswith(indent + "\t") \
                    and len(nxt) - len(nxt.lstrip()) < len(indent):
                break
            end += 1
        block = _model_block(indent)
        if lines[start:end] == block:
            return lines, False  # 已经是规范内容：一个字节都不动
        return lines[:start] + block + lines[end:], True

    # 不存在：插在 agent-default-model 之前（同一个 patch 条目里的 models 列表末尾）
    indent = _find_model_indent(lines, "amika-super-1")
    insert_at = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*- id: agent-default-model\s*$", line):
            insert_at = i
            break
    if insert_at is None:
        raise SystemExit("找不到 agent-default-model 条目，文件结构已变，请人工看一眼")
    return lines[:insert_at] + _model_block(indent) + lines[insert_at:], True


def _ensure_default_model(lines: list[str], want: str) -> tuple[list[str], bool]:
    """agent-default-model 段落里的 model: 改成 want。"""
    out = list(lines)
    in_block = False
    for i, line in enumerate(out):
        if re.match(r"^\s*- id: agent-default-model\s*$", line):
            in_block = True
            continue
        if in_block:
            if re.match(r"^\s*- id: ", line):  # 进入下一个条目，收工
                break
            m = re.match(r"^(\s*)model:\s*(\S+)\s*$", line)
            if m:
                if m.group(2) == want:
                    return out, False
                out[i] = f"{m.group(1)}model: {want}"
                return out, True
    raise SystemExit("agent-default-model 段里没有 model: 行，请人工检查")


def plan(patch: Path, want_default: str) -> tuple[list[str], list[str]]:
    """返回 (原始行, 目标行) 与变更说明。"""
    text = patch.read_text(encoding="utf-8")
    lines = text.splitlines()
    changed: list[str] = []

    new_lines, changed_model = _replace_model_block(lines)
    if changed_model:
        changed.append(f"models 列表补齐/规范了 {MODEL_ID}")

    new_lines, changed_default = _ensure_default_model(new_lines, want_default)
    if changed_default:
        changed.append(f"agent-default-model.model → {want_default}")

    return lines, new_lines, changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="DSH patch 层幂等生成器")
    ap.add_argument("--patch", default=str(DEFAULT_PATCH))
    ap.add_argument("--check", action="store_true", help="只检查")
    ap.add_argument("--apply", action="store_true", help="写入（自动备份）")
    ap.add_argument("--default-model", default="auto")
    args = ap.parse_args(argv)

    patch = Path(args.patch)
    if not patch.exists():
        print(f"补丁文件不存在：{patch}")
        return 2

    lines, new_lines, changed = plan(patch, args.default_model)
    if not changed:
        print(f"已就位：{patch}（{len(lines)} 行，无需改动）")
        return 0
    print("需要改动：" + "；".join(changed))
    if args.check or not args.apply:
        return 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = patch.with_suffix(patch.suffix + f".bak-{stamp}")
    shutil.copy2(patch, backup)
    tmp = patch.with_suffix(patch.suffix + ".tmp")
    tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    tmp.replace(patch)
    print(f"已写入：{patch}（备份 {backup.name}）")
    # 复查：再算一次必须"无改动"，否则说明写出来不是稳定态
    _, _, again = plan(patch, args.default_model)
    print("幂等复查：" + ("通过（再跑一次无改动）" if not again else f"不通过 → {again}"))
    return 0 if not again else 3


if __name__ == "__main__":
    sys.exit(main())