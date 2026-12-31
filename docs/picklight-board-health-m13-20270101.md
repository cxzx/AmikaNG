# 拾光岗位巡检：board_health（DUTY-20270101-m13-r2）

## 岗位使命
负责桌面客户端与打包工程、端侧资源、打包签名、自动更新和安装升级回归，确保构建产物可复现、依赖可锁定、签名与哈希可核验、更新失败可回退旧版。

## 检查范围
- 岗位：拾光（客户端与打包工程负责人）
- 岗位卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能：打包签名与自动更新
- 本轮探针：`board_health`
- 探针参数：无
- 优先目标仓：
  - `D:\AmikaRepos\AmikaCore`
  - `D:\AmikaRepos\AmikaQinglong`
  - `D:\AmikaRepos\AmikaTeam`
  - `D:\AmikaRepos\AmikaAssistant`
  - `D:\AmikaRepos\AmikaDSH`
  - `D:\AmikaNG`（兼容层、运行数据和文档入口）

## 检查标准
- 冻结依赖后，同源码构建产物可复现。
- 安装包签名或哈希可独立核验。
- 版本号与更新清单一致。
- 更新失败时能回退旧版。
- 本轮探针必须有真实执行输出，不引用历史 DUTY 报告。

## 证据
### 岗位技能证据
来源：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 的只读快照。

岗位技能卡明确要求：
- 冻结依赖。
- 构建。
- 校验哈希或签名。
- 生成更新清名单。
- 灰度。
- 失败回滚。
- 验收同源码产物可复现、更新失败可回退、签名及哈希可核。

证据等级：B；这是岗位口径，但不是本轮实时仓库探针证据。

### 本轮探针执行证据
```text
探针：board_health
参数：无
状态：未验证，待执行
真实输出：未取得
原因：本轮执行通道未返回探针进程输出
