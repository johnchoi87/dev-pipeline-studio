"""파이프라인 실행 관리자 (Step 1 진행 중 버전).

현재 지원:
- POST /api/runs 요청 검증 → RunState 생성 → 백그라운드 태스크로 단계 순차 실행
- 단계별 실행기 선택(단계 지정 > 실행 요청), 이전 단계 산출물 전달
- 실시간 이벤트 발행(state_updated / log_appended / run_finished) 및 파일 영속화
- 프롬프트 템플릿이 아직 없는 단계에 도달하면 그 지점에서 실행을 정상 종료
- 파일을 수정하는 단계(개발)는 첫 실행 직전에 만든 작업 공간(git worktree, 전용 브랜치)에서 실행

아직 미구현 (다음 단계에서 추가):
- auto_pass 외 게이트 판정(command_check / llm_review / hybrid) 및 루프백
"""

from __future__ import annotations

import asyncio
import re
import secrets
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config_loader import load_config
from ..models.pipeline import PipelineConfig, StageConfig
from ..models.state import (
    AgentState,
    ArtifactVersion,
    LogLine,
    RunState,
    RunSummary,
    StageExecutionState,
    StartRunRequest,
    add_usage,
    utcnow,
)
from ..storage.artifact_store import ArtifactStore
from ..storage.run_store import RunStore
from .prompting import load_template
from .runner import (
    CODEX_ENV,
    RUNNER_EXECUTABLES,
    RUNNER_LABELS,
    RunnerError,
    RunnerEvent,
    enabled_runners,
    resolve_runner,
)
from .stage_executor import execute_stage
from .tool_policy import is_write_stage
from .workspace import Workspace, WorkspaceError, ensure_workspace, git_repo_problem


class RunRequestError(ValueError):
    """사용자 입력 오류 → HTTP 400."""


def make_branch_name(task: str) -> str:
    words = re.findall(r"[a-z0-9]+", task.lower())
    slug = "-".join(words[:5])[:48].strip("-")
    return f"feature/{slug}" if slug else f"feature/task-{datetime.now():%Y%m%d-%H%M%S}"


def check_repo_path(raw: str) -> Path:
    repo = Path(raw).expanduser()
    if not repo.is_absolute():
        raise RunRequestError(f"repo_path 는 절대 경로여야 합니다: {raw}")
    if not repo.is_dir():
        raise RunRequestError(f"repo_path 디렉터리가 존재하지 않습니다: {repo}")
    return repo.resolve()


def check_runner_enabled(runner: str) -> None:
    if runner not in enabled_runners():
        raise RunRequestError(
            f"{RUNNER_LABELS.get(runner, runner)} 실행기는 꺼져 있습니다. "
            f"서버를 {CODEX_ENV}=1 로 실행하면 켤 수 있습니다."
        )


def check_runners_installed(runners: set[str]) -> None:
    missing = [r for r in runners if r in RUNNER_EXECUTABLES and not shutil.which(RUNNER_EXECUTABLES[r])]
    if missing:
        names = ", ".join(f"{RUNNER_LABELS[m]}({RUNNER_EXECUTABLES[m]})" for m in sorted(missing))
        raise RunRequestError(f"실행기 CLI 가 설치되어 있지 않습니다: {names}")


def apply_stage_models(config: PipelineConfig, overrides: dict[str, str]) -> PipelineConfig:
    """실행 요청의 단계별 모델 지정을 이번 실행의 설정 스냅샷에만 반영한다."""
    if not overrides:
        return config
    ids = {s.id for s in config.stages}
    unknown = sorted(set(overrides) - ids)
    if unknown:
        raise RunRequestError(f"stage_models 에 없는 단계가 있습니다: {', '.join(unknown)}")
    stages = [s.model_copy(update={"model": overrides[s.id]}) if s.id in overrides else s for s in config.stages]
    return config.model_copy(update={"stages": stages})


def stage_is_implemented(stage: StageConfig) -> bool:
    try:
        load_template(stage)
        return True
    except (FileNotFoundError, ValueError):
        return False


class RunManager:
    def __init__(
        self,
        *,
        artifact_store: ArtifactStore | None = None,
        run_store: RunStore | None = None,
        config_path: Path | None = None,
    ):
        self.artifacts = artifact_store or ArtifactStore()
        self.store = run_store or RunStore(self.artifacts.root)
        self.config_path = config_path
        self.runs: dict[str, RunState] = {}
        self.logs: dict[str, list[LogLine]] = {}
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    # ── 생명주기 ─────────────────────────────────────────────
    def load_existing(self) -> None:
        """서버 시작 시 저장된 실행을 복원. 진행 중이던 실행은 FAILED 로 마킹 (SPEC FR-6)."""
        for state in self.store.load_all():
            self.logs[state.run_id] = self.store.load_logs(state.run_id)
            self.runs[state.run_id] = state
            if state.status in ("PENDING", "RUNNING"):
                state.status = "FAILED"
                state.finished_at = state.finished_at or utcnow()
                for ss in state.stage_states.values():
                    if ss.status == "RUNNING":
                        ss.status = "FAILED"
                self._log(state, None, "서버 재시작으로 중단된 실행을 FAILED 로 표시했습니다.", "error")
                self.store.save_state(state)

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    # ── 조회 ────────────────────────────────────────────────
    def list_runs(self) -> list[RunSummary]:
        out = [
            RunSummary(
                run_id=r.run_id,
                task_prompt=r.task_prompt,
                status=r.status,
                runner=r.runner,
                started_at=r.started_at,
                total_loopbacks=r.total_loopbacks,
            )
            for r in self.runs.values()
        ]
        return sorted(out, key=lambda s: s.started_at, reverse=True)

    def get(self, run_id: str) -> RunState | None:
        return self.runs.get(run_id)

    # ── 실행 시작 ───────────────────────────────────────────
    def validate_request(self, req: StartRunRequest) -> tuple[Path, PipelineConfig]:
        task = req.task_prompt.strip()
        check_runner_enabled(req.runner)
        if not task:
            raise RunRequestError("개발 요청 내용이 비어 있습니다.")
        repo = check_repo_path(req.repo_path)
        config = apply_stage_models(load_config(self.config_path), req.stage_models)
        stages = [s for s in config.sorted_stages() if stage_is_implemented(s)]
        # 파일을 수정하는 단계는 git worktree 작업 공간이 필요하다
        if any(is_write_stage(s.allowed_tools) for s in stages):
            problem = git_repo_problem(repo)
            if problem:
                raise RunRequestError(f"개발 단계는 git 저장소에서만 실행할 수 있습니다. {problem}")
        # 실제 실행될 단계들이 요구하는 CLI 가 설치되어 있는지 미리 확인
        check_runners_installed({resolve_runner(s, req.runner) for s in stages} | {req.runner})
        return repo, config

    async def start(self, req: StartRunRequest, *, intake_notes: str | None = None) -> RunState:
        """intake_notes: 대화형 요건 정리의 질의응답 기록. 요구사항 분석 프롬프트에 함께 전달한다."""
        repo, config = self.validate_request(req)
        run_id = f"run_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(2)}"
        agents: list[AgentState] = []
        for s in config.sorted_stages():
            if not any(a.role == s.agent_role for a in agents):
                agents.append(AgentState(role=s.agent_role, runner=resolve_runner(s, req.runner)))
        state = RunState(
            run_id=run_id,
            pipeline_id=config.pipeline_id,
            task_prompt=req.task_prompt.strip(),
            repo_path=str(repo),
            branch_name=(req.branch_name or "").strip() or make_branch_name(req.task_prompt),
            runner=req.runner,
            pipeline_snapshot=config,
            stage_states={s.id: StageExecutionState() for s in config.stages},
            agents=agents,
            intake_id=req.intake_id if intake_notes else None,
        )
        self.runs[run_id] = state
        self.logs[run_id] = []
        self.store.save_request(run_id, req)
        if intake_notes:
            self.store.save_intake_notes(run_id, intake_notes)
        self.store.save_state(state)
        src = f" (파일: {req.task_source_filename})" if req.task_source_filename else ""
        self._log(state, None, f"개발 요청 접수{src} · {len(state.task_prompt)}자 · runner={req.runner}")
        if req.stage_models:
            names = {s.id: s.name for s in config.stages}
            picked = ", ".join(f"{names[k]}={v}" for k, v in req.stage_models.items())
            self._log(state, None, f"이번 실행의 단계 모델 지정: {picked} (설정 파일은 그대로)")
        if intake_notes:
            self._log(state, None, f"요건 정리 대화 기록 첨부 ({state.intake_id}) → 요구사항 분석에 전달")
        self._tasks[run_id] = asyncio.create_task(self._execute(state), name=f"run:{run_id}")
        self._tasks[run_id].add_done_callback(lambda _t, rid=run_id: self._tasks.pop(rid, None))
        return state

    # ── 구독 (SSE) ──────────────────────────────────────────
    def subscribe(self, run_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(run_id, set()).add(q)
        return q

    def unsubscribe(self, run_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.get(run_id, set()).discard(q)

    def _broadcast(self, run_id: str, event: str, data: Any) -> None:
        for q in self._subscribers.get(run_id, set()):
            q.put_nowait({"event": event, "data": data})

    def _publish(self, state: RunState) -> None:
        state.updated_at = utcnow()
        self.store.save_state(state)
        self._broadcast(state.run_id, "state_updated", state.model_dump(mode="json"))

    def _log(self, state: RunState, stage_id: str | None, message: str, level: str = "info") -> None:
        line = LogLine(stage_id=stage_id, level=level, message=message)  # type: ignore[arg-type]
        self.logs.setdefault(state.run_id, []).append(line)
        self.store.append_log(state.run_id, line)
        self._broadcast(state.run_id, "log_appended", line.model_dump(mode="json"))

    def _agent(self, state: RunState, role: str) -> AgentState | None:
        return next((a for a in state.agents if a.role == role), None)

    # ── 실행 ────────────────────────────────────────────────
    async def _execute(self, state: RunState) -> None:
        config = state.pipeline_snapshot
        repo = Path(state.repo_path)
        upstream: dict[str, ArtifactVersion] = {}
        workspace: Workspace | None = None
        intake_notes = self.store.load_intake_notes(state.run_id)
        state.status = "RUNNING"
        self._log(state, None, f"파이프라인 실행 시작 · {config.name} · 브랜치 {state.branch_name}")
        self._publish(state)
        try:
            for stage in config.sorted_stages():
                if not stage_is_implemented(stage):
                    self._log(
                        state,
                        stage.id,
                        f"'{stage.name}' 단계 에이전트(프롬프트 {stage.prompt_template})가 "
                        "아직 구현되지 않아 여기서 실행을 종료합니다.",
                        "warn",
                    )
                    break
                if is_write_stage(stage.allowed_tools) and workspace is None:
                    workspace = await self._prepare_workspace(state, stage, repo)
                    if workspace is None:
                        return  # 실패 처리 완료
                version = await self._run_stage(state, stage, repo, upstream, workspace, intake_notes)
                if version is None:
                    return  # 실패 처리 완료
                upstream[stage.id] = version
            state.status = "COMPLETED"
            self._log(state, None, "실행 완료")
        except asyncio.CancelledError:
            state.status = "FAILED"
            self._log(state, state.current_stage_id, "서버 종료로 실행이 취소되었습니다.", "error")
            raise
        except Exception as exc:  # 예기치 못한 오류도 실행을 FAILED 로 정리한다
            state.status = "FAILED"
            self._log(state, state.current_stage_id, f"내부 오류: {exc!r}", "error")
        finally:
            if state.finished_at is None:
                self._finish(state)

    def _finish(self, state: RunState) -> None:
        state.finished_at = utcnow()
        state.current_stage_id = None
        for a in state.agents:
            a.active_tool = None
            if a.status == "WORKING":
                a.status = "IDLE"
        self._publish(state)
        self._broadcast(state.run_id, "run_finished", state.model_dump(mode="json"))

    async def _prepare_workspace(self, state: RunState, stage: StageConfig, repo: Path) -> Workspace | None:
        try:
            ws, created = await asyncio.to_thread(
                ensure_workspace, repo, self.artifacts.root / state.run_id, state.branch_name
            )
        except WorkspaceError as exc:
            state.stage_states[stage.id].status = "FAILED"
            state.status = "FAILED"
            self._log(state, stage.id, f"작업 공간을 만들지 못했습니다: {exc}", "error")
            self._finish(state)
            return None
        if ws.branch != state.branch_name:
            msg = f"브랜치 '{state.branch_name}' 가 이미 있어 '{ws.branch}' 를 사용합니다."
            self._log(state, stage.id, msg, "warn")
        state.branch_name = ws.branch
        state.workspace_path = str(ws.path)
        state.base_commit = ws.base_commit
        verb = "생성" if created else "재사용"
        self._log(state, stage.id, f"작업 공간 {verb}: {ws.path} · 브랜치 {ws.branch} · 기준 커밋 {ws.base_commit[:8]}")
        self._publish(state)
        return ws

    async def _run_stage(
        self,
        state: RunState,
        stage: StageConfig,
        repo: Path,
        upstream: dict[str, ArtifactVersion],
        workspace: Workspace | None = None,
        intake_notes: str | None = None,
    ) -> ArtifactVersion | None:
        ss = state.stage_states[stage.id]
        runner_name = resolve_runner(stage, state.runner)
        agent = self._agent(state, stage.agent_role)
        ss.status = "RUNNING"
        ss.attempts += 1
        state.current_stage_id = stage.id
        if agent:
            agent.status, agent.runner, agent.active_tool = "WORKING", runner_name, None
            agent.current_task = (
                f"{stage.name} 진행 중" if ss.attempts == 1 else f"{ss.attempts}차 보완 작업 · {stage.name}"
            )
        self._publish(state)
        if stage.runner == "codex" and runner_name == "claude_code":
            self._log(
                state,
                stage.id,
                f"[{stage.name}] Codex 가 꺼져 있어 Claude Code 로 실행합니다 ({CODEX_ENV}=1 로 켬)",
                "warn",
            )

        def on_event(ev: RunnerEvent) -> None:
            if ev.kind == "tool" and agent:
                agent.active_tool = ev.tool
                self._publish(state)
            if ev.kind == "usage" and ev.usage is not None:
                ss.usage = add_usage(ss.usage, ev.usage)
                state.usage = add_usage(state.usage, ev.usage)
                self._publish(state)
            self._log(state, stage.id, ev.message, ev.level)

        try:
            version = await execute_stage(
                run_id=state.run_id,
                stage=stage,
                task_prompt=state.task_prompt,
                repo_path=repo,
                runner_name=runner_name,
                store=self.artifacts,
                upstream=dict(upstream),
                on_event=on_event,
                workspace=workspace if is_write_stage(stage.allowed_tools) else None,
                intake_notes=intake_notes,
            )
        except RunnerError as exc:
            ss.status = "FAILED"
            state.status = "FAILED"
            if agent:
                agent.status, agent.current_task, agent.active_tool = "IDLE", f"{stage.name} 실패", None
            self._log(state, stage.id, f"[{stage.name}] 실행 실패: {exc}", "error")
            self._finish(state)
            return None

        if stage.gate.type != "auto_pass":
            self._log(state, stage.id, f"게이트 '{stage.gate.type}' 판정기는 아직 미구현 → 통과로 처리합니다.", "warn")
        ss.status = "COMPLETED"
        if agent:
            agent.status, agent.current_task, agent.active_tool = "IDLE", f"{stage.name} 완료", None
        self._publish(state)
        return version
