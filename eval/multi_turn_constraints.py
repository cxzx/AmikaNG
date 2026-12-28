class ConstraintTracker:
  def __init__(self):
    self.active = {}
    self.expired = {}

  def apply(self, changes):
    for change in changes:
      key = change["constraint_id"]
      action = change["action"]

      if action == "add":
        self.active[key] = change["value"]
        self.expired.pop(key, None)

      elif action == "update":
        if key not in self.active:
          raise ValueError(
            f"Cannot update inactive constraint: {key}"
          )

        self.expired[key] = self.active[key]
        self.active[key] = change["value"]

      elif action == "remove":
        if key not in self.active:
          raise ValueError(
            f"Cannot remove inactive constraint: {key}"
          )

        self.expired[key] = self.active.pop(key)

      else:
        raise ValueError(
          f"Unknown action: {action}"
        )
