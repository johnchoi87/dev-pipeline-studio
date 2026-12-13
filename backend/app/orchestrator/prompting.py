"""단계 프롬프트 렌더링.

prompt_template 이 backend/ 기준 파일 경로이면 파일을 읽고, 아니면 인라인 지침으로 취급한다.
템플릿 변수는 {{변수}} 형식이며, 정의되지 않은 변수는 그대로 남긴다.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..config_loader import BACKEND_DIR
from ..models.pipeline import StageConfig
from ..models.state import ArtifactVersion, LoopbackEvent

MAX_EMBED_CHARS = 30_000


def load_template(stage: StageConfig) -> str:
    ref = stage.prompt_template
    if ref.endswith((".md", ".txt")):
        path = (BACKEND_DIR / ref).resolve()
        if not path.is_relative_to(BACKEND_DIR):
            raise ValueError(f"prompt_template 경로가 backend/ 밖을 가리킵니다: {ref}")
        if not path.exists():
            raise FileNotFoundError(f"프롬프트 템플릿을 찾을 수 없습니다: {path}")
        return path.read_text(encoding="utf-8")
    return ref


def _truncate(text: str) -> str:
    if len(text) <= MAX_EMBED_CHARS:
        return text
    return text[:MAX_EMBED_CHARS] + f"\n\n…(이하 {len(text) - MAX_EMBED_CHARS}자 생략)"


def feedback_section(feedback: list[LoopbackEvent]) -> str:
    if not feedback:
        return "(없음 — 최초 시도이거나 반려 이력이 없습니다.)"
    lines = [
        f"{i}. [Loop #{f.loop_index}] {f.from_stage_name} 단계가 반려: {f.reason}"
        for i, f in enumerate(feedback, start=1)
    ]
    return "\n".join(lines) + "\n\n위 지적사항을 모두 해소해야 합니다. 각 항목을 어떻게 반영했는지 산출물에 명시하세요."


def previous_artifact_section(prev: ArtifactVersion | None) -> str:
    if prev is None:
        return "(없음 — 최초 시도입니다.)"
    return (
        f"직전 {prev.attempt}차 산출물 (`{prev.filename}`). 처음부터 다시 쓰지 말고 이를 개선하세요.\n\n"
        f"<previous_artifact>\n{_truncate(prev.content)}\n</previous_artifact>"
    )


def upstream_section(upstream: dict[str, ArtifactVersion] | None) -> str:
    if not upstream:
        return "(없음)"
    parts = [
        f'<artifact stage="{sid}" file="{v.filename}" attempt="{v.attempt}">\n{_truncate(v.content)}\n</artifact>'
        for sid, v in upstream.items()
    ]
    return "\n\n".join(parts)


def render_stage_prompt(
    stage: StageConfig,
    *,
    task_prompt: str,
    repo_path: Path,
    attempt: int,
    feedback: list[LoopbackEvent],
    previous_artifact: ArtifactVersion | None,
    upstream: dict[str, ArtifactVersion] | None = None,
    intake_notes: str | None = None,
) -> str:
    values = {
        "task_prompt": task_prompt.strip(),
        "repo_path": str(repo_path),
        "attempt": str(attempt),
        "stage_name": stage.name,
        "agent_role": stage.agent_role,
        "artifact_filename": stage.artifact.filename,
        "artifact_format": stage.artifact.format,
        "feedback_section": feedback_section(feedback),
        "previous_artifact_section": previous_artifact_section(previous_artifact),
        "upstream_artifacts_section": upstream_section(upstream),
        "intake_section": (
            f"<intake_dialogue>\n{_truncate(intake_notes.strip())}\n</intake_dialogue>"
            if intake_notes and intake_notes.strip()
            else "(없음 — 사용자가 요청을 직접 입력했습니다.)"
        ),
    }
    template = load_template(stage)
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: values.get(m.group(1), m.group(0)), template)
