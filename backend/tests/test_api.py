"""REST API + SSE — 개발 요청 접수부터 개발 단계 완료까지 (MockRunner)."""

import json
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from app.config_loader import DEFAULT_CONFIG_PATH
from app.main import create_app

from .conftest import run_git

TASK = "실행 이력 목록에 검색 기능 추가\n\n- run_id 검색\n- 상태 필터"


@pytest.fixture
def env(tmp_path, monkeypatch, git_repo):
    monkeypatch.setenv("MOCK_RUNNER_DELAY", "0")
    cfg = tmp_path / "pipeline.config.json"
    shutil.copy(DEFAULT_CONFIG_PATH, cfg)
    return tmp_path / "runs", cfg, git_repo


@pytest.fixture
def client(env):
    runs, cfg, _ = env
    with TestClient(create_app(runs_root=runs, config_path=cfg)) as c:
        yield c


def wait_finished(client, run_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = client.get(f"/api/runs/{run_id}").json()
        if state["finished_at"]:
            return state
        time.sleep(0.05)
    raise AssertionError("실행이 끝나지 않았습니다")


def test_get_and_put_config(client):
    cfg = client.get("/api/pipeline/config").json()
    assert cfg["pipeline_id"] == "default-sdlc-6stage"
    cfg["stages"][0]["name"] = "요구사항 정리"
    assert client.put("/api/pipeline/config", json=cfg).json()["stages"][0]["name"] == "요구사항 정리"
    cfg["stages"] = []
    r = client.put("/api/pipeline/config", json=cfg)
    assert r.status_code == 400 and "[규칙 1]" in r.json()["detail"][0]


def test_runners(client, monkeypatch):
    monkeypatch.delenv("DEVAGENT_ENABLE_CODEX", raising=False)
    assert [r["id"] for r in client.get("/api/runners").json()] == ["mock", "claude_code"]
    monkeypatch.setenv("DEVAGENT_ENABLE_CODEX", "1")
    assert [r["id"] for r in client.get("/api/runners").json()] == ["mock", "claude_code", "codex"]


def test_codex_request_rejected_when_disabled(client, monkeypatch, tmp_path):
    monkeypatch.delenv("DEVAGENT_ENABLE_CODEX", raising=False)
    r = client.post("/api/runs", json={"task_prompt": "x", "repo_path": str(tmp_path), "runner": "codex"})
    assert r.status_code == 400 and "꺼져 있습니다" in r.json()["detail"]


@pytest.mark.parametrize(
    "body,expect",
    [
        ({"task_prompt": "   ", "repo_path": "/tmp"}, "비어 있습니다"),
        ({"task_prompt": "x", "repo_path": "relative/path"}, "절대 경로"),
        ({"task_prompt": "x", "repo_path": "/definitely/not/here"}, "존재하지 않습니다"),
    ],
)
def test_start_run_validation(client, body, expect):
    r = client.post("/api/runs", json=body)
    assert r.status_code == 400 and expect in r.json()["detail"]


def test_start_run_rejects_unknown_runner(client, env):
    r = client.post("/api/runs", json={"task_prompt": "x", "repo_path": str(env[2]), "runner": "gpt"})
    assert r.status_code == 422


def test_start_run_executes_through_dev_then_stops_before_review(client, env):
    runs, _, repo = env
    r = client.post(
        "/api/runs",
        json={
            "task_prompt": TASK,
            "repo_path": str(repo),
            "runner": "mock",
            "task_source_filename": "request.md",
        },
    )
    assert r.status_code == 201
    run_id = r.json()["run_id"]
    state = wait_finished(client, run_id)

    assert state["status"] == "COMPLETED"
    assert state["task_prompt"] == TASK.strip()
    assert {k: v for k, v in state["stage_states"]["analysis"].items() if k != "usage"} == {
        "status": "COMPLETED",
        "attempts": 1,
        "reject_count": 0,
    }
    assert {k: v for k, v in state["stage_states"]["design"].items() if k != "usage"} == {
        "status": "COMPLETED",
        "attempts": 1,
        "reject_count": 0,
    }
    assert {k: v for k, v in state["stage_states"]["dev"].items() if k != "usage"} == {
        "status": "COMPLETED",
        "attempts": 1,
        "reject_count": 0,
    }
    assert state["stage_states"]["review"]["status"] == "PENDING"  # 04_review.md 미구현 → 개발검수 직전에서 종료
    # 단계별 사용량(가상)이 쌓이고, 실행 전체 합계와 일치한다
    stage_usage = [s["usage"] for s in state["stage_states"].values() if s.get("usage")]
    assert len(stage_usage) == 3 and state["usage"]["models"] == ["mock"]
    assert state["usage"]["output_tokens"] == sum(u["output_tokens"] for u in stage_usage)
    pm = next(a for a in state["agents"] if a["role"] == "PM-Architect")
    assert pm["status"] == "IDLE" and pm["runner"] == "mock" and pm["current_task"] == "설계 완료"
    # Mock 요청이면 단계 지정 실행기보다 우선해 모든 단계가 mock
    coder = next(a for a in state["agents"] if a["role"] == "Dev-Coder")
    assert coder["runner"] == "mock" and coder["current_task"] == "개발 완료"

    arts = client.get(f"/api/runs/{run_id}/artifacts/analysis").json()
    assert len(arts["versions"]) == 1 and arts["versions"][0]["content"].startswith("# 요구사항 정의서")
    prd = arts["versions"][0]["content"]
    design = client.get(f"/api/runs/{run_id}/artifacts/design").json()["versions"]
    assert len(design) == 1 and design[0]["content"].startswith("# 설계서")
    assert "FR-1" in design[0]["content"] and "FR-2" in design[0]["content"]
    # 설계 프롬프트에 PRD 본문이 그대로 주입된다
    design_prompt = (runs / run_id / "artifacts" / "design" / "attempt_1" / "prompt.md").read_text(encoding="utf-8")
    assert prd in design_prompt and '<artifact stage="analysis"' in design_prompt
    dev = client.get(f"/api/runs/{run_id}/artifacts/dev").json()["versions"]
    assert len(dev) == 1 and dev[0]["format"] == "diff"
    assert dev[0]["content"].startswith("diff --git") and "DEVAGENT_MOCK_CHANGES.md" in dev[0]["content"]
    assert dev[0]["notes"].startswith("# 개발 작업 보고")
    logs = (runs / run_id / "logs.jsonl").read_text(encoding="utf-8")
    assert "언급되지 않은 항목" not in logs and "'개발검수' 단계 에이전트" in logs

    # 작업 공간: 대상 저장소의 worktree + 전용 브랜치, 원본 작업 트리는 그대로
    ws = state["workspace_path"]
    assert ws == str((runs / run_id / "workspace").resolve()) and state["base_commit"]
    assert state["branch_name"] == "feature/run-id"
    assert run_git(repo, "status", "--porcelain") == ""
    assert run_git(repo, "log", "-1", "--format=%s", state["branch_name"]).startswith("[DevAgent] 개발 1차")
    assert client.get(f"/api/runs/{run_id}/artifacts/nope").status_code == 404

    saved = json.loads((runs / run_id / "request.json").read_text(encoding="utf-8"))
    assert saved["task_prompt"] == TASK and saved["task_source_filename"] == "request.md"

    listed = client.get("/api/runs").json()
    assert listed[0]["run_id"] == run_id and listed[0]["status"] == "COMPLETED"


def test_stream_replays_finished_run(client, env):
    run_id = client.post("/api/runs", json={"task_prompt": TASK, "repo_path": str(env[2])}).json()["run_id"]
    wait_finished(client, run_id)
    events = []
    with client.stream("GET", f"/api/runs/{run_id}/stream") as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append(line.split(":", 1)[1].strip())
    assert events[0] == "log_appended"
    assert events[-2:] == ["state_updated", "run_finished"]


def test_unknown_run_404(client):
    assert client.get("/api/runs/run_nope").status_code == 404
    assert client.get("/api/runs/run_nope/stream").status_code == 404


def test_restart_restores_runs_and_marks_interrupted_failed(env):
    runs, cfg, repo = env
    with TestClient(create_app(runs_root=runs, config_path=cfg)) as c:
        run_id = c.post("/api/runs", json={"task_prompt": TASK, "repo_path": str(repo)}).json()["run_id"]
        wait_finished(c, run_id)
    # 진행 중이던 실행을 흉내: 저장된 상태를 RUNNING 으로 되돌림
    p = runs / run_id / "run.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data["status"], data["finished_at"] = "RUNNING", None
    p.write_text(json.dumps(data), encoding="utf-8")
    with TestClient(create_app(runs_root=runs, config_path=cfg)) as c:
        state = c.get(f"/api/runs/{run_id}").json()
        assert state["status"] == "FAILED"
        assert c.get(f"/api/runs/{run_id}/artifacts/analysis").json()["versions"]


def test_non_git_repo_rejected_because_dev_stage_needs_worktree(client, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    r = client.post("/api/runs", json={"task_prompt": TASK, "repo_path": str(plain)})
    assert r.status_code == 400 and "git 저장소" in r.json()["detail"]


def test_existing_branch_is_not_overwritten(client, env):
    _, _, repo = env
    run_git(repo, "branch", "feature/run-id")
    run_id = client.post("/api/runs", json={"task_prompt": TASK, "repo_path": str(repo)}).json()["run_id"]
    state = wait_finished(client, run_id)
    assert state["status"] == "COMPLETED" and state["branch_name"] == "feature/run-id-2"
    assert run_git(repo, "rev-parse", "feature/run-id") == run_git(repo, "rev-parse", "main")


def test_runner_failure_marks_stage_failed(client, env, monkeypatch):
    from app.orchestrator.runners.mock_runner import MockRunner

    async def boom(self, ctx, on_event=None):
        from app.orchestrator.runner import RunnerError

        raise RunnerError("CLI 인증 만료")

    monkeypatch.setattr(MockRunner, "run", boom)
    run_id = client.post("/api/runs", json={"task_prompt": TASK, "repo_path": str(env[2])}).json()["run_id"]
    state = wait_finished(client, run_id)
    assert state["status"] == "FAILED"
    assert state["stage_states"]["analysis"]["status"] == "FAILED"


def test_stage_models_override_only_this_run(client, env):
    runs, cfg, repo = env
    body = {"task_prompt": TASK, "repo_path": str(repo), "runner": "mock", "stage_models": {"design": "haiku"}}
    run_id = client.post("/api/runs", json=body).json()["run_id"]
    state = wait_finished(client, run_id)
    snap = {s["id"]: s.get("model") for s in state["pipeline_snapshot"]["stages"]}
    assert snap["design"] == "haiku" and snap["analysis"] == "sonnet"  # 지정한 단계만 바뀐다
    assert client.get("/api/pipeline/config").json()["stages"][1]["model"] == "sonnet"  # 설정 파일은 그대로
    logs = (runs / run_id / "logs.jsonl").read_text(encoding="utf-8")
    assert "단계 모델 지정: 설계=haiku" in logs


@pytest.mark.parametrize(
    "models,expect",
    [({"nope": "haiku"}, 400), ({"design": "haiku; rm -rf /"}, 422), ({"design": ""}, 422)],
)
def test_stage_models_rejected(client, env, models, expect):
    body = {"task_prompt": TASK, "repo_path": str(env[2]), "runner": "mock", "stage_models": models}
    assert client.post("/api/runs", json=body).status_code == expect
