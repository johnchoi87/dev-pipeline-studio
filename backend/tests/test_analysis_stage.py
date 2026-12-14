"""요구사항 분석 단계 (MockRunner) — 렌더링·저장·회차·피드백 주입 검증."""

import pytest

from app.models.state import LoopbackEvent
from app.orchestrator.prompting import render_stage_prompt
from app.orchestrator.runner import RunnerError, resolve_runner
from app.orchestrator.runners.mock_runner import MockRunner
from app.orchestrator.stage_executor import execute_stage, normalize_content

TASK = "OAuth 리프레시 토큰 암호화 및 만료 예외 처리 추가"


def fb(i, reason):
    return LoopbackEvent(
        loop_index=i,
        from_stage_id="design",
        from_stage_name="설계",
        to_stage_id="analysis",
        to_stage_name="요구사항 분석",
        reason=reason,
    )


def test_prompt_renders_all_variables(config, repo):
    prompt = render_stage_prompt(
        config.stage("analysis"), task_prompt=TASK, repo_path=repo, attempt=1, feedback=[], previous_artifact=None
    )
    assert TASK in prompt and str(repo) in prompt and "PRD_spec.md" in prompt
    assert "{{" not in prompt
    assert "읽기 전용" in prompt


def test_resolve_runner_priority(config, monkeypatch):
    monkeypatch.setenv("DEVAGENT_ENABLE_CODEX", "1")
    dev = config.stage("dev").model_copy(update={"runner": "codex"})
    assert resolve_runner(config.stage("analysis"), "claude_code") == "claude_code"
    assert resolve_runner(dev, "claude_code") == "codex"  # 단계 지정 우선


async def test_first_attempt_saves_prd(config, store, repo):
    events = []
    runner = MockRunner(delay=0)
    v = await execute_stage(
        run_id="run_t1",
        stage=config.stage("analysis"),
        task_prompt=TASK,
        repo_path=repo,
        runner_name="mock",
        store=store,
        on_event=events.append,
        runner=runner,
    )
    assert v.attempt == 1 and v.runner == "mock" and v.format == "markdown"
    assert v.content.startswith("# 요구사항 정의서")
    d = store.attempt_dir("run_t1", "analysis", 1)
    assert (d / "PRD_spec.md").read_text(encoding="utf-8") == v.content
    assert (d / "prompt.md").exists() and (d / "meta.json").exists()
    assert any(e.kind == "tool" and e.tool == "repo_read" for e in events)
    assert store.load("run_t1", "analysis", 1) == v


async def test_second_attempt_injects_feedback_and_previous(config, store, repo):
    stage = config.stage("analysis")
    await execute_stage(
        run_id="run_t2",
        stage=stage,
        task_prompt=TASK,
        repo_path=repo,
        runner_name="mock",
        store=store,
        runner=MockRunner(delay=0),
    )
    runner = MockRunner(delay=0)
    feedback = [fb(1, "수용 기준이 측정 불가능함")]
    v2 = await execute_stage(
        run_id="run_t2",
        stage=stage,
        task_prompt=TASK,
        repo_path=repo,
        runner_name="mock",
        store=store,
        feedback=feedback,
        runner=runner,
    )
    assert v2.attempt == 2
    assert "수용 기준이 측정 불가능함" in runner.last_prompt
    assert "<previous_artifact>" in runner.last_prompt
    assert "반영한 반려 피드백" in v2.content
    assert [v.attempt for v in store.list_versions("run_t2", "analysis")] == [1, 2]
    assert store.load("run_t2", "analysis", 1).feedback_applied == []  # 1차는 덮어쓰지 않음


async def test_empty_output_is_runner_error_and_not_counted(config, store, repo):
    class Empty(MockRunner):
        async def run(self, ctx, on_event=None):
            r = await super().run(ctx, on_event)
            r.content = "   "
            return r

    with pytest.raises(RunnerError):
        await execute_stage(
            run_id="run_t3",
            stage=config.stage("analysis"),
            task_prompt=TASK,
            repo_path=repo,
            runner_name="mock",
            store=store,
            runner=Empty(delay=0),
        )
    assert store.attempts("run_t3", "analysis") == []
    assert (store.attempt_dir("run_t3", "analysis", 1) / "prompt.md").exists()


async def test_markdown_without_heading_rejected(config, store, repo):
    class NoHeading(MockRunner):
        async def run(self, ctx, on_event=None):
            r = await super().run(ctx, on_event)
            r.content = "그냥 텍스트"
            return r

    with pytest.raises(RunnerError, match="제목"):
        await execute_stage(
            run_id="run_t4",
            stage=config.stage("analysis"),
            task_prompt=TASK,
            repo_path=repo,
            runner_name="mock",
            store=store,
            runner=NoHeading(delay=0),
        )


def test_normalize_strips_whole_fence():
    assert normalize_content("```markdown\n# 제목\n본문\n```") == "# 제목\n본문\n"
    assert normalize_content("# 제목\n```py\nx\n```\n") == "# 제목\n```py\nx\n```\n"


async def test_invalid_repo_path(config, store, tmp_path):
    with pytest.raises(RunnerError, match="디렉터리"):
        await execute_stage(
            run_id="run_t5",
            stage=config.stage("analysis"),
            task_prompt=TASK,
            repo_path=tmp_path / "missing",
            runner_name="mock",
            store=store,
        )


def test_store_rejects_path_traversal(store):
    with pytest.raises(ValueError):
        store.stage_dir("../etc", "analysis")
