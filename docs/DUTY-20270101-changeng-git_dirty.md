# 长庚岗位探针巡检（git_dirty）

## 岗位使命
让后端服务边界清、接口稳、资源可控、故障能分类定位。

本轮按“检索与记忆服务化”巡检：
- 分块、混合检索、重排、记忆滑窗/摘要
- 上下文 token 预算
- 热点缓存
- 来源引用
- 超预算截断稳定性
- P95 延迟可测性

## 检查范围
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主库兼容层：`D:\AmikaNG`

本轮不得以无法访问主库 `D:\AmikaNG` 为阻塞原因；应优先取拆分仓状态。

## 探针与证据

### 岗位技能卡
已由任务资料提供的岗位技能卡确立本轮要求：

- 步骤：请求格式 → 检索 top-k → 重排 → 预算截断 → 缓存 → 返回引用
- 验收：返回结果带来源；超预算稳定截断不丢关键；P95 延迟可测
- 来源：`S21`、`S02`、`S22`

证据等级：A，来源为真实附件 `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`。

### git_dirty 探针执行尝试
本轮实际执行了技能卡与六个仓库状态探针，但本机执行接口返回权限拒绝。

技能卡命令：

```text
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest\team
python role_skills.py show changeng
