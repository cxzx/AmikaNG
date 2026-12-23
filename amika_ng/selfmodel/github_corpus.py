"""从 GitHub 仓库调取公开内容并构建自研 P1 训练语料（clean-room，纯标准库）。

能力边界：
- 解析 owner/repo 或 GitHub URL，按分支/标签下载源码归档并安全解包；
- 识别 LICENSE，默认只接收宽松许可证仓库（copyleft/未知需显式放行）；
- 过滤二进制、大文件、依赖目录与疑似密钥文件；
- 把文档/代码切分成自监督 prompt-response 训练对，写出 train/val/mixed 语料与来源账本；
- 不包含第三方 ML 框架，不替第三方仓库做授权判断；调用方需确认有权使用该仓库训练。
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import random
import re
import subprocess
import tarfile
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Optional

USER_AGENT = "AmikaNG/1.0 (self-hosted P1 corpus builder)"
PERMISSIVE_LICENSES = {
    "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC",
    "MPL-2.0", "Unlicense", "CC0-1.0",
}
COPYLEFT_LICENSES = {"GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0", "AGPL-3.0"}

DEFAULT_EXTENSIONS = {
    ".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml",
    ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".c", ".h",
    ".cpp", ".cc", ".cs", ".sh", ".ps1", ".sql",
}
EXCLUDE_DIRS = {
    ".git", ".github", "node_modules", "vendor", "build", "dist",
    "__pycache__", ".venv", "venv", "env", "target", "out", "third_party",
    "site-packages", ".mypy_cache", ".pytest_cache", "coverage",
}
_SECRET_RE = re.compile(
    r"(AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
    r"sk-[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})"
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_PY_BLOCK_RE = re.compile(r"(?m)^(?=(?:async\s+)?def\s+\w+|class\s+\w+)")


def parse_repo_ref(ref: str) -> dict[str, str]:
    """解析 owner/repo、https://github.com/owner/repo 或 /tree/<ref> URL。"""
    raw = str(ref or "").strip().rstrip("/")
    if not raw:
        raise ValueError("仓库引用不能为空")
    m = re.match(
        r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)"
        r"(?:\.git)?(?:/tree/([^/]+))?$", raw)
    if m:
        owner, repo, branch = m.groups()
        return {"owner": owner, "repo": repo, "ref": branch or ""}
    parts = raw.split("/")
    if len(parts) == 2 and all(parts):
        owner, repo = parts
        return {"owner": owner, "repo": repo.replace(".git", ""), "ref": ""}
    raise ValueError(f"无法识别的 GitHub 仓库引用：{ref!r}（应为 owner/repo 或仓库 URL）")


def detect_license(root: Path) -> str:
    """从仓库根目录 LICENSE/COPYING 文件或 SPDX 行识别许可证。"""
    root = Path(root)
    candidates = []
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING", "COPYING.md"):
        p = root / name
        if p.is_file():
            candidates.append(p)
    for p in sorted(root.iterdir()) if root.is_dir() else []:
        if p.is_file() and p.name.lower().startswith(("license", "copying")):
            if p not in candidates:
                candidates.append(p)
    text = ""
    for p in candidates:
        try:
            text += "\n" + p.read_text(encoding="utf-8", errors="ignore")[:12000]
        except OSError:
            continue
    low = text.lower()
    spdx = re.search(r"spdx-license-identifier:\s*([A-Za-z0-9.+-]+)", text)
    if spdx:
        ident = spdx.group(1)
        mapping = {"apache-2.0": "Apache-2.0", "mit": "MIT", "bsd-3-clause": "BSD-3-Clause",
                   "bsd-2-clause": "BSD-2-Clause", "isc": "ISC", "mpl-2.0": "MPL-2.0",
                   "agpl-3.0": "AGPL-3.0", "gpl-3.0": "GPL-3.0", "gpl-2.0": "GPL-2.0",
                   "lgpl-3.0": "LGPL-3.0", "lgpl-2.1": "LGPL-2.1", "unlicense": "Unlicense",
                   "cc0-1.0": "CC0-1.0"}
        if ident.lower() in mapping:
            return mapping[ident.lower()]
    if "mit license" in low or "permission is hereby granted, free of charge" in low:
        return "MIT"
    if "apache license" in low and "2.0" in low:
        return "Apache-2.0"
    if "gnu affero general public license" in low:
        return "AGPL-3.0"
    if "gnu lesser general public license" in low:
        return "LGPL-3.0" if "version 3" in low else "LGPL-2.1"
    if "gnu general public license" in low:
        if "version 3" in low:
            return "GPL-3.0"
        if "version 2" in low:
            return "GPL-2.0"
    if "mozilla public license" in low:
        return "MPL-2.0"
    if "unlicense" in low or "this is free and unencumbered software" in low:
        return "Unlicense"
    if "cc0" in low:
        return "CC0-1.0"
    if "isc license" in low or "permission to use, copy, modify, and/or distribute" in low:
        return "ISC"
    if "redistribution and use in source and binary forms" in low:
        return "BSD-3-Clause" if "neither the name" in low else "BSD-2-Clause"
    return "UNKNOWN"


def license_allowed(license_name: str, allow_copyleft: bool = False,
                    allow_unknown: bool = False) -> bool:
    name = str(license_name or "UNKNOWN")
    if name in PERMISSIVE_LICENSES:
        return True
    if name in COPYLEFT_LICENSES:
        return bool(allow_copyleft)
    return bool(allow_unknown) and name == "UNKNOWN"


def _download(url: str, headers: dict[str, str], timeout: int,
              max_archive_bytes: int) -> bytes:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_archive_bytes + 1)
    if len(data) > max_archive_bytes:
        raise RuntimeError(f"仓库归档超过大小上限（{max_archive_bytes} bytes）")
    return data


def _remote_head(owner: str, repo: str, timeout: int = 30) -> tuple[str, str]:
    """用 git ls-remote 获取默认分支与 HEAD 提交；失败返回 ("", "")。"""
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--symref", f"https://github.com/{owner}/{repo}.git", "HEAD"],
            capture_output=True, text=True, timeout=timeout)
    except Exception:
        return "", ""
    if proc.returncode != 0:
        return "", ""
    default_ref, commit = "", ""
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("ref:") and line.endswith("HEAD"):
            default_ref = line.split()[1].replace("refs/heads/", "")
        elif line and "\tHEAD" in line:
            commit = line.split()[0]
    return default_ref, commit


def fetch_repo_archive(repo_ref: str, dest: Path, ref: str = "",
                       token: Optional[str] = None, timeout: int = 60,
                       max_archive_bytes: int = 50 * 1024 * 1024) -> dict[str, Any]:
    """下载仓库快照并安全解包。

    优先走 GitHub API（支持 token）；未配置 token 或 API 限额时回退到
    codeload 直链 + git ls-remote 解析 HEAD，避免共享 IP 的匿名 API 限额。
    """
    info = parse_repo_ref(repo_ref)
    branch = ref or info.get("ref") or ""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    api_url = f"https://api.github.com/repos/{info['owner']}/{info['repo']}/tarball"
    if branch:
        api_url += "/" + urllib.parse.quote(branch, safe="")
    errors: list[str] = []
    data: Optional[bytes] = None
    used_url = api_url
    used_ref = branch
    fetch_via = "api"
    # 1) 有 token 时优先 API；无 token 直接尝试 API 也便宜，但限额时立即回退。
    try:
        data = _download(api_url, headers, timeout, max_archive_bytes)
    except Exception as exc:
        errors.append(f"api:{type(exc).__name__}:{exc}")
    # 2) 回退 codeload 直链（不消耗 GitHub REST API 限额）。
    if data is None:
        default_ref, commit = _remote_head(info["owner"], info["repo"], timeout=min(timeout, 30))
        target = branch or commit or default_ref
        if not target:
            target = "HEAD"
        used_ref = target
        used_url = f"https://codeload.github.com/{info['owner']}/{info['repo']}/tar.gz/{urllib.parse.quote(target, safe='')}"
        last_exc: Optional[Exception] = None
        for attempt in range(2):  # codeload 偶发 SSL EOF，安全重试一次
            try:
                data = _download(used_url, {"User-Agent": USER_AGENT}, timeout, max_archive_bytes)
                fetch_via = "codeload"
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(1.0)
        if data is None:
            errors.append(f"codeload:{type(last_exc).__name__}:{last_exc}")
            raise RuntimeError("GitHub 归档下载失败：" + "; ".join(errors)) from last_exc
    archive = dest / "archive.tar.gz"
    archive.write_bytes(data)
    root = extract_archive(archive, dest / "src", max_file_bytes=2 * 1024 * 1024)
    return {
        **info,
        "ref": used_ref or "default",
        "fetch_via": fetch_via,
        "archive_url": used_url,
        "archive_bytes": len(data),
        "root": str(root),
    }


def extract_archive(archive: Path, dest: Path,
                    max_file_bytes: int = 2 * 1024 * 1024) -> Path:
    """安全解包 tar，拒绝路径穿越/链接，剥离 GitHub 归档顶层目录。"""
    archive = Path(archive)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    with tarfile.open(archive, "r:*") as tf:
        for member in tf.getmembers():
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError(f"归档包含不安全条目：{member.name}")
            parts = PurePosixPath(member.name).parts
            if not parts or ".." in parts or parts[0] == "/" or member.name.startswith("/"):
                raise ValueError(f"归档路径越界：{member.name}")
            rel_parts = parts[1:] if len(parts) > 1 else parts
            if not rel_parts:
                continue
            target = (dest / Path(*rel_parts)).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise ValueError(f"归档路径越界：{member.name}") from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            if member.size > max_file_bytes:
                continue
            src = tf.extractfile(member)
            if src is None:
                continue
            target.write_bytes(src.read())
    # 如果归档没有统一顶层目录，则根就是 dest；有则返回唯一的子目录。
    children = [p for p in dest.iterdir() if p.is_dir()]
    if len(children) == 1 and not any(p.is_file() for p in dest.iterdir()):
        return children[0]
    return dest


def collect_repo_files(root: Path, allowed_exts: Optional[Iterable[str]] = None,
                       max_file_bytes: int = 200_000,
                       skip_secret_like: bool = True) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """收集可训练文本文件，返回 (files, skipped_stats)。"""
    root = Path(root)
    exts = {e.lower() for e in (allowed_exts or DEFAULT_EXTENSIONS)}
    files: list[dict[str, Any]] = []
    skipped: Counter = Counter()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            p = Path(dirpath) / name
            rel = str(p.relative_to(root)).replace("\\", "/")
            ext = p.suffix.lower()
            if ext not in exts:
                skipped["extension"] += 1
                continue
            try:
                size = p.stat().st_size
            except OSError:
                skipped["stat_error"] += 1
                continue
            if size < 80:
                skipped["too_small"] += 1
                continue
            if size > max_file_bytes:
                skipped["too_large"] += 1
                continue
            try:
                raw = p.read_bytes()
            except OSError:
                skipped["read_error"] += 1
                continue
            if b"\x00" in raw[:4096]:
                skipped["binary"] += 1
                continue
            text = raw.decode("utf-8", errors="ignore").strip()
            if len(text) < 80:
                skipped["too_small"] += 1
                continue
            if skip_secret_like and _SECRET_RE.search(text):
                skipped["secret_like"] += 1
                continue
            files.append({"path": rel, "ext": ext, "size": size, "text": text})
    return files, dict(skipped)


def _language(ext: str) -> str:
    return {".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".go": "Go",
            ".rs": "Rust", ".java": "Java", ".c": "C", ".h": "C", ".cpp": "C++",
            ".cs": "C#", ".sh": "Shell", ".ps1": "PowerShell", ".sql": "SQL"}.get(ext, "文本")


def _doc_pairs(path: str, text: str, max_chars: int = 800) -> list[dict[str, str]]:
    pairs: list[dict[str, str]] = []
    title = Path(path).stem
    body_lines: list[str] = []

    def flush() -> None:
        body = "\n".join(body_lines).strip()
        body_lines.clear()
        if len(body) < 80:
            return
        pairs.append({
            "prompt": f"请说明「{title}」的要点。",
            "response": body[:max_chars].strip(),
        })

    for line in text.splitlines():
        m = _HEADING_RE.match(line.strip())
        if m:
            flush()
            title = m.group(2).strip()[:60] or title
        else:
            body_lines.append(line)
    flush()
    if not pairs:
        clip = text[:max_chars].strip()
        if len(clip) >= 80:
            pairs.append({"prompt": f"请说明文档「{Path(path).name}」的主要内容。", "response": clip})
    return pairs


def _code_pairs(path: str, text: str, max_chars: int = 700) -> list[dict[str, str]]:
    lang = _language(Path(path).suffix.lower())
    starts = [m.start() for m in _PY_BLOCK_RE.finditer(text)] if Path(path).suffix == ".py" else []
    chunks: list[str] = []
    if starts:
        if starts[0] > 0 and text[:starts[0]].strip():
            chunks.append(text[:starts[0]].strip())
        for i, s in enumerate(starts):
            e = starts[i + 1] if i + 1 < len(starts) else len(text)
            block = text[s:e].strip()
            if len(block) >= 100:
                chunks.append(block[:max_chars * 2])
    else:
        lines = text.splitlines()
        for i in range(0, len(lines), 24):
            block = "\n".join(lines[i:i + 36]).strip()
            if len(block) >= 100:
                chunks.append(block[:max_chars * 2])
    pairs: list[dict[str, str]] = []
    for chunk in chunks:
        if len(chunk) < 130:
            continue
        cut = max(60, int(len(chunk) * 0.45))
        head, tail = chunk[:cut].strip(), chunk[cut:].strip()
        if len(head) < 30 or len(tail) < 30:
            continue
        pairs.append({
            "prompt": f"请补全以下{lang}代码：\n{head}",
            "response": tail[:max_chars].strip(),
        })
    return pairs


def build_pairs(files: Iterable[dict[str, Any]], max_pairs: int = 2000,
                max_chars: int = 800, seed: int = 42) -> list[dict[str, str]]:
    """把仓库文件转成自监督训练对；纯本地、无外部生成模型。"""
    pairs: list[dict[str, str]] = []
    for f in files:
        ext = str(f.get("ext") or "").lower()
        path = str(f.get("path") or "")
        text = str(f.get("text") or "")
        if ext in {".md", ".txt"}:
            pairs.extend(_doc_pairs(path, text, max_chars=max_chars))
        elif ext in DEFAULT_EXTENSIONS:
            pairs.extend(_code_pairs(path, text, max_chars=max_chars))
        if len(pairs) >= max_pairs:
            break
    rng = random.Random(seed)
    rng.shuffle(pairs)
    return pairs[:max_pairs]


def load_jsonl(path: Path) -> list[dict[str, str]]:
    p = Path(path)
    if not p.is_file():
        return []
    out: list[dict[str, str]] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(r.get("prompt"), str) and isinstance(r.get("response"), str):
            out.append({"prompt": r["prompt"], "response": r["response"]})
    return out


def build_github_corpus(repo_root: Path, out_dir: Path,
                        replay_paths: Iterable[Path] = (),
                        max_pairs: int = 2000,
                        github_repeat: int = 2,
                        max_file_bytes: int = 200_000,
                        max_chars: int = 800,
                        seed: int = 42,
                        allow_copyleft: bool = False,
                        allow_unknown_license: bool = False,
                        provenance: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """从已解包的 GitHub 仓库生成 train/val/mixed 语料与来源账本。"""
    repo_root = Path(repo_root)
    out_dir = Path(out_dir)
    license_name = detect_license(repo_root)
    if not license_allowed(license_name, allow_copyleft, allow_unknown_license):
        raise PermissionError(
            f"许可证 {license_name} 不在默认可训练范围；如确认有权使用请显式传入允许参数")
    files, skipped = collect_repo_files(repo_root, max_file_bytes=max_file_bytes)
    pairs = build_pairs(files, max_pairs=max_pairs, max_chars=max_chars, seed=seed)
    rng = random.Random(seed)
    rng.shuffle(pairs)
    n_val = max(1, int(len(pairs) * 0.1)) if len(pairs) >= 2 else 0
    val, train = pairs[:n_val], pairs[n_val:]
    out_dir.mkdir(parents=True, exist_ok=True)

    def dump(name: str, rows: Iterable[dict[str, str]]) -> None:
        (out_dir / name).write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""),
            encoding="utf-8")

    dump("github_train.jsonl", train)
    dump("github_val.jsonl", val)
    replay_rows: list[dict[str, str]] = []
    for rp in replay_paths:
        replay_rows.extend(load_jsonl(Path(rp)))
    mixed = list(train) * max(1, int(github_repeat)) + replay_rows
    rng.shuffle(mixed)
    dump("github_mixed.jsonl", mixed)
    prov = dict(provenance or {})
    prov.update({
        "license": license_name,
        "license_allowed": True,
        "files_selected": len(files),
        "bytes_selected": sum(f["size"] for f in files),
        "skipped": skipped,
        "pairs": len(pairs),
        "train": len(train),
        "val": len(val),
        "github_repeat": max(1, int(github_repeat)),
        "replay": len(replay_rows),
        "mixed_train": len(mixed),
        "sources": dict(Counter(Path(f["path"]).suffix.lower() for f in files)),
        "file_sample": [f["path"] for f in files[:200]],
        "built_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "note": "GitHub 仓库自监督语料；仅使用明确许可的内容，保留来源与许可证记录。",
    })
    (out_dir / "github_provenance.json").write_text(
        json.dumps(prov, ensure_ascii=False, indent=2), encoding="utf-8")
    return prov


__all__ = [
    "PERMISSIVE_LICENSES", "COPYLEFT_LICENSES", "DEFAULT_EXTENSIONS",
    "parse_repo_ref", "detect_license", "license_allowed",
    "fetch_repo_archive", "extract_archive", "collect_repo_files",
    "build_pairs", "load_jsonl", "build_github_corpus",
]