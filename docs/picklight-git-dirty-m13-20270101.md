# 拾光岗位巡检：git_dirty（DUTY-20270101-m13）

## 岗位使命
负责客户端与打包工程、端侧性能及端侧推理资源管理；确认低配机可启动、内存/显存/磁盘预算有数据支撑，并能在量化、CPU 回退等降档条件下切换。

## 检查范围
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，成员 `m13`
- 本轮探针：`git_dirty`，参数：无
- 优先仓库：`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`
- 兼容层及运行入口：`D:\AmikaNG`
- 当前工作目录：`C:\Users\Terry\DoubaoWork\AmikaTest`

## 结论
本轮未取得真实 `git_dirty` 输出。技能卡命令、仓库状态命令及落盘写入均因交互授权缺失被拒绝执行，因此不能确认仓库是否 dirty，也不能提供本轮真实文件差异、行号或资源峰值。

## 证据

尝试执行：

```text
python C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show m13
