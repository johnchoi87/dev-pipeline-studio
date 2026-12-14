"""개발 단계 — 작업 공간(git worktree), 변경 수집·커밋, 실행기 선택, 프롬프트."""

import pytest

from app.models.state import ArtifactVersion, LoopbackEvent
from app.orchestrator.prompting import render_stage_prompt
from app.orchestrator.runner import AgentRunner, RunnerError, RunnerResult, resolve_runner
from app.orchestrator.runners.mock_runner import MOCK_CHANGE_FILE, MockRunner
from app.orchestrator.stage_executor import execute_stage
from app.orchestrator.workspace import (
    WorkspaceError,
    commit_changes,
    cumulative_diff,
    ensure_workspace,
    git_repo_problem,
    unique_branch,
)

from .conftest import run_git

TASK = "hello 함수가 이름을 받아 인사하도록 변경"


def design_version() -> ArtifactVersion:
    return ArtifactVersion(
        stage_id="design",
        attempt=1,
        filename="architecture_design.md",
        format="markdown",
        content="# 설계서: 인사\n\n## 8. 구현 작업 순서\n- [ ] T-1. app.py hello(name) (관련: FR-1)\n",
        runner="mock",
    )


class EditingRunner(AgentRunner):
    """작업 공간의 app.py 를 고치고 작업 보고를 돌려주는 실행기."""

    name = "mock"

    def __init__(self, body: str | None = "def hello(name):\n    return f'hi {name}'\n"):
        self.body = body
        self.ctx = None

    async def run(self, ctx, on_event=None):
        self.ctx = ctx
        if self.body is not None:
            (ctx.repo_path / "app.py").write_text(self.body, encoding="utf-8")
        return RunnerResult(content="```markdown\n# 개발 작업 보고\n\n## 1. 구현 요약\nhello(name)\n```")


@pytest.fixture
def ws(git_repo, tmp_path):
    workspace, created = ensure_workspace(git_repo, tmp_path / "runs" / "run_x", "feature/greet")
    assert created
    return workspace


# ── 작업 공간 ────────────────────────────────────────────
def test_workspace_is_worktree_on_new_branch(git_repo, ws, tmp_path):
    assert ws.path == (tmp_path / "runs" / "run_x" / "workspace").resolve()
    assert ws.branch == "feature/greet"
    assert ws.base_commit == run_git(git_repo, "rev-parse", "HEAD").strip()
    assert run_git(ws.path, "rev-parse", "--abbrev-ref", "HEAD").strip() == "feature/greet"
    assert (ws.path / "app.py").exists()
    # 다시 열면 같은 작업 공간을 재사용
    again, created = ensure_workspace(git_repo, tmp_path / "runs" / "run_x", "ignored")
    assert not created and again == ws


def test_commit_and_cumulative_diff_keep_original_untouched(git_repo, ws):
    assert commit_changes(ws, "noop") is None  # 변경 없음
    (ws.path / "app.py").write_text("def hello(name):\n    return name\n", encoding="utf-8")
    (ws.path / "new.py").write_text("X = 1\n", encoding="utf-8")
    c1 = commit_changes(ws, "[DevAgent] 1")
    assert c1
    (ws.path / "new.py").write_text("X = 2\n", encoding="utf-8")
    commit_changes(ws, "[DevAgent] 2")
    diff = cumulative_diff(ws)
    assert "diff --git a/app.py b/app.py" in diff and "+X = 2" in diff and "+X = 1" not in diff
    assert run_git(git_repo, "status", "--porcelain") == ""  # 원본 작업 트리는 그대로
    assert (git_repo / "app.py").read_text() == "def hello():\n    return 'hi'\n"


def test_unique_branch_and_repo_problems(git_repo, tmp_path):
    run_git(git_repo, "branch", "feature/a")
    run_git(git_repo, "branch", "feature/a-2")
    assert unique_branch(git_repo, "feature/a") == "feature/a-3"
    assert unique_branch(git_repo, "feature/b") == "feature/b"

    plain = tmp_path / "plain"
    plain.mkdir()
    assert "git 저장소가 아닙니다" in git_repo_problem(plain)
    empty = tmp_path / "empty"
    empty.mkdir()
    run_git(empty, "init", "-q")
    assert "커밋이 하나도 없는" in git_repo_problem(empty)
    with pytest.raises(WorkspaceError):
        ensure_workspace(plain, tmp_path / "runs" / "run_y", "feature/x")


# ── 실행기 선택 ───────────────────────────────────────────
def test_mock_request_overrides_stage_runner(config, monkeypatch):
    monkeypatch.setenv("DEVAGENT_ENABLE_CODEX", "1")
    dev = config.stage("dev").model_copy(update={"runner": "codex"})
    assert resolve_runner(dev, "mock") == "mock"
    assert resolve_runner(dev, "claude_code") == "codex"
    assert resolve_runner(config.stage("analysis"), "codex") == "codex"


def test_codex_disabled_by_default(config, monkeypatch):
    from app.orchestrator.runner import detect_runners, enabled_runners

    monkeypatch.delenv("DEVAGENT_ENABLE_CODEX", raising=False)
    dev = config.stage("dev").model_copy(update={"runner": "codex"})
    assert enabled_runners() == ("mock", "claude_code")
    assert resolve_runner(dev, "claude_code") == "claude_code"  # 단계에 codex 가 남아 있어도 Claude Code 로
    assert resolve_runner(dev, "mock") == "mock"
    import asyncio

    assert [r["id"] for r in asyncio.run(detect_runners())] == ["mock", "claude_code"]


# ── 프롬프트 ──────────────────────────────────────────────
def test_dev_prompt_has_design_and_git_rules(config, ws):
    prompt = render_stage_prompt(
        config.stage("dev"),
        task_prompt=TASK,
        repo_path=ws.path,
        attempt=1,
        feedback=[],
        previous_artifact=None,
        upstream={"design": design_version()},
    )
    assert "{{" not in prompt and TASK in prompt and str(ws.path) in prompt
    assert '<artifact stage="design"' in prompt and "T-1. app.py hello(name)" in prompt
    assert "git commit" in prompt and "# 개발 작업 보고" in prompt


# ── 단계 실행 ─────────────────────────────────────────────
async def test_dev_stage_saves_diff_and_report(config, store, git_repo, ws):
    runner = EditingRunner()
    events = []
    v = await execute_stage(
        run_id="run_x",
        stage=config.stage("dev"),
        task_prompt=TASK,
        repo_path=git_repo,
        runner_name="mock",
        store=store,
        upstream={"design": design_version()},
        on_event=events.append,
        runner=runner,
        workspace=ws,
    )
    assert runner.ctx.repo_path == ws.path  # 원본이 아니라 작업 공간에서 실행
    assert v.filename == "changes.diff" and v.content.startswith("diff --git a/app.py b/app.py")
    assert "+    return f'hi {name}'" in v.content
    assert v.notes.startswith("# 개발 작업 보고")  # 코드펜스 제거
    assert store.load("run_x", "dev", 1).notes == v.notes
    assert any("변경 커밋" in e.message for e in events)
    assert run_git(ws.path, "log", "-1", "--format=%s").startswith("[DevAgent] 개발 1차 (run_x)")


async def test_dev_retry_builds_on_previous_attempt(config, store, git_repo, ws):
    runner = MockRunner(delay=0)
    common = dict(
        run_id="run_x",
        stage=config.stage("dev"),
        task_prompt=TASK,
        repo_path=git_repo,
        runner_name="mock",
        store=store,
        runner=runner,
        workspace=ws,
    )
    v1 = await execute_stage(**common)
    fb = LoopbackEvent(
        loop_index=1,
        from_stage_id="review",
        from_stage_name="개발검수",
        to_stage_id="dev",
        to_stage_name="개발",
        reason="예외 처리 누락",
    )
    v2 = await execute_stage(**common, feedback=[fb])
    assert (v1.attempt, v2.attempt) == (1, 2)
    assert "개발 1차" in v2.content and "개발 2차" in v2.content  # 기준 커밋 대비 누적 diff
    assert "예외 처리 누락" in v2.notes and "직전 1차 산출물" in runner.last_prompt
    assert len(run_git(ws.path, "log", "--format=%s", f"{ws.base_commit}..HEAD").splitlines()) == 2
    assert (ws.path / MOCK_CHANGE_FILE).exists()


async def test_dev_stage_without_changes_fails(config, store, git_repo, ws):
    with pytest.raises(RunnerError, match="변경하지 않았습니다"):
        await execute_stage(
            run_id="run_x",
            stage=config.stage("dev"),
            task_prompt=TASK,
            repo_path=git_repo,
            runner_name="mock",
            store=store,
            runner=EditingRunner(body=None),
            workspace=ws,
        )
    assert store.attempts("run_x", "dev") == []


async def test_write_stage_requires_workspace(config, store, git_repo):
    with pytest.raises(RunnerError, match="작업 공간"):
        await execute_stage(
            run_id="run_x",
            stage=config.stage("dev"),
            task_prompt=TASK,
            repo_path=git_repo,
            runner_name="mock",
            store=store,
            runner=EditingRunner(),
        )
    assert run_git(git_repo, "status", "--porcelain") == ""  # 원본은 건드리지 않음
