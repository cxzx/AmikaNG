# 玄圃（算法研究负责人）· 新想法

- 一句话主张：给记忆/上下文检索加一个可回归的离线排序评测集，改动每次可见 Recall@5 涨跌，不再靠人肉判断"检索好像变好了"。

- 落点（文件/函数）：新增 `D:\AmikaNG\tests\eval_memory_recall.py`；挂接现有记忆检索入口函数（具体函数名待核实，本机未见 agent.py 源码贴片，先以纪要中墨岩提到的 agent.py 为线索定位）。

- 怎么做（3 步内）：
  1) 从真实历史对话抽 30 条 query→正确记忆片段对，做成固定 fixtures（`tests/fixtures/memory_recall_cases.json`），冻结为回归基线；
  2) 写评测脚本：对每条 query 调检索接口取 top-5，统计 Recall@5 / MRR，输出 JSON 报告；
  3) 接入 CI（或先做成 `python -m tests.eval_memory_recall` 手动门槛，两周内不强制改流水线）。

- 怎么验证（可执行命令或指标）：
  `python -m tests.eval_memory_recall --report out.json`；基线指标冻结后，任何改排序/压缩逻辑的提交必须报告该命令的 Recall@5 变化，下降即阻塞。

- 与纪要已有的区别：纪要里"评测驱动验收"（明枢预判项，对应问渠/白露）是流程层要求；我这条多走一步在于把它落成一个具体可执行的检索排序回归基准——有冻结数据集、有命令、有阻塞阈值，不依赖谁自觉去评测。
