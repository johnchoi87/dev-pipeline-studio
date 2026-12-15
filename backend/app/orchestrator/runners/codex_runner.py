"""CodexRunner: `codex exec` 비대화형 실행 + JSONL 이벤트 파싱.

Codex 이벤트 스키마는 버전에 따라 달라질 수 있어 알려진 필드만 방어적으로 읽는다.
최종 응답은 `--output-last-message` 파일을 우선 사용한다.
"""

from __future__ import annotations

import json
import os
import shutil
from typing import Any

from ...models.state import UsageStats, usage_summary
from ..runner import AgentRunner, EventCallback, RunnerError, RunnerEvent, RunnerResult, StageContext, emit
from ..tool_policy import codex_sandbox
from ._proc import run_streaming

_TOOL_ITEM_TYPES = {
    "command_execution": "shell",
    "file_change": "file_write",
    "mcp_tool_call": "mcp",
    "web_search": "web_search",
}


def _item_of(ev: dict[str, Any]) -> dict[str, Any]:
    # 신규 포맷: {"type": "item.started", "item": {...}} / 구 포맷: {"msg": {"type": ...}}
    if isinstance(ev.get("item"), dict):
        return ev["item"]
    if isinstance(ev.get("msg"), dict):
        return ev["msg"]
    return {}


def codex_usage(usage: dict[str, Any]) -> UsageStats:
    """turn.completed 의 usage → UsageStats.

    Codex 는 비용을 알려 주지 않는다. cached_input_tokens 는 input_tokens 의 일부다.
    """

    def num(key: str) -> int:
        v = usage.get(key)
        return int(v) if isinstance(v, (int, float)) else 0

    cached = num("cached_input_tokens")
    return UsageStats(
        input_tokens=max(num("input_tokens") - cached, 0),
        cache_read_tokens=cached,
        output_tokens=num("output_tokens"),
        num_turns=1,
        models=["codex"],
    )


class CodexRunner(AgentRunner):
    name = "codex"

    def __init__(self, executable: str | None = None, model: str | None = None):
        self.executable = executable or os.environ.get("CODEX_BIN") or shutil.which("codex") or "codex"
        self.model = model or os.environ.get("CODEX_MODEL")

    def build_command(self, ctx: StageContext) -> list[str]:
        cmd = [
            self.executable,
            "exec",
            "--json",
            "--skip-git-repo-check",
            "--ephemeral",
            "--sandbox",
            codex_sandbox(ctx.stage.allowed_tools),
            "--cd",
            str(ctx.repo_path),
            "--output-last-message",
            str(ctx.work_dir / "codex_last_message.md"),
        ]
        if self.model:
            cmd += ["--model", self.model]
        cmd.append("-")  # 프롬프트는 stdin 으로
        return cmd

    async def run(self, ctx: StageContext, on_event: EventCallback | None = None) -> RunnerResult:
        ctx.work_dir.mkdir(parents=True, exist_ok=True)
        last_msg_file = ctx.work_dir / "codex_last_message.md"
        last_msg_file.unlink(missing_ok=True)
        cmd = self.build_command(ctx)
        last_agent_text = ""
        usage: dict[str, Any] = {}
        error_text: str | None = None

        async def on_line(line: str) -> None:
            nonlocal last_agent_text, usage, error_text
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                await emit(on_event, RunnerEvent("log", line[:300]))
                return
            etype = str(ev.get("type", ""))
            item = _item_of(ev)
            itype = str(item.get("type", ""))

            if etype in ("thread.started", "session_configured"):
                await emit(on_event, RunnerEvent("log", "Codex 세션 시작"))
            elif itype in _TOOL_ITEM_TYPES and etype != "item.completed":
                tool = _TOOL_ITEM_TYPES[itype]
                detail = item.get("command") or item.get("tool") or item.get("query") or ""
                if isinstance(detail, list):
                    detail = " ".join(map(str, detail))
                await emit(on_event, RunnerEvent("tool", f"{tool} {str(detail)[:160]}".strip(), tool=tool))
            elif itype in ("agent_message", "assistant_message") and item.get("text"):
                last_agent_text = item["text"]
                preview = last_agent_text.strip().splitlines()[0][:160] if last_agent_text.strip() else ""
                await emit(on_event, RunnerEvent("log", f"응답: {preview}"))
            elif etype == "turn.completed" and isinstance(ev.get("usage"), dict):
                usage = ev["usage"]
            elif etype in ("error", "turn.failed") or itype == "error":
                raw = ev.get("message") or item.get("message") or ev.get("error") or line
                if isinstance(raw, dict):  # turn.failed: {"error": {"message": ...}}
                    raw = raw.get("message") or json.dumps(raw, ensure_ascii=False)
                text = str(raw)[:1000]
                if text != error_text:  # error 와 turn.failed 가 같은 내용을 연달아 보내는 경우 한 번만 기록
                    await emit(on_event, RunnerEvent("log", f"Codex 오류: {text}", level="error"))
                error_text = text

        proc = await run_streaming(
            cmd,
            cwd=ctx.repo_path,
            stdin_text=ctx.prompt,
            timeout_sec=ctx.stage.timeout_sec,
            on_line=on_line,
        )
        if usage:
            stats = codex_usage(usage)
            await emit(on_event, RunnerEvent("usage", f"사용량: {usage_summary(stats)}", usage=stats))
        if proc.exit_code != 0:
            raise RunnerError(f"Codex 실행 실패 (exit {proc.exit_code}): {error_text or proc.stderr_tail}".strip())

        content = last_msg_file.read_text(encoding="utf-8") if last_msg_file.exists() else ""
        if not content.strip():
            content = last_agent_text
        return RunnerResult(content=content, exit_code=0, meta={"usage": usage, "command": cmd})
