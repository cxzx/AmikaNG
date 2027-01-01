# T317 自检：文档悬空引用 mm_cpu_run\mm_gate.json｜青岚｜2027-01-01

## 目标
来源 docs/80m_landed_status_20261231.md 被指引用了不存在的 mm_cpu_run\mm_gate.json。
处置原则：不补造门禁 JSON（伪造实测，违反该文档「只记录实测值」口径），先实测定位，再删引用或补真实产物说明。

## 证据命令（本轮纯推理轮，输出未验证·待执行）
1. [[shell:Test-Path "mm_cpu_run\mm_gate.json"]]
2. [[shell:Select-String -Path docs/80m_landed_status_20261231.md -Pattern 'mm_gate']]
3. [[shell:Get-ChildItem -Recurse -Filter "mm_gate.json" | Select-Object FullName]]

## 判定与预案
- 命中2 → 文档悬空引用成立：patch 删除该引用行，或改为指向实际存在的 gate_80m.json。
- 命中1/3 → 文件真实存在：在 docs/80m_landed_status_20261231.md 补一行路径与生成时间说明即可。
- 全未命中 → mm_cpu_run 目录未产生，引用为上游笔误，删引用并在文档末尾加勘误说明。

## 已确认事实（快照摘录范围内）
- docs/80m_landed_status_20261231.md 第 1 节门禁表引用的是 gate_80m.json（FAIL：val_loss 3.038317>0.86，token_acc 0.335873<0.75）。
- mm_gate.json 的引用位置在快照未展开部分，未验证·待核实。

## 下一步
[[task:执行 T317 三条定位命令并按预案处置悬空引用 | owner=qinglan | priority=2 | mode=code | detail=跑 docs/duty/T317-mm-gate-reference-check.md 中的命令，按判定分支 patch docs/80m_landed_status_20261231.md 或补文件说明，回填真实输出]]

## 风险
- 补造 mm_gate.json 会污染 80M 上线判据，禁止。
- 快照链路曾明文带入 secrets 文件内容，建议执衡评估装配脱敏。
