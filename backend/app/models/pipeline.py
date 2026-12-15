"""파이프라인 설정 모델 (SPEC.md 2장 FR-1, 4.1)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

RunnerType = Literal["mock", "claude_code", "codex"]
GateType = Literal["auto_pass", "command_check", "llm_review", "hybrid"]
ArtifactFormat = Literal["markdown", "diff", "json", "text"]

RUNNER_TYPES: tuple[str, ...] = ("mock", "claude_code", "codex")
MODEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._\-\[\]]{0,63}$"
"""Claude Code 모델 별칭(sonnet / opus / haiku) 또는 전체 모델 ID."""
EffortLevel = Literal["low", "medium", "high", "xhigh", "max"]
EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")


class _Strict(BaseModel):
    # 오타 난 키를 조용히 무시하지 않도록 정의되지 않은 필드는 거부한다.
    model_config = ConfigDict(extra="forbid")


class GateConfig(_Strict):
    type: GateType
    deterministic_commands: list[str] | None = None
    on_reject_target_stage_id: str | None = None
    max_retries: int = Field(default=2, ge=0)


class ArtifactSpec(_Strict):
    filename: str = Field(min_length=1)
    format: ArtifactFormat


class StageConfig(_Strict):
    id: str = Field(min_length=1)
    order: int = Field(ge=1)
    name: str = Field(min_length=1)
    agent_role: str = Field(min_length=1)
    runner: RunnerType | None = None
    model: str | None = Field(default=None, pattern=MODEL_PATTERN)
    """Claude Code 모델 (별칭 sonnet / opus / haiku 또는 전체 ID). 생략 시 Claude Code 기본 모델. Codex 는 무시."""
    effort: EffortLevel | None = None
    """Claude Code 노력 수준 (--effort). 생략 시 모델 기본값."""
    timeout_sec: int = Field(default=900, gt=0)
    prompt_template: str = Field(min_length=1)
    allowed_tools: list[str] = Field(default_factory=list)
    gate: GateConfig
    artifact: ArtifactSpec


class PipelineConfig(_Strict):
    pipeline_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    global_max_loopbacks: int = Field(default=3, ge=0)
    stages: list[StageConfig]

    def sorted_stages(self) -> list[StageConfig]:
        return sorted(self.stages, key=lambda s: s.order)

    def stage(self, stage_id: str) -> StageConfig:
        for s in self.stages:
            if s.id == stage_id:
                return s
        raise KeyError(f"단계 '{stage_id}' 가 파이프라인에 없습니다.")
