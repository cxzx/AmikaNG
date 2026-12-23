# AmikaNG 自研超模部署指南（amika-deploy/v1）

`amika_ng/deploy.py` 是 AmikaNG 的超模部署引擎：把「模型权重 + 运行时 + 硬件画像 + 服务端点」收敛为一份可校验、可迁移、可自检的部署清单与计划。纯标准库实现，零强制依赖。

## 1. 部署清单

```bash
amika-ng deploy manifest --model-dir ./models/p1 --json > manifest.json
```

清单核心字段：

| 字段 | 说明 |
|------|------|
| `schema` | 固定 `amika-deploy/v1` |
| `engine` | `selfmodel`（自研 NumPy 主核） |
| `model` | 主权重文件（`name/format/bytes/sha256`） |
| `files` | 全部模型文件与 SHA-256 列表 |
| `hardware` | `min_ram_mb / recommended_ram_mb / min_disk_mb / min_vram_mb` |
| `service` | 监听地址、端口、OpenAI 兼容端点与健康检查路径 |
| `meta` | `arch / quant / tokenizer` |
| `digest` | 清单核心字段 SHA-256 指纹，改动任一字段即失效 |

## 2. 生成部署计划

```bash
amika-ng deploy plan --model-dir ./models/p1
```

- 自动探测 CPU / 内存 / 磁盘 / NVIDIA GPU / Python / NumPy；
- 按硬件选择六档 `lite / nano / micro / standard / pro / ultra`（也可 `--tier` 指定）；
- 输出资源检查项、警告、设备选择（`cuda` / `cpu`）与启动命令；
- 未就绪时返回码 3，便于 CI 拦截。

## 3. 落盘部署

```bash
amika-ng deploy apply --model-dir ./models/p1 --out .amika-deploy
```

生成：

- `deployment.json` —— 计划 + 清单快照
- `manifest.json` —— 独立清单
- `amika-serve.cmd` / `amika-serve.sh` —— 跨平台启动器
- `amika-ng.service` —— Linux systemd 用户单元模板
- `docker-compose.yml` —— 容器部署模板（含健康检查）

## 4. 自检与启动

```bash
amika-ng deploy doctor .amika-deploy
amika-ng deploy serve .amika-deploy --dry-run
amika-ng deploy serve .amika-deploy
amika-ng deploy verify .amika-deploy
amika-ng deploy status .amika-deploy
amika-ng deploy uninstall .amika-deploy [--purge]
```

服务走既有网关，提供 OpenAI 兼容接口：

- `GET /v1/models`
- `POST /v1/chat/completions`

## 5. 远端拉取产物

```bash
amika-ng deploy pull ./models/p1/model.npz --url https://... --sha256 <hex>
```

流式写入临时文件，校验 SHA-256 通过后原子替换目标文件；校验失败自动清理，不留半成品。

## 6. 设计边界

- 部署层只做清单、计划、校验、启动与卸载，不复制任何第三方推理引擎代码；
- 外部推理兼容（Ollama / llama.cpp / vLLM / OpenAI）仍通过既有 OpenAI 兼容配置接入，不改变主核自研路线；
- 更多思想来源与对照见 `docs/cleanroom_deployment_learning_2026.md`。