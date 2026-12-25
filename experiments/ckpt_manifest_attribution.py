digest = hashlib.sha256()
for block in iter(lambda: stream.read(1024 * 1024), b""):
  digest.update(block)
  size += len(block)
  if count_lines:
    lines += block.count(b"\n")
    last = block[-1:]
