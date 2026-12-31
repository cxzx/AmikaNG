# 岗位巡检报告｜board_health

- 任务：DUTY-20270101-yanwei-r2
- 岗位：研微（研发工程师（实验与实现））
- 轮岗重点技能：性能剖析——用真实测量找瓶颈（显存/内存峰值、步耗时、吞吐、数据加载）；先量再优化
- 巡检时间：2027-01-01
- 状态：探针命令未在本轮实际执行，输出全部标「未验证·待执行」

## 岗位使命

把实验脚手架写稳、对照跑全、性能测准：先跑基线→记录指标→定位热点→只改一处→复测→记录收益，优化前后必须有数字，不凭感觉优化（来源：S07 显存优化策略篇、S08 ZeRO学习）。

## 检查范围

按职责选拆分仓取证：性能剖析与对照实验落在青龙模型仓 `D:\AmikaRepos\AmikaQinglong`（qinglong_model/、experiments、tests）；本轮不把「无法访问 D:\AmikaNG」当阻塞。

本轮应执行但未执行的探针（原命令照贴）：

```text
python role_skills.py show yanwei        # 在 team 目录运行，读完整技能卡（快照未含 yanwei 段，待核实）
git -C D:\AmikaRepos\AmikaQinglong status --porcelain   # 探针 board_health 关联的仓健康检查（未验证·待执行）
git -C D:\AmikaRepos\AmikaQinglong log --oneline -5      # 最近提交（未验证·待执行）
