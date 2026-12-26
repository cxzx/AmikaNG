# 团队日志并发写坏行：诊断与原子写修复（T551）

> 面向：青龙研发组全体成员 / 后续接手日志与 trace 的同学
> 结论先行：多进程共用 `open(JOURNAL, "a")` 追加 JSONL，一旦单行长度超过一次 write 的原子边界，
> 就会出现半行碎片。修复方式不是"少写日志"，而是**一次系统调用写完整行 + 独占锁**。

## 1. 现象与取证

`team/logs/journal.jsonl` 实测 3,008,879 字节、12,094 行（CRLF 计数 12,095），逐行 `json.loads` 得：

| 指标 | 数值 |
| --- | --- |
| 可解析行 | 12,074 |
| 不可解析行 | 20 |

坏行形态（原文取样）都是被截断的 JSON 碎片，例如：

```
b'sts\\test_creative_intent_fingerprint.py"}'
b'"}'
b'\x80\x82"}'
```

特征组合：

1. **不是编码问题**——全文件没有 U+FFFD 替换符，说明不是把 GBK 当 UTF-8 读；
2. **不是磁盘写满**——同一文件前后行完好，只有零星断裂；
3. **断口落在行中间**——碎片以 `"}` 结尾，说明写入方原意是写一整行，但被别的写入方插入了一段字节。

## 2. 根因

`team/` 下 16 个模块各自实现了一份 `journal()`，体内都是同一写法：

```python
with JOURNAL.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"ts": now(), "event": event, **kw}, ensure_ascii=False) + "\n")
```

Python 的文本层 `write()` 不保证"一次调用 = 一次系统调用"。当行较长（team 事件常带 detail / 结果摘要，单行可达数 KB）时：

- 文本层会先填内部 buffer，再在 flush 时拆成多次 `write(2)`；
- 多个进程（orchestrator / member_duty / proactive / 定时脚本）同时对同一文件 `O_APPEND` 写，
  **内核只保证单个 `write(2)` 调用原子追加，不保证跨调用的行完整性**；
- 于是 A 进程的行被 B 进程的行插在中间，产生半行碎片。

这是典型的"看起来是文件坏了，实际是写入协议没定好"。

## 3. 修复

### 3.1 统一写入入口

新增 `team/journal_io.py`（参考实现同步在 `tools/journal_io.py`）作为 journal 的唯一安全入口：

- `append(path, event, **kw)`：
  1. `os.open(path, O_WRONLY | O_CREAT | O_APPEND | O_BINARY)`，二进制模式，避免文本层拆分；
  2. 独立锁文件 `<journal>.lock` 上**独占锁**（Windows `msvcrt.locking`，POSIX `fcntl.flock`），最多等 60s；
  3. 整行 `json.dumps(..., ensure_ascii=False) + "\n"` 编码成 bytes 后**单次 `os.write`**；
  4. 若返回长度小于实际长度（极端短写），循环补齐剩余字节；
  5. 释放锁、关闭 fd。
- `iter_events(path, on_bad=None)`：容错读取，坏行交给 `on_bad` 后跳过，不中断遍历；
- `stats(path)`：返回 `{good, bad, bad_samples}`，`bad_samples` 存字符串（不能存 bytes，否则 `json.dumps` 报 `TypeError`）；
- `repair(path)`：备份 → 逐行筛 → 原子 `os.replace` 替换，坏行原文另存 `<journal>.bad-<stamp>.log`。

### 3.2 各模块收敛

16 个模块的 `journal()` / `_journal()` 统一改为委托：

```python
def journal(event: str, **kw) -> None:
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass
```

覆盖：`orchestrator / autonomy / budget_review / channel_health / daily_lines / egress_guard /
hr / hr_duty / idea_engine / kaggle_daily / mcy_wallet / member_duty / paper_pipeline /
proactive / problem_meeting / study_engine`。

`orchestrator` 原先没有 `JOURNAL` 常量（只在调用点内联 `LOGS / "journal.jsonl"`），补了模块级常量，
否则新函数体会 `NameError` 并被 `except` 静默吞掉 —— 这类"修复完反而丢日志"的坑要在冒烟里抓。

### 3.3 存量数据清洗

```
python journal_io.py repair
{"kept": 12074, "dropped": 20, "stamp": "20261226-131950"}
```

复核 `stats` → `good=12074, bad=0`。备份 `journal.jsonl.bak-20261226-131950`，
坏行原文 `journal.jsonl.bad-20261226-131950.log`，两者都保留，不删证据。

## 4. 验证

`team/tests/test_journal_io.py`（`python team/tests/test_journal_io.py` 或 pytest）：

| 用例 | 断言 |
| --- | --- |
| 8 进程 × 120 行、每行约 2.4KB 并发写 | 总 960 行、`bad == 0`、每行可解析、8 个 worker 全覆盖 |
| 混入 2 行坏行的修复杂例 | `kept=2 / dropped=2`，`stats.bad=0`，坏行留档文件存在 |
| 含非 UTF-8 垃圾字节的遍历 | 好行照常产出，坏行回调收到行号 |

实机冒烟：`python -c "import orchestrator as o; o.journal('t551_smoke', ok=True)"`
→ journal 行数 12,074 → 12,075，`bad=0`。

## 5. 边界与后续

- **锁文件必须与日志同目录**：跨机器共享日志仍不安全（网络盘锁语义不保证），需要时改用"每进程一个日志文件 + 汇总读"。
- 锁竞争最坏等 60s，之后抛异常被 `except` 吞掉=丢一条日志。若将来要求"日志零丢失"，改成写本地队列文件 + 单写进程合并。
- `team/` 不在 AmikaNG 仓库内（`AmikaTest` 不是 git 仓库），所以本文只记录方法，**代码本体在 `AmikaTest\team\journal_io.py`**。
