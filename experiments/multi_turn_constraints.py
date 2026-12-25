"""
多轮约束评测模块。

原始路径：eval/multi_turn_constraints.py
迁移原因：调度器禁止修改 eval/ 目录。

公开接口：
- load_samples(path)
- score_sample(sample)
- aggregate(rows)
- evaluate(path, output_dir=None)

注意：
原始只读快照仅包含接口声明，
未提供实际实现，因此不虚构评分逻辑。
"""


def load_samples(path):
  """加载评测样本。具体数据格式待核实。"""
  raise NotImplementedError("待迁移原始样本加载实现")


def score_sample(sample):
  """对单条样本评分。评分规则待核实。"""
  raise NotImplementedError("待迁移原始评分实现")


def aggregate(rows):
  """汇总评分结果。聚合规则待核实。"""
  raise NotImplementedError("待迁移原始聚合实现")


def evaluate(path, output_dir=None):
  """运行评测。输出格式及执行流程待核实。"""
  raise NotImplementedError("待迁移原始评测实现")
