"""단일 단계 실행: 프롬프트 렌더링 → 실행기 호출 → 산출물 정리·검증 → 회차별 저장.

엔진(engine.py)은 이 함수를 단계마다 호출하고, 게이트 판정·루프백은 엔진이 담당한다.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from ..models.pipeline import RunnerType, StageConfig
from ..models.state import ArtifactVersion, LoopbackEvent, UsageStats
from ..storage.artifact_store import ArtifactStore
from .drawings import inspect_drawings
from .prompting import render_stage_prompt
from .runner import AgentRunner, EventCallback, RunnerError, RunnerEvent, StageContext, emit, get_runner
from .tool_policy import is_write_stage
from .workspace import Workspace, changed_files, commit_changes, cumulative_diff

_FENCE = re.compile(r"^\s*```[\w-]*\n(?P<body>.*)\n```\s*$", re.S)
_REQ_ID = re.compile(r"\bFR-\d+\b")


_FIRST_TITLE = re.compile(r"^# \S", re.M)


def normalize_content(content: str, fmt: str | None = None) -> str:
    """응답 전체가 코드펜스로 감싸져 있으면 벗겨낸다.

    Markdown 산출물은 첫 제목(# ) 앞에 붙은 에이전트의 말("이제 작성합니다" 등)을 잘라낸다.
    """
    text = content.strip()
    m = _FENCE.match(text)
    text = (m.group("body") if m else text).strip()
    if fmt == "markdown":
        title = _FIRST_TITLE.search(text)
        if title and title.start() > 0 and "```" not in text[: title.start()]:
            text = text[title.start() :]
    return text + "\n"


def check_artifact(stage: StageConfig, content: str) -> None:
    """형식별 최소 검증. 실패 시 RunnerError (실행 실패로 취급, 반려와 구분)."""
    if not content.strip():
        raise RunnerError(f"{stage.name}: 실행기가 빈 산출물을 반환했습니다.")
    if stage.artifact.format == "diff" and not content.startswith("diff --git"):
        raise RunnerError(f"{stage.name}: diff 산출물 형식이 아닙니다.")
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
    workspace: Workspace | None = None,
    intake_notes: str | None = None,
) -> ArtifactVersion:
    """파일을 수정하는 단계는 workspace(대상 저장소의 worktree)에서 실행한다.

    이때 실행기의 최종 응답은 작업 보고(notes)로, 실제 변경(git diff)은 산출물로 저장한다.
    """
    writes = is_write_stage(stage.allowed_tools)
    if writes:
        if workspace is None:
            raise RunnerError(f"{stage.name}: 파일을 수정하는 단계는 작업 공간(git worktree)이 필요합니다.")
        repo_path = workspace.path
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
        intake_notes=intake_notes,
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
        notes: str | None = None
        if writes:
            assert workspace is not None
            notes = normalize_content(result.content) if result.content.strip() else None
            commit = await asyncio.to_thread(
                commit_changes, workspace, f"[DevAgent] {stage.name} {attempt}차 ({run_id})"
            )
            if commit is None:
                raise RunnerError(f"{stage.name}: 실행기가 파일을 하나도 변경하지 않았습니다.")
            content = await asyncio.to_thread(cumulative_diff, workspace)
            files = await asyncio.to_thread(changed_files, workspace)
            await emit(
                on_event,
                RunnerEvent("log", f"[{stage.name}] 변경 커밋 {commit[:8]} · 누적 변경 파일 {len(files)}개"),
            )
        else:
            content = normalize_content(result.content, stage.artifact.format)
        check_artifact(stage, content)
    except RunnerError:
        # 실패한 회차도 프롬프트는 남겨 원인 분석이 가능하게 한다 (meta.json 이 없으므로 회차로 집계되지 않음).
        (work_dir / "prompt.md").write_text(prompt, encoding="utf-8")
        raise

    if stage.artifact.format == "markdown":
        drawings = inspect_drawings(content)
        if drawings.diagrams or drawings.mockups:
            await emit(
                on_event,
                RunnerEvent(
                    "log", f"[{stage.name}] 그림: 다이어그램 {drawings.diagrams}개 · 화면 시안 {drawings.mockups}개"
                ),
            )
        for warning in drawings.warnings:
            await emit(on_event, RunnerEvent("log", f"[{stage.name}] {warning}", level="warn"))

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
        notes=notes,
        usage=UsageStats.model_validate(result.meta["usage"]) if result.meta.get("usage") else None,
    )
    path = store.save(run_id, version, prompt=prompt)
    await emit(on_event, RunnerEvent("log", f"[{stage.name}] 산출물 저장: {path}"))
    return version
