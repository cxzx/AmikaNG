"""
AmikaNG Memory Summary Slot

摘要槽位模块。

迁移来源：
  memory_store/summary_slot.py

迁移目标：
  amika_ng/memory_store/summary_slot.py

注意：
  原始实现尚未提供。
  不在此处伪造摘要生成、持久化或检索逻辑。
"""

from __future__ import annotations


class SummarySlot:
  """摘要槽位接口占位实现。"""

  def __init__(self) -> None:
    self._summary: str = ""

  def set_summary(self, summary: str) -> None:
    """设置当前摘要。"""
    if not isinstance(summary, str):
      raise TypeError("summary must be a string")
    self._summary = summary

  def get_summary(self) -> str:
    """读取当前摘要。"""
    return self._summary

  def clear(self) -> None:
    """清空当前摘要。"""
    self._summary = ""
