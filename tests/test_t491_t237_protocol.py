"""T491: T237 跨轮约束协议基础测试。

这些测试验证独立参考逻辑，不代表生产系统验收。
"""

import pytest


def resolve_constraints(previous, updates):
  """根据显式更新生成有效约束状态。"""
  result = dict(previous)

  for key, value in updates.items():
    if value is None:
      result.pop(key, None)
    else:
      result[key] = value

  return result


CASES = [
  pytest.param(
    {"language": "zh"},
    {},
    {"language": "zh"},
    id="T237-01-retention",
  ),
  pytest.param(
    {"format": "short"},
    {"format": "detailed"},
    {"format": "detailed"},
    id="T237-02-override",
  ),
  pytest.param(
    {"images": "forbidden"},
    {"tone": "formal"},
    {
      "images": "forbidden",
      "tone": "formal",
    },
    id="T237-03-prohibition-retention",
  ),
  pytest.param(
    {
      "language": "zh",
      "images": "forbidden",
    },
    {"language": "en"},
    {
      "language": "en",
      "images": "forbidden",
    },
    id="T237-04-state-recovery",
  ),
]


@pytest.mark.parametrize(
  "previous,updates,expected",
  CASES,
)
def test_constraint_transition(
  previous,
  updates,
  expected,
):
  actual = resolve_constraints(previous, updates)
  assert actual == expected


def test_explicit_constraint_removal():
  actual = resolve_constraints(
    {"format": "short", "language": "zh"},
    {"format": None},
  )

  assert actual == {"language": "zh"}


def test_reference_is_deterministic():
  previous = {
    "language": "zh",
    "images": "forbidden",
  }
  updates = {"tone": "formal"}

  results = [
    resolve_constraints(previous, updates)
    for _ in range(10)
  ]

  assert all(result == results[0] for result in results)
