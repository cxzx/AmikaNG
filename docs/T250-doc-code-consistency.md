# T250｜文档与代码一致性巡检报告

## 1. 结论

本轮对调度器实际提供的只读证据完成了代码—文档事实核对，范围为主库根目录的 `AmikaNG-Service.py` 与 `amika_ng/academic_portal.py`。

- **已核实一致**：服务入口脚本的路径、配置默认值与启动方式见第 2 节；`academic_portal.py` 模块说明中的实例化方式、`search` 调用参数及主要命令行开关与其模块自述一致，但命令行解析实现未进入快照，**不能据此认定已实现**，见第 3 节。
- **本轮未直接修改 `README.md`、ADR 或接口文档**：这些文件的原文未进入本轮只读快照，缺少可复核的原文和行号，直接整文件改写会造成新的文档损坏。未验证项不得写成“已实跑一致”。
- **证据边界**：本报告依据 L2 只读代码快照；本轮未执行 README 命令、未启动 Windows 服务、未调用第三方学术门户。快照重复列出的 `AmikaNG-Service.py` 不能计为多个文件。

## 2. 已核实：服务入口

### 2.1 文件与符号证据

证据来源：L2 快照 `D:\AmikaNG\AmikaNG-Service.py` 首部全文。

| 检查项 | 代码事实 | 判定 |
|---|---|---|
| 入口文件 | `AmikaNG-Service.py` 位于主库根目录 | 已核实存在（快照提供） |
| 工作目录 | `ROOT = Path(__file__).resolve().parent`，随后 `os.chdir(str(ROOT))` | 已核实 |
| 导入路径 | 当 `str(ROOT)` 不在 `sys.path` 时插入到首位 | 已核实 |
| 默认配置 | `os.environ.setdefault("AMIKA_NG_CONFIG", str(ROOT / "config.json"))` | 已核实；仅当环境变量尚未设置时生效 |
| 启动函数 | `from amika_ng.service import run_service` | 导入目标为 `amika_ng.service.run_service` |
| 直接执行行为 | `if __name__ == "__main__": run_service()` | 已核实 |
| `amika_ng/service.py` 是否提供 `run_service` | 快照未提供该文件 | 待核实，不能宣称启动链已验证 |

`backups/team-c-20261227/outbox/T636_3/AmikaNG-Service.py` 是备份/历史快照，不应作为现行入口文档的权威源；现行权威源是根目录 `AmikaNG-Service.py`。

### 2.2 与入口代码一致的复现命令（本轮未执行）

以下命令仅用于复核导入与静态配置逻辑，**不会启动常驻服务**。在 PowerShell 中、以 `D:\AmikaNG` 为工作目录执行：

```powershell
$root = Resolve-Path .
Test-Path -LiteralPath "$root\AmikaNG-Service.py"
Test-Path -LiteralPath "$root\config.json"
Test-Path -LiteralPath "$root\amika_ng\service.py"
Select-String -Path "$root\AmikaNG-Service.py" -Pattern 'AMIKA_NG_CONFIG|amika_ng.service|run_service'
