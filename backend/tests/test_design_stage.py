"""설계 단계 — PRD 주입, 요구사항 누락 점검, Mock 산출물 검증."""

from app.models.state import ArtifactVersion
from app.orchestrator.prompting import render_stage_prompt
from app.orchestrator.runner import AgentRunner, RunnerResult
from app.orchestrator.runners.mock_runner import MockRunner
from app.orchestrator.stage_executor import execute_stage, missing_requirement_ids

TASK = "OAuth 리프레시 토큰 암호화 및 만료 예외 처리 추가"
PRD = """# 요구사항 정의서 (PRD): 토큰 암호화

## 4. 기능 요구사항
| ID | 요구사항 | 수용 기준 | 근거 |
| --- | --- | --- | --- |
| FR-1 | 토큰 암호화 저장 | 평문 없음 | auth/token_store.py:42 |
| FR-2 | 만료 예외 분리 | 401 반환 | auth/refresh.py:10 |
| FR-3 | 키 회전 | 이전 키 복호화 | - |
"""


def prd_version(content: str = PRD) -> ArtifactVersion:
    return ArtifactVersion(
        stage_id="analysis", attempt=2, filename="PRD_spec.md", format="markdown", content=content, runner="mock"
    )


class FixedRunner(AgentRunner):
    """정해진 문서를 돌려주는 실행기."""

    name = "mock"

    def __init__(self, content: str):
        self.content = content
        self.ctx = None

    async def run(self, ctx, on_event=None):
        self.ctx = ctx
        return RunnerResult(content=self.content)


def test_design_prompt_embeds_prd_and_rules(config, repo):
    prompt = render_stage_prompt(
        config.stage("design"),
        task_prompt=TASK,
        repo_path=repo,
        attempt=1,
        feedback=[],
        previous_artifact=None,
        upstream={"analysis": prd_version()},
    )
    assert "{{" not in prompt
    assert TASK in prompt and str(repo) in prompt and "architecture_design.md" in prompt
    assert '<artifact stage="analysis" file="PRD_spec.md" attempt="2">' in prompt and "FR-3 | 키 회전" in prompt
    assert "읽기 전용" in prompt and "요구사항 추적표" in prompt


def test_missing_requirement_ids():
    up = {"analysis": prd_version()}
    assert missing_requirement_ids("FR-1, FR-2, FR-3 모두 반영", up) == []
    assert missing_requirement_ids("FR-2 만 언급", up) == ["FR-1", "FR-3"]
    assert missing_requirement_ids("FR-10 은 FR-1 이 아니다", {"analysis": prd_version("FR-1 FR-10")}) == []
    assert missing_requirement_ids("아무거나", {}) == []  # PRD 없음 → 점검하지 않음


async def test_mock_design_traces_every_prd_requirement(config, store, repo):
    events = []
    runner = MockRunner(delay=0)
    v = await execute_stage(
        run_id="run_d1",
        stage=config.stage("design"),
        task_prompt=TASK,
        repo_path=repo,
        runner_name="mock",
        store=store,
        upstream={"analysis": prd_version()},
        on_event=events.append,
        runner=runner,
    )
    assert v.filename == "architecture_design.md" and v.content.startswith(f"# 설계서: {TASK}")
    assert "## 9. 요구사항 추적표" in v.content
    assert missing_requirement_ids(v.content, {"analysis": prd_version()}) == []
    assert not any(e.level == "warn" for e in events)
    assert "PRD_spec.md" in runner.last_prompt


async def test_design_warns_when_requirement_missing(config, store, repo):
    events = []
    runner = FixedRunner("# 설계서: x\n\n## 9. 요구사항 추적표\n| FR-1 | ... |\n")
    v = await execute_stage(
        run_id="run_d2",
        stage=config.stage("design"),
        task_prompt=TASK,
        repo_path=repo,
        runner_name="mock",
        store=store,
        upstream={"analysis": prd_version()},
        on_event=events.append,
        runner=runner,
    )
    assert v.attempt == 1  # 경고만 남기고 저장은 한다
    warns = [e.message for e in events if e.level == "warn"]
    assert len(warns) == 1 and "FR-2, FR-3" in warns[0]
    assert runner.ctx.upstream["analysis"].attempt == 2


def test_cli_run_stage_feeds_previous_stage_artifact(tmp_path, repo, monkeypatch, capsys):
    from app.cli import main

    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("MOCK_RUNNER_DELAY", "0")
    base = ["--task", TASK, "--repo", str(repo), "--run-id", "run_cli"]
    assert main(["run-stage", "analysis", *base]) == 0
    assert main(["run-stage", "design", *base]) == 0
    assert "입력 산출물: analysis v1" in capsys.readouterr().out
    attempt = tmp_path / "runs" / "run_cli" / "artifacts" / "design" / "attempt_1"
    prd = (tmp_path / "runs" / "run_cli" / "artifacts" / "analysis" / "attempt_1" / "PRD_spec.md").read_text()
    assert prd in (attempt / "prompt.md").read_text()
    assert (attempt / "architecture_design.md").read_text().startswith("# 설계서")
