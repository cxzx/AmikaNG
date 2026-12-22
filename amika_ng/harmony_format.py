"""自研结构化对话线格式（Harmony 风格渲染器/解析器，clean-room）。

借鉴 OpenAI Harmony 的“带显式通道与工具调用的多角色线格式”思想，自写约定与解析器，不复制其源码：
  * 每条消息是一个块： ``<|start|>{role}<|channel|>{channel}[<|recipient|>{name}]<|message|>{content}{终结符}``
  * 终结符：普通消息 ``<|end|>``；assistant 发出的工具调用 ``<|call|>``；tool 返回 ``<|return|>``
  * 角色：system / developer / user / assistant / tool
  * 通道：analysis / commentary / final（system/developer/user/tool 只能 final；assistant 三者均可）
  * 工具调用块： role=assistant, channel=commentary, recipient=工具名, content=JSON 参数（json.dumps sort_keys）
  * 工具结果块： role=tool, channel=commentary, recipient=工具名, content=结果文本
render_messages(msgs) 与 parse_messages(text) 可往返；非法块抛 HarmonyFormatError。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

START = "<|start|>"
CHANNEL = "<|channel|>"
RECIPIENT = "<|recipient|>"
MESSAGE = "<|message|>"
END = "<|end|>"
CALL = "<|call|>"
RETURN = "<|return|>"

_TERMINATORS = (END, CALL, RETURN)
ROLES = ("system", "developer", "user", "assistant", "tool")
CHANNELS = ("analysis", "commentary", "final")
_ROLE_CHANNELS = {
    "system": ("final",),
    "developer": ("final",),
    "user": ("final",),
    "assistant": ("analysis", "commentary", "final"),
    "tool": ("commentary", "final"),
}


class HarmonyFormatError(ValueError):
    """线格式不合法（角色/通道/缺失标记/未知终结符）。"""


def _validate(msg: Dict[str, Any]) -> None:
    role = msg.get("role")
    if role not in ROLES:
        raise HarmonyFormatError(f"未知角色: {role!r}")
    channel = msg.get("channel") or ("commentary" if role == "tool" else "final")
    if channel not in CHANNELS:
        raise HarmonyFormatError(f"未知通道: {channel!r}")
    if channel not in _ROLE_CHANNELS[role]:
        raise HarmonyFormatError(f"角色 {role} 不允许通道 {channel}")
    if not isinstance(msg.get("content", ""), str):
        raise HarmonyFormatError("content 必须是字符串")
    if role == "tool" and not msg.get("recipient"):
        raise HarmonyFormatError("tool 消息必须带 recipient（工具名）")
    if role not in ("assistant", "tool") and msg.get("recipient"):
        raise HarmonyFormatError("仅 assistant 工具调用与 tool 结果可带 recipient")
    if role != "assistant" and msg.get("tool_call"):
        raise HarmonyFormatError("只有 assistant 可以标 tool_call")


def render_messages(messages: List[Dict[str, Any]]) -> str:
    """把消息列表渲染为线格式文本（块间用 '\\n' 分隔）。"""
    out: List[str] = []
    for msg in messages:
        _validate(msg)
        role = msg["role"]
        channel = msg.get("channel") or ("commentary" if role == "tool" else "final")
        recipient = msg.get("recipient")
        content = msg.get("content", "")
        if role == "assistant" and msg.get("tool_call"):
            if not recipient:
                raise HarmonyFormatError("assistant 工具调用必须带 recipient")
            end = CALL
        elif role == "tool":
            end = RETURN
        else:
            end = END
        head = f"{START}{role}{CHANNEL}{channel}"
        if recipient:
            head += f"{RECIPIENT}{recipient}"
        out.append(f"{head}{MESSAGE}{content}{end}")
    return "\n".join(out)


def parse_messages(text: str) -> List[Dict[str, Any]]:
    """把线格式文本解析回消息列表；不合法结构抛 HarmonyFormatError。"""
    if not isinstance(text, str):
        raise HarmonyFormatError("输入必须是字符串")
    text = text.strip("\n")
    if not text:
        return []
    msgs: List[Dict[str, Any]] = []
    for raw in text.split(START):
        block = raw.strip("\n")
        if not block:
            continue
        if CHANNEL not in block or MESSAGE not in block:
            raise HarmonyFormatError("块缺少 <|channel|> 或 <|message|>")
        head, rest = block.split(MESSAGE, 1)
        end = None
        for term in _TERMINATORS:
            if rest.endswith(term):
                end = term
                break
        if end is None:
            raise HarmonyFormatError("块缺少合法终结符")
        content = rest[: -len(end)]
        role_part, channel_part = head.split(CHANNEL, 1)
        role = role_part.strip()
        recipient = None
        if RECIPIENT in channel_part:
            channel_part, recipient = channel_part.split(RECIPIENT, 1)
            recipient = recipient.strip()
        channel = channel_part.strip()
        msg: Dict[str, Any] = {"role": role, "channel": channel, "content": content}
        if recipient:
            msg["recipient"] = recipient
        if role == "assistant" and end == CALL:
            msg["tool_call"] = True
        elif end == CALL and role != "assistant":
            raise HarmonyFormatError("只有 assistant 消息可用 <|call|> 终结")
        elif end == RETURN and role != "tool":
            raise HarmonyFormatError("只有 tool 消息可用 <|return|> 终结")
        _validate(msg)
        msgs.append(msg)
    return msgs


def tool_call_block(name: str, arguments: Dict[str, Any], channel: str = "commentary") -> Dict[str, Any]:
    """构造一个规范化的 assistant 工具调用消息（arguments 稳定排序序列化）。"""
    return {"role": "assistant", "channel": channel, "recipient": name,
            "content": json.dumps(arguments, ensure_ascii=False, sort_keys=True),
            "tool_call": True}


def tool_result_block(name: str, result: str) -> Dict[str, Any]:
    return {"role": "tool", "channel": "commentary", "recipient": name, "content": str(result)}


def decode_tool_arguments(msg: Dict[str, Any]) -> Dict[str, Any]:
    """从 assistant 工具调用消息里取回参数 dict。"""
    if not msg.get("tool_call"):
        raise HarmonyFormatError("该消息不是工具调用")
    try:
        obj = json.loads(msg.get("content", ""))
    except json.JSONDecodeError as exc:
        raise HarmonyFormatError(f"工具参数不是合法 JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise HarmonyFormatError("工具参数必须是 JSON 对象")
    return obj


def to_chat_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """转成通用 chat 结构（assistant 工具调用折成 OpenAI 风格 tool_calls 列表）。"""
    out: List[Dict[str, Any]] = []
    for msg in messages:
        role = msg["role"]
        if role == "assistant" and msg.get("tool_call"):
            out.append({"role": "assistant", "content": msg.get("content", ""), "tool_calls": [{
                "type": "function",
                "function": {"name": msg.get("recipient", ""),
                             "arguments": msg.get("content", "")},
            }]})
        else:
            item = {"role": role, "content": msg.get("content", "")}
            if msg.get("recipient"):
                item["name"] = msg["recipient"]
            out.append(item)
    return out


__all__ = ["HarmonyFormatError", "START", "CHANNEL", "RECIPIENT", "MESSAGE", "END", "CALL", "RETURN",
           "render_messages", "parse_messages", "tool_call_block", "tool_result_block",
           "decode_tool_arguments", "to_chat_messages"]