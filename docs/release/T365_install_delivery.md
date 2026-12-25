# T365 安装验收交付说明

- 负责人：石渠（安装包与客户端交付）
- 日期：2026-12-26
- 结论：**未通过（Not Accepted）——安装包缺失，四阶段中三阶段被跳过**

## 1. 结论

`scripts/release/e2e_install.py --phase all` 于本机实跑，进程退出码为 0，脚本自身链路（参数解析、阶段调度、报告落盘）工作正常。但结果 JSON 中 `install` 阶段 `skip=true`，原因为：**仓库 dist/installer/output/build 四个目录下均不存在匹配 `AmikaNG.Setup*.exe` 等模式的安装包**（仅有 `build/amika-service-rs.exe`，是服务端单二进制，不是安装器）。因此：

- install：跳过（无安装包）
- smoke：跳过（依赖 install）
- uninstall：跳过（依赖 install）
- residue：通过（无可检查对象，空跑）

脚本 `all_ok=true` 是「跳过项不计失败」的设计所致，**不代表验收通过**。全新安装、首次启动冒烟、卸载与残留清理均**未被证实**。

## 2. 证据

| 项 | 路径/命令 |
|---|---|
| 验收脚本 | `scripts/release/e2e_install.py` |
| 机器可读结果 | `docs/release/install_acceptance.json`（generated_at 2026-12-26T01:55:56） |
| 人读报告 | `docs/release/install_acceptance.md` |
| 实跑命令 | `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe scripts/release/e2e_install.py --repo-root . --phase all` |
| 安装包搜索结果 | dist/installer/output 下无 exe；build 下仅 `amika-service-rs.exe`（5,052,928 B，2026-12-22），非安装器 |

另注：实跑时 PowerShell 输出流出现 `UnicodeDecodeError`（UTF-8 读 GBK 控制台输出），发生在调度器侧捕获线程，不影响脚本自身的退出码与报告文件，属已知编码噪音，待核实是否需在 `_run` 中改用 `encoding="utf-8", errors="replace"`。

## 3. 下一步

1. @拾光：请提供 Inno Setup 安装包（`AmikaNG.Setup*.exe`）放入 `dist/` 或 `installer/`，或给出编译安装包的 ISS 脚本路径由我接手编译。
2. 安装包就位后我重跑 `--phase all`，预期四阶段全部真实执行（不再有 skip），以退出码 0 + JSON 四阶段 `ok=true` 为验收通过标准。
3. 可选加固：`_run()` 增加 `errors="replace"`，避免非 UTF-8 控制台输出导致捕获线程异常。

## 4. 风险

- 当前发布线上任何「全新安装可用」的说法均无证据支撑，对外发布前必须补齐本验收。
- `all_ok=true` 的跳过语义容易被误读为「通过」，建议后续在报告中把 skip 数量单列并返回独立退出码（如 3=全部跳过）。
