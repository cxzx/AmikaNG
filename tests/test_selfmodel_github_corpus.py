# -*- coding: utf-8 -*-
"""GitHub 仓库调取、安全解包与 P1 语料构建测试（纯本地，不访问网络）。"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from amika_ng.selfmodel.github_corpus import (
    build_github_corpus, build_pairs, collect_repo_files, detect_license,
    extract_archive, license_allowed, parse_repo_ref,
)
from amika_ng.selfmodel import github_corpus as gc

ROOT = Path(__file__).resolve().parents[1]

MIT_TEXT = """MIT License
Copyright (c) 2026 Example
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software.
"""

README = """# 示例项目
这是一个用于测试的示例项目，包含基本说明和用法示例，帮助理解训练语料如何从仓库文档中提取。
## 安装
先创建虚拟环境，然后安装依赖并运行示例脚本，即可完成基础配置和验证流程。
## 用法
运行脚本后输入问题，程序会读取配置并返回结果，这部分用于生成文档训练对。
"""

CODE = '''def add_numbers(a, b):
    """Return the sum of two numbers with a small validation path."""
    total = a + b
    if total < 0:
        return 0
    return total


def repeat_text(text, times):
    """Repeat text multiple times for testing self-supervised code pairs."""
    return " ".join([text] * max(1, times))
'''


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "LICENSE").write_text(MIT_TEXT, encoding="utf-8")
    (repo / "README.md").write_text(README, encoding="utf-8")
    (repo / "math_utils.py").write_text(CODE, encoding="utf-8")
    (repo / "leak.py").write_text(
        "def leaked():\n    token = 'ghp_" + "A" * 36 + "'\n    return token\n" + "# pad\n" * 20,
        encoding="utf-8")
    (repo / "binary.py").write_bytes(b"\x00\x01\x02" + b"x" * 200)
    (repo / "tiny.md").write_text("tiny", encoding="utf-8")
    return repo


def test_parse_repo_ref_and_license_policy():
    assert parse_repo_ref("karpathy/micrograd") == {
        "owner": "karpathy", "repo": "micrograd", "ref": ""}
    assert parse_repo_ref("https://github.com/psf/requests/tree/main") == {
        "owner": "psf", "repo": "requests", "ref": "main"}
    assert license_allowed("MIT")
    assert not license_allowed("GPL-3.0")
    assert license_allowed("GPL-3.0", allow_copyleft=True)
    assert not license_allowed("UNKNOWN")
    assert license_allowed("UNKNOWN", allow_unknown=True)


def test_detect_license_and_extract_archive_rejects_traversal(tmp_path):
    repo = _make_repo(tmp_path)
    assert detect_license(repo) == "MIT"

    good = tmp_path / "good.tar.gz"
    with tarfile.open(good, "w:gz") as tf:
        data = b"hello world\n" * 20
        info = tarfile.TarInfo("repo-abc/file.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    root = extract_archive(good, tmp_path / "out_good")
    assert (root / "file.txt").read_text(encoding="utf-8").startswith("hello world")

    bad = tmp_path / "bad.tar.gz"
    with tarfile.open(bad, "w:gz") as tf:
        data = b"evil"
        info = tarfile.TarInfo("../evil.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    with pytest.raises(ValueError):
        extract_archive(bad, tmp_path / "out_bad")


def test_collect_filters_secret_and_builds_corpus(tmp_path):
    repo = _make_repo(tmp_path)
    files, skipped = collect_repo_files(repo)
    paths = {f["path"] for f in files}
    assert "README.md" in paths and "math_utils.py" in paths
    assert "leak.py" not in paths and "binary.py" not in paths
    assert skipped.get("secret_like", 0) >= 1
    pairs = build_pairs(files, max_pairs=50, seed=7)
    assert pairs and all("prompt" in p and "response" in p for p in pairs)

    replay = tmp_path / "replay.jsonl"
    replay.write_text(json.dumps({"prompt": "你好", "response": "你好！"}, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    out = tmp_path / "corpus"
    prov = build_github_corpus(repo, out, replay_paths=[replay], max_pairs=50,
                               github_repeat=2, seed=7)
    assert prov["license"] == "MIT"
    assert prov["files_selected"] == len(files)
    assert prov["pairs"] >= 2 and prov["val"] >= 1
    assert prov["replay"] == 1
    for name in ("github_train.jsonl", "github_val.jsonl", "github_mixed.jsonl",
                 "github_provenance.json"):
        assert (out / name).is_file()
    all_text = "".join((out / n).read_text(encoding="utf-8")
                       for n in ("github_train.jsonl", "github_val.jsonl", "github_mixed.jsonl"))
    assert "ghp_" not in all_text

    unknown = tmp_path / "unknown_repo"
    unknown.mkdir()
    (unknown / "README.md").write_text(README * 2, encoding="utf-8")
    with pytest.raises(PermissionError):
        build_github_corpus(unknown, tmp_path / "unknown_out")


def test_fetch_falls_back_to_codeload_on_api_limit(tmp_path, monkeypatch):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"MIT License\n" + b"x" * 200
        info = tarfile.TarInfo("repo-deadbeef/LICENSE")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    archive_bytes = buf.getvalue()
    calls = []

    def fake_download(url, headers, timeout, max_bytes):
        calls.append(url)
        if url.startswith("https://api.github.com"):
            raise RuntimeError("api rate limit")
        return archive_bytes

    monkeypatch.setattr(gc, "_download", fake_download)
    monkeypatch.setattr(gc, "_remote_head", lambda *a, **k: ("main", "abc123"))
    out = gc.fetch_repo_archive("owner/repo", tmp_path / "work")
    assert out["fetch_via"] == "codeload"
    assert "abc123" in out["archive_url"]
    assert any("api.github.com" in u for u in calls)
    assert (Path(out["root"]) / "LICENSE").is_file()


def test_cli_build_from_local_source(tmp_path):
    repo = _make_repo(tmp_path)
    work = tmp_path / "work"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools/p1/github_train.py"),
         "--source-dir", str(repo), "--work-dir", str(work), "--max-pairs", "40"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["ok"] and data["license"] == "MIT" and data["pairs"] >= 1
    assert (work / "corpus" / "github_provenance.json").is_file()