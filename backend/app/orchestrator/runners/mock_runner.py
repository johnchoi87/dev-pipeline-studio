"""MockRunner: API 키·CLI 없이 플로우를 검증하기 위한 한국어 시나리오 산출물 생성기."""

from __future__ import annotations

import asyncio
import json
import os

from ...models.state import LoopbackEvent
from ..runner import AgentRunner, EventCallback, RunnerEvent, RunnerResult, StageContext, emit


def _feedback_md(feedback: list[LoopbackEvent]) -> str:
    if not feedback:
        return ""
    lines = "\n".join(f"- Loop #{f.loop_index} ({f.from_stage_name}): {f.reason} → 반영 완료" for f in feedback)
    return f"\n## 반영한 반려 피드백\n{lines}\n"


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line.strip() else ">" for line in text.strip().splitlines())


def _analysis_prd(ctx: StageContext) -> str:
    return f"""# 요구사항 정의서 (PRD)

> **작업 요청**
>
{_quote(ctx.task_prompt)}
>
> 대상 저장소: `{ctx.repo_path}` · 시도 {ctx.attempt}차 · 생성: MockRunner

## 1. 요약
요청된 변경의 목적과 범위를 정리하고, 이후 설계·개발 단계가 바로 착수할 수 있도록 수용 기준을 정의한다.

## 2. 배경 및 현재 상태
- (Mock) 저장소를 실제로 분석하지 않았다. 실제 분석은 Claude Code / Codex 실행기를 선택한다.

## 3. 범위
- **포함:** 위 작업 요청에 명시된 기능
- **제외:** 요청과 무관한 리팩터링, 인프라 변경

## 4. 기능 요구사항
| ID | 요구사항 | 수용 기준 |
| --- | --- | --- |
| FR-1 | 요청 기능의 핵심 동작 구현 | 정상 시나리오 테스트 통과 |
| FR-2 | 실패·예외 경로 처리 | 예외 시 명시적 오류 반환, 엣지 케이스 테스트 통과 |

## 5. 비기능 요구사항
- 기존 공개 API 하위 호환 유지
- 민감 정보는 평문으로 저장·로그 출력하지 않는다

## 6. 영향 범위
- (Mock) 실제 실행 시 관련 파일 경로가 나열된다.

## 7. 가정 및 확인 필요 사항
- [ ] 대상 브랜치와 배포 일정 확인

## 8. 수용 기준 체크리스트
- [ ] FR-1, FR-2 테스트 통과
- [ ] 보안 스캔 HIGH 이슈 0건
{_feedback_md(ctx.feedback)}"""


def _generic(ctx: StageContext) -> str:
    fmt = ctx.stage.artifact.format
    if fmt == "json":
        return json.dumps(
            {
                "stage": ctx.stage.id,
                "attempt": ctx.attempt,
                "verdict": "PASS",
                "summary": "MockRunner 기본 산출물",
                "feedback_applied": [f.reason for f in ctx.feedback],
            },
            ensure_ascii=False,
            indent=2,
        )
    if fmt == "diff":
        return (
            f"diff --git a/{ctx.stage.id}.txt b/{ctx.stage.id}.txt\n"
            f"--- a/{ctx.stage.id}.txt\n+++ b/{ctx.stage.id}.txt\n@@ -0,0 +1 @@\n"
            f"+{ctx.stage.name} {ctx.attempt}차 변경 (Mock)\n"
        )
    if fmt == "text":
        return f"[{ctx.stage.name}] {ctx.attempt}차 실행 로그 (Mock)\n작업: {ctx.task_prompt}\n"
    return f"# {ctx.stage.name} ({ctx.attempt}차, Mock)\n\n작업: {ctx.task_prompt}\n{_feedback_md(ctx.feedback)}"


CONTENT_BUILDERS = {"analysis": _analysis_prd}


class MockRunner(AgentRunner):
    name = "mock"

    def __init__(self, delay: float | None = None):
        self.delay = float(os.environ.get("MOCK_RUNNER_DELAY", "0.3")) if delay is None else delay
        self.last_prompt: str | None = None

    async def run(self, ctx: StageContext, on_event: EventCallback | None = None) -> RunnerResult:
        self.last_prompt = ctx.prompt
        await emit(on_event, RunnerEvent("log", f"MockRunner 시작 · 프롬프트 {len(ctx.prompt)}자"))
        for tool in ctx.stage.allowed_tools:
            if self.delay:
                await asyncio.sleep(self.delay)
            await emit(on_event, RunnerEvent("tool", f"{tool} (시뮬레이션)", tool=tool))
        builder = CONTENT_BUILDERS.get(ctx.stage.id, _generic)
        return RunnerResult(content=builder(ctx), meta={"simulated": True})
