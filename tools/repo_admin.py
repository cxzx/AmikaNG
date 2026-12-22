# -*- coding: utf-8 -*-
"""AmikaNG 仓库共管工具（0.41.15，工具箱脚本，不进主核）。

作者 cxzx 与自研超模共同管理 GitHub 仓库 cxzx/AmikaNG：
  status  仓库概况（可见性/star/fork/open issues）
  issues  列出 open issues
  comment <n> <text>  以作者令牌发评论（超模草稿须带 [AmikaNG-bot] 前缀）
  sync    把本机 72h 耐压/训练报告同步进 docs/reports/ 并 commit+push（SSH）
  triage  超模对未回复的 open issue 生成回复草稿并发评论（带 bot 标识）

令牌只读本机文件 C:\\Users\\Terry\\DoubaoWork\\.gh_token（不入库、不打印）。
"""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO = "cxzx/AmikaNG"
API = "https://api.github.com/repos/" + REPO
SRC = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")
RUN = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest")
PY = r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
TOKEN_FILE = Path(r"C:\Users\Terry\DoubaoWork\.gh_token")
BOT = "[AmikaNG-bot] "


def token():
    return TOKEN_FILE.read_text(encoding="utf-8").strip()


def req(method, url, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + token(),
        "Accept": "application/vnd.github+json",
        "User-Agent": "amika-ng-repo-admin",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(r, timeout=30) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def git(*args):
    p = subprocess.run(["git"] + list(args), cwd=str(SRC), capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def cmd_status():
    j = req("GET", API)
    print(json.dumps({"full_name": j.get("full_name"), "private": j.get("private"),
                      "stars": j.get("stargazers_count"), "forks": j.get("forks_count"),
                      "open_issues": j.get("open_issues_count"),
                      "default_branch": j.get("default_branch"),
                      "pushed_at": j.get("pushed_at")}, ensure_ascii=False))


def cmd_issues():
    js = req("GET", API + "/issues?state=open&per_page=50")
    out = [{"number": i["number"], "title": i["title"], "user": i["user"]["login"],
            "comments": i["comments"], "is_pr": "pull_request" in i}
           for i in js if "pull_request" not in i]
    print(json.dumps(out, ensure_ascii=False))


def cmd_comment(n, text):
    j = req("POST", API + "/issues/%d/comments" % int(n), {"body": text})
    print(json.dumps({"id": j.get("id"), "url": j.get("html_url")}, ensure_ascii=False))


def cmd_sync():
    rep = SRC / "docs" / "reports"
    rep.mkdir(parents=True, exist_ok=True)
    hb = RUN / "data" / "soak72" / "heartbeat.jsonl"
    sm = RUN / "data" / "soak72" / "summary.json"
    if hb.is_file():
        lines = hb.read_text(encoding="utf-8").splitlines()[-24:]
        (rep / "soak72_heartbeat_tail.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if sm.is_file():
        (rep / "soak72_summary.json").write_text(sm.read_text(encoding="utf-8"), encoding="utf-8")
    p = subprocess.run([PY, "-m", "amika_ng", "selfmodel", "status", "--json"],
                       cwd=str(RUN), capture_output=True, text=True, timeout=180)
    (rep / "selfmodel_status.json").write_text(p.stdout or "{}", encoding="utf-8")
    rc, msg = git("add", "docs/reports")
    rc, msg = git("commit", "-m", "chore(reports): 72h 耐压与超模训练巡检报告自动同步")
    if rc != 0 and "nothing to commit" in msg:
        print(json.dumps({"sync": "no-change"}, ensure_ascii=False))
        return
    rc, msg = git("push", "origin", "main")
    print(json.dumps({"sync_rc": rc, "msg": msg[-400:]}, ensure_ascii=False))


def cmd_triage():
    js = req("GET", API + "/issues?state=open&per_page=50")
    done = []
    for i in js:
        if "pull_request" in i:
            continue
        cs = req("GET", API + "/issues/%d/comments" % i["number"])
        if any((c.get("body") or "").startswith(BOT) for c in cs):
            continue
        prompt = ("你是 AmikaNG 仓库的维护助手。请用中文简短回复这条 issue，"
                  "给出可能原因与下一步排查建议，不要承诺未验证的修复。issue 标题：%s 正文：%s"
                  % (i["title"], (i.get("body") or "")[:1500]))
        p = subprocess.run([PY, "-m", "amika_ng", "selfmodel", "chat", prompt,
                            "--raw", "--greedy", "--max-tokens", "120"], cwd=str(RUN),
                           capture_output=True, text=True, timeout=240)
        draft = (p.stdout or "").strip()[-800:] or "已收到，维护者会尽快复现与跟进。"
        j = req("POST", API + "/issues/%d/comments" % i["number"], {"body": BOT + draft})
        done.append({"number": i["number"], "comment": j.get("html_url")})
    print(json.dumps({"triaged": done}, ensure_ascii=False))


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return
    if a[0] == "status":
        cmd_status()
    elif a[0] == "issues":
        cmd_issues()
    elif a[0] == "comment":
        cmd_comment(a[1], " ".join(a[2:]))
    elif a[0] == "sync":
        cmd_sync()
    elif a[0] == "triage":
        cmd_triage()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()