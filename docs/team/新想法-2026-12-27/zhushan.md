# 铸山（开发负责人（交付与发版））· 新想法

- 一句话主张：把发版验收从"人工看末行 ARTIFACT"变成脚本自校验的产物清单门禁。

- 落点（文件/函数）：`scripts/release.py`（L4 历史任务提到过此文件落盘，当前仓库是否已存在待核实）；新增 `docs/team/skills/release.md`。

- 怎么做（3 步内）：
  1. 在 `scripts/release.py` 末尾发布路径上加 `verify_manifest()`：核对末行 ARTIFACT 输出、产物存在性、大小非零，任一失败返回退出码 5（区别于现有 0/2/3/4）。
  2. 写 `docs/team/skills/release.md`，固化"/release 流程"为可复用步骤（预检→发布→verify_manifest→复审），供后续发版直接引用。
  3. 删一个产物文件复跑，确认能拦住。

- 怎么验证（可执行命令或指标）：`python scripts/release.py --dry-run` 退出码 0；删除 artifacts 产物后重跑，退出码必须为 5 且不产出"发布成功"字样。

- 与纪要已有的区别：纪要只提"技能式流程固化写进 team/skills"和 T751 历史里的退出码；我这条多走一步在：不只是记录流程文档，而是把验收做成脚本内的硬门禁函数，失败即阻断并新增退出码语义，可被 CI 直接消费。

（注：`scripts/release.py` 与 artifacts 目录现状为未验证，落地前需先在仓库确认。）
