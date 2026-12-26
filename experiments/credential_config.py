# -*- coding: utf-8 -*-
"""本地实验凭据配置检查。

安全约束：
1. 不硬编码真实凭据。
2. 通过环境变量读取配置。
3. 不打印凭据明文。
4. 缺少配置时明确报错。
"""

from __future__ import annotations

import os


def get_credential(name: str) -> str:
  """读取指定环境变量中的凭据。"""
  if not name or not name.strip():
    raise ValueError("凭据环境变量名称不能为空")

  value = os.environ.get(name, "").strip()

  if not value:
    raise RuntimeError(
      f"缺少环境变量：{name}。"
      "请在本地配置，不要将凭据提交到代码仓库。"
    )

  return value


def credential_available(name: str) -> bool:
  """检查凭据是否存在，不输出敏感内容。"""
  return bool(os.environ.get(name, "").strip())
