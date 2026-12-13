"""대화형 요건 정리 API.

POST /api/intake                    처음 요청으로 세션 시작 (첫 응답까지 기다려 반환)
GET  /api/intake/{id}               세션 조회
POST /api/intake/{id}/messages      답변 보내기 → 다음 응답
POST /api/intake/{id}/wrap-up       "이제 정리해 줘" → 질문 없이 요건 완성
확정·실행은 POST /api/runs 에 intake_id 를 함께 보낸다.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..models.intake import IntakeReplyRequest, IntakeSession, IntakeWrapUpRequest, StartIntakeRequest
from ..orchestrator.engine import RunRequestError, check_repo_path, check_runners_installed
from ..orchestrator.intake import IntakeBusy, IntakeError, IntakeManager, IntakeNotFound
from ..orchestrator.runner import RunnerError

router = APIRouter(prefix="/api/intake", tags=["intake"])


def _manager(request: Request) -> IntakeManager:
    return request.app.state.intake_manager


def _get(request: Request, intake_id: str) -> IntakeSession:
    try:
        return _manager(request).get(intake_id)
    except IntakeNotFound:
        raise HTTPException(status_code=404, detail=f"요건 정리 세션 '{intake_id}' 을(를) 찾을 수 없습니다.") from None


def _runner_failed(exc: RunnerError) -> HTTPException:
    return HTTPException(status_code=502, detail=f"요건 정리 에이전트 실행 실패: {exc}")


@router.post("", status_code=201, response_model=IntakeSession)
async def start_intake(request: Request, body: StartIntakeRequest) -> IntakeSession:
    try:
        repo = check_repo_path(body.repo_path)
        check_runners_installed({body.runner})
    except RunRequestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        return await _manager(request).start(request=body.request, repo_path=repo, runner=body.runner)
    except RunnerError as exc:
        raise _runner_failed(exc) from None


@router.get("/{intake_id}", response_model=IntakeSession)
def get_intake(request: Request, intake_id: str) -> IntakeSession:
    return _get(request, intake_id)


async def _continue(request: Request, intake_id: str, text: str | None, draft: str | None) -> IntakeSession:
    _get(request, intake_id)
    manager = _manager(request)
    try:
        if text is None:
            return await manager.wrap_up(intake_id, draft=draft)
        return await manager.reply(intake_id, text, draft=draft)
    except IntakeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except IntakeBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except RunnerError as exc:
        raise _runner_failed(exc) from None


@router.post("/{intake_id}/messages", response_model=IntakeSession)
async def reply_intake(request: Request, intake_id: str, body: IntakeReplyRequest) -> IntakeSession:
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="답변이 비어 있습니다.")
    return await _continue(request, intake_id, body.text, body.draft)


@router.post("/{intake_id}/wrap-up", response_model=IntakeSession)
async def wrap_up_intake(request: Request, intake_id: str, body: IntakeWrapUpRequest | None = None) -> IntakeSession:
    return await _continue(request, intake_id, None, body.draft if body else None)
