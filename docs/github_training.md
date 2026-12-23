# 从 GitHub 调取仓库并训练 P1（东方青龙 / 龙女）

> 目标：给 AmikaNG 增加一条可复现的「GitHub 仓库 → 自研语料 → P1 训练」流水线；只使用明确许可的开源内容，保留来源与许可证账本。

## 新增模块与命令

- `amika_ng/selfmodel/github_corpus.py`（主核，纯标准库）
  - `parse_repo_ref`：支持 `owner/repo`、`https://github.com/owner/repo`、`/tree/<branch>`。
  - `fetch_repo_archive`：优先 GitHub API（支持 `GITHUB_TOKEN`/`GH_TOKEN`）；匿名 API 限流或失败时回退 `codeload` 直链 + `git ls-remote` 解析 HEAD。
  - `extract_archive`：安全解包 tar，拒绝路径穿越和链接条目，剥离归档顶层目录。
  - `detect_license` / `license_allowed`：识别 MIT/Apache-2.0/BSD/ISC/MPL/Unlicense/CC0 等宽松许可证；GPL/AGPL 等 copyleft 与未知许可证默认拒绝，需显式放行。
  - `collect_repo_files`：只收集文本/代码扩展名，跳过二进制、占位小文件、超大文件和疑似密钥文件。
  - `build_pairs` / `build_github_corpus`：把 Markdown 章节、Python 函数块及其他代码块转成自监督 prompt-response 对，写出 `github_train.jsonl`、`github_val.jsonl`、`github_mixed.jsonl`、`github_provenance.json`。
- `tools/p1/github_train.py`：一条命令串联 下载 → 许可证检查 → 语料构建 → 可选训练；训练调用 `tools/p1/train.py`，支持 `--replay` 通用回放、`--config` 配置、`--resume` 续训。
- `tools/p1/train.py` 修复：编码样本时为 `<s>`/`</s>` 预留 2 个 token 位，避免长样本超过 `max_seq` 导致位置编码越界。

## 使用示例

```powershell
$repo='C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG'
$py='C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe'
$env:PYTHONPATH="$repo;C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps;$repo\tests;$repo\tools\p1"

# 1) 只拉取并构建语料（MIT 宽松许可证仓库）
& $py tools\p1\github_train.py --repo karpathy/micrograd `
  --work-dir C:\Users\Terry\DoubaoWork\kaggle_publish\github_pipeline_test\micrograd `
  --replay "$repo\tools\p1\seed_corpus.jsonl" --max-pairs 300

# 2) 拉取并训练（冒烟配置）
& $py tools\p1\github_train.py --repo karpathy/micrograd `
  --work-dir C:\Users\Terry\DoubaoWork\kaggle_publish\github_pipeline_test\micrograd `
  --replay "$repo\tools\p1\seed_corpus.jsonl" --max-pairs 300 `
  --train --config C:\path\to\tiny.json --steps 300 --batch 8 --lr 1e-3 --device cpu
```

私有仓库：提前设置环境变量 `$env:GITHUB_TOKEN='...'`，不要在命令行或日志中传递 token；`github_provenance.json` 不记录任何 token。

## 本机实测（2026-12-23）

- 拉取 `karpathy/micrograd`（匿名 API 403 限流 → 自动回退 codeload 成功，许可证 `MIT`）。
- 生成语料：5 个文件、14 对 GitHub 自监督样本；混入 `tools/p1/seed_corpus.jsonl` 571 条通用回放后 `647+` 条训练样本（`github_repeat=2` 时 `mixed_train=597`）。
- 冒烟训练：512-768 词表微型配置 20 步成功，`ckpt/tokenizer.json`、`last.pt`、`best.pt` 产出正常；证明 GitHub 拉取、语料、训练链路可运行。

## 边界与安全

- 默认只接收宽松许可证仓库；GPL/AGPL/未知许可证必须显式 `--allow-copyleft` / `--allow-unknown-license`，由调用方自行确认授权。
- 自动过滤疑似密钥与二进制文件；但无法替代人工来源合规审查。
- GitHub 匿名 API 可能限流；回退 `codeload` 只支持公开仓库，私有仓库需配置 token。
- 这是「自监督语料训练链路」，不代表模型已具备代码理解或真实仓库开发能力；训练结果需通过独立评测验证。