# 格物（科研负责人）· git_dirty 探针巡检假设卡
任务：DUTY-20261231-gewu｜2026-12-31｜探针 git_dirty（参数：无）

## 0. 诚实声明（先于一切结论）
- 本轮为纯推理注入，调度器未回贴任何 [[shell:]]/[[read:]] 真实输出。
- 因此本卡**不含任何虚构的探针输出**；所有待执行命令标【未验证】。
- 可作为「事实」引用的只有调度器提供的源码快照与 L1 任务文本本身，逐条标出处。

## 1. 岗位使命
让科研课题从「探索一下」变成可证伪假设：每个问题写清假设、预测、否证条件、通过线与实验边界（对应本轮轮岗重点技能，role_skills.py 格物技能卡方向，源码快照可见通用底座「事实核查与幻觉分型」「双轨评测思维」条目）。

## 2. 检查范围
- 轮岗重点：课题立项与可证伪假设——先定通过线与实验边界。
- 探针：git_dirty（查各拆分仓工作区是否干净/有无未入库改动）。
- 拆分仓（出处：L1 任务文本）：D:\AmikaRepos\AmikaCore / AmikaQinglong / AmikaTeam / AmikaAssistant / AmikaDSH；D:\AmikaNG 为主库/兼容层/文档，不再是唯一源码仓。

## 3. 假设（本轮产出核心：把巡检写成可否证命题）

### H1：各拆分仓存在未提交的 dirty 改动
- 假设：2026-12-28 拆仓后，5 个拆分仓至少有 1 个工作区非干净（有未提交/未跟踪文件）。
- 预测：`git status --porcelain` 输出非空。
- 否证条件：5 仓 porcelain 输出全为空 → 假设不成立，问题清单清零。
- 通过线：每仓 dirty 条目有归属（改了什么、为什么、该提交还是该回滚），不允许「有改动但说不清」。
- 取证命令【未验证】：
  ```powershell
  foreach ($r in "AmikaCore","AmikaQinglong","AmikaTeam","AmikaAssistant","AmikaDSH") {
    "=== $r ==="; git -C "D:\AmikaRepos\$r" status --porcelain; git -C "D:\AmikaRepos\$r" diff --stat
  }
