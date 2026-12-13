"""단일 단계 실행: 프롬프트 렌더링 → 실행기 호출 → 산출물 정리·검증 → 회차별 저장.

엔진(engine.py)은 이 함수를 단계마다 호출하고, 게이트 판정·루프백은 엔진이 담당한다.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..models.pipeline import RunnerType, StageConfig
from ..models.state import ArtifactVersion, LoopbackEvent
from ..storage.artifact_store import ArtifactStore
from .prompting import render_stage_prompt
from .runner import AgentRunner, EventCallback, RunnerError, RunnerEvent, StageContext, emit, get_runner

_FENCE = re.compile(r"^\s*```[\w-]*\n(?P<body>.*)\n```\s*$", re.S)
_REQ_ID = re.compile(r"\bFR-\d+\b")


def normalize_content(content: str) -> str:
    """응답 전체가 코드펜스로 감싸져 있으면 벗겨낸다."""
    text = content.strip()
    m = _FENCE.match(text)
    return (m.group("body") if m else text).strip() + "\n"


def check_artifact(stage: StageConfig, content: str) -> None:
    """형식별 최소 검증. 실패 시 RunnerError (실행 실패로 취급, 반려와 구분)."""
    if not content.strip():
        raise RunnerError(f"{stage.name}: 실행기가 빈 산출물을 반환했습니다.")
    if stage.artifact.format == "markdown" and not re.search(r"^#{1,3} ", content, re.M):
        raise RunnerError(f"{stage.name}: Markdown 산출물에 제목(#)이 없습니다. 응답 형식을 확인하세요.")


def missing_requirement_ids(content: str, upstream: dict[str, ArtifactVersion] | None) -> list[str]:
    """요구사항 분석 산출물(PRD)의 FR-n 중 content 에 한 번도 언급되지 않은 ID 목록."""
    prd = (upstream or {}).get("analysis")
    if prd is None:
        return []
    required = dict.fromkeys(_REQ_ID.findall(prd.content))  # 순서 유지 + 중복 제거
    mentioned = set(_REQ_ID.findall(content))
    return [rid for rid in required if rid not in mentioned]


async def execute_stage(
    *,
    run_id: str,
    stage: StageConfig,
    task_prompt: str,
    repo_path: Path,
    runner_name: RunnerType,
    store: ArtifactStore,
    feedback: list[LoopbackEvent] | None = None,
    upstream: dict[str, ArtifactVersion] | None = None,
    on_event: EventCallback | None = None,
    runner: AgentRunner | None = None,
) -> ArtifactVersion:
    repo_path = repo_path.expanduser().resolve()
    if not repo_path.is_dir():
        raise RunnerError(f"repo_path 가 디렉터리가 아닙니다: {repo_path}")

    feedback = list(feedback or [])
    upstream = dict(upstream or {})
    attempt = store.next_attempt(run_id, stage.id)
    previous = store.latest(run_id, stage.id)
    prompt = render_stage_prompt(
        stage,
        task_prompt=task_prompt,
        repo_path=repo_path,
        attempt=attempt,
        feedback=feedback,
        previous_artifact=previous,
        upstream=upstream,
    )
    work_dir = store.attempt_dir(run_id, stage.id, attempt)
    work_dir.mkdir(parents=True, exist_ok=True)

    runner = runner or get_runner(runner_name)
    ctx = StageContext(
        run_id=run_id,
        stage=stage,
        attempt=attempt,
        task_prompt=task_prompt,
        repo_path=repo_path,
        prompt=prompt,
        work_dir=work_dir,
        feedback=feedback,
        previous_artifact=previous,
        upstream=upstream,
    )
    await emit(on_event, RunnerEvent("log", f"[{stage.name}] {attempt}차 시도 시작 · runner={runner.name}"))
    if feedback:
        await emit(on_event, RunnerEvent("log", f"[{stage.name}] 누적 반려 피드백 {len(feedback)}건 주입"))

    try:
        result = await runner.run(ctx, on_event)
        content = normalize_content(result.content)
        check_artifact(stage, content)
    except RunnerError:
        # 실패한 회차도 프롬프트는 남겨 원인 분석이 가능하게 한다 (meta.json 이 없으므로 회차로 집계되지 않음).
        (work_dir / "prompt.md").write_text(prompt, encoding="utf-8")
        raise

    if stage.artifact.format == "markdown" and stage.id != "analysis":
        missing = missing_requirement_ids(content, upstream)
        if missing:
            await emit(
                on_event,
                RunnerEvent(
                    "log",
                    f"[{stage.name}] PRD 요구사항 중 산출물에 언급되지 않은 항목: {', '.join(missing)}",
                    level="warn",
                ),
            )

    version = ArtifactVersion(
        stage_id=stage.id,
        attempt=attempt,
        filename=stage.artifact.filename,
        format=stage.artifact.format,
        content=content,
        runner=runner.name,
        feedback_applied=feedback,
        verdict=None,
    )
    path = store.save(run_id, version, prompt=prompt)
    await emit(on_event, RunnerEvent("log", f"[{stage.name}] 산출물 저장: {path}"))
    return version
