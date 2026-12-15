"""대화형 요건 정리(intake) 세션 관리.

한 턴 = 사용자 메시지 1개 → 에이전트 응답 1개 (메시지·질문·정리된 요건 전체·미정 사항).
- 질문 횟수 제한은 없다. 에이전트가 ready 를 알리거나 사용자가 "이제 정리해 줘"(wrap_up)로 끝낸다.
- 첫 턴만 저장소를 읽고(repo_findings 로 요약), 이후 턴은 저장소를 다시 읽지 않는다.
- 대화가 길어져도 프롬프트 크기가 일정하도록 정리된 요건 + 최근 대화만 넘긴다.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config_loader import ConfigValidationError, load_config
from ..models.intake import IntakeMessage, IntakeQuestion, IntakeSession
from ..models.pipeline import ArtifactSpec, GateConfig, RunnerType, StageConfig
from ..models.state import UsageStats, add_usage, utcnow
from ..storage.artifact_store import _check_id
from .prompting import load_template
from .runner import AgentRunner, RunnerError, RunnerEvent, StageContext, get_runner

PROMPT_TEMPLATE = "prompts/00_intake.md"
RECENT_MESSAGES = 6
"""프롬프트에 그대로 넣는 최근 메시지 수. 그 이전 대화는 정리된 요건에 반영되어 있다고 본다."""
FIRST_TURN_TIMEOUT = 600
LATER_TURN_TIMEOUT = 240
MAX_QUESTIONS = 3

TURN_FIRST = (
    "처음 요청을 읽고, 관련된 저장소 코드를 **빠르게** 살펴본 뒤(핵심 파일 위주, 깊게 파지 않음) "
    "확인한 사실을 repo_findings 에 남기고, 정리된 요건 초안과 첫 질문을 만드세요."
)
TURN_REPLY = (
    "사용자의 마지막 답변을 정리된 요건에 반영하고, 아직 정해야 할 것이 있으면 이어서 질문하세요. "
    "**이번 턴에는 저장소를 다시 읽지 말고** 위의 '확인한 사실'만 참고하세요."
)
TURN_WRAP_UP = (
    "사용자가 대화를 마무리하자고 했습니다. **더 질문하지 말고**(questions 는 빈 배열) 지금까지의 내용으로 "
    "정리된 요건을 완성하세요. 답을 듣지 못한 것은 open_items 에 남기고 ready 는 true 로 합니다. "
    "저장소를 다시 읽지 마세요."
)


class IntakeError(ValueError):
    """사용자 입력 오류 → HTTP 400."""


class IntakeNotFound(KeyError):
    pass


class IntakeBusy(RuntimeError):
    """이미 응답을 만드는 중 → HTTP 409."""


def intake_stage(first_turn: bool, base: StageConfig | None = None) -> StageConfig:
    """실행기 재사용을 위한 가상 단계 설정. 첫 턴만 저장소 읽기 도구를 허용한다.

    base: 파이프라인의 첫 단계(요구사항 분석). 요건 정리는 그 앞 단계이므로 같은 모델·노력 수준을 쓴다.
    """
    return StageConfig(
        model=base.model if base else None,
        effort=base.effort if base else None,
        id="intake",
        order=1,
        name="요건 정리",
        agent_role="Intake-Analyst",
        timeout_sec=FIRST_TURN_TIMEOUT if first_turn else LATER_TURN_TIMEOUT,
        prompt_template=PROMPT_TEMPLATE,
        allowed_tools=["repo_read", "file_search"] if first_turn else [],
        gate=GateConfig(type="auto_pass"),
        artifact=ArtifactSpec(filename="intake.json", format="json"),
    )


# ── 프롬프트 ───────────────────────────────────────────────
def _bullets(items: list[str], empty: str) -> str:
    return "\n".join(f"- {x}" for x in items) if items else empty


def format_message(m: IntakeMessage) -> str:
    who = "사용자" if m.role == "user" else "에이전트"
    lines = [f"**{who}:** {m.text.strip()}"]
    if m.meta.get("draft_edited"):
        lines.append("  - (사용자가 정리된 요건을 직접 수정함 — 위 '현재 정리된 요건'이 수정본)")
    for i, q in enumerate(m.questions, start=1):
        opts = f" (선택지: {' / '.join(q.options)})" if q.options else ""
        lines.append(f"  - 질문 {i}. {q.text}{opts}")
    return "\n".join(lines)


def recent_dialogue(session: IntakeSession) -> str:
    msgs = session.messages[-RECENT_MESSAGES:]
    skipped = len(session.messages) - len(msgs)
    head = f"(이전 대화 {skipped}건은 위 정리된 요건에 반영되어 있습니다.)\n\n" if skipped else ""
    return head + "\n\n".join(format_message(m) for m in msgs)


def render_intake_prompt(session: IntakeSession, mode: str) -> str:
    instruction = {"first": TURN_FIRST, "reply": TURN_REPLY, "wrap_up": TURN_WRAP_UP}[mode]
    values = {
        "turn_index": str(session.turns + 1),
        "turn_instruction": instruction,
        "initial_request": session.initial_request.strip(),
        "repo_path": session.repo_path,
        "repo_findings": _bullets(session.repo_findings, "(아직 없음)"),
        "draft": session.draft.strip() or "(아직 없음)",
        "open_items": _bullets(session.open_items, "(없음)"),
        "recent_dialogue": recent_dialogue(session),
    }
    template = load_template(intake_stage(mode == "first"))
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: values.get(m.group(1), m.group(0)), template)


# ── 응답 해석 ──────────────────────────────────────────────
def _extract_json(text: str) -> dict[str, Any] | None:
    body = text.strip()
    fence = re.match(r"^```[\w-]*\n(.*)\n```$", body, re.S)
    if fence:
        body = fence.group(1).strip()
    for candidate in (body, body[body.find("{") : body.rfind("}") + 1] if "{" in body else ""):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if str(x).strip()]


def parse_turn(text: str) -> dict[str, Any]:
    """에이전트 응답(JSON)을 해석한다. JSON 이 아니면 전체를 메시지로 취급한다 (parse_error=True)."""
    data = _extract_json(text)
    if data is None:
        return {"message": text.strip(), "questions": [], "parse_error": True}
    questions: list[IntakeQuestion] = []
    for q in data.get("questions") or []:
        if isinstance(q, str) and q.strip():
            questions.append(IntakeQuestion(text=q.strip()))
        elif isinstance(q, dict) and str(q.get("text", "")).strip():
            options = _str_list(q.get("options"))
            rec = q.get("recommended")
            rec = str(rec).strip() if rec else None
            if rec not in options:
                rec = None
            questions.append(IntakeQuestion(text=str(q["text"]).strip(), options=options, recommended=rec))
    out: dict[str, Any] = {
        "message": str(data.get("message") or "").strip(),
        "questions": questions[:MAX_QUESTIONS],
        "ready": bool(data.get("ready")),
        "parse_error": False,
    }
    if isinstance(data.get("draft"), str) and data["draft"].strip():
        out["draft"] = data["draft"].strip()
    if "open_items" in data:
        out["open_items"] = _str_list(data.get("open_items"))
    out["repo_findings"] = _str_list(data.get("repo_findings"))
    return out


# ── Mock 시나리오 (실제 LLM 없이 흐름 확인용) ──────────────────
MOCK_SCRIPT: list[tuple[str, list[IntakeQuestion]]] = [
    (
        "(Mock) 저장소를 실제로 읽지는 않았습니다. 요청 내용을 기준으로 먼저 두 가지를 확인할게요.",
        [
            IntakeQuestion(text="이번 변경의 범위는?", options=["기존 기능 수정", "새 기능 추가", "둘 다"]),
            IntakeQuestion(
                text="완료를 어떻게 확인할까요?",
                options=["자동 테스트 추가", "수동 확인 절차", "둘 다"],
                recommended="자동 테스트 추가",
            ),
        ],
    ),
    (
        "답변을 요건에 반영했습니다. 호환성과 제약도 정해 주세요.",
        [
            IntakeQuestion(
                text="기존 동작과의 호환성은?",
                options=["기존 동작 유지 (하위 호환)", "바뀌어도 됨"],
                recommended="기존 동작 유지 (하위 호환)",
            ),
            IntakeQuestion(text="특히 신경 쓸 제약이 있나요?", options=["성능", "보안", "특별히 없음"]),
        ],
    ),
]


def _answer_lines(messages: list[IntakeMessage]) -> list[str]:
    return [
        line.strip()
        for m in messages
        if m.role == "user" and m.meta.get("mode") != "wrap_up"
        for line in m.text.splitlines()
        if line.strip()
    ]


def _mock_draft(session: IntakeSession) -> str:
    # 사용자가 직접 고친 요건이 있으면 그것을 이어받고, 함께 보낸 답변과 그 뒤 답변만 덧붙인다
    edited = [i for i, m in enumerate(session.messages) if isinstance(m.meta.get("edited_draft"), str)]
    if edited:
        base = session.messages[edited[-1]].meta["edited_draft"]
        later = _answer_lines(session.messages[edited[-1] :])
        if not later:
            return base
        return base.rstrip() + "\n\n## 추가로 확인된 사항\n" + "\n".join(f"- {x}" for x in later) + "\n"
    title = session.initial_request.strip().splitlines()[0].lstrip("# ").strip()[:80] or "개발 요청"
    answers = _answer_lines(session.messages[1:])
    decided = "\n".join(f"- {a}" for a in answers) or "- (아직 없음)"
    return (
        f"# {title}\n\n## 목적\n{session.initial_request.strip()}\n\n"
        f"## 범위\n- 포함: 위 요청에 명시된 기능\n- 제외: 요청과 무관한 리팩터링\n\n"
        f"## 확인된 사항\n{decided}\n\n## 수용 기준\n- 확인된 사항이 모두 반영된다\n- 기존 테스트가 모두 통과한다\n"
    )


def mock_turn(session: IntakeSession, mode: str) -> dict[str, Any]:
    idx = session.turns
    if mode == "wrap_up" or idx >= len(MOCK_SCRIPT):
        last = next((m for m in reversed(session.messages) if m.role == "assistant"), None)
        # 마무리 요청 직전에 받은 질문은 답을 듣지 못했으므로 미정으로 남긴다
        unanswered = [q.text for q in last.questions] if (mode == "wrap_up" and last) else []
        msg = (
            "대화를 마무리하고 요건을 정리했습니다."
            if mode == "wrap_up"
            else "더 확인할 내용이 없습니다. 오른쪽 요건을 확인하고 확정하세요."
        )
        return {"message": msg, "questions": [], "draft": _mock_draft(session), "open_items": unanswered, "ready": True}
    message, questions = MOCK_SCRIPT[idx]
    return {
        "message": message,
        "questions": questions,
        "draft": _mock_draft(session),
        "open_items": [q.text for q in questions],
        "repo_findings": ["(Mock) 저장소를 읽지 않음"] if idx == 0 else [],
        "ready": False,
    }


# ── 세션 관리 ──────────────────────────────────────────────
class IntakeManager:
    def __init__(self, root: Path, *, runner_factory=get_runner, config_path: Path | None = None):
        self.root = root
        self.config_path = config_path
        self.sessions: dict[str, IntakeSession] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._runner_factory = runner_factory

    def _first_stage(self) -> StageConfig | None:
        if self.config_path is None:
            return None
        try:
            return load_config(self.config_path).sorted_stages()[0]
        except (ConfigValidationError, OSError, ValueError, IndexError):
            return None

    def _path(self, intake_id: str) -> Path:
        return self.root / f"{_check_id(intake_id, 'intake_id')}.json"

    def save(self, session: IntakeSession) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        session.updated_at = utcnow()
        tmp = self._path(session.intake_id).with_suffix(".json.tmp")
        tmp.write_text(session.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(self._path(session.intake_id))

    def get(self, intake_id: str) -> IntakeSession:
        if intake_id in self.sessions:
            return self.sessions[intake_id]
        try:
            path = self._path(intake_id)
        except ValueError:
            raise IntakeNotFound(intake_id) from None
        if not path.exists():
            raise IntakeNotFound(intake_id)
        session = IntakeSession.model_validate_json(path.read_text(encoding="utf-8"))
        self.sessions[intake_id] = session
        return session

    def _lock(self, intake_id: str) -> asyncio.Lock:
        return self._locks.setdefault(intake_id, asyncio.Lock())

    async def start(self, *, request: str, repo_path: Path, runner: RunnerType) -> IntakeSession:
        intake_id = f"intake_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(2)}"
        session = IntakeSession(
            intake_id=intake_id, repo_path=str(repo_path), runner=runner, initial_request=request.strip()
        )
        session.messages.append(IntakeMessage(role="user", text=request.strip()))
        await self._turn(session, "first")  # 실패하면 세션을 저장하지 않는다
        self.sessions[intake_id] = session
        self.save(session)
        return session

    async def reply(self, intake_id: str, text: str, *, draft: str | None = None) -> IntakeSession:
        return await self._continue(intake_id, text.strip(), "reply", draft)

    async def wrap_up(self, intake_id: str, *, draft: str | None = None) -> IntakeSession:
        return await self._continue(intake_id, "이제 정리해 줘", "wrap_up", draft)

    def mark_used(self, intake_id: str, run_id: str) -> None:
        session = self.get(intake_id)
        session.status, session.run_id = "USED", run_id
        self.save(session)

    async def _continue(self, intake_id: str, text: str, mode: str, draft: str | None) -> IntakeSession:
        session = self.get(intake_id)
        if session.status != "ACTIVE":
            raise IntakeError("이미 실행에 사용한 요건 정리 세션입니다. 새로 시작하세요.")
        lock = self._lock(intake_id)
        if lock.locked():
            raise IntakeBusy("이전 메시지에 대한 응답을 만드는 중입니다.")
        async with lock:
            meta: dict[str, Any] = {"mode": mode}
            prev_draft = session.draft
            if draft is not None and draft.strip() and draft.strip() != session.draft.strip():
                session.draft = draft.strip()  # 사용자가 직접 고친 요건을 이어받는다
                meta["draft_edited"] = True
                meta["edited_draft"] = session.draft
            session.messages.append(IntakeMessage(role="user", text=text, meta=meta))
            try:
                await self._turn(session, mode)
            except RunnerError:
                # 실패한 턴은 없던 일로 → 같은 답변으로 다시 시도할 수 있다
                session.messages.pop()
                session.draft = prev_draft
                raise
            self.save(session)
        return session

    async def _turn(self, session: IntakeSession, mode: str) -> None:
        started = time.monotonic()
        tools_used = 0
        usage: UsageStats | None = None
        if session.runner == "mock":
            result = mock_turn(session, mode)
            result.setdefault("parse_error", False)
        else:
            prompt = render_intake_prompt(session, mode)
            work_dir = self.root / session.intake_id / f"turn_{session.turns + 1}"
            work_dir.mkdir(parents=True, exist_ok=True)
            (work_dir / "prompt.md").write_text(prompt, encoding="utf-8")
            ctx = StageContext(
                run_id=session.intake_id,
                stage=intake_stage(mode == "first", self._first_stage()),
                attempt=session.turns + 1,
                task_prompt=session.initial_request,
                repo_path=Path(session.repo_path),
                prompt=prompt,
                work_dir=work_dir,
            )

            def on_event(ev: RunnerEvent) -> None:
                nonlocal tools_used, usage
                if ev.kind == "tool":
                    tools_used += 1
                if ev.kind == "usage" and ev.usage is not None:
                    usage = ev.usage
                    session.usage = add_usage(session.usage, ev.usage)

            runner: AgentRunner = self._runner_factory(session.runner)
            res = await runner.run(ctx, on_event)
            (work_dir / "response.txt").write_text(res.content, encoding="utf-8")
            if not res.content.strip():
                raise RunnerError("요건 정리 에이전트가 빈 응답을 반환했습니다.")
            result = parse_turn(res.content)

        if mode == "wrap_up":
            result["questions"], result["ready"] = [], True
        session.messages.append(
            IntakeMessage(
                role="assistant",
                text=result.get("message") or "요건을 갱신했습니다.",
                questions=result.get("questions") or [],
                meta={
                    "runner": session.runner,
                    "tools_used": tools_used,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "parse_error": bool(result.get("parse_error")),
                    **({"usage": usage.model_dump()} if usage else {}),
                },
            )
        )
        if "draft" in result:
            session.draft = result["draft"]
        if "open_items" in result:
            session.open_items = result["open_items"]
        for fact in result.get("repo_findings") or []:
            if fact not in session.repo_findings:
                session.repo_findings.append(fact)
        session.ready = bool(result.get("ready")) and not result.get("questions")


def final_task_prompt(session: IntakeSession) -> str:
    """정리된 요건 + 미정 사항 = 실행에 넘길 개발 요청."""
    body = session.draft.strip() or session.initial_request.strip()
    if session.open_items:
        body += "\n\n## 미정 사항\n" + "\n".join(f"- {x}" for x in session.open_items)
    return body + "\n"


def transcript_markdown(session: IntakeSession) -> str:
    """요구사항 분석 단계에 전달하는 질의응답 기록."""
    parts = [format_message(m) for m in session.messages if m.meta.get("mode") != "wrap_up"]
    head = f"요건 정리 세션 `{session.intake_id}` · 에이전트 응답 {session.turns}회\n\n"
    if session.repo_findings:
        head += "저장소에서 확인한 사실:\n" + _bullets(session.repo_findings, "") + "\n\n"
    return head + "\n\n".join(parts)
