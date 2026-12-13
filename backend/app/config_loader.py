"""pipeline.config.json 로드·저장 및 그래프 무결성 검증 (SPEC.md 4.2)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .models.pipeline import PipelineConfig

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = BACKEND_DIR / "configs" / "pipeline.config.json"


class ConfigValidationError(ValueError):
    """설정이 스키마 또는 4.2 규칙을 위반했을 때. errors 에 사람이 읽을 메시지 목록을 담는다."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("\n".join(errors))


def config_path() -> Path:
    return Path(os.environ.get("PIPELINE_CONFIG_PATH", DEFAULT_CONFIG_PATH))


def _schema_errors(exc: ValidationError) -> list[str]:
    out = []
    for e in exc.errors():
        loc = ".".join(str(p) for p in e["loc"])
        out.append(f"{loc}: {e['msg']}")
    return out


def validate_config(raw: Any) -> PipelineConfig:
    """스키마 검증 후 4.2 의 그래프 규칙을 검사한다. 위반 시 ConfigValidationError."""
    try:
        config = PipelineConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigValidationError(_schema_errors(exc)) from None

    errors: list[str] = []

    # 규칙 1
    if not config.stages:
        errors.append("[규칙 1] stages 배열은 최소 1개 이상의 단계를 포함해야 합니다.")

    # 규칙 2
    seen_ids: set[str] = set()
    seen_orders: set[int] = set()
    for s in config.stages:
        if s.id in seen_ids:
            errors.append(f"[규칙 2] 단계 id '{s.id}' 가 중복되었습니다.")
        if s.order in seen_orders:
            errors.append(f"[규칙 2] order {s.order} 가 중복되었습니다.")
        seen_ids.add(s.id)
        seen_orders.add(s.order)

    # 규칙 3, 4 (규칙 5 runner 값은 스키마의 Literal 로 검증됨)
    orders = {s.id: s.order for s in config.stages}
    for s in config.stages:
        if s.gate.type == "auto_pass":
            continue
        target = s.gate.on_reject_target_stage_id
        if not target:
            errors.append(f"[규칙 3] {s.id}: gate.type 이 auto_pass 가 아니면 on_reject_target_stage_id 가 필요합니다.")
        elif target not in orders:
            errors.append(f"[규칙 3] {s.id}: on_reject_target_stage_id '{target}' 단계가 존재하지 않습니다.")
        elif orders[target] > s.order:
            errors.append(
                f"[규칙 4] {s.id}: 루프백 대상 '{target}'(order {orders[target]})는 "
                f"현재 단계(order {s.order})보다 앞서거나 같아야 합니다."
            )

    if errors:
        raise ConfigValidationError(errors)
    return config


def load_config(path: Path | None = None) -> PipelineConfig:
    p = path or config_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigValidationError([f"JSON 문법 오류: {exc}"]) from None
    return validate_config(raw)


def save_config(raw: Any, path: Path | None = None) -> PipelineConfig:
    """검증을 통과한 경우에만 원자적으로 저장한다."""
    config = validate_config(raw)
    p = path or config_path()
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(
        json.dumps(config.model_dump(exclude_none=True), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(p)
    return config
