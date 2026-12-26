# 建议新增路径，不代表已确认仓库结构。
import asyncio
import re
from collections import Counter


class UpstreamFailure(Exception):
  def __init__(self, reason, *, status=None):
    super().__init__(reason)
    self.reason = reason
    self.status = status


class EscalatedFailure(Exception):
  def __init__(self, metadata):
    super().__init__("fallback failed")
    self.metadata = metadata


def output_reason(text):
  text = (text or "").strip()
  if not text:
    return "empty_output"
  if sum(not char.isspace() for char in text) < 8:
    return "short_output"

  sentences = re.split(r"[。！？!?\n]+|(?<!\d)\.|\.(?!\d)", text)
  counts = Counter(" ".join(s.split()) for s in sentences if s.strip())
  if any(count >= 3 for count in counts.values()):
    return "repetition"
  return None


async def dispatch(provider, model_fallbacks, *, call_once, record,
          request_id, local_timeout=90):
  if not provider.startswith("deepseek-local-"):
    return await call_once(provider), {}

  try:
    result = await asyncio.wait_for(
      call_once(provider), timeout=local_timeout
    )
  except asyncio.TimeoutError:
    failure = UpstreamFailure("timeout")
  except UpstreamFailure as exc:
    if exc.status is not None and 500 <= exc.status <= 599:
      failure = UpstreamFailure("http_5xx", status=exc.status)
    elif exc.reason in {"connection_failed", "timeout"}:
      failure = exc
    else:
      raise
  else:
    reason = output_reason(result["text"])
    if reason is None:
      return result, {}
    failure = UpstreamFailure(reason)

  if not model_fallbacks:
    raise failure

  target = model_fallbacks[0]
  metadata = {
    "escalated_from": provider,
    "escalate_reason": failure.reason,
  }
  await record({
    "event": "model_escalation",
    "request_id": request_id,
    "escalated_to": target,
    **metadata,
  })
  try:
    return await call_once(target), metadata
  except (UpstreamFailure, asyncio.TimeoutError) as exc:
    raise EscalatedFailure(metadata) from exc
