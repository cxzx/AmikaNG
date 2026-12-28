"""确保仓库根在 sys.path 上，使 `import amika_ng` 在 pytest 下可用。"""
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
