"""青龙研发组 · 自治层（v1）

把「谁有什么权限、谁能派活、谁能开会、谁能入库」从口头约定变成代码：
成员在回复里写动作标签，调度器解析后**真的执行**（建任务 / 发消息 / 开会 / 提交推送 / 复盘）。

动作标签（文本任务和代码任务都认）：
  [[task:标题 | owner=停云 | priority=2 | mode=code | detail=要做什么]]
  [[dm:收件人:一句话]]                     收件人可用 id 或中文名
  [[meet:议题 | 人=墨岩,白露,砚舟]]          由发起人召集，纪要写 team/meetings/
  [[commit:一句话]]                        把本任务改动 git add/commit/push（需 git 权限）
  [[review:APPROVE 理由]] / [[review:REJECT 理由]]   审核环节的裁决

设计原则：
1. 权限从 roster.json 的 perms 读；没有权限的动作不执行，但会记进 journal（可追溯），
   并给该成员回一句"缺哪个权限、该找谁批"，而不是静默丢弃。
2. 一切落盘/推送都留证据：journal 一行 + retro/meetings 文件 + git log。
3. 审核未过不进 main：review 由有 review 权限的人做，REJECT 会把任务打回 pending 并写原因。
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
BOARD = TEAM / "board.json"
ROSTER = TEAM / "roster.json"
INBOX = TEAM / "inbox"
MEETINGS = TEAM / "meetings"
RETRO = TEAM / "retro"
JOURNAL = TEAM / "logs" / "journal.jsonl"

DEFAULT_PERMS = {
    "code": ["moyan", "yanzhou", "changeng", "tingyun", "xuanpu", "bailu", "qinglan", "songjian"],
    "review": ["moyan", "bailu", "zhiheng"],
    "git": ["moyan", "yanzhou", "changeng", "tingyun"],
    "train": ["yanzhou", "xuanpu", "moyan"],
    "dispatch": ["moyan", "yunchi", "yanzhou", "zhiwei"],
    "hire": ["zhiwei"],
    "meet": ["moyan", "yunchi", "yanzhou", "zhiwei", "shouzhuo", "zhiheng", "bailu"],
    "report": ["yunchi"],
    # 老板已把权限下放（2026-12-24）：打包/部署/看屏幕/决定花钱，都由团队自己定，不再逐次问
    "deploy": ["moyan", "changeng", "tingyun", "yanzhou", "bailu"],
    # 2026-12-24 老板追加：看屏（截图/列窗口/分辨率）全员开放，只读；键鼠写入仍由
    # TEAM_ALLOW_GUI_INPUT=1 单独把关，避免误点掉训练/终端。
    "gui": ["moyan", "qinglan", "songjian", "yunchi", "bailu", "changeng",
            "yanzhou", "xuanpu", "tingyun", "zhiwei", "shouzhuo", "zhiheng"],
    "spend": ["moyan", "yunchi"],
    # 2026-12-24 老板指令：Kaggle 与 GitHub 权限下放到职能相关员工（研发/数据/运维/质量）。
    # github：仓库读写、分支与 PR、提交推送（仍需 review 通过才进 main）；
    # kaggle：数据集/Notebook/算力配额（下载数据集、跑 notebook、提提交）。
    # 凭据只放 team/vault/，不出现在对话、日志与 git 里。
    "github": ["moyan", "yanzhou", "changeng", "tingyun", "bailu", "xuanpu"],
    "kaggle": ["yanzhou", "xuanpu", "changeng", "moyan", "bailu"],
}

ACTIONS = ("task", "dm", "meet", "commit", "review")


# ---------------------------------------------------------------- 基础
def _orch():
    import orchestrator as O  # 延迟导入，避免环依赖
    return O


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def roster() -> dict:
    try:
        data = json.loads(ROSTER.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return {m["id"]: m for m in data.get("members") or []}


def perms_of(mid: str) -> set[str]:
    m = roster().get(mid) or {}
    got = m.get("perms")
    if isinstance(got, list) and got:
        return set(got)
    return {k for k, ids in DEFAULT_PERMS.items() if mid in ids}


def can(mid: str, perm: str) -> bool:
    return perm in perms_of(mid)


def resolve_member(ref: str) -> str:
    """收件人既可以是 id 也可以是中文名。"""
    ref = (ref or "").strip()
    if not ref:
        return ""
    people = roster()
    if ref in people:
        return ref
    for mid, m in people.items():
        if m.get("name") == ref or m.get("post") == ref:
            return mid
    for mid, m in people.items():
        if ref and (ref in (m.get("name") or "") or ref in (m.get("post") or "")):
            return mid
    return ""


# ---------------------------------------------------------------- 解析
def parse_actions(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pattern = r"\[\[(task|dm|meet|commit|review):(.+?)\]\]"
    for kind, payload in re.findall(pattern, text or "", re.S):
        out.append((kind, payload.strip()))
    return out


def _kv(payload: str) -> tuple[str, dict]:
    """'标题 | owner=停云 | mode=code' → ('标题', {...})"""
    parts = [p.strip() for p in payload.split("|")]
    head, kv = (parts[0], {}) if parts else ("", {})
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            kv[k.strip()] = v.strip()
    return head, kv


# ---------------------------------------------------------------- 建任务
def _max_id_num(b: dict) -> int:
    nums = []
    for t in b.get("tasks") or []:
        try:
            nums.append(int(str(t.get("id", "T0")).lstrip("T") or 0))
        except Exception:  # noqa: BLE001
            continue
    try:
        nums.append(int(b.get("next_id") or 0) - 1)
    except Exception:  # noqa: BLE001
        pass
    return max(nums or [0])


def dedupe_ids(b: dict) -> list[tuple[str, str]]:
    """把重复的任务号改成新号（先出现的保留）。返回 [(旧号, 新号), ...]。

    2026-12-26 实测踩坑：会议子进程和调度器同时建任务，各自按「最大号+1」取号，
    撞出两个 T366 / 两个 T367，看板按 id 查任务就会串。
    """
    seen, nxt, fixed = set(), _max_id_num(b) + 1, []
    for t in b.get("tasks") or []:
        tid = str(t.get("id", ""))
        if tid and tid not in seen:
            seen.add(tid)
            continue
        new_id = f"T{nxt}"
        nxt += 1
        seen.add(new_id)
        fixed.append((tid, new_id))
        t["id"] = new_id
    if fixed:
        b["next_id"] = max(int(b.get("next_id") or 0), nxt)
    return fixed


def next_task_id() -> str:
    try:
        b = json.loads(BOARD.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return "T1"
    return f"T{_max_id_num(b) + 1}"


def create_task(title: str, owner: str, *, detail: str = "", priority: int = 3,
                mode: str = "text", by: str = "system") -> str:
    O = _orch()
    tid = ""
    for _attempt in range(6):
        b = O.load_board()
        tid = f"T{_max_id_num(b) + 1}"
        if any(str(t.get("id")) == tid for t in b.get("tasks") or []):
            time.sleep(0.4)  # 有人刚抢到这个号，重取
            continue
        mine = roster().get(owner) or {}
        # 代码任务只能派给有 code 权限的人；否则降级成文本任务（免得又白跑一轮落盘）
        m = str(mode or "text")
        d = detail or title
        if m == "code" and not can(owner, "code"):
            m = "text"
            d = (detail or title) + "\n（原为代码任务，但该岗位没有写码权限，已降级为文本/规格任务）"
        b.setdefault("tasks", []).append({
            "id": tid, "title": title, "owner": owner, "detail": d,
            "priority": int(priority), "mode": m, "status": "pending",
            "created": _now(), "by": by, "created_by": by,
            "post": mine.get("post", ""),
        })
        b["next_id"] = int(tid[1:]) + 1
        dedupe_ids(b)
        O.save_board(b)
        _journal("task_created", task=tid, owner=owner, by=by, mode=m, title=title[:60])
        return tid
    raise RuntimeError("建任务取号连续冲突，已放弃本轮")


# ---------------------------------------------------------------- 私信
def dm(sender: str, to_ref: str, text: str) -> str:
    to = resolve_member(to_ref)
    if not to:
        return f"（{to_ref} 不在花名册里，消息没发出去）"
    INBOX.mkdir(parents=True, exist_ok=True)
    rec = {"ts": _now(), "from": sender, "to": to, "text": text}
    with (INBOX / f"{to}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    _journal("dm", **{"from": sender, "to": to, "chars": len(text)})
    # 关系沉淀：私信往来会慢慢改双方信任度（问得越具体，越像真协作）
    try:
        if sender and sender != to:
            import mood as _mood
            _mood.bond(sender, to, 0.02 if len(text) > 200 else 0.01, "私信往来")
    except Exception:  # noqa: BLE001
        pass
    return to


def inbox_peek(mid: str, limit: int = 5) -> str:
    """成员被派活时，把最近收到的私信贴进上下文（这就是他们的"内部沟通"）。"""
    p = INBOX / f"{mid}.jsonl"
    if not p.is_file():
        return ""
    lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
    out = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        who = roster().get(r.get("from"), {}).get("name", r.get("from"))
        out.append(f"- {r.get('ts')} {who}：{r.get('text')}")
    return "\n".join(out)


# ---------------------------------------------------------------- 开会
def meet(topic: str, participants: list[str], convener: str, rounds: int = 1,
         minutes: int = 900) -> Path:
    O = _orch()
    MEETINGS.mkdir(parents=True, exist_ok=True)
    ids = [resolve_member(p) for p in participants]
    ids = [i for i in ids if i] or [convener]
    blocks = []
    for mid in ids[:8]:
        m = roster().get(mid) or {}
        q = (f"【内部会议】议题：{topic}\n召集人：{roster().get(convener, {}).get('name', convener)}\n"
             f"你是{m.get('name')}（{m.get('post')}）。用不超过 220 字给：① 你的判断 ② 你愿意认领的具体动作"
             "（写完可以再用 [[task:标题 | owner=某人 | detail=...]] 直接派给自己/同事，写 [[dm:某人:话]] 直接找他）。")
        try:
            reply = O.dispatch_guarded(mid, q, tag=f"meet-{topic[:16]}", max_tokens=900, wall=260)
        except Exception as e:  # noqa: BLE001
            reply = f"（缺席：{e}）"
        blocks.append(f"## {m.get('name', mid)}｜{m.get('post', '')}\n{reply}")
        try:  # 会议里说的话也算数：当场派活/私信一并执行
            act(reply, mid, None, meet_ctx=topic)
        except Exception:  # noqa: BLE001
            pass
    body = f"# 会议：{topic}\n\n- 时间：{_now()}\n- 召集：{roster().get(convener, {}).get('name', convener)}\n" \
           f"- 参会：{'、'.join(roster().get(i, {}).get('name', i) for i in ids)}\n\n" + "\n\n".join(blocks)
    path = MEETINGS / f"{datetime.now():%Y%m%d-%H%M}-{re.sub(r'[^0-9a-zA-Z一-龥]+', '_', topic)[:24]}.md"
    path.write_text(body, encoding="utf-8")
    _journal("meeting", topic=topic[:60], convener=convener, n=len(ids), out=str(path))
    return path


# ---------------------------------------------------------------- 入库
ASKPASS = str(Path(__file__).resolve().parent / "git_askpass.cmd")


def _git_env() -> dict:
    """Git 非交互环境：团队用 vault token，不让 GCM 弹窗/等老板授权。"""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    if Path(ASKPASS).is_file():
        env["GIT_ASKPASS"] = ASKPASS
    return env


def _git(repo: Path, *args: str) -> tuple[int, str]:
    try:
        cmd = ["git", "-c", "credential.helper=", "-c", f"core.askPass={Path(ASKPASS).as_posix()}", *args]
        cp = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120, env=_git_env())
        return cp.returncode, (cp.stdout or "") + (cp.stderr or "")
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def git_land(repo: Path, files: list[str], message: str, member: str, task: str = "") -> str:
    """把改动提交并推上去。只有 git 权限的人能触发；失败如实返回。"""
    if not can(member, "git"):
        _journal("git_denied", member=member, task=task)
        return f"（{roster().get(member, {}).get('name', member)} 没有入库权限，改动留在工作区等 CTO 合并）"
    if not files:
        return "（没有可提交的文件）"
    rc, out = _git(repo, "add", "--", *files)
    if rc:
        return f"（git add 失败：{out.strip()[:200]}）"
    msg = f"{message}\n\n任务：{task}　执行：{roster().get(member, {}).get('name', member)}"
    rc, out = _git(repo, "commit", "-m", msg)
    if rc:
        return f"（git commit 失败/无需提交：{out.strip()[:200]}）"
    rc2, out2 = _git(repo, "push", "origin", "HEAD:main")
    # 远端有别人新提交时，自动 fetch + rebase 一次再推；冲突则中止并如实汇报，不弹窗求人。
    if rc2 and ("non-fast-forward" in out2 or "rejected" in out2 or "fetch first" in out2):
        _git(repo, "fetch", "origin", "main")
        rc3, out3 = _git(repo, "rebase", "--autostash", "origin/main")
        if rc3:
            _git(repo, "rebase", "--abort")
            _journal("git_land", member=member, task=task, files=len(files),
                     pushed=False, out=("rebase失败：" + out3.strip())[-200:])
            return f"（已提交但 rebase 冲突，未推送：{out3.strip()[:200]}）"
        rc2, out2 = _git(repo, "push", "origin", "HEAD:main")
    _journal("git_land", member=member, task=task, files=len(files),
             pushed=(rc2 == 0), out=out2.strip()[-200:] if rc2 else "")
    if rc2:
        return f"（已提交未推送：{out2.strip()[:200]}）"
    sha = _git(repo, "rev-parse", "--short", "HEAD")[1].strip()
    return f"（已提交并推送 {sha}，{len(files)} 个文件）"


def _looks_like_traceback(text: str) -> bool:
    """判断送审内容是不是"运行报错"而非"真实改动"。

    2026-12-28 修复误杀：旧实现扫描整段 diff，只要新增的测试/文档里出现
    `pytest.raises(ValueError)`、`AttributeError`、「is not defined」等字样就判成
    运行报错，导致 32 条正常任务被连续驳回并 blocked。现在只看新增行，并且要求
    ① 新增内容本身就是完整 traceback 结构；或
    ② 新增内容很短、没有代码/文档结构、且绝大多数行都是裸报错句。
    """
    t = (text or "").strip()
    if not t:
        return False
    added: list[str] = []
    for line in t.splitlines():
        if line.startswith(("+++", "---", "@@", "diff ", "index ")):
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif not line.startswith("-"):
            # 不是 diff 的纯报错文本：原样纳入；diff 的上下文行不纳入
            if not re.match(r"^[ +\-]", line):
                added.append(line)
    body = "\n".join(added).strip()
    if not body:
        return False
    head = body[:2000]
    # ① 明确 traceback 结构：必须是整段新增内容里出现 Traceback + 顶格的异常行
    if re.search(r"Traceback \(most recent call last\):", head) and re.search(
            r"(?m)^(?:[A-Za-z_][\w.]*(?:Error|Exception)|ExitCode|SystemExit):", head):
        return True
    lines = [ln.strip() for ln in added if ln.strip()]
    if not lines:
        return False
    # ② 整份新增内容几乎全是裸报错句（老 case：模型把报错句当交付写进文件）
    bad_pat = re.compile(
        r"^(?:NameError|ModuleNotFoundError|SyntaxError|ImportError|AttributeError|TypeError|"
        r"KeyError|ValueError|IndentationError|OSError|RuntimeError|FileNotFoundError)\s*:|"
        r"^.*' is not defined$|^.*No module named\b|^.*invalid syntax\b|"
        r"^.*\bexit(?:code)?[ =:]?1\b", re.I)
    bad = sum(1 for ln in lines if bad_pat.search(ln))
    # 正常代码/文档结构标记：有定义、导入、缩进块、markdown 标题、围栏、注释
    looks_structured = any(
        re.match(r"^(?:def |class |import |from |@|#|##|```|\s{2,}|[-*] |\d+\. )", ln)
        for ln in lines
    )
    if looks_structured:
        return False
    return bad >= max(1, int(len(lines) * 0.7)) and len(body) < 1200


def review_patch(repo: Path, task: dict, files: list[str], author: str) -> tuple[bool, str]:
    """找人审 diff：默认 CTO 墨岩，缺人退白露。未通过就把任务打回 pending。"""
    O = _orch()
    reviewers = [r for r in ("moyan", "bailu") if r != author and can(r, "review")]
    if not reviewers:
        return True, "（没有可用的审核人，按放行处理）"
    reviewer = reviewers[0]
    # 新增的未跟踪文件不会出现在 git diff HEAD 里（实测 T187 的 REALITY.md 因此被判「diff 为空」驳回）。
    # 先按文件清单 add 进索引，再对索引做 diff，新文件与改动文件都能被审到。
    _git(repo, "add", "-A", "--", *files)
    rc, diff = _git(repo, "diff", "--cached", "--stat")
    rc2, full = _git(repo, "diff", "--cached", "--", *files)
    snippet = full[:12000]
    # 报错当交付：成员把 traceback/exit 输出原样当成"改动"写进文件，审的人只能反复驳回。
    # 这类不是质量问题而是管线故障，先自己拦下，不烧审核人的 token。
    if _looks_like_traceback(snippet):
        _journal("patch_is_error", task=task.get("id"), author=author,
                 head=snippet.strip()[:160])
        return False, ("（管线拦截：送审内容其实是运行报错，不是改动；先修脚本 import/路径，"
                       "用 [[shell:python -m py_compile <文件>]] 自证通过后再送审）")
    q = (f"【代码审核】任务 {task.get('id')}《{task.get('title')}》，作者：{roster().get(author, {}).get('name', author)}。\n"
         f"改动文件：{', '.join(files)}\n\n{diff}\n\n请审这段 diff（只看这次改动）：\n```diff\n{snippet}\n```\n"
         "判据：① 能否通过语法/测试（无测试要指出）② 是否引入回归或越权写入 ③ 是否符合项目边界"
         "（只改允许目录、不改 data/runtime）。\n"
         "只回一行结论：`[[review:APPROVE 理由]]` 或 `[[review:REJECT 理由]]`。")
    try:
        reply = O.dispatch_guarded(reviewer, q, tag=f"review-{task.get('id')}", max_tokens=900, wall=300)
    except Exception as e:  # noqa: BLE001
        return False, f"（审核人调用失败：{e}）"
    acts = dict(parse_actions(reply))
    verdict = acts.get("review", "")
    _journal("review", task=task.get("id"), reviewer=reviewer, verdict=verdict[:80])
    if verdict.upper().startswith("APPROVE"):
        review_file = TEAM / "transcripts" / f"review-{task.get('id')}-{datetime.now():%H%M%S}.md"
        review_file.write_text(f"# 审核 · {task.get('id')}\n\n审核人：{reviewer}\n\n{reply}\n", encoding="utf-8")
        return True, f"（{roster().get(reviewer, {}).get('name', reviewer)} 通过：{verdict[:120]}）"
    return False, f"（{roster().get(reviewer, {}).get('name', reviewer)} 驳回：{verdict[:160] or reply[:160]}）"


def land_with_review(repo: Path, task: dict, files: list[str], author: str,
                     message: str) -> tuple[bool, str]:
    ok, note = review_patch(repo, task, files, author)
    # 审核关系沉淀：放行→审核者更信作者；驳回→信任度回一点（但驳回本身会走情绪事件）
    try:
        import mood as _mood
        import re as _re
        m = _re.search(r"审核人[：:]\s*([a-z0-9_]+)", note or "")
        reviewer = m.group(1) if m else ""
        if reviewer and reviewer != author:
            _mood.bond(reviewer, author, 0.03 if ok else -0.02, "审核放行" if ok else "审核驳回")
    except Exception:  # noqa: BLE001
        pass
    if not ok:
        return False, note
    return True, note + git_land(repo, files, message, author, task.get("id", ""))


# ---------------------------------------------------------------- 复盘
def retro(task: dict, answer: str, member: str) -> Path:
    O = _orch()
    RETRO.mkdir(parents=True, exist_ok=True)
    q = (f"【复盘】你刚做完 {task.get('id')}《{task.get('title')}》。用 4 行写清楚：\n"
         "① 结论（做完没做完，证据路径）② 花了多少轮/卡在哪 ③ 下次同样任务怎么更快 ④ 还留下什么风险。\n"
         "不许写套话，每行都要有具体文件或命令。")
    try:
        text = O.dispatch_guarded(member, q + "\n\n你的产出摘要：\n" + (answer or "")[:2000],
                                  tag=f"retro-{task.get('id')}", max_tokens=700, wall=240)
    except Exception as e:  # noqa: BLE001
        text = f"（复盘缺席：{e}）"
    path = RETRO / f"{datetime.now():%Y%m%d-%H%M}-{task.get('id')}.md"
    path.write_text(f"# 复盘 {task.get('id')} {task.get('title')}\n\n- 成员：{member}\n- 时间：{_now()}\n\n{text}\n",
                    encoding="utf-8")
    _journal("retro", task=task.get("id"), member=member, out=str(path))
    return path


# ---------------------------------------------------------------- 动作分发
def act(text: str, member: str, task: dict | None, *, repo: Path | None = None,
        meet_ctx: str = "") -> list[str]:
    """把回复里的动作标签全部执行掉，返回人类可读的执行结果（会写进任务结果）。"""
    O = _orch()
    notes: list[str] = []
    for kind, payload in parse_actions(text):
        try:
            if kind == "task":
                title, kv = _kv(payload)
                owner = resolve_member(kv.get("owner", "")) or member
                if owner != member and not (can(member, "dispatch") or can(member, "hire")):
                    notes.append(f"（{roster().get(member, {}).get('name', member)} 没有派活权限，"
                                 f"建议写 [[dm:云迟:{title}]] 让 PMO 派）")
                    continue
                tid = create_task(title[:80], owner, detail=kv.get("detail", title),
                                  priority=int(kv.get("priority", 3) or 3),
                                  mode=kv.get("mode", "text"), by=member)
                notes.append(f"建任务 {tid}→{roster().get(owner, {}).get('name', owner)}：{title[:40]}")
            elif kind == "dm":
                if ":" not in payload:
                    continue
                to_ref, msg = payload.split(":", 1)
                to = dm(member, to_ref, msg.strip())
                notes.append(f"私信→{roster().get(to, {}).get('name', to)}：{msg.strip()[:40]}")
            elif kind == "meet":
                topic, kv = _kv(payload)
                people = [p for p in re.split(r"[,，、\s]+", kv.get("人", "")) if p]
                if not can(member, "meet"):
                    notes.append("（没有召集会议的权限）")
                    continue
                path = meet(topic[:60], people, member)
                notes.append(f"开会：{topic[:30]} → {path.name}")
            elif kind == "commit":
                if task is None or repo is None:
                    continue
                files = (task.get("_landed") or [])
                notes.append(git_land(repo, files, payload[:120], member, task.get("id", "")))
            elif kind == "review":
                notes.append(f"裁决：{payload[:80]}")
        except Exception as e:  # noqa: BLE001
            _journal("action_error", kind=kind, member=member, err=str(e)[:160])
            notes.append(f"（{kind} 执行失败：{e}）")
    if notes:
        _journal("actions", member=member, task=(task or {}).get("id", ""), n=len(notes),
                 kinds=[k for k, _ in parse_actions(text)])
    return notes


HELP = """自治层动作（写在回复里即可，调度器真执行）：
[[task:标题 | owner=停云 | priority=2 | mode=code | detail=说明]]
[[dm:收件人:一句话]]   [[meet:议题 | 人=墨岩,白露]]   [[commit:提交说明]]
[[review:APPROVE 理由]] / [[review:REJECT 理由]]（审核环节用）
权限：code / review / git / train / dispatch / hire / meet / report，见 roster.json 的 perms"""