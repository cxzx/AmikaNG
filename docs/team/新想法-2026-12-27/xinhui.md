# 薪火（科研工程师（论文复现与实验））· 新想法

- 一句话主张：把“论文复现结论”从一次性笔记变成可回归的实验资产，每个复现结论绑定一个可重跑脚本 + 固定指标阈值。

- 落点（文件/函数）：
  - 新建 `experiments/registry.py`：实验注册表，每条记录（id、入口脚本、seed、判定阈值、当前 PASS/FAIL）。
  - 新建 `experiments/run_all.py`：遍历 registry 顺序执行并生成 `docs/academic/regression_report.md`。

- 怎么做（3 步内）：
  1. registry.py 定义 `Experiment` dataclass 与 `register()` 装饰器；
  2. 把已有的 T319 Monte Carlo（如已落盘）迁入注册表，作为第一条记录；
  3. run_all.py 汇总输出，报告任何 FAIL。

- 怎么验证（可执行命令或指标）：
  `python experiments/run_all.py`，退出码非 0 当且仅当有 FAIL；报告含每条实验的 seed、运行次数、统计量数值。

- 与纪要已有的区别：纪要里“评测驱动验收”（对应问渠/白露）偏 Agent 行为评测；我这条是把**科研复现结论**本身纳入同一回归框架，多走的一步是：复现结论随代码演进自动复检，防止后续改动悄悄破坏已验证的实验。
