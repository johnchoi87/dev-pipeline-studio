"""실행 상태 영속화 (Step 1 임시 구현: run 별 JSON 파일).

runs/<run_id>/run.json      ← RunState 스냅샷 (상태 변경 시마다 원자적 갱신)
runs/<run_id>/request.json  ← 사용자가 제출한 원본 개발 요청
runs/<run_id>/logs.jsonl    ← 실행 로그
runs/<run_id>/intake.md     ← 대화형 요건 정리 질의응답 기록 (있을 때만)

SPEC 의 SQLite(storage/db.py) 로 교체할 때 이 클래스의 인터페이스를 유지한다.
"""

from __future__ import annotations

from pathlib import Path

from ..models.state import LogLine, RunState, StartRunRequest
from .artifact_store import _check_id, runs_dir


class RunStore:
    def __init__(self, root: Path | None = None):
        self.root = root or runs_dir()

    def run_dir(self, run_id: str) -> Path:
        return self.root / _check_id(run_id, "run_id")

    def save_request(self, run_id: str, req: StartRunRequest) -> None:
        d = self.run_dir(run_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "request.json").write_text(req.model_dump_json(indent=2), encoding="utf-8")

    def save_intake_notes(self, run_id: str, notes: str) -> None:
        d = self.run_dir(run_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "intake.md").write_text(notes, encoding="utf-8")

    def load_intake_notes(self, run_id: str) -> str | None:
        p = self.run_dir(run_id) / "intake.md"
        return p.read_text(encoding="utf-8") if p.exists() else None

    def save_state(self, state: RunState) -> None:
        d = self.run_dir(state.run_id)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "run.json.tmp"
        tmp.write_text(state.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(d / "run.json")

    def append_log(self, run_id: str, line: LogLine) -> None:
        with (self.run_dir(run_id) / "logs.jsonl").open("a", encoding="utf-8") as f:
            f.write(line.model_dump_json() + "\n")

    def load_logs(self, run_id: str) -> list[LogLine]:
        p = self.run_dir(run_id) / "logs.jsonl"
        if not p.exists():
            return []
        return [LogLine.model_validate_json(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]

    def load_all(self) -> list[RunState]:
        if not self.root.exists():
            return []
        states = []
        for p in self.root.glob("*/run.json"):
            try:
                states.append(RunState.model_validate_json(p.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                continue  # 손상된 파일은 건너뛴다
        return states
