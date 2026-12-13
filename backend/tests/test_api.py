"""REST API + SSE — 개발 요청 접수부터 요구사항 분석 완료까지 (MockRunner)."""

import json
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from app.config_loader import DEFAULT_CONFIG_PATH
from app.main import create_app

TASK = "실행 이력 목록에 검색 기능 추가\n\n- run_id 검색\n- 상태 필터"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_RUNNER_DELAY", "0")
    cfg = tmp_path / "pipeline.config.json"
    shutil.copy(DEFAULT_CONFIG_PATH, cfg)
    repo = tmp_path / "repo"
    repo.mkdir()
    return tmp_path / "runs", cfg, repo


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


def test_runners(client):
    ids = [r["id"] for r in client.get("/api/runners").json()]
    assert ids == ["mock", "claude_code", "codex"]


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


def test_start_run_executes_analysis_and_design_then_stops_before_dev(client, env):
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
    assert state["stage_states"]["analysis"] == {"status": "COMPLETED", "attempts": 1, "reject_count": 0}
    assert state["stage_states"]["design"] == {"status": "COMPLETED", "attempts": 1, "reject_count": 0}
    assert state["stage_states"]["dev"]["status"] == "PENDING"  # 03_dev.md 미구현 → 개발 직전에서 종료
    pm = next(a for a in state["agents"] if a["role"] == "PM-Architect")
    assert pm["status"] == "IDLE" and pm["runner"] == "mock" and pm["current_task"] == "설계 완료"

    arts = client.get(f"/api/runs/{run_id}/artifacts/analysis").json()
    assert len(arts["versions"]) == 1 and arts["versions"][0]["content"].startswith("# 요구사항 정의서")
    prd = arts["versions"][0]["content"]
    design = client.get(f"/api/runs/{run_id}/artifacts/design").json()["versions"]
    assert len(design) == 1 and design[0]["content"].startswith("# 설계서")
    assert "FR-1" in design[0]["content"] and "FR-2" in design[0]["content"]
    # 설계 프롬프트에 PRD 본문이 그대로 주입된다
    design_prompt = (runs / run_id / "artifacts" / "design" / "attempt_1" / "prompt.md").read_text(encoding="utf-8")
    assert prd in design_prompt and '<artifact stage="analysis"' in design_prompt
    assert client.get(f"/api/runs/{run_id}/artifacts/dev").json()["versions"] == []
    logs = (runs / run_id / "logs.jsonl").read_text(encoding="utf-8")
    assert "언급되지 않은 항목" not in logs and "'개발' 단계 에이전트" in logs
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
