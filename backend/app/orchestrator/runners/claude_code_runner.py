"""ClaudeCodeRunner: `claude -p` 헤드리스 실행 + stream-json 파싱."""

from __future__ import annotations

import json
import os
import shutil
from typing import Any

from ..runner import AgentRunner, EventCallback, RunnerError, RunnerEvent, RunnerResult, StageContext, emit
from ..tool_policy import claude_allowed_tools, claude_disallowed_tools
from ._proc import run_streaming


def _tool_detail(name: str, args: dict[str, Any]) -> str:
    for key in ("file_path", "path", "pattern", "command", "query"):
        if isinstance(args.get(key), str):
            val = args[key]
            return f"{name} {val[:160]}"
    return name


class ClaudeCodeRunner(AgentRunner):
    name = "claude_code"

    def __init__(self, executable: str | None = None, model: str | None = None):
        self.executable = executable or os.environ.get("CLAUDE_BIN") or shutil.which("claude") or "claude"
        self.model = model or os.environ.get("CLAUDE_MODEL")

    def build_command(self, ctx: StageContext) -> list[str]:
        cmd = [
            self.executable,
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",  # stream-json 출력에 필요
            "--no-session-persistence",
            # 허용 목록 밖의 도구는 묻지 않고 거부 (비대화형 실행에서 멈추지 않도록)
            "--permission-mode",
            "dontAsk",
        ]
        if self.model:
            cmd += ["--model", self.model]
        deny = claude_disallowed_tools(ctx.stage.allowed_tools)
        if deny:
            cmd += ["--disallowedTools", *deny]
        tools = claude_allowed_tools(ctx.stage.allowed_tools)
        if tools:
            # 가변 인자 옵션이므로 다른 옵션 뒤에 둔다. 프롬프트는 stdin 으로 전달.
            cmd += ["--allowedTools", *tools]
        return cmd

    async def run(self, ctx: StageContext, on_event: EventCallback | None = None) -> RunnerResult:
        cmd = self.build_command(ctx)
        final: dict[str, Any] | None = None
        last_text = ""

        async def on_line(line: str) -> None:
            nonlocal final, last_text
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                await emit(on_event, RunnerEvent("log", line[:300]))
                return
            etype = ev.get("type")
            if etype == "system" and ev.get("subtype") == "init":
                await emit(on_event, RunnerEvent("log", f"Claude Code 세션 시작 · model={ev.get('model', '?')}"))
            elif etype == "assistant":
                for item in (ev.get("message") or {}).get("content") or []:
                    if item.get("type") == "tool_use":
                        name = item.get("name", "tool")
                        detail = _tool_detail(name, item.get("input") or {})
                        await emit(on_event, RunnerEvent("tool", detail, tool=name))
                    elif item.get("type") == "text" and item.get("text", "").strip():
                        last_text = item["text"]
                        preview = last_text.strip().splitlines()[0][:160]
                        await emit(on_event, RunnerEvent("log", f"응답: {preview}"))
            elif etype == "user":
                # 도구 실행 결과. 권한 거부·실패를 로그로 드러낸다.
                for item in (ev.get("message") or {}).get("content") or []:
                    if isinstance(item, dict) and item.get("type") == "tool_result" and item.get("is_error"):
                        body = item.get("content")
                        if isinstance(body, list):
                            body = " ".join(str(b.get("text", "")) for b in body if isinstance(b, dict))
                        msg = f"도구 거부/실패: {str(body).strip()[:200]}"
                        await emit(on_event, RunnerEvent("log", msg, level="warn"))
            elif etype == "result":
                final = ev

        proc = await run_streaming(
            cmd,
            cwd=ctx.repo_path,
            stdin_text=ctx.prompt,
            timeout_sec=ctx.stage.timeout_sec,
            on_line=on_line,
        )

        if final is None:
            raise RunnerError(
                f"Claude Code 가 결과 없이 종료했습니다 (exit {proc.exit_code}). {proc.stderr_tail}".strip()
            )
        if final.get("is_error") or proc.exit_code != 0:
            detail = final.get("result") or final.get("subtype") or proc.stderr_tail
            raise RunnerError(f"Claude Code 실행 실패 (exit {proc.exit_code}): {str(detail)[:1000]}")

        content = final.get("result") or last_text
        meta = {
            k: final.get(k)
            for k in ("session_id", "num_turns", "duration_ms", "total_cost_usd")
            if final.get(k) is not None
        }
        meta["command"] = cmd
        return RunnerResult(content=content, exit_code=proc.exit_code, meta=meta)
