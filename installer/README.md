# AmikaNG 安装与部署入口

四种方式，按场景选择：

| 场景 | 命令 | 说明 |
|------|------|------|
| Windows 一键安装（推荐） | `powershell -c "irm https://raw.githubusercontent.com/cxzx/AmikaNG/main/installer/install.ps1 \| iex"` | 自动建独立 venv、生成 `amika-ng` 命令、跑 `deploy doctor` |
| Linux / macOS 一键安装 | `curl -fsSL https://raw.githubusercontent.com/cxzx/AmikaNG/main/installer/install.sh \| sh` | 安装到 `~/.local/share/amika-ng`，命令软链到 `~/.local/bin/amika-ng` |
| Windows 图形安装器（Inno Setup） | `powershell -ExecutionPolicy Bypass -File installer\build_inno.ps1` | 产出 `dist\AmikaNG-Setup-0.41.15.exe`，支持简中/英/俄、自启、卸载 |
| 便携 EXE / 离线包 | `powershell -ExecutionPolicy Bypass -File installer\build_installer.ps1` | 原 PyInstaller onefile 自举安装器（内嵌源码/runtime/Python） |

## 安装器脚本参数

`install.ps1` / `install.sh` 支持：

- `--prefix DIR`：安装根目录（默认用户级目录，无需管理员）
- `--version main|vX.Y.Z`：从 GitHub 下载指定分支/标签
- `--from-dir DIR`：从本地源码目录安装（离线开发）
- `--wheel FILE`：从 `.whl` 安装
- `--dry-run`：只显示计划，不改系统
- `--uninstall`：移除启动器、快捷方式与自启动
- `--no-venv` / `--with-deps`：复用系统 Python / 同时安装可选依赖

`amika_installer.py`（PyInstaller 图形/静默安装器）新增：

- `--dry-run`：只打印安装计划与步骤
- `--uninstall`：移除启动器、快捷方式、HKCU 自启动项（保留安装目录与用户数据）

## 部署引擎

安装完成后用自研部署引擎管理超模权重与服务：

```bash
amika-ng deploy manifest --model-dir ./models/p1 --json
amika-ng deploy plan --model-dir ./models/p1
amika-ng deploy apply --model-dir ./models/p1 --out .amika-deploy
amika-ng deploy doctor .amika-deploy
amika-ng deploy serve .amika-deploy --dry-run
```

部署清单格式（`amika-deploy/v1`）、硬件档位和自检项见 `docs/deploy_guide.md`。