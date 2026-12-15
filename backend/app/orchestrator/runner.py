"""에이전트 실행기 공통 인터페이스 및 팩토리 (SPEC.md FR-5).

엔진·단계 실행기는 AgentRunner 만 호출하며, 어떤 실행기(mock / claude_code / codex)가
동작 중인지 알 필요가 없다.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import shutil
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ..models.pipeline import RunnerType, StageConfig
from ..models.state import ArtifactVersion, LoopbackEvent, UsageStats


@dataclass
class RunnerEvent:
    """실행 중 실시간으로 올라오는 이벤트. 엔진이 log_appended / 에이전트 카드 갱신으로 변환한다."""

    kind: Literal["log", "tool", "usage"]
    message: str
    tool: str | None = None
    level: Literal["info", "warn", "error"] = "info"
    usage: UsageStats | None = None
    """kind == "usage": 세션이 끝날 때(성공·실패 모두) 한 번 보고하는 사용량."""


EventCallback = Callable[[RunnerEvent], Awaitable[None] | None]


@dataclass
class StageContext:
    """실행기 입력 계약."""

    run_id: str
    stage: StageConfig
    attempt: int
    task_prompt: str
    repo_path: Path
    prompt: str
    """렌더링이 끝난 최종 프롬프트 (작업 요청·피드백·직전 산출물 포함)."""
    work_dir: Path
    """실행기가 임시 파일(예: codex 의 마지막 메시지)을 둘 수 있는 회차 전용 디렉터리."""
    feedback: list[LoopbackEvent] = field(default_factory=list)
    previous_artifact: ArtifactVersion | None = None
    upstream: dict[str, ArtifactVersion] = field(default_factory=dict)
    """앞 단계들의 최신 산출물 (stage_id → 버전). 프롬프트에도 이미 포함되어 있다."""


@dataclass
class RunnerResult:
    """실행기 출력 계약."""

    content: str
    exit_code: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


class RunnerError(RuntimeError):
    """실행 실패 (CLI 미설치, 비정상 종료, 빈 응답 등). 게이트 반려(REJECTED)와 구분된다."""


class RunnerTimeout(RunnerError):
    """단계 timeout_sec 초과."""


class AgentRunner(ABC):
    name: RunnerType

    @abstractmethod
    async def run(self, ctx: StageContext, on_event: EventCallback | None = None) -> RunnerResult: ...


async def emit(on_event: EventCallback | None, event: RunnerEvent) -> None:
    if on_event is None:
        return
    res = on_event(event)
    if inspect.isawaitable(res):
        await res


CODEX_ENV = "DEVAGENT_ENABLE_CODEX"


def codex_enabled() -> bool:
    """Codex 실행기는 기본으로 꺼 둔다. 환경변수 DEVAGENT_ENABLE_CODEX=1 로 켠다.

    꺼져 있으면 실행기 목록에 나오지 않고, 단계에 codex 가 지정되어 있어도 Claude Code 로 실행한다.
    """
    return os.environ.get(CODEX_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def enabled_runners() -> tuple[RunnerType, ...]:
    return ("mock", "claude_code", "codex") if codex_enabled() else ("mock", "claude_code")


def resolve_runner(stage: StageConfig, requested: RunnerType) -> RunnerType:
    """선택 우선순위: 단계 지정 > 실행 요청 (SPEC FR-5).

    단, 실행 요청이 mock 이면 모든 단계를 mock 으로 실행한다.
    Mock 은 "실제 LLM 을 쓰지 않는 시험 실행"이므로 단계 지정(예: 개발=codex)보다 우선한다.
    Codex 가 꺼져 있으면(codex_enabled) codex 대신 claude_code 로 실행한다.
    """
    if requested == "mock":
        return "mock"
    runner = stage.runner or requested
    if runner == "codex" and not codex_enabled():
        return "claude_code"
    return runner


def get_runner(name: RunnerType) -> AgentRunner:
    # 순환 import 방지를 위해 지연 import
    if name == "mock":
        from .runners.mock_runner import MockRunner

        return MockRunner()
    if name == "claude_code":
        from .runners.claude_code_runner import ClaudeCodeRunner

        return ClaudeCodeRunner()
    if name == "codex":
        from .runners.codex_runner import CodexRunner

        return CodexRunner()
    raise ValueError(f"알 수 없는 runner: {name}")


RUNNER_EXECUTABLES: dict[str, str] = {"claude_code": "claude", "codex": "codex"}
RUNNER_LABELS: dict[str, str] = {"mock": "Mock", "claude_code": "Claude Code", "codex": "Codex"}


async def _version_of(exe: str) -> str | None:
    try:
        proc = await asyncio.create_subprocess_exec(
            exe, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        return out.decode(errors="replace").strip().splitlines()[0] if out else None
    except (TimeoutError, OSError, IndexError):
        return None


async def detect_runners() -> list[dict[str, Any]]:
    """GET /api/runners 응답: 실행기별 설치 여부와 버전."""
    result: list[dict[str, Any]] = [
        {"id": "mock", "label": RUNNER_LABELS["mock"], "available": True, "version": "내장 시나리오"}
    ]
    for rid, exe in RUNNER_EXECUTABLES.items():
        if rid not in enabled_runners():
            continue
        path = shutil.which(exe)
        version = await _version_of(path) if path else None
        result.append({"id": rid, "label": RUNNER_LABELS[rid], "available": bool(path), "version": version})
    return result
