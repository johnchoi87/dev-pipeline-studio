from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Request

from ..config_loader import ConfigValidationError, load_config, save_config
from ..models.pipeline import PipelineConfig

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])


@router.get("/config", response_model=PipelineConfig, response_model_exclude_none=True)
def get_config(request: Request) -> PipelineConfig:
    return load_config(request.app.state.config_path)


@router.put("/config", response_model=PipelineConfig, response_model_exclude_none=True)
def put_config(request: Request, body: Annotated[Any, Body()]) -> PipelineConfig:
    try:
        return save_config(body, request.app.state.config_path)
    except ConfigValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.errors) from None
