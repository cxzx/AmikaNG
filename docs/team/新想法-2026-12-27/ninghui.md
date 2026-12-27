# 凝辉（视觉负责人（立绘与品牌视觉））· 新想法

- 一句话主张：把立绘表情做成可校验的参数表文件，而不是每次口头约定的散值。

- 落点（文件/函数）：新增 `assets/visual/expression-spec.yaml`（若 assets/ 仍在白名单外，则放 `docs/visual/expression-spec.yaml`，路径以仓库现状为准）；配套脚本 `scripts/check_expression_spec.py`。

- 怎么做（3 步内）：
  1. 定 6 个基础表情 × 3 强度的眼部/眉部/嘴部参数区间，写成 YAML；
  2. 脚本解析 YAML，校验每个表情必填字段（eye_open、brow_y、mouth_curve 等）与取值范围；
  3. 表情名与立绘命名 `ch{角色}_emo{编号}` 对齐，脚本顺带校验文件存在。

- 怎么验证（可执行命令或指标）：`python scripts/check_expression_spec.py`，退出码 0 且输出 `all N expressions valid`；缺字段或越界时列出具体表情名。

- 与纪要已有的区别：纪要讨论的是记忆压缩、子代理拆分等 Agent 侧事项（见纪要各人发言），无视觉参数规范化条目；我这条多走的一步是把表情从“美术约定”变成 CI 可跑的结构化资产，之前被打回的“口型与表情视觉规范”缺的正是可执行校验这一环。
