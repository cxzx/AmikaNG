# T299 签名安装包与发版清单诊断方案

## 结论

本轮按裁决只交诊断方案，不修改业务源码、模型权重、第三方依赖或构建逻辑。

真实编译、签名、SHA256归档和发版清单尚未形成闭环。资料快照中的脚本、清单和报告只能作为阻塞证据，不代表成功执行。

根因有三项：

1. 脚本缺少可核验的真实编译入口、证书指纹和版本号。
2. 验收要求产物写入 `D:\AmikaNG\release\artifacts`，但任务允许修改的目标路径未明确授权该目录。
3. 验收要求 `release_manifest.json`，资料快照实际只有旧结构的 `manifest.json`，清单文件口径冲突。

## 证据

| 编号 | 结论 | 原始证据 | 等级 |
|---|---|---|---|
| E1 | 本轮只能交诊断方案，不改源码 | 本任务“自动裁决·降级为诊断方案” | 已实测/资料快照 |
| E2 | 修改范围只限脚本、清单和报告 | 任务目标路径：`D:\AmikaNG\tools\release\`、`D:\AmikaNG\release\manifest.json`、`D:\AmikaNG\release\reports\` | 已实测/资料快照 |
| E3 | 清单处于阻塞状态 | `D:\AmikaNG\release\manifest.json` 中 `status=blocked`、`exit_code=2`、`signature_status=not_executed`、`verified=false` | 已实测/资料快照 |
| E4 | 前置条件失败退出码为2 | 脚本快照定义参数或前置条件失败为退出码2 | 已实测/资料快照 |
| E5 | 唯一允许产物目录与任务白名单冲突 | 脚本快照将 `$AllowedOutput` 设为 `D:\AmikaNG\release\artifacts`；该目录不在目标修改范围的明确列举中 | 已实测/资料快照 |
| E6 | 上轮真实环境检查被交互授权拒绝 | 原文：`Permission denied because no interactive user response was available` | 已实测/资料快照 |
| E7 | 清单文件名冲突 | 验收要求 `release_manifest.json`；资料快照提供的是 `manifest.json` | 已实测/资料快照 |
| E8 | 未取得真实编译、签名和哈希证据 | 清单中文件名、版本、SHA256、编译时间、产物路径均为 `null`；附件未展开真实日志 | 待核实 |

## 根因

脚本在编译前检查编译命令、证书指纹、版本号和输出目录。资料快照中缺少：

- 实际工程入口和编译命令；
- 实际证书指纹或证书可用性；
- 最终产物文件名；
- 真实SHA256；
- 签名核验状态；
- 编译日志；
- 签名日志；
- 提交或版本来源；
- `manifest.json` 与 `release_manifest.json` 的兼容口径。

这些缺失不是缺少脚本即可解决的：在产物目录未获授权、证书未核验或清单口径未统一时，继续尝试编译只会重复退出码2或产生不可核验状态。

## 最小修复方案

1. 确认拆分仓与唯一构建入口：
   - `D:\AmikaRepos\AmikaCore`
   - `D:\AmikaRepos\AmikaQinglong`
   - `D:\AmikaRepos\AmikaTeam`
   - `D:\AmikaRepos\AmikaAssistant`
   - `D:\AmikaRepos\AmikaDSH`
2. 明确真实工程入口、版本来源、构建配置和目标产物格式。
3. 明确清单兼容口径。保留现有 `manifest.json`；若验收要求 `release_manifest.json`，脚本应将规范化的同一份记录同时写入兼容副本，不得生成互相矛盾的数据。
4. 明确授权 `D:\AmikaNG\release\artifacts`。未授权时脚本仍应退出码2并保留清晰错误，不允许绕过路径检查。
5. 编译成功后先核验产物存在，再计算SHA256。
6. 签名成功后核验 `Authenticode` 签名状态；签名失败不得写成成功。
7. 只在产物、SHA256和签名核验完成后落盘清单和报告。

建议保留以下退出码：

```powershell
$ExitParameterOrPrerequisite = 2
$ExitBuildFailed = 3
$ExitArtifactOrHashFailed = 4
$ExitSigningFailed = 5
$ExitManifestOrReportFailed = 6
