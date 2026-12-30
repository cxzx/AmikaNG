# 拾光岗位巡检：board_health（DUTY-20261231-m13-r2）

## 岗位使命
负责桌面客户端集成、端侧资源、打包签名、自动更新和安装升级回归，确保低配机可启动，并在内存、显存或磁盘不足时自动降档而不是启动 OOM。

## 检查范围
- 岗位：拾光（客户端与打包工程负责人）
- 岗位卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，成员 `m13`
- 岗位卡本轮验收口径：端侧内存、显存、磁盘有预算；量化与 CPU 回退可切换；低配机可启动；记录峰值与降档条件
- 本轮探针：`board_health`
- 参数：无
- 优先取证仓：
  - `D:\AmikaRepos\AmikaCore`
  - `D:\AmikaRepos\AmikaQinglong`
  - `D:\AmikaRepos\AmikaTeam`
  - `D:\AmikaRepos\AmikaAssistant`
  - `D:\AmikaRepos\AmikaDSH`
  - `D:\AmikaNG`（兼容层及运行数据，不作为唯一源码仓）

## 证据

### 岗位技能证据
- `prompt-22632-1798672808236.txt:862`：岗位使命为桌面客户端、端侧资源、打包签名与升级回归。
- `prompt-22632-1798672808236.txt:863`：本轮第一优先技能为端侧推理资源管理。
- `prompt-22632-1798672808236.txt:864`：验收要求为低配机可启动，以及具有峰值数字和降档条件。

### board_health 探针证据
本轮探针原命令：

```powershell
python team\board_probe.py board_health
