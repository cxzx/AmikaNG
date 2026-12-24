# 团队外部平台权限下放（GitHub / Kaggle）

- 时间：2026-12-24 19:3x（Europe/Moscow）
- 老板指令原话：「Kaggle 和 github 权限下放到职能相关员工」
- 落地位置（本机工作区，非本仓库）：`C:\Users\Terry\DoubaoWork\AmikaTest\team\`
  - `roster.json` — 12 人 perms（本轮给 6 人各追加 github / kaggle）
  - `autonomy.py` — `DEFAULT_PERMS` 新增 `github`、`kaggle` 两个 key
  - `orchestrator.py` — `perm` 表格扩到 12 列；新增 `ext_perm_line()`，只给有权限的人在身份卡注入用法说明
  - `AUTONOMY.md` — 新增「外部平台权限」一节
  - `vault/github.txt`、`vault/kaggle.txt` — 凭据（不入 git、不进日志、不进对话）

## 权限矩阵（新增两列）

| 成员 | 岗位 | github | kaggle |
|---|---|---|---|
| 墨岩 moyan | CTO | ✔ | ✔ |
| 砚舟 yanzhou | 数据与训练管线 | ✔ | ✔ |
| 长庚 changeng | 后端/运维 | ✔ | ✔ |
| 玄圃 xuanpu | 算法研究 | ✔ | ✔ |
| 白露 bailu | 测试与质量 | ✔ | ✔ |
| 停云 tingyun | 前端工程 | ✔ | – |
| 青岚/松间/云迟/知微/守拙/执衡 | 视觉/文档/PMO/HR/行政/法务 | – | – |

## 验证证据

- `python orchestrator.py perm`：12 列全表，github / kaggle 两列逐行 ✔/·
- `autonomy.can("moyan","github") == True`；`autonomy.can("qinglan","github") == False`
- Kaggle：`python -m kaggle --version` → `Kaggle CLI 2.2.6`；`KaggleApi().authenticate()` → `kaggle auth OK, user= terryzhangku`
- GitHub：`GET https://api.github.com/repos/cxzx/AmikaNG` 带 token 返回仓库 JSON；`git ls-remote` → `cd03e962… refs/heads/main`（与本地 main 一致）
- 身份卡注入：`ext_perm_line(墨岩)` 有内容、`ext_perm_line(青岚)` 为空；token 值不写进 prompt

## 边界

- 公开仓库/公网发布仍属红线②，先过墨岩（技术）+ 执衡（法务）
- Kaggle 不刷榜、不搬运他人私有数据集
- token/key 只在 `team/vault/` 与运行时环境使用；泄露即视为事故，由墨岩立即更换
