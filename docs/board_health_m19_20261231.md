# 听澜岗位巡检｜board_health｜2026-12-31

## 岗位使命
负责本地长期记忆检索、向量/关键词混合检索、上下文压缩，并按语义分块、关键词+向量混合、查询改写、重排及 Graph RAG 方法检查检索结果的相关性与来源。

## 检查范围
- 岗位技能入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能卡：`m19`
- 本轮探针：`board_health`
- 优先职责仓：公共核心、青龙模型、团队模型、龙女助手及 DSH 仓
- D:\AmikaNG 仅作为主库、兼容层、运行数据与文档入口，不作为唯一源码依据。

## 结论
本轮未得到可验收的 `board_health` 真实召回结果。执行只读与命令取证时，运行环境返回交互授权拒绝，因此不能把任何推测表述成真实巡检结论。

不影响结论的事实：
- 岗位技能入口明确提供 `python role_skills.py show <id>` 用于读取个人完整技能卡；见 `team/role_skills.py` 顶部命令说明。
- 检索角色的技能方法应包含语义分块、关键词+向量混合、图谱关系补全、来源回溯及无相关结果不硬塞。
- 引用完整性相关入口在只读快照中明确定位到：
  - `amika_ng/academic.py` 第 159 行：`def audit(text: str) -> list[str]`
  - `amika_ng/academic.py` 第 187 行：`print(citations(arg))`
  - `amika_ng/academic.py` 第 187 行：执行引用审计输出
  - `amika_ng/chat_hub.py` 第 181 行：读取成员 prompt
  - `amika_ng/chat_hub.py` 第 185 行：读取成员记忆 prompt

## 探针证据

### 已实测
执行：

```text
Set-Location 'C:\Users\Terry\DoubaoWork\AmikaTest\team'
python role_skills.py show m19
