"""시도 회차별 산출물 저장·조회 (SPEC.md FR-3).

runs/<run_id>/artifacts/<stage_id>/attempt_<n>/<filename>   ← 산출물 원본
runs/<run_id>/artifacts/<stage_id>/attempt_<n>/meta.json     ← ArtifactVersion 메타데이터
runs/<run_id>/artifacts/<stage_id>/attempt_<n>/prompt.md     ← 에이전트에 전달한 프롬프트 (디버깅용)
기존 회차 디렉터리는 절대 덮어쓰지 않는다.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..config_loader import BACKEND_DIR
from ..models.state import ArtifactVersion

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


def runs_dir() -> Path:
    return Path(os.environ.get("RUNS_DIR", BACKEND_DIR.parent / "runs"))


def _check_id(value: str, what: str) -> str:
    if not _SAFE_ID.match(value) or value in {".", ".."}:
        raise ValueError(f"잘못된 {what}: {value!r}")
    return value


class ArtifactStore:
    def __init__(self, root: Path | None = None):
        self.root = root or runs_dir()

    def stage_dir(self, run_id: str, stage_id: str) -> Path:
        return self.root / _check_id(run_id, "run_id") / "artifacts" / _check_id(stage_id, "stage_id")

    def attempts(self, run_id: str, stage_id: str) -> list[int]:
        d = self.stage_dir(run_id, stage_id)
        if not d.exists():
            return []
        nums = []
        for child in d.iterdir():
            m = re.fullmatch(r"attempt_(\d+)", child.name)
            if m and (child / "meta.json").exists():
                nums.append(int(m.group(1)))
        return sorted(nums)

    def next_attempt(self, run_id: str, stage_id: str) -> int:
        existing = self.attempts(run_id, stage_id)
        return (existing[-1] + 1) if existing else 1

    def attempt_dir(self, run_id: str, stage_id: str, attempt: int) -> Path:
        return self.stage_dir(run_id, stage_id) / f"attempt_{attempt}"

    def save(self, run_id: str, version: ArtifactVersion, prompt: str | None = None) -> Path:
        d = self.attempt_dir(run_id, version.stage_id, version.attempt)
        if (d / "meta.json").exists():
            raise FileExistsError(f"{d} 는 이미 저장된 회차입니다 (덮어쓰기 금지).")
        d.mkdir(parents=True, exist_ok=True)
        filename = _check_id(Path(version.filename).name, "filename")
        (d / filename).write_text(version.content, encoding="utf-8")
        if prompt is not None:
            (d / "prompt.md").write_text(prompt, encoding="utf-8")
        # meta.json 을 마지막에 써서, meta 가 있으면 회차가 완전히 저장된 것으로 본다.
        (d / "meta.json").write_text(version.model_dump_json(exclude={"content"}, indent=2), encoding="utf-8")
        return d / filename

    def load(self, run_id: str, stage_id: str, attempt: int) -> ArtifactVersion:
        d = self.attempt_dir(run_id, stage_id, attempt)
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        meta["content"] = (d / Path(meta["filename"]).name).read_text(encoding="utf-8")
        return ArtifactVersion.model_validate(meta)

    def list_versions(self, run_id: str, stage_id: str) -> list[ArtifactVersion]:
        return [self.load(run_id, stage_id, n) for n in self.attempts(run_id, stage_id)]

    def latest(self, run_id: str, stage_id: str) -> ArtifactVersion | None:
        nums = self.attempts(run_id, stage_id)
        return self.load(run_id, stage_id, nums[-1]) if nums else None
