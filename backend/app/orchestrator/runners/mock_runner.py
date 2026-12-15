"""MockRunner: API 키·CLI 없이 플로우를 검증하기 위한 한국어 시나리오 산출물 생성기."""

from __future__ import annotations

import asyncio
import json
import os
import re

from ...models.state import LoopbackEvent, UsageStats, usage_summary
from ..runner import AgentRunner, EventCallback, RunnerEvent, RunnerResult, StageContext, emit
from ..tool_policy import is_write_stage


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


MOCK_SCREEN = """<style>
  body { margin: 0; font-family: sans-serif; background: #F4F5F7; color: #1B1F24; }
  .bar { background: #111418; color: #fff; padding: 14px 24px; font-weight: 700; }
  .card { margin: 20px 24px; background: #fff; border: 1px solid #E3E6EA; border-radius: 12px; padding: 16px 20px; }
  .new { outline: 2px dashed #F59E0B; outline-offset: 4px; position: relative; }
  .tag { position: absolute; top: -12px; right: 0; background: #F59E0B; color: #111418;
         font-size: 11px; font-weight: 700; padding: 1px 6px; border-radius: 4px; }
  input { height: 34px; width: 320px; border: 1px solid #CBD0D6; border-radius: 8px; padding: 0 10px; }
  table { width: 100%; border-collapse: collapse; margin-top: 14px; font-size: 14px; }
  td, th { text-align: left; padding: 8px; border-top: 1px solid #E3E6EA; }
</style>
<div class="bar">DevAgent Orchestrator</div>
<div class="card">
  <b>실행 이력</b>
  <div class="new" style="margin-top: 12px">
    <span class="tag">신규</span>
    <input placeholder="run_id 또는 요청 내용 검색"> <select><option>전체 상태</option></select>
  </div>
  <table>
    <tr><th>run_id</th><th>작업</th><th>상태</th></tr>
    <tr><td>run_20261214_001</td><td>주문 내역 CSV 내보내기</td><td>COMPLETED</td></tr>
    <tr><td>run_20261214_002</td><td>OAuth 토큰 암호화</td><td>RUNNING</td></tr>
  </table>
</div>"""
"""설계서 Mock 의 화면 시안 예시 (```mockup 블록 본문)."""


def _design_doc(ctx: StageContext) -> str:
    prd = ctx.upstream.get("analysis")
    req_ids = list(dict.fromkeys(re.findall(r"\bFR-\d+\b", prd.content))) if prd else []
    title = next((ln.strip() for ln in ctx.task_prompt.splitlines() if ln.strip()), "작업").lstrip("# ")
    tasks = "\n".join(f"- [ ] T-{i}. {rid} 구현 및 테스트 (관련: {rid})" for i, rid in enumerate(req_ids, 1))
    trace = "\n".join(
        f"| {rid} | 3. D-1, 4. 변경 상세 | T-{i} | test_{rid.lower().replace('-', '_')} |"
        for i, rid in enumerate(req_ids, 1)
    )
    prd_note = f"`{prd.filename}` {prd.attempt}차" if prd else "(PRD 없음)"
    return f"""# 설계서: {title}

> 기준 문서: {prd_note} · 시도 {ctx.attempt}차 · 생성: MockRunner

## 1. 개요
PRD의 요구사항을 기존 모듈 구조 안에서 구현한다. 새 의존성 없이 기존 관례(계층·오류 처리·테스트 방식)를 따른다.

## 2. 현재 구조
- (Mock) 저장소를 실제로 분석하지 않았다. 실제 설계는 Claude Code / Codex 실행기를 선택한다.

## 3. 설계 결정
| ID | 결정 | 검토한 대안 | 선택 이유 |
| --- | --- | --- | --- |
| D-1 | 기존 서비스 계층에 기능 추가 | 별도 모듈 신설 | 변경 범위 최소화 |

## 4. 변경 상세
| 파일 | 구분 | 변경 내용 |
| --- | --- | --- |
| (Mock) | 수정 | 실제 실행 시 파일별 변경이 나열된다 |

### 4.1 시스템 구성도
(Mock) 예시 그림이다. 초록색은 신규, 주황색은 변경 요소.

```mermaid
flowchart LR
  ui["대시보드 화면"]:::changed --> api["REST API"]:::changed
  api --> svc["검색 서비스"]:::new
  svc --> store[("실행 기록 저장소")]
  classDef new fill:#E7F6EC,stroke:#1F7A3D,stroke-width:2px
  classDef changed fill:#FFF4E0,stroke:#B45309,stroke-width:2px
```

### 4.2 화면 시안
(Mock) 예시 화면이다. 점선 영역이 새로 생기는 부분 (관련: {", ".join(req_ids[:2]) or "FR-1"}).

```mockup
{MOCK_SCREEN}
```

## 5. 인터페이스·데이터 변경
없음

## 6. 처리 흐름
```mermaid
sequenceDiagram
  participant U as 사용자
  participant A as REST API
  participant S as 검색 서비스
  U->>A: 검색 요청
  A->>S: 조건 검증 후 조회
  S-->>A: 결과 목록
  A-->>U: 200 응답 (오류 시 400)
```

## 7. 테스트 전략
| 테스트 | 위치 | 검증 내용 | 관련 요구사항 |
| --- | --- | --- | --- |
| 단위 테스트 | tests/ | 정상·예외 경로 | {", ".join(req_ids) or "-"} |

## 8. 구현 작업 순서
{tasks or "- [ ] T-1. 요청 기능 구현"}

## 9. 요구사항 추적표
| 요구사항 | 설계 반영 위치 | 구현 작업 | 테스트 |
| --- | --- | --- | --- |
{trace or "| - | - | - | - |"}

## 10. 리스크 및 미해결 사항
- (Mock) 실제 실행에서 확인 필요
{_feedback_md(ctx.feedback)}"""


MOCK_CHANGE_FILE = "DEVAGENT_MOCK_CHANGES.md"


def _apply_mock_change(ctx: StageContext) -> None:
    """쓰기 단계: 작업 공간에 실제 파일 변경을 만들어 diff·커밋 흐름을 검증할 수 있게 한다."""
    path = ctx.repo_path / MOCK_CHANGE_FILE
    old = path.read_text(encoding="utf-8") if path.exists() else "# DevAgent Mock 변경 기록\n\n"
    line = f"- {ctx.stage.name} {ctx.attempt}차: {ctx.task_prompt.strip().splitlines()[0][:80]}\n"
    path.write_text(old + line, encoding="utf-8")


def _dev_report(ctx: StageContext) -> str:
    return f"""# 개발 작업 보고

## 1. 구현 요약
(Mock) 실제 코드를 작성하지 않고 `{MOCK_CHANGE_FILE}` 에 변경 기록 한 줄을 추가했다. 시도 {ctx.attempt}차.

## 2. 변경 파일
| 파일 | 구분 | 내용 |
| --- | --- | --- |
| {MOCK_CHANGE_FILE} | {"신규" if ctx.attempt == 1 else "수정"} | Mock 변경 기록 |

## 3. 작업 체크리스트
- [x] T-1. (Mock) 변경 기록 추가

## 4. 테스트
- (Mock) 실행하지 않음

## 5. 설계와 달라진 점·미해결
- 없음
{_feedback_md(ctx.feedback)}"""


CONTENT_BUILDERS = {"analysis": _analysis_prd, "design": _design_doc, "dev": _dev_report}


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
        if is_write_stage(ctx.stage.allowed_tools):
            _apply_mock_change(ctx)
        builder = CONTENT_BUILDERS.get(ctx.stage.id, _generic)
        content = builder(ctx)
        # 화면 확인용 가상 사용량 (비용 0). 대략 한국어 2자 ≈ 1토큰으로 잡는다.
        usage = UsageStats(
            input_tokens=len(ctx.prompt) // 2,
            output_tokens=len(content) // 2,
            num_turns=len(ctx.stage.allowed_tools) + 1,
            models=["mock"],
        )
        await emit(on_event, RunnerEvent("usage", f"사용량(가상): {usage_summary(usage)}", usage=usage))
        return RunnerResult(content=content, meta={"simulated": True, "usage": usage.model_dump()})
