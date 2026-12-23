# 开源模型部署与安装器 clean-room 学习登记（2026-12）

本文件登记本轮对主流开源本地模型项目「部署方式 / 安装器写法」的公开资料研读，以及 AmikaNG 的自研映射。
**只借鉴公开文档与 README 中的产品/工程思想，不复制、不翻译、不引入任何第三方源码或脚本片段。**

## 1. 公开资料与观察

| 项目 | 公开资料 | 观察到的做法（思想层） |
|------|----------|------------------------|
| Ollama | Quickstart <https://docs.ollama.com/quickstart>；安装方式综述 <https://www.aquanode.io/blog/what-is-ollama> | 一条命令安装（macOS/Linux `curl … \| sh`、Windows `irm … \| iex`）；本机守护进程 `ollama serve`；`/api/chat` 与 OpenAI 兼容 `/v1/chat/completions`；模型拉取 `pull` + 本地模型目录 |
| vLLM | 仓库 README <https://raw.githubusercontent.com/vllm-project/vllm/main/README.md> | 以 OpenAI 兼容服务为核心交付形态；安装与内核预下载分离；明确硬件/量化支持矩阵 |
| llama.cpp | 部署指南 <https://www.aquanode.io/blog/llama-cpp-guide>、<https://vucense.com/dev-corner/llama-cpp-tutorial-run-gguf-models-2026/> | 单一可执行服务 `llama-server`；显式端口/上下文/GPU 层数参数；本地 OpenAI 风格端点；按显存裁剪参数 |
| Jan | 公开评测与 README 摘要 <https://techloghub.com/open-source/jan-local-ai> | 桌面应用内置模型 Hub + 受监督推理工作进程；设置页一键开启本地 OpenAI 兼容 API（默认 127.0.0.1 端口） |
| Open WebUI | Quick Start <https://docs.openwebui.com/getting-started/quick-start/> | pip / 容器双安装路径；数据卷持久化；离线/内网环境变量；按 GPU/轻量拆分镜像标签 |

## 2. 提炼出的可复用工程原则

1. **一条命令可安装**：引导脚本负责环境检查、隔离安装、生成命令入口、安装后自检；失败信息给出下一步动作。
2. **清单驱动**：模型权重、运行时、硬件门槛与服务端点用一份带摘要（SHA-256）的清单描述，可校验、可迁移。
3. **硬件画像 → 部署计划**：先探测 CPU/RAM/磁盘/GPU，再决定档位、设备与上下文，未满足条件时明确报错而不是运行中崩溃。
4. **服务契约固定**：统一暴露 OpenAI 兼容 `/v1/models` 与 `/v1/chat/completions`，健康检查独立路径。
5. **启动方式多形态**：同一份计划可生成 Windows `.cmd`、Linux systemd 单元、docker-compose 模板与 shell 启动器。
6. **安装器可逆**：提供 `--dry-run` 预览与 `--uninstall` 清理启动器/快捷方式/自启动，保留用户数据。
7. **产物校验**：下载模型/运行时流式落盘到临时文件，SHA-256 校验通过后原子替换。

## 3. AmikaNG 自研落地

| 原则 | 自研实现 |
|------|----------|
| 清单驱动 | `amika_ng/deploy.py`：`amika-deploy/v1` 清单，`build_manifest` / `validate_manifest` / `manifest_digest` |
| 硬件画像 → 计划 | `probe_host` + `choose_tier` + `plan_deployment`（六档 lite→ultra，自动选 `cuda`/`cpu`） |
| 服务契约 | `plan["service"]` 固定 `base_url` / `/v1/models` / `/v1/chat/completions`，对接既有 `amika_ng serve` 网关 |
| 启动器多形态 | `write_deployment` 生成 `amika-serve.cmd`、`amika-serve.sh`、`amika-ng.service`、`docker-compose.yml` |
| 自检与校验 | `doctor_deployment` / `verify_deployment`，覆盖 Python、NumPy、网关、端口、清单摘要、权重 SHA-256、RAM/磁盘 |
| 产物拉取 | `pull_artifact`：流式下载 + 临时文件 + SHA-256 校验 + 原子替换 |
| 卸载 | `uninstall_deployment`（默认删生成物，`--purge` 才删权重） |
| 安装器现代化 | `installer/install.ps1`、`installer/install.sh`（venv + `amika-ng` shim + `deploy doctor`）、`installer/AmikaNG.Setup.iss`（Inno Setup，简中/英/俄）、`amika_installer.py` 新增 `--dry-run` / `--uninstall` |

## 4. 边界与合规

- 上述外部项目的名称仅用于资料溯源；AmikaNG 代码中不包含它们的源码、脚本或资源。
- 自研超模主核仍为纯 NumPy/ndarray 路线；外部 OpenAI/Ollama/llama.cpp/vLLM 仅作为可选兼容后端，不改变默认主核。
- 部署引擎不依赖任何第三方包（标准库），遵循 `docs/architecture_review_2026-12.md` 的架构边界与 `scripts/audit_architecture.py` 审计。