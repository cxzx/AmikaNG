import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_REPOS = [
    r"D:\AmikaNG",
    r"D:\AmikaRepos\AmikaCore",
    r"D:\AmikaRepos\AmikaQinglong",
    r"D:\AmikaRepos\AmikaTeam",
    r"D:\AmikaRepos\AmikaAssistant",
    r"D:\AmikaRepos\AmikaDSH",
]

PIPELINE_PREFIXES = (
    "corpus/",
    "datasets/",
    "eval/",
    "experiments/",
    "scripts/",
)

def run_git(repo: Path, args: list[str]) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {repo}: "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout

def classify_status(status: str) -> str:
    if status in {"M", "A", "D", "R"}:
        return status
    if status == "??":
        return "??"
    return "other"

def classify_bucket(path: str) -> str:
    normalized = path.replace("\\", "/")
    if normalized == "docs" or normalized.startswith("docs/"):
        return "docs"
    if any(normalized.startswith(prefix) for prefix in PIPELINE_PREFIXES):
        return "pipeline"
    return "other"

def parse_porcelain(output: str) -> list[dict[str, str]]:
    entries = []
    for line in output.splitlines():
        if len(line) < 3:
            continue
        index_status = line[0]
        worktree_status = line[1]
        path_text = line[3:].strip()
        status = "??" if line[:2] == "??" else (
            worktree_status if worktree_status != " " else index_status
        )
        if " -> " in path_text:
            old_path, new_path = path_text.split(" -> ", 1)
            path_text = new_path.strip()
        entries.append({
            "status": classify_status(status),
            "path": path_text.replace("\\", "/"),
            "raw": line,
        })
    return entries

def probe_repo(repo: Path) -> dict:
    if not repo.is_dir():
        return {
            "path": str(repo),
            "exists": False,
            "error": "directory_not_found",
        }
    if not (repo / ".git").is_dir():
        return {
            "path": str(repo),
            "exists": True,
            "error": "git_repository_not_found",
        }

    head = run_git(repo, ["rev-parse", "HEAD"]).strip()[:12]
    branch = run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    entries = parse_porcelain(
        run_git(repo, ["status", "--porcelain"])
    )

    by_status = {key: 0 for key in ("M", "A", "D", "R", "??")}
    by_bucket = {"pipeline": 0, "docs": 0, "other": 0}
    bucket_paths = {"pipeline": [], "docs": [], "other": []}

    for entry in entries:
        status = entry["status"]
        if status in by_status:
            by_status[status] += 1
        bucket = classify_bucket(entry["path"])
        by_bucket[bucket] += 1
        bucket_paths[bucket].append(entry["path"])

    return {
        "path": str(repo),
        "exists": True,
        "branch": branch,
        "head": head,
        "by_status": by_status,
        "by_bucket": by_bucket,
        "pipeline_paths": sorted(set(bucket_paths["pipeline"])),
        "docs_paths": sorted(set(bucket_paths["docs"])),
        "other_paths": sorted(set(bucket_paths["other"])),
        "details": entries[:200],
    }

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Probe git dirty state across Amika repositories."
    )
    parser.add_argument(
        "repos",
        nargs="*",
        default=DEFAULT_REPOS,
        help="Repositories to probe",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional JSON report path",
    )
    args = parser.parse_args()

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "repos": [probe_repo(Path(repo)) for repo in args.repos],
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
