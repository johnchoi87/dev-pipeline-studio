from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from sse_starlette.sse import EventSourceResponse

from ..config_loader import ConfigValidationError
from ..models.state import RunState, RunSummary, StartRunRequest
from ..orchestrator.engine import RunManager, RunRequestError
from ..orchestrator.intake import IntakeNotFound, transcript_markdown
from ..orchestrator.runner import detect_runners

router = APIRouter(prefix="/api", tags=["runs"])

TERMINAL = {"COMPLETED", "FAILED", "FAILED_MAX_RETRIES"}


def _manager(request: Request) -> RunManager:
    return request.app.state.run_manager


def _get_run(request: Request, run_id: str) -> RunState:
    state = _manager(request).get(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"run '{run_id}' 을(를) 찾을 수 없습니다.")
    return state


@router.get("/runners")
async def list_runners() -> list[dict[str, Any]]:
    return await detect_runners()


@router.post("/runs", status_code=201)
async def start_run(request: Request, body: StartRunRequest) -> dict[str, str]:
    intakes = request.app.state.intake_manager
    notes: str | None = None
    if body.intake_id:
        try:
            session = intakes.get(body.intake_id)
        except IntakeNotFound:
            raise HTTPException(status_code=400, detail=f"요건 정리 세션 '{body.intake_id}' 이 없습니다.") from None
        if session.status != "ACTIVE":
            raise HTTPException(status_code=400, detail="이미 실행에 사용한 요건 정리 세션입니다.")
        notes = transcript_markdown(session)
    try:
        state = await _manager(request).start(body, intake_notes=notes)
    except RunRequestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ConfigValidationError as exc:
        raise HTTPException(status_code=400, detail=["파이프라인 설정 오류", *exc.errors]) from None
    if body.intake_id:
        intakes.mark_used(body.intake_id, state.run_id)
    return {"run_id": state.run_id}


@router.get("/runs", response_model=list[RunSummary])
def list_runs(request: Request) -> list[RunSummary]:
    return _manager(request).list_runs()


@router.get("/runs/{run_id}", response_model=RunState)
def get_run(request: Request, run_id: str) -> RunState:
    return _get_run(request, run_id)


@router.get("/runs/{run_id}/artifacts/{stage_id}")
def get_artifacts(request: Request, run_id: str, stage_id: str) -> dict[str, Any]:
    state = _get_run(request, run_id)
    if stage_id not in state.stage_states:
        raise HTTPException(status_code=404, detail=f"단계 '{stage_id}' 가 이 실행에 없습니다.")
    versions = _manager(request).artifacts.list_versions(run_id, stage_id)
    return {
        "run_id": run_id,
        "stage_id": stage_id,
        "versions": [v.model_dump(mode="json") for v in versions],
    }


@router.get("/runs/{run_id}/stream")
async def stream_run(request: Request, run_id: str) -> EventSourceResponse:
    """SSE: 연결 시 기존 로그와 현재 스냅샷을 먼저 보내고, 이후 변경을 실시간 전송한다."""
    manager = _manager(request)
    _get_run(request, run_id)
    queue = manager.subscribe(run_id)  # 재생 전에 구독해 사이에 발생한 이벤트를 놓치지 않는다

    async def events():
        try:
            for line in list(manager.logs.get(run_id, [])):
                yield {"event": "log_appended", "data": line.model_dump_json()}
            state = manager.get(run_id)
            assert state is not None
            yield {"event": "state_updated", "data": state.model_dump_json()}
            if state.status in TERMINAL and state.finished_at is not None:
                yield {"event": "run_finished", "data": state.model_dump_json()}
                return
            while True:
                if await request.is_disconnected():
                    return
                msg = await queue.get()
                yield {"event": msg["event"], "data": json.dumps(msg["data"], ensure_ascii=False)}
                if msg["event"] == "run_finished":
                    return
        finally:
            manager.unsubscribe(run_id, queue)

    return EventSourceResponse(events(), ping=15)
