"""대화형 요건 정리(intake): 응답 해석, 세션 진행, 실행 연결."""

import asyncio
import json

import pytest

from app.models.intake import IntakeMessage, IntakeSession
from app.orchestrator.intake import (
    IntakeBusy,
    IntakeManager,
    final_task_prompt,
    parse_turn,
    recent_dialogue,
    render_intake_prompt,
    transcript_markdown,
)
from app.orchestrator.runner import AgentRunner, RunnerError, RunnerEvent, RunnerResult, emit

from .test_api import client, env, wait_finished  # noqa: F401  (fixture 재사용)

REQUEST = "# 주문 내역 CSV 내보내기\n\n관리자 주문 목록에서 CSV 로 내려받게 한다."


# ── 응답 해석 ──────────────────────────────────────────────
def test_parse_turn_plain_and_fenced_json():
    payload = {
        "message": "확인했습니다.",
        "questions": [{"text": "범위는?", "options": ["A", "B"], "recommended": "A"}],
        "draft": "# 제목\n\n## 목적\n...",
        "open_items": ["범위"],
        "repo_findings": ["api.py 에 목록 API"],
        "ready": False,
    }
    for text in (
        json.dumps(payload),
        f"```json\n{json.dumps(payload)}\n```",
        f"결과입니다:\n{json.dumps(payload)}\n끝",
    ):
        out = parse_turn(text)
        assert out["parse_error"] is False
        assert out["questions"][0].recommended == "A"
        assert out["draft"].startswith("# 제목")
        assert out["open_items"] == ["범위"]


def test_parse_turn_sanitizes_questions():
    text = json.dumps(
        {
            "message": "m",
            "questions": [
                "문자열 질문",
                {"text": "q", "options": ["x"], "recommended": "없는 선택지"},
                {"text": "3"},
                {"text": "4"},
            ],
        }
    )
    out = parse_turn(text)
    assert [q.text for q in out["questions"]] == ["문자열 질문", "q", "3"]  # 최대 3개
    assert out["questions"][1].recommended is None
    assert "draft" not in out and "open_items" not in out  # 없으면 기존 값 유지


def test_parse_turn_non_json_becomes_message():
    out = parse_turn("JSON 이 아닌 답변입니다.")
    assert out == {"message": "JSON 이 아닌 답변입니다.", "questions": [], "parse_error": True}


def test_recent_dialogue_keeps_prompt_bounded():
    s = IntakeSession(intake_id="i", repo_path="/r", runner="mock", initial_request="req")
    s.messages = [IntakeMessage(role="user" if i % 2 == 0 else "assistant", text=f"m{i}") for i in range(10)]
    text = recent_dialogue(s)
    assert "이전 대화 4건" in text and "m3" not in text and "m9" in text


def test_final_task_prompt_appends_open_items():
    s = IntakeSession(intake_id="i", repo_path="/r", runner="mock", initial_request="req", draft="# T\n")
    assert final_task_prompt(s) == "# T\n"
    s.open_items = ["전화번호 처리"]
    assert final_task_prompt(s).endswith("## 미정 사항\n- 전화번호 처리\n")


# ── 실제 실행기 경로 (가짜 실행기) ─────────────────────────────
class FakeRunner(AgentRunner):
    name = "claude_code"

    def __init__(self, replies):
        self.replies = list(replies)
        self.contexts = []

    async def run(self, ctx, on_event=None):
        self.contexts.append(ctx)
        await emit(on_event, RunnerEvent("tool", "Read app.py", tool="Read"))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return RunnerResult(content=reply)


def turn(questions=(), ready=False, draft="# CSV 내보내기\n", findings=()):
    return json.dumps(
        {
            "message": "반영했습니다.",
            "questions": [{"text": q, "options": ["예", "아니오"]} for q in questions],
            "draft": draft,
            "open_items": list(questions),
            "repo_findings": list(findings),
            "ready": ready,
        },
        ensure_ascii=False,
    )


async def test_manager_turns_with_runner(tmp_path, repo):
    fake = FakeRunner(
        [
            turn(["범위는?"], findings=["admin/orders.py 에 목록 API"]),
            RunnerError("시간 초과"),
            turn([], ready=True, draft="# CSV 내보내기\n\n## 목적\n확정"),
        ]
    )
    m = IntakeManager(tmp_path / "_intake", runner_factory=lambda _name: fake)
    s = await m.start(request=REQUEST, repo_path=repo, runner="claude_code")

    first = fake.contexts[0]
    assert first.stage.allowed_tools == ["repo_read", "file_search"]  # 첫 턴만 저장소 읽기
    assert REQUEST.strip() in first.prompt and "1번째 응답" in first.prompt
    assert s.messages[-1].meta["tools_used"] == 1
    assert s.repo_findings == ["admin/orders.py 에 목록 API"] and not s.ready

    with pytest.raises(RunnerError):
        await m.reply(s.intake_id, "전체 범위", draft="# 실패할 수정")
    assert len(s.messages) == 2 and s.draft == "# CSV 내보내기"  # 실패한 턴은 기록·반영하지 않음

    s = await m.reply(s.intake_id, "전체 범위", draft="# CSV 내보내기 (사용자 수정)\n")
    second = fake.contexts[-1]
    assert "# CSV 내보내기 (사용자 수정)" in second.prompt and "직접 수정함" in second.prompt
    assert second.stage.allowed_tools == []
    assert "저장소를 다시 읽지 말고" in second.prompt and "admin/orders.py 에 목록 API" in second.prompt
    assert "전체 범위" in second.prompt and "# CSV 내보내기" in second.prompt
    assert s.ready and s.draft.endswith("확정")

    # 저장 후 새 관리자에서도 그대로 읽힌다
    again = IntakeManager(tmp_path / "_intake").get(s.intake_id)
    assert again.turns == 2 and again.draft == s.draft
    assert (tmp_path / "_intake" / s.intake_id / "turn_2" / "prompt.md").exists()


async def test_wrap_up_prompt_and_busy(tmp_path, repo):
    gate = asyncio.Event()

    class Slow(FakeRunner):
        async def run(self, ctx, on_event=None):
            if "마무리" in ctx.prompt:
                await gate.wait()
            return await super().run(ctx, on_event)

    fake = Slow([turn(["범위는?"]), turn(["또 질문"], ready=False)])
    m = IntakeManager(tmp_path / "_intake", runner_factory=lambda _name: fake)
    s = await m.start(request=REQUEST, repo_path=repo, runner="claude_code")
    task = asyncio.create_task(m.wrap_up(s.intake_id))
    await asyncio.sleep(0.01)
    with pytest.raises(IntakeBusy):
        await m.reply(s.intake_id, "동시에 보낸 답변")
    gate.set()
    s = await task
    assert "더 질문하지 말고" in fake.contexts[-1].prompt
    assert s.ready and s.messages[-1].questions == []  # 마무리 턴은 질문을 버린다


def test_render_prompt_has_no_unfilled_variables():
    s = IntakeSession(intake_id="i", repo_path="/r", runner="claude_code", initial_request="req")
    s.messages.append(IntakeMessage(role="user", text="req"))
    for mode in ("first", "reply", "wrap_up"):
        assert "{{" not in render_intake_prompt(s, mode)


# ── API (Mock) ─────────────────────────────────────────────
def test_api_mock_flow_to_run(client, env):  # noqa: F811
    runs, _, repo = env
    r = client.post("/api/intake", json={"request": REQUEST, "repo_path": str(repo), "runner": "mock"})
    assert r.status_code == 201, r.text
    s = r.json()
    iid = s["intake_id"]
    assert len(s["messages"]) == 2 and len(s["messages"][1]["questions"]) == 2
    assert s["draft"].startswith("# 주문 내역 CSV 내보내기") and not s["ready"]

    s = client.post(f"/api/intake/{iid}/messages", json={"text": "범위 → 새 기능 추가"}).json()
    assert len(s["messages"][-1]["questions"]) == 2 and "범위 → 새 기능 추가" in s["draft"]
    s = client.post(f"/api/intake/{iid}/messages", json={"text": "호환성 → 유지"}).json()
    assert s["ready"] and s["messages"][-1]["questions"] == [] and s["open_items"] == []
    assert client.get(f"/api/intake/{iid}").json()["draft"] == s["draft"]

    r = client.post(
        "/api/runs",
        json={"task_prompt": s["draft"], "repo_path": str(repo), "runner": "mock", "intake_id": iid},
    )
    assert r.status_code == 201, r.text
    run_id = r.json()["run_id"]
    state = wait_finished(client, run_id)
    assert state["intake_id"] == iid and state["stage_states"]["analysis"]["status"] == "COMPLETED"
    prompt = (runs / run_id / "artifacts" / "analysis" / "attempt_1" / "prompt.md").read_text(encoding="utf-8")
    assert "<intake_dialogue>" in prompt and "호환성 → 유지" in prompt and "기존 동작과의 호환성은?" in prompt

    used = client.get(f"/api/intake/{iid}").json()
    assert used["status"] == "USED" and used["run_id"] == run_id
    assert client.post(f"/api/intake/{iid}/messages", json={"text": "더"}).status_code == 400
    again = {"task_prompt": "x", "repo_path": str(repo), "runner": "mock", "intake_id": iid}
    assert client.post("/api/runs", json=again).status_code == 400


def test_api_wrap_up_keeps_unanswered_as_open_items(client, env):  # noqa: F811
    _, _, repo = env
    iid = client.post("/api/intake", json={"request": REQUEST, "repo_path": str(repo)}).json()["intake_id"]
    s = client.post(f"/api/intake/{iid}/wrap-up").json()
    assert s["ready"] and s["open_items"] == ["이번 변경의 범위는?", "완료를 어떻게 확인할까요?"]
    assert "이제 정리해 줘" not in s["draft"]
    assert "이제 정리해 줘" not in transcript_markdown(IntakeSession.model_validate(s))


def test_api_mock_keeps_user_edited_draft(client, env):  # noqa: F811
    _, _, repo = env
    iid = client.post("/api/intake", json={"request": REQUEST, "repo_path": str(repo)}).json()["intake_id"]
    edited = "# 직접 고친 요건\n\n- 파일 이름은 orders_YYYYMMDD.csv"
    s = client.post(f"/api/intake/{iid}/messages", json={"text": "범위 → 새 기능", "draft": edited}).json()
    assert s["messages"][-2]["meta"]["draft_edited"]
    assert s["draft"] == edited + "\n\n## 추가로 확인된 사항\n- 범위 → 새 기능\n"  # 함께 보낸 답변도 반영
    s = client.post(f"/api/intake/{iid}/messages", json={"text": "호환성 → 유지"}).json()
    assert s["draft"].startswith(edited) and "- 범위 → 새 기능\n- 호환성 → 유지" in s["draft"]
    s = client.post(f"/api/intake/{iid}/wrap-up").json()
    assert s["draft"].startswith(edited) and s["draft"].count("추가로 확인된 사항") == 1


def test_api_errors(client, env):  # noqa: F811
    _, _, repo = env
    assert client.post("/api/intake", json={"request": "x", "repo_path": "relative"}).status_code == 400
    assert client.post("/api/intake", json={"request": "", "repo_path": str(repo)}).status_code == 422
    assert client.get("/api/intake/intake_nope").status_code == 404
    assert client.get("/api/intake/..").status_code == 404
    assert client.post("/api/intake/intake_nope/messages", json={"text": "a"}).status_code == 404
    body = {"task_prompt": "x", "repo_path": str(repo), "runner": "mock", "intake_id": "intake_nope"}
    assert client.post("/api/runs", json=body).status_code == 400


async def test_intake_uses_analysis_model_and_records_usage(tmp_path, repo):
    from app.config_loader import DEFAULT_CONFIG_PATH
    from app.models.state import UsageStats
    from app.orchestrator.runner import RunnerEvent

    class UsageRunner(FakeRunner):
        async def run(self, ctx, on_event=None):
            on_event(RunnerEvent("usage", "사용량", usage=UsageStats(cost_usd=0.05, output_tokens=300, num_turns=2)))
            return await super().run(ctx, on_event)

    fake = UsageRunner([turn(["범위는?"]), turn([], ready=True)])
    m = IntakeManager(tmp_path / "_intake", runner_factory=lambda _name: fake, config_path=DEFAULT_CONFIG_PATH)
    s = await m.start(request=REQUEST, repo_path=repo, runner="claude_code")
    s = await m.reply(s.intake_id, "전체")
    assert fake.contexts[0].stage.model == "sonnet"  # 파이프라인 첫 단계(요구사항 분석)와 같은 모델
    assert s.messages[1].meta["usage"]["output_tokens"] == 300
    assert s.usage is not None and s.usage.output_tokens == 600 and s.usage.cost_usd == pytest.approx(0.1)
