class SummarySlot:
  def read_latest(self):
    """读取最新摘要及版本号。"""
    ...

  def update(self, conversation_turn):
    """合并本轮信息，生成新摘要版本。"""
    ...

  def history(self):
    """读取摘要版本历史。"""
    ...
