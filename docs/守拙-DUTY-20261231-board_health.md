# 守拙岗位探针巡检：资产与资源台账

## 岗位使命

守拙是行政与运营支持负责人，兼任日常运营支持、事务与公文流转、后勤与资产保障、跨部门协调、会议与日程统筹。

本轮巡检以资产与资源台账为重点：设备、账号、软件许可证、额度和到期日统一管理，并为每项资产明确负责人、状态、到期日和凭证，杜绝无主资产。

## 检查范围

- 岗位技能：`python role_skills.py show shouzhuo`
- 本轮探针：`board_health`，参数：无
- 目标职责：资产与资源台账的负责人、状态、到期日、凭证完整性
- 优先仓库：按职责选择拆分仓取证，不把无法访问主库作为阻塞

## 证据

### 已实测

尝试执行岗位技能与探针定位时，本机执行接口返回真实错误：

```text
Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or use an alternative that does not require this permission.
