"""개발용 CLI. 엔진·API 없이 단일 단계를 실행해 볼 수 있다.

사용 예:
  python -m app.cli runners
  python -m app.cli validate-config
  python -m app.cli run-stage analysis --task "OAuth 토큰 암호화" --repo ../sample-repo --runner claude_code
  python -m app.cli run-stage analysis --run-id run_20261213_101500 --task "..." --repo ... \
      --feedback "수용 기준이 측정 불가능함"        # 같은 run 에 2차 시도(피드백 주입)
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

from .config_loader import ConfigValidationError, load_config
from .models.pipeline import RUNNER_TYPES
from .models.state import LoopbackEvent
from .orchestrator.engine import make_branch_name
from .orchestrator.runner import CODEX_ENV, RunnerError, RunnerEvent, detect_runners, enabled_runners, resolve_runner
from .orchestrator.stage_executor import execute_stage
from .orchestrator.tool_policy import is_write_stage
from .orchestrator.workspace import ensure_workspace
from .storage.artifact_store import ArtifactStore


def _print_event(ev: RunnerEvent) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    icon = {"tool": "🔧", "log": "·", "usage": "Σ"}[ev.kind] if ev.level == "info" else "!"
    print(f"{ts} {icon} {ev.message}", flush=True)


async def _cmd_runners(_: argparse.Namespace) -> int:
    for r in await detect_runners():
        mark = "✓" if r["available"] else "✗"
        print(f"{mark} {r['id']:<12} {r['label']:<12} {r['version'] or '(미설치)'}")
    return 0


async def _cmd_validate(_: argparse.Namespace) -> int:
    cfg = load_config()
    print(f"✓ {cfg.pipeline_id}: 단계 {len(cfg.stages)}개 유효")
    for s in cfg.sorted_stages():
        print(f"  {s.order}. {s.id:<9} {s.name:<8} runner={s.runner or '(실행 요청값)'} gate={s.gate.type}")
    return 0


async def _cmd_run_stage(args: argparse.Namespace) -> int:
    cfg = load_config()
    stage = cfg.stage(args.stage)
    if args.runner not in enabled_runners():
        print(f"{args.runner} 실행기는 꺼져 있습니다. {CODEX_ENV}=1 로 켤 수 있습니다.", file=sys.stderr)
        return 2
    runner = resolve_runner(stage, args.runner)
    if runner != (stage.runner or args.runner) and args.runner != "mock":
        print(f"단계 지정 실행기 {stage.runner} 가 꺼져 있어 {runner} 로 실행합니다.", flush=True)
    run_id = args.run_id or datetime.now().strftime("run_%Y%m%d_%H%M%S")
    store = ArtifactStore()
    feedback = [
        LoopbackEvent(
            loop_index=i,
            from_stage_id="manual",
            from_stage_name="사용자",
            to_stage_id=stage.id,
            to_stage_name=stage.name,
            reason=text,
        )
        for i, text in enumerate(args.feedback or [], start=1)
    ]
    # 같은 run 의 앞 단계 최신 산출물을 입력으로 넘긴다 (예: 설계 ← 요구사항 분석 PRD)
    upstream = {
        s.id: v for s in cfg.sorted_stages() if s.order < stage.order and (v := store.latest(run_id, s.id)) is not None
    }
    print(f"run_id={run_id} · stage={stage.id} · runner={runner} · repo={Path(args.repo).resolve()}", flush=True)
    print(f"입력 산출물: {', '.join(f'{k} v{v.attempt}' for k, v in upstream.items()) or '없음'}", flush=True)
    workspace = None
    if is_write_stage(stage.allowed_tools):
        branch = args.branch or make_branch_name(args.task)
        workspace, created = ensure_workspace(Path(args.repo).resolve(), store.root / run_id, branch)
        print(f"작업 공간 {'생성' if created else '재사용'}: {workspace.path} · 브랜치 {workspace.branch}", flush=True)
    print(flush=True)
    version = await execute_stage(
        run_id=run_id,
        stage=stage,
        task_prompt=args.task,
        repo_path=Path(args.repo),
        runner_name=runner,
        store=store,
        feedback=feedback,
        upstream=upstream,
        on_event=_print_event,
        workspace=workspace,
    )
    out = store.attempt_dir(run_id, stage.id, version.attempt)
    print(f"\n✓ {version.attempt}차 산출물: {out / version.filename}  ({len(version.content)}자)")
    if args.show:
        if version.notes:
            print("\n" + "─" * 80 + "\n" + version.notes)
        print("\n" + "─" * 80 + "\n" + version.content)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="DevAgent Orchestrator 개발용 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("runners", help="실행기 설치 여부·버전 확인")
    sub.add_parser("validate-config", help="pipeline.config.json 검증")
    p = sub.add_parser("run-stage", help="단일 단계 실행")
    p.add_argument("stage", help="단계 id (예: analysis)")
    p.add_argument("--task", required=True, help="작업 요청 (task_prompt)")
    p.add_argument("--repo", required=True, help="대상 저장소 경로 (repo_path)")
    p.add_argument("--runner", choices=RUNNER_TYPES, default="mock", help="실행 요청 runner (단계 지정값이 우선)")
    p.add_argument("--run-id", help="기존 run 에 이어서 실행 (앞 단계 산출물을 입력으로 사용, 같은 단계는 다음 회차)")
    p.add_argument("--feedback", action="append", help="주입할 반려 피드백 (여러 번 지정 가능)")
    p.add_argument("--branch", help="쓰기 단계 작업 공간의 브랜치 이름 (기본: 작업 요청으로 생성)")
    p.add_argument("--show", action="store_true", help="산출물 본문 출력")
    args = parser.parse_args(argv)

    handler = {"runners": _cmd_runners, "validate-config": _cmd_validate, "run-stage": _cmd_run_stage}[args.cmd]
    try:
        return asyncio.run(handler(args))
    except ConfigValidationError as exc:
        print("✗ 설정 오류:\n  " + "\n  ".join(exc.errors), file=sys.stderr)
    except (RunnerError, KeyError, FileNotFoundError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\n중단됨", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
