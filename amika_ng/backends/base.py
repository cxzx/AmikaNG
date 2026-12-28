"""推理后端的公共类型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


class BackendError(Exception):
    """后端调用失败（可切换到下一个 provider）。"""


class BackendUnavailable(BackendError):
    """后端当前不可用：模型文件缺失、显存/内存不足、API Key 未配置等。"""


@dataclass
class ChatResult:
    content: str
    finish_reason: str = "stop"
    usage: dict = field(default_factory=dict)
    model: str = ""
    raw: dict = field(default_factory=dict)

    def to_openai_message(self) -> dict:
        return {"role": "assistant", "content": self.content}


@dataclass
class StreamChunk:
    delta: str = ""
    done: bool = False
    finish_reason: Optional[str] = None
    usage: Optional[dict] = None
    model: str = ""
    # 流式里的工具调用：后端一旦吐出 tool_calls 就挂在这里，网关要原样转发，
    # 否则严格客户端（DSH）只能看到空 content，判定"模型没回话"。
    tool_calls: Optional[list] = None