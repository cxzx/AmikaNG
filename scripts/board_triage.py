  if not isinstance(tasks, list):
    raise SystemExit("board 的 tasks 必须是列表")

  scoped = {}
  for task in tasks:
    if not isinstance(task, dict):
      raise SystemExit("board 包含非对象任务记录")
    if str(task.get("status", "")).lower() not in {"pending", "blocked"}:
      continue
    tid = task.get("id")
    if not isinstance(tid, str) or not tid.strip() or tid in scoped:
      raise SystemExit(f"目标任务 ID 缺失、无效或重复: {tid!r}")
    scoped[tid] = task
  return scoped
