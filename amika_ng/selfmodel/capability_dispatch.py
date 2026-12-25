"""把混合路由的决定转换为执行或确认；不加载模型，也不修改路由分数。"""
from typing import Any, Callable, Optional


CONFIRM_MESSAGE = "我还不能确定该用哪项能力。请确认能力名称，或补充具体目标。"


def dispatch_capability(
  request: str,
  *,
  select: Callable[[str], Optional[str]],
  execute: Callable[[str, str], Any],
) -> dict[str, Any]:
  """select 返回已选能力 ID；低分拒识须由调用端归一化为 None。"""
  capability_id = select(request)
  if capability_id is None:
    return {
      "status": "abstain",
      "requires_confirmation": True,
      "message": CONFIRM_MESSAGE,
    }
  return {
    "status": "routed",
    "capability_id": capability_id,
    "result": execute(capability_id, request),
  }
