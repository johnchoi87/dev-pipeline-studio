"""실행 상태 모델 (SPEC.md 4.3)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .pipeline import MODEL_PATTERN, ArtifactFormat, PipelineConfig, RunnerType

# FAILED: 실행기 오류·타임아웃 등 실행 실패 (게이트 반려 REJECTED 와 구분)
StageStatus = Literal["PENDING", "RUNNING", "REJECTED", "COMPLETED", "FAILED"]
RunStatus = Literal["PENDING", "RUNNING", "COMPLETED", "FAILED", "FAILED_MAX_RETRIES"]
AgentStatus = Literal["IDLE", "WORKING", "WAITING"]
Verdict = Literal["PASS", "REJECTED"]


def utcnow() -> datetime:
    return datetime.now(UTC)


class UsageStats(BaseModel):
    """실행기가 보고한 사용량. 토큰은 Claude Code 결과(usage) 기준, 비용은 Claude Code 가 계산한 추정치(USD)."""

    cost_usd: float = 0.0
    input_tokens: int = 0
    """캐시에 없던 입력 토큰."""
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    num_turns: int = 0
    duration_ms: int = 0
    models: list[str] = Field(default_factory=list)

    @property
    def total_input_tokens(self) -> int:
        return self.input_tokens + self.cache_write_tokens + self.cache_read_tokens

    def plus(self, other: UsageStats | None) -> UsageStats:
        if other is None:
            return self.model_copy()
        return UsageStats(
            cost_usd=round(self.cost_usd + other.cost_usd, 6),
            input_tokens=self.input_tokens + other.input_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            num_turns=self.num_turns + other.num_turns,
            duration_ms=self.duration_ms + other.duration_ms,
            models=self.models + [m for m in other.models if m not in self.models],
        )


def add_usage(base: UsageStats | None, extra: UsageStats) -> UsageStats:
    return extra.model_copy() if base is None else base.plus(extra)


def fmt_tokens(n: int) -> str:
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n / 1000:.0f}K" if n >= 1000 else str(n)


def usage_summary(u: UsageStats) -> str:
    cost = f"${u.cost_usd:.2f} · " if u.cost_usd else ""
    model = f" · {', '.join(u.models)}" if u.models else ""
    return (
        f"{cost}입력 {fmt_tokens(u.total_input_tokens)} (캐시 읽기 {fmt_tokens(u.cache_read_tokens)}) · "
        f"출력 {fmt_tokens(u.output_tokens)} · {u.num_turns}턴{model}"
    )


class StageExecutionState(BaseModel):
    status: StageStatus = "PENDING"
    attempts: int = 0
    reject_count: int = 0
    usage: UsageStats | None = None
    """이 단계의 모든 회차(실패 포함) 사용량 합계."""


class LoopbackEvent(BaseModel):
    loop_index: int
    from_stage_id: str
    from_stage_name: str
    to_stage_id: str
    to_stage_name: str
    reason: str
    timestamp: datetime = Field(default_factory=utcnow)


class AgentState(BaseModel):
    role: str
    status: AgentStatus = "WAITING"
    current_task: str | None = None
    active_tool: str | None = None
    runner: RunnerType | None = None


class ArtifactVersion(BaseModel):
    stage_id: str
    attempt: int
    filename: str
    format: ArtifactFormat
    content: str
    created_at: datetime = Field(default_factory=utcnow)
    runner: RunnerType
    feedback_applied: list[LoopbackEvent] = Field(default_factory=list)
    verdict: Verdict | None = None
    notes: str | None = None
    """산출물 외의 에이전트 보고 (예: 개발 단계의 작업 보고 Markdown — 산출물은 diff)."""
    usage: UsageStats | None = None
    """이 회차의 사용량."""


class RunState(BaseModel):
    run_id: str
    pipeline_id: str
    task_prompt: str
    repo_path: str
    branch_name: str
    runner: RunnerType = "mock"
    status: RunStatus = "PENDING"
    current_stage_id: str | None = None
    total_loopbacks: int = 0
    started_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    pipeline_snapshot: PipelineConfig
    stage_states: dict[str, StageExecutionState] = Field(default_factory=dict)
    loopback_history: list[LoopbackEvent] = Field(default_factory=list)
    agents: list[AgentState] = Field(default_factory=list)
    workspace_path: str | None = None
    """파일을 수정하는 단계용 작업 공간 (대상 저장소의 git worktree). 첫 쓰기 단계 직전에 생성."""
    base_commit: str | None = None
    intake_id: str | None = None
    """대화형 요건 정리로 요청을 만든 경우 그 세션 ID (질의응답 기록은 runs/<run_id>/intake.md)."""
    usage: UsageStats | None = None
    """실행 전체(모든 단계·회차) 사용량 합계. 요건 정리 대화는 포함하지 않는다."""


class LogLine(BaseModel):
    timestamp: datetime = Field(default_factory=utcnow)
    stage_id: str | None = None
    level: Literal["info", "warn", "error"] = "info"
    message: str


MAX_TASK_PROMPT_CHARS = 100_000


class StartRunRequest(BaseModel):
    """POST /api/runs 요청 본문."""

    task_prompt: str = Field(min_length=1, max_length=MAX_TASK_PROMPT_CHARS)
    repo_path: str = Field(min_length=1)
    runner: RunnerType = "mock"
    branch_name: str | None = None
    task_source_filename: str | None = Field(default=None, max_length=255)
    """요청 본문을 파일에서 불러온 경우 원본 파일명 (추적용)."""
    intake_id: str | None = None
    """대화형 요건 정리 세션에서 확정한 요청이면 그 세션 ID. 질의응답 기록이 분석 단계에 전달된다."""
    stage_models: dict[str, Annotated[str, Field(pattern=MODEL_PATTERN)]] = Field(default_factory=dict, max_length=20)
    """이번 실행에서만 단계 모델을 바꾼다 (예: {"design": "haiku"}). 파이프라인 설정 파일은 바꾸지 않는다."""


class RunSummary(BaseModel):
    run_id: str
    task_prompt: str
    status: RunStatus
    runner: RunnerType
    started_at: datetime
    total_loopbacks: int
