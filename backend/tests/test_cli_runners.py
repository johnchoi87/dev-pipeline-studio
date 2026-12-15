"""ClaudeCodeRunner / CodexRunner — 가짜 CLI 로 명령 구성·스트림 파싱·오류·타임아웃 검증 (사용량 소모 없음)."""

import json

import pytest

from app.orchestrator.runner import RunnerError, RunnerTimeout
from app.orchestrator.runners.claude_code_runner import ClaudeCodeRunner
from app.orchestrator.runners.codex_runner import CodexRunner
from app.orchestrator.stage_executor import execute_stage

TASK = "로그인 실패 횟수 제한 추가"

CLAUDE_OK = """
def out(o): print(json.dumps(o, ensure_ascii=False), flush=True)
out({"type": "system", "subtype": "init", "model": "fake-model"})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Grep", "input": {"pattern": "login"}}]}})
out({"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True, "content": "Permission to use Bash has been denied."}]}})
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "# 요구사항 정의서 (PRD): 로그인\\n\\n## 1. 요약\\n내용"}]}})
out({"type": "result", "subtype": "success", "is_error": False, "result": "# 요구사항 정의서 (PRD): 로그인\\n\\n## 1. 요약\\n내용", "num_turns": 3, "total_cost_usd": 0.01})
"""

CODEX_OK = """
argv = sys.argv[1:]
last = argv[argv.index('--output-last-message') + 1]
def out(o): print(json.dumps(o, ensure_ascii=False), flush=True)
out({"type": "thread.started", "thread_id": "t1"})
out({"type": "item.started", "item": {"id": "1", "type": "command_execution", "command": "rg -n login"}})
out({"type": "item.completed", "item": {"id": "1", "type": "command_execution", "command": "rg -n login", "exit_code": 0}})
out({"type": "item.completed", "item": {"id": "2", "type": "agent_message", "text": "# PRD\\n\\n## 1. 요약\\n코덱스"}})
out({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}})
open(last, 'w').write("# PRD\\n\\n## 1. 요약\\n코덱스")
"""


async def run_with(runner, config, store, repo, run_id="run_x", stage_id="analysis"):
    events = []
    v = await execute_stage(
        run_id=run_id,
        stage=config.stage(stage_id),
        task_prompt=TASK,
        repo_path=repo,
        runner_name=runner.name,
        store=store,
        on_event=events.append,
        runner=runner,
    )
    return v, events


async def test_claude_runner_success(config, store, repo, make_fake_cli):
    exe, log = make_fake_cli("claude", CLAUDE_OK)
    v, events = await run_with(ClaudeCodeRunner(executable=str(exe)), config, store, repo)
    call = json.loads(log.read_text())
    argv = call["argv"]
    assert argv[:3] == ["-p", "--output-format", "stream-json"]
    assert "--verbose" in argv and argv[argv.index("--permission-mode") + 1] == "dontAsk"
    tools = argv[argv.index("--allowedTools") + 1 :]
    assert set(tools) == {"Read", "Glob", "Grep"}  # repo_read + file_search, 쓰기 도구 없음
    deny = argv[argv.index("--disallowedTools") + 1 : argv.index("--allowedTools")]
    # 읽기 전용 단계는 쓰기·Bash 를, 모든 단계는 웹 도구를 명시적으로 거부
    assert set(deny) == {"Edit", "Write", "NotebookEdit", "Bash", "WebSearch", "WebFetch"}
    # 가벼운 세션 (사용자 MCP·플러그인·스킬 제외), 기본 설정의 분석 단계 모델은 sonnet
    assert {"--strict-mcp-config", "--disable-slash-commands"} <= set(argv)
    assert argv[argv.index("--setting-sources") + 1] == "project,local"
    assert argv[argv.index("--model") + 1] == "sonnet" and "--effort" not in argv
    assert TASK in call["prompt"] and call["cwd"] == str(repo.resolve())
    assert v.content.startswith("# 요구사항 정의서 (PRD): 로그인") and v.runner == "claude_code"
    assert any(e.kind == "tool" and e.tool == "Grep" for e in events)
    assert any(e.level == "warn" and "denied" in e.message for e in events)


async def test_claude_write_stage_gets_edit_tools(config, store, repo, make_fake_cli):
    exe, log = make_fake_cli("claude", CLAUDE_OK.replace("# 요구사항", "diff"))
    runner = ClaudeCodeRunner(executable=str(exe))
    from app.orchestrator.runner import StageContext

    ctx = StageContext(
        run_id="r", stage=config.stage("dev"), attempt=1, task_prompt=TASK, repo_path=repo, prompt="p", work_dir=repo
    )
    cmd = runner.build_command(ctx)
    tools = cmd[cmd.index("--allowedTools") + 1 :]
    assert "Edit" in tools and "Write" in tools and "Bash(git diff:*)" in tools
    deny = cmd[cmd.index("--disallowedTools") + 1 : cmd.index("--allowedTools")]
    assert deny == ["WebSearch", "WebFetch"]  # 쓰기 + git diff 허용 단계는 웹 도구만 거부


async def test_claude_error_result_raises(config, store, repo, make_fake_cli):
    exe, _ = make_fake_cli(
        "claude",
        """
print(json.dumps({"type": "result", "is_error": True, "result": "인증 필요"}), flush=True)
sys.exit(1)
""",
    )
    with pytest.raises(RunnerError, match="인증 필요"):
        await run_with(ClaudeCodeRunner(executable=str(exe)), config, store, repo)
    assert store.attempts("run_x", "analysis") == []


async def test_claude_no_result_raises(config, store, repo, make_fake_cli):
    exe, _ = make_fake_cli("claude", "sys.stderr.write('boom'); sys.exit(2)\n")
    with pytest.raises(RunnerError, match="boom"):
        await run_with(ClaudeCodeRunner(executable=str(exe)), config, store, repo)


async def test_timeout_kills_process(config, store, repo, make_fake_cli):
    exe, _ = make_fake_cli("claude", "time.sleep(30)\n")
    stage = config.stage("analysis").model_copy(update={"timeout_sec": 1})
    import time

    t0 = time.monotonic()
    with pytest.raises(RunnerTimeout):
        await execute_stage(
            run_id="run_to",
            stage=stage,
            task_prompt=TASK,
            repo_path=repo,
            runner_name="claude_code",
            store=store,
            runner=ClaudeCodeRunner(executable=str(exe)),
        )
    assert time.monotonic() - t0 < 5


async def test_missing_executable(config, store, repo, tmp_path):
    with pytest.raises(RunnerError, match="찾을 수 없습니다"):
        await run_with(ClaudeCodeRunner(executable=str(tmp_path / "nope")), config, store, repo)


async def test_codex_runner_success(config, store, repo, make_fake_cli):
    exe, log = make_fake_cli("codex", CODEX_OK)
    v, events = await run_with(CodexRunner(executable=str(exe)), config, store, repo)
    argv = json.loads(log.read_text())["argv"]
    assert argv[0] == "exec" and "--json" in argv and argv[-1] == "-"
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("--cd") + 1] == str(repo.resolve())
    assert v.content == "# PRD\n\n## 1. 요약\n코덱스\n" and v.runner == "codex"
    tool_events = [e for e in events if e.kind == "tool"]
    assert len(tool_events) == 1 and "rg -n login" in tool_events[0].message


async def test_codex_write_stage_sandbox(config, repo, make_fake_cli):
    from app.orchestrator.runner import StageContext

    ctx = StageContext(
        run_id="r", stage=config.stage("dev"), attempt=1, task_prompt=TASK, repo_path=repo, prompt="p", work_dir=repo
    )
    cmd = CodexRunner(executable="codex").build_command(ctx)
    assert cmd[cmd.index("--sandbox") + 1] == "workspace-write"


async def test_codex_fallback_to_agent_message(config, store, repo, make_fake_cli):
    exe, _ = make_fake_cli("codex", CODEX_OK.replace("open(last, 'w').write(", "(lambda *_: None)("))
    v, _ = await run_with(CodexRunner(executable=str(exe)), config, store, repo, run_id="run_fb")
    assert "코덱스" in v.content


async def test_codex_failure(config, store, repo, make_fake_cli):
    exe, _ = make_fake_cli(
        "codex",
        """
print(json.dumps({"type": "error", "message": "not logged in"}), flush=True)
sys.exit(1)
""",
    )
    with pytest.raises(RunnerError, match="not logged in"):
        await run_with(CodexRunner(executable=str(exe)), config, store, repo)


async def test_codex_auth_error_logged_once(config, repo, tmp_path, make_fake_cli):
    from app.orchestrator.runner import RunnerError, StageContext
    from app.orchestrator.runners.codex_runner import CodexRunner

    script, _ = make_fake_cli(
        "codex_auth",
        """
        msg = "Your access token could not be refreshed."
        print(json.dumps({"type": "error", "message": msg}), flush=True)
        print(json.dumps({"type": "turn.failed", "error": {"message": msg}}), flush=True)
        sys.exit(1)
        """,
    )
    ctx = StageContext(
        run_id="r",
        stage=config.stage("analysis"),
        attempt=1,
        task_prompt="t",
        repo_path=repo,
        prompt="p",
        work_dir=tmp_path / "w",
    )
    events = []
    with pytest.raises(RunnerError, match="access token could not be refreshed"):
        await CodexRunner(executable=str(script)).run(ctx, events.append)
    errors = [e.message for e in events if e.level == "error"]
    assert errors == ["Codex 오류: Your access token could not be refreshed."]
