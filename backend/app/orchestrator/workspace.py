"""실행별 작업 공간 (대상 저장소의 git worktree).

파일을 수정하는 단계(개발 등)는 사용자의 작업 트리를 건드리지 않도록
`runs/<run_id>/workspace` 에 대상 저장소의 worktree 를 만들고 전용 브랜치에서 작업한다.

- 기준 커밋: 실행 시작 시점의 대상 저장소 HEAD
- 회차마다 변경을 커밋해 이력을 남기고, 산출물에는 기준 커밋 대비 누적 diff 를 저장한다
- 작업 공간과 브랜치는 실행 후에도 남겨 사용자가 확인·push 할 수 있게 한다
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .runner import RunnerError

GIT_TIMEOUT_SEC = 120
COMMIT_IDENTITY = ["-c", "user.name=DevAgent Orchestrator", "-c", "user.email=devagent@localhost"]
META_FILE = "workspace.json"


class WorkspaceError(RunnerError):
    """작업 공간 생성·커밋 실패."""


@dataclass(frozen=True)
class Workspace:
    path: Path
    branch: str
    base_commit: str


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SEC,
            env=env,
            check=False,
        )
    except FileNotFoundError:
        raise WorkspaceError("git 이 설치되어 있지 않습니다.") from None
    except subprocess.TimeoutExpired:
        raise WorkspaceError(f"git {args[0]} 이 {GIT_TIMEOUT_SEC}초 안에 끝나지 않았습니다.") from None
    if proc.returncode != 0:
        raise WorkspaceError(f"git {' '.join(args[:3])} 실패: {proc.stderr.strip()[:500]}")
    return proc.stdout


def git_repo_problem(repo: Path) -> str | None:
    """작업 공간을 만들 수 없는 이유. 문제가 없으면 None."""
    try:
        if git(repo, "rev-parse", "--is-inside-work-tree").strip() != "true":
            return f"git 작업 트리가 아닙니다: {repo}"
    except WorkspaceError:
        return f"git 저장소가 아닙니다: {repo}"
    try:
        git(repo, "rev-parse", "--verify", "HEAD")
    except WorkspaceError:
        return f"커밋이 하나도 없는 저장소입니다 (기준 커밋 필요): {repo}"
    return None


def branch_exists(repo: Path, branch: str) -> bool:
    try:
        git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
        return True
    except WorkspaceError:
        return False


def unique_branch(repo: Path, branch: str) -> str:
    """같은 이름의 브랜치가 있으면 -2, -3 … 을 붙인다 (기존 브랜치를 덮어쓰지 않는다)."""
    if not branch_exists(repo, branch):
        return branch
    n = 2
    while branch_exists(repo, f"{branch}-{n}"):
        n += 1
    return f"{branch}-{n}"


def ensure_workspace(repo: Path, run_dir: Path, branch: str) -> tuple[Workspace, bool]:
    """run_dir/workspace 를 열거나 새로 만든다. (작업 공간, 새로 만들었는지) 를 돌려준다."""
    meta = run_dir / META_FILE
    if meta.exists():
        data = json.loads(meta.read_text(encoding="utf-8"))
        ws = Workspace(path=Path(data["path"]), branch=data["branch"], base_commit=data["base_commit"])
        if not ws.path.is_dir():
            raise WorkspaceError(f"작업 공간이 사라졌습니다: {ws.path}")
        return ws, False

    problem = git_repo_problem(repo)
    if problem:
        raise WorkspaceError(problem)
    dest = run_dir / "workspace"
    if dest.exists():
        raise WorkspaceError(f"작업 공간 경로가 이미 있습니다: {dest}")
    base = git(repo, "rev-parse", "HEAD").strip()
    name = unique_branch(repo, branch)
    run_dir.mkdir(parents=True, exist_ok=True)
    git(repo, "worktree", "add", "-b", name, str(dest), base)
    ws = Workspace(path=dest.resolve(), branch=name, base_commit=base)
    meta.write_text(json.dumps({**asdict(ws), "path": str(ws.path)}, ensure_ascii=False, indent=2), encoding="utf-8")
    return ws, True


def commit_changes(ws: Workspace, message: str) -> str | None:
    """작업 공간의 변경을 모두 커밋하고 커밋 해시를 돌려준다. 변경이 없으면 None."""
    git(ws.path, "add", "-A")
    if not git(ws.path, "diff", "--cached", "--name-only").strip():
        return None
    # 대상 저장소의 pre-commit 훅은 에이전트 작업 브랜치에 적용하지 않는다 (검증은 이후 단계의 몫)
    git(ws.path, *COMMIT_IDENTITY, "commit", "--no-verify", "-q", "-m", message)
    return git(ws.path, "rev-parse", "HEAD").strip()


def cumulative_diff(ws: Workspace) -> str:
    """기준 커밋 대비 누적 변경 (이 실행에서 에이전트가 만든 전체 변경)."""
    return git(ws.path, "diff", "--no-color", "--find-renames", ws.base_commit, "HEAD")


def changed_files(ws: Workspace) -> list[str]:
    out = git(ws.path, "diff", "--name-status", "--find-renames", ws.base_commit, "HEAD")
    return [line for line in out.splitlines() if line.strip()]
