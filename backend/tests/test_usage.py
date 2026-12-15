"""사용량 기록 · 가벼운 세션 · 단계별 모델 지정."""

import json

import pytest

from app.models.state import UsageStats, usage_summary
from app.orchestrator.runner import RunnerError, StageContext
from app.orchestrator.runners.claude_code_runner import ClaudeCodeRunner, usage_from_result
from app.orchestrator.runners.codex_runner import codex_usage
from app.orchestrator.stage_executor import execute_stage

TASK = "로그인 실패 횟수 제한 추가"

RESULT = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "# 요구사항 정의서 (PRD): 로그인\n\n## 1. 요약\n내용",
    "num_turns": 12,
    "duration_ms": 65000,
    "total_cost_usd": 0.4213,
    "usage": {
        "input_tokens": 40,
        "cache_creation_input_tokens": 20000,
        "cache_read_input_tokens": 310000,
        "output_tokens": 5200,
    },
    "modelUsage": {"claude-sonnet-5-5": {}},
}


def fake_body(result: dict, exit_code: int = 0) -> str:
    return f"print({json.dumps(result, ensure_ascii=False)!r}, flush=True)\nsys.exit({exit_code})\n"


def test_usage_from_result_and_summary():
    u = usage_from_result(RESULT)
    assert u.cost_usd == pytest.approx(0.4213)
    assert (u.input_tokens, u.cache_write_tokens, u.cache_read_tokens, u.output_tokens) == (40, 20000, 310000, 5200)
    assert u.total_input_tokens == 330040 and u.num_turns == 12 and u.models == ["claude-sonnet-5-5"]
    assert usage_summary(u) == "$0.42 · 입력 330K (캐시 읽기 310K) · 출력 5K · 12턴 · claude-sonnet-5-5"
    total = u.plus(UsageStats(cost_usd=0.1, output_tokens=800, num_turns=3, models=["claude-opus-5-5"]))
    assert total.output_tokens == 6000 and total.num_turns == 15
    assert total.models == ["claude-sonnet-5-5", "claude-opus-5-5"]


def test_codex_usage_splits_cached_tokens():
    u = codex_usage({"input_tokens": 1000, "cached_input_tokens": 700, "output_tokens": 50})
    assert (u.input_tokens, u.cache_read_tokens, u.output_tokens, u.cost_usd) == (300, 700, 50, 0.0)


async def test_claude_usage_saved_on_artifact_and_reported(config, store, repo, make_fake_cli):
    exe, _ = make_fake_cli("claude", fake_body(RESULT))
    events = []
    v = await execute_stage(
        run_id="run_u",
        stage=config.stage("analysis"),
        task_prompt=TASK,
        repo_path=repo,
        runner_name="claude_code",
        store=store,
        on_event=events.append,
        runner=ClaudeCodeRunner(executable=str(exe)),
    )
    assert v.usage is not None and v.usage.cache_read_tokens == 310000
    usage_events = [e for e in events if e.kind == "usage"]
    assert len(usage_events) == 1 and usage_events[0].message.startswith("사용량: $0.42")
    meta = json.loads((store.attempt_dir("run_u", "analysis", 1) / "meta.json").read_text(encoding="utf-8"))
    assert meta["usage"]["output_tokens"] == 5200


async def test_failed_session_still_reports_usage(config, repo, tmp_path, make_fake_cli):
    failed = {**RESULT, "is_error": True, "subtype": "error_during_execution", "result": "You've hit your limit"}
    exe, _ = make_fake_cli("claude", fake_body(failed, exit_code=1))
    events = []
    ctx = StageContext(
        run_id="r",
        stage=config.stage("analysis"),
        attempt=1,
        task_prompt=TASK,
        repo_path=repo,
        prompt="p",
        work_dir=tmp_path,
    )
    with pytest.raises(RunnerError, match="limit"):
        await ClaudeCodeRunner(executable=str(exe)).run(ctx, events.append)
    assert [e.usage.output_tokens for e in events if e.kind == "usage"] == [5200]


def test_stage_model_and_effort_flags(config, repo, tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_MODEL", raising=False)
    stage = config.stage("analysis").model_copy(update={"model": "sonnet", "effort": "medium"})
    ctx = StageContext(
        run_id="r", stage=stage, attempt=1, task_prompt=TASK, repo_path=repo, prompt="p", work_dir=tmp_path
    )
    cmd = ClaudeCodeRunner(executable="claude").build_command(ctx)
    assert cmd[cmd.index("--model") + 1] == "sonnet" and cmd[cmd.index("--effort") + 1] == "medium"
    # 단계 지정이 없으면 CLAUDE_MODEL 환경변수
    monkeypatch.setenv("CLAUDE_MODEL", "opus")
    plain = ctx.__class__(**{**ctx.__dict__, "stage": config.stage("verify")})
    cmd = ClaudeCodeRunner(executable="claude").build_command(plain)
    assert cmd[cmd.index("--model") + 1] == "opus" and "--effort" not in cmd


def test_lean_flags_can_be_turned_off(config, repo, tmp_path, monkeypatch):
    ctx = StageContext(
        run_id="r",
        stage=config.stage("analysis"),
        attempt=1,
        task_prompt=TASK,
        repo_path=repo,
        prompt="p",
        work_dir=tmp_path,
    )
    assert "--strict-mcp-config" in ClaudeCodeRunner(executable="claude").build_command(ctx)
    monkeypatch.setenv("DEVAGENT_CLAUDE_LEAN", "0")
    cmd = ClaudeCodeRunner(executable="claude").build_command(ctx)
    assert "--strict-mcp-config" not in cmd and "--setting-sources" not in cmd


def test_default_config_models(config):
    assert config.stage("analysis").model == "sonnet" and config.stage("design").model == "sonnet"
    assert config.stage("dev").model == "opus"


@pytest.mark.parametrize("bad", ["sonnet; rm -rf /", "", "-x", "a" * 80])
def test_invalid_model_rejected(bad):
    from app.config_loader import DEFAULT_CONFIG_PATH, ConfigValidationError, validate_config

    raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    raw["stages"][0]["model"] = bad
    with pytest.raises(ConfigValidationError):
        validate_config(raw)
