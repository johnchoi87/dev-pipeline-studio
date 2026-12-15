"""대화형 요건 정리(intake) 세션 모델.

개발 요청을 실행하기 전에 에이전트가 질문하고 사용자가 답하며 요건을 다듬는다.
확정된 요건은 개발 요청(task_prompt)이 되고, 질의응답 기록은 요구사항 분석 단계에 함께 전달된다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from .pipeline import RunnerType
from .state import MAX_TASK_PROMPT_CHARS, UsageStats, utcnow

IntakeStatus = Literal["ACTIVE", "USED"]
"""ACTIVE: 대화 중 · USED: 이 요건으로 실행을 시작함 (더 이상 대화 불가)."""

MAX_REPLY_CHARS = 20_000


class IntakeQuestion(BaseModel):
    text: str
    options: list[str] = Field(default_factory=list)
    recommended: str | None = None


class IntakeMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    questions: list[IntakeQuestion] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    meta: dict[str, Any] = Field(default_factory=dict)
    """assistant: runner, tools_used(도구 호출 수), duration_ms, parse_error 등."""


class IntakeSession(BaseModel):
    intake_id: str
    repo_path: str
    runner: RunnerType
    initial_request: str
    status: IntakeStatus = "ACTIVE"
    messages: list[IntakeMessage] = Field(default_factory=list)
    draft: str = ""
    """정리된 요건 (Markdown). 매 턴 에이전트가 전체를 갱신한다."""
    open_items: list[str] = Field(default_factory=list)
    """아직 정해지지 않은 사항."""
    repo_findings: list[str] = Field(default_factory=list)
    """첫 턴에 저장소를 살펴보고 얻은 사실. 이후 턴은 저장소를 다시 읽지 않고 이것을 참고한다."""
    ready: bool = False
    """에이전트가 더 물을 것이 없다고 판단함."""
    run_id: str | None = None
    usage: UsageStats | None = None
    """대화 전체 사용량 합계 (턴별 사용량은 assistant 메시지 meta.usage)."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def turns(self) -> int:
        return sum(1 for m in self.messages if m.role == "assistant")


class StartIntakeRequest(BaseModel):
    """POST /api/intake 요청 본문."""

    request: str = Field(min_length=1, max_length=MAX_TASK_PROMPT_CHARS)
    repo_path: str = Field(min_length=1)
    runner: RunnerType = "mock"


class IntakeReplyRequest(BaseModel):
    """POST /api/intake/{id}/messages 요청 본문."""

    text: str = Field(min_length=1, max_length=MAX_REPLY_CHARS)
    draft: str | None = Field(default=None, max_length=MAX_TASK_PROMPT_CHARS)
    """사용자가 정리된 요건을 직접 고쳤으면 그 내용. 에이전트는 이를 이어받아 갱신한다."""


class IntakeWrapUpRequest(BaseModel):
    """POST /api/intake/{id}/wrap-up 요청 본문 (선택)."""

    draft: str | None = Field(default=None, max_length=MAX_TASK_PROMPT_CHARS)
