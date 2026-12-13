# DevAgent Orchestrator — Step 1 MVP 요구사항 및 기술 설계 명세서

> **대상 도구:** Claude Code (CLI / Agentic Coding)  
> **목적:** JSON 설정으로 커스터마이징 가능한 멀티에이전트 개발 파이프라인 오케스트레이터 및 실시간 시각화 대시보드(Step 1 MVP) 구축

---

## 1. 프로젝트 개요

### 1.1 배경 및 목표
사용자가 개발 작업을 요청하면 **JSON 설정 파일(`pipeline.config.json`)로 자유롭게 정의·수정할 수 있는 개발 단계 파이프라인**(기본 6단계: `요구사항 분석 → 설계 → 개발 → 개발검수 → 검증 → PR 요청`)에 따라 멀티 에이전트가 순차 및 반복 실행된다.  
실행 과정의 **실시간 상태 그래프, 루프백(반려) 횟수 및 상세 사유, 단계별 산출물과 회차별 버전(`v1`, `v2`...) 비교**를 웹 대시보드에서 직관적으로 관측할 수 있는 로컬 개발 오케스트레이터를 구축한다.

### 1.2 Step 1 MVP 범위 (Scope)
* **포함:**
  * JSON 기반 파이프라인 단계 추가·수정·삭제·순서 변경 및 유효성 검증
  * 상태 머신 기반 파이프라인 실행 엔진 및 조건부 루프백(Loopback) 제어
  * 시도 회차(`attempt`)별 산출물(Markdown, Diff, JSON, Log) 버전 보존 및 조회
  * React Flow 기반 동적 파이프라인 그래프, 루프백 타임라인, 에이전트 현황, 산출물 검사기(Artifact Inspector) 웹 UI
  * API 키 없이도 전체 플로우와 루프백 시나리오를 즉시 검증할 수 있는 `MockRunner` 모드 지원
* **제외 (Step 2~3 확장 예정):**
  * 멀티 프로젝트 전환 및 `git worktree` 기반 다중 브랜치 병렬 실행 레인 뷰

---

## 2. 기능 요구사항 명세 (PRD)

### FR-1. 커스터마이징 가능한 파이프라인 정의 (JSON 기반)
* 사용자는 `backend/configs/pipeline.config.json` 파일 또는 웹 UI의 JSON 에디터를 통해 파이프라인 단계를 자유롭게 추가·수정·삭제·순서 변경할 수 있어야 한다.
* 각 단계(`StageConfig`)는 다음 속성을 포함한다:
  * `id` (string): 단계 고유 식별자 (예: `analysis`, `design`, `dev`, `review`, `verify`, `pr`)
  * `order` (int): 실행 순서 (1부터 시작하는 오름차순)
  * `name` (string): UI 그래프에 표시될 단계 이름
  * `agent_role` (string): 해당 단계를 담당하는 에이전트 역할명 (예: `PM-Architect`, `Dev-Coder`)
  * `prompt_template` (string): 에이전트에 전달할 프롬프트 템플릿 파일 경로 또는 인라인 지침
  * `allowed_tools` (list[string]): 해당 단계에서 에이전트에게 허용된 도구 목록
  * `gate` (object): 단계 통과 및 반려 판정 규칙
    * `type`: `auto_pass` | `command_check` | `llm_review` | `hybrid`
    * `deterministic_commands` (optional, list[string]): 검증을 위해 실행할 CLI 명령어 (예: `pytest -v`, `semgrep --config auto --json`)
    * `on_reject_target_stage_id` (optional, string): 검증 실패 또는 반려 시 되돌아갈 대상 단계 ID
    * `max_retries` (int, default `2`): 해당 단계에서 허용되는 최대 반려(루프백) 횟수
  * `artifact` (object): 기대 산출물 정의
    * `filename` (string): 기본 산출물 파일명
    * `format` (string): `markdown` | `diff` | `json` | `text`

### FR-2. 파이프라인 실행 엔진 및 루프백(Loopback) 제어
* 사용자가 작업 요청(`task_prompt`, `repo_path`)을 제출하면 고유한 `run_id`를 발급하고 비동기로 파이프라인을 실행한다.
* 엔진은 `order` 순서대로 단계를 실행하며, 각 단계 완료 후 `gate` 판정을 수행한다:
  * **통과(`PASS`):** 다음 `order`의 단계로 전이한다. 마지막 단계 통과 시 전체 실행 상태를 `COMPLETED`로 종료한다.
  * **반려(`REJECTED`):**
    1. 반려 사유(`reason`), 실패 상세 내역, 발생 시각을 `LoopbackEvent`로 기록한다.
    2. 해당 단계의 재시도 카운터 및 전체 `total_loopbacks`를 1 증가시킨다.
    3. `max_retries` 또는 `global_max_loopbacks`를 초과한 경우 무한 루프 방지를 위해 `FAILED_MAX_RETRIES` 상태로 안전하게 중단한다.
    4. 한도 이내라면 현재 실행 포인터를 `on_reject_target_stage_id`로 이동시키고, 해당 단계 상태를 `RUNNING`(재작업), 반려 발생 단계 상태를 `REJECTED`로 표시한다.
    5. 재실행되는 대상 단계의 에이전트 컨텍스트에는 **직전 시도 산출물과 누적된 반려 피드백 목록**이 자동으로 주입된다.

### FR-3. 산출물(Artifact) 회차별 버전 관리
* 모든 단계 실행 결과는 `runs/<run_id>/artifacts/<stage_id>/` 디렉터리 아래에 시도 회차(`attempt_1`, `attempt_2`, ...)별로 분리 저장된다.
* 기존 회차의 파일을 덮어쓰지 않으므로, 사용자는 1차 시도에서 반려된 결과물과 2차 시도에서 피드백을 반영해 수정된 결과물을 UI에서 전환하며 비교할 수 있다.

### FR-4. 실시간 관측 대시보드 (Web UI)
* **상단 요약 헤더:** `run_id`, 작업 제목, 전체 상태 배지(`RUNNING`, `COMPLETED`, `FAILED`), 활성 에이전트 수(`Working / Total`), 경과 시간, **총 루프백 횟수**, 대상 브랜치 표시.
* **동적 파이프라인 그래프 (React Flow):**
  * `pipeline.config.json`의 `stages` 배열을 동적으로 읽어 노드와 순방향 엣지를 자동 배치한다.
  * `on_reject_target_stage_id`가 정의된 단계에는 역방향 루프백(점선/곡선) 엣지와 누적 반려 횟수 라벨을 렌더링한다.
  * 노드 상태별 시각 구분: `PENDING`(회색), `RUNNING`(주황색 강조 + 진행 배지), `REJECTED`(빨간색 경고), `COMPLETED`(초록색 체크).
* **루프백 이력 및 피드백 패널 (Loopback & Retry History):**
  * 발생한 모든 루프백 이벤트를 회차순(`Loop #1`, `Loop #2`...)으로 나열하며, 출발/도착 단계, 반려 사유 요약, 반영 목표를 표시한다.
* **활성 에이전트 풀 (Agent Pool):**
  * 파이프라인에 정의된 에이전트 역할별 카드(`IDLE`, `WORKING`, `WAITING`), 현재 수행 태스크, 활성 도구(`git diff`, `pytest` 등)를 표시한다.
* **산출물 검사기 (Artifact Inspector):**
  * 그래프에서 임의의 단계 노드를 클릭하면 해당 단계의 산출물 뷰어가 열린다.
  * 상단 탭에서 시도 회차(`1차 (v1)`, `2차 (v2)` 등)를 선택할 수 있으며, 이전 회차 반려 피드백 반영 요약과 함께 포맷(`markdown`, `diff`, `json`, `text`)에 맞춘 본문을 렌더링한다.
* **파이프라인 설정 에디터 (Pipeline JSON Editor):**
  * 웹 UI에서 현재 `pipeline.config.json`을 편집·저장하고, 저장 즉시 그래프 미리보기에 반영되는 기능을 제공한다.

---

## 3. 시스템 아키텍처 및 기술 설계 (TDD)

### 3.1 기술 스택
* **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2, asyncio
* **Realtime Streaming:** Server-Sent Events (SSE) (`sse-starlette` 또는 FastAPI `StreamingResponse`)
* **Persistence:** SQLite (`runs/orchestrator.db` — 실행 이력 및 상태 메타데이터) + 로컬 파일시스템 (`runs/<run_id>/artifacts/` — 산출물 원본)
* **Frontend:** React 18+, TypeScript, Vite, Tailwind CSS, `@xyflow/react` (React Flow), `lucide-react`

### 3.2 디렉터리 구조

```text
dev-agent-orchestrator/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI 앱, CORS, 라우터 등록
│   │   ├── config_loader.py         # pipeline.config.json 로드, 저장 및 그래프 무결성 검증
│   │   ├── models/
│   │   │   ├── pipeline.py          # PipelineConfig, StageConfig, GateConfig Pydantic 모델
│   │   │   └── state.py             # RunState, StageExecutionState, LoopbackEvent, ArtifactVersion 모델
│   │   ├── orchestrator/
│   │   │   ├── engine.py            # 비동기 파이프라인 상태 머신 및 루프백 제어 엔진
│   │   │   ├── runner.py            # 에이전트 실행 추상화 (MockRunner / LLMRunner)
│   │   │   └── gates.py             # Gate 판정기 (auto_pass, command_check, llm_review, hybrid)
│   │   ├── storage/
│   │   │   ├── db.py                # SQLite 초기화 및 RunState 영속화
│   │   │   └── artifact_store.py    # 시도 회차별 산출물 파일 저장 및 조회
│   │   └── api/
│   │       ├── routes_pipeline.py   # GET/PUT /api/pipeline/config
│   │       └── routes_runs.py       # POST/GET /api/runs, SSE stream, artifacts 조회
│   ├── configs/
│   │   └── pipeline.config.json     # 기본 6단계 파이프라인 설정 파일
│   ├── prompts/                     # 단계별 기본 프롬프트 템플릿 (.md)
│   └── tests/
│       ├── test_config_loader.py    # JSON 유효성 및 잘못된 타깃 스테이지 검증 테스트
│       └── test_engine_loopback.py  # 6단계 정상 완주 및 2회 루프백 후 통과 시나리오 테스트
├── frontend/
│   ├── src/
│   │   ├── types/
│   │   │   └── orchestrator.ts      # 백엔드 스키마와 동기화된 TypeScript 인터페이스
│   │   ├── hooks/
│   │   │   └── useRunStream.ts      # SSE 실시간 이벤트 구독 및 상태 동기화 훅
│   │   ├── components/
│   │   │   ├── HeaderBar.tsx        # 상단 실행 요약 및 총 루프백 카운터
│   │   │   ├── PipelineGraph.tsx    # React Flow 기반 동적 노드 & 루프백 엣지 그래프
│   │   │   ├── LoopbackHistory.tsx  # 회차별 반려 사유 타임라인 패널
│   │   │   ├── AgentPoolPanel.tsx   # 에이전트 역할별 상태 및 활성 도구 카드
│   │   │   ├── ArtifactInspector.tsx# 노드 클릭 시 산출물 및 v1/v2 회차 전환 뷰어
│   │   │   └── PipelineEditorModal.tsx # JSON 파이프라인 커스터마이징 에디터
│   │   ├── App.tsx                  # 대시보드 레이아웃 및 작업 실행 폼 통합
│   │   └── main.tsx
├── runs/                            # 런타임 실행 데이터 및 산출물 (.gitignore에 추가)
└── SPEC.md                          # 본 명세서
```

---

## 4. 핵심 데이터 스키마

### 4.1 기본 파이프라인 설정 (`backend/configs/pipeline.config.json`)

```json
{
  "pipeline_id": "default-sdlc-6stage",
  "name": "Standard 6-Stage Dev Pipeline",
  "global_max_loopbacks": 3,
  "stages": [
    {
      "id": "analysis",
      "order": 1,
      "name": "요구사항 분석",
      "agent_role": "PM-Architect",
      "prompt_template": "prompts/01_analysis.md",
      "allowed_tools": ["repo_read", "file_search"],
      "gate": {
        "type": "auto_pass"
      },
      "artifact": {
        "filename": "PRD_spec.md",
        "format": "markdown"
      }
    },
    {
      "id": "design",
      "order": 2,
      "name": "설계",
      "agent_role": "PM-Architect",
      "prompt_template": "prompts/02_design.md",
      "allowed_tools": ["repo_read", "file_search"],
      "gate": {
        "type": "auto_pass"
      },
      "artifact": {
        "filename": "architecture_design.md",
        "format": "markdown"
      }
    },
    {
      "id": "dev",
      "order": 3,
      "name": "개발",
      "agent_role": "Dev-Coder",
      "prompt_template": "prompts/03_dev.md",
      "allowed_tools": ["repo_read", "file_write", "git_diff"],
      "gate": {
        "type": "auto_pass"
      },
      "artifact": {
        "filename": "changes.diff",
        "format": "diff"
      }
    },
    {
      "id": "review",
      "order": 4,
      "name": "개발검수",
      "agent_role": "Reviewer-QA",
      "prompt_template": "prompts/04_review.md",
      "allowed_tools": ["repo_read", "git_diff", "semgrep_scan"],
      "gate": {
        "type": "hybrid",
        "deterministic_commands": ["semgrep --config auto --json"],
        "on_reject_target_stage_id": "dev",
        "max_retries": 2
      },
      "artifact": {
        "filename": "review_report.json",
        "format": "json"
      }
    },
    {
      "id": "verify",
      "order": 5,
      "name": "검증",
      "agent_role": "Security-Scanner",
      "prompt_template": "prompts/05_verify.md",
      "allowed_tools": ["shell_test_runner"],
      "gate": {
        "type": "command_check",
        "deterministic_commands": ["pytest -v"],
        "on_reject_target_stage_id": "dev",
        "max_retries": 2
      },
      "artifact": {
        "filename": "test_verification.log",
        "format": "text"
      }
    },
    {
      "id": "pr",
      "order": 6,
      "name": "PR 요청",
      "agent_role": "PR-Integrator",
      "prompt_template": "prompts/06_pr.md",
      "allowed_tools": ["git_status", "git_diff"],
      "gate": {
        "type": "auto_pass"
      },
      "artifact": {
        "filename": "PR_draft.md",
        "format": "markdown"
      }
    }
  ]
}
```

### 4.2 파이프라인 설정 유효성 검증 규칙 (`config_loader.py`)
`PUT /api/pipeline/config` 또는 파일 로드 시 다음 조건을 반드시 검증한다:
1. `stages` 배열은 최소 1개 이상의 단계를 포함해야 한다.
2. 모든 단계의 `id`는 고유해야 하며, `order`는 중복되지 않아야 한다.
3. `gate.type`이 `auto_pass`가 아닌 경우 `on_reject_target_stage_id`가 존재해야 하며, 해당 ID는 현재 `stages` 목록 내에 존재하는 단계여야 한다.
4. `on_reject_target_stage_id`의 `order`는 현재 단계의 `order`보다 작거나 같아야 한다(앞선 단계로의 역방향 루프백만 허용).

### 4.3 실행 상태 모델 (`RunState`)

```json
{
  "run_id": "run_20261212_001",
  "pipeline_id": "default-sdlc-6stage",
  "task_prompt": "OAuth 리프레시 토큰 암호화 및 만료 예외 처리 추가",
  "repo_path": "/workspace/sample-repo",
  "branch_name": "feature/oauth-rotation",
  "status": "RUNNING",
  "current_stage_id": "dev",
  "total_loopbacks": 2,
  "started_at": "2026-12-12T14:00:00Z",
  "updated_at": "2026-12-12T14:08:45Z",
  "stage_states": {
    "analysis": { "status": "COMPLETED", "attempts": 1, "reject_count": 0 },
    "design": { "status": "COMPLETED", "attempts": 1, "reject_count": 0 },
    "dev": { "status": "RUNNING", "attempts": 3, "reject_count": 0 },
    "review": { "status": "REJECTED", "attempts": 2, "reject_count": 2 },
    "verify": { "status": "PENDING", "attempts": 0, "reject_count": 0 },
    "pr": { "status": "PENDING", "attempts": 0, "reject_count": 0 }
  },
  "loopback_history": [
    {
      "loop_index": 1,
      "from_stage_id": "review",
      "from_stage_name": "개발검수",
      "to_stage_id": "dev",
      "to_stage_name": "개발",
      "reason": "예외 처리 누락 및 토큰 만료 엣지 케이스 4개 테스트 실패",
      "timestamp": "2026-12-12T14:04:12Z"
    },
    {
      "loop_index": 2,
      "from_stage_id": "review",
      "from_stage_name": "개발검수",
      "to_stage_id": "dev",
      "to_stage_name": "개발",
      "reason": "보안 취약점 지적: 리프레시 토큰 평문 저장 및 암호화 누락",
      "timestamp": "2026-12-12T14:08:30Z"
    }
  ],
  "agents": [
    { "role": "PM-Architect", "status": "IDLE", "current_task": null, "active_tool": null },
    { "role": "Dev-Coder", "status": "WORKING", "current_task": "3차 보완 코딩 진행 중", "active_tool": "file_write" },
    { "role": "Reviewer-QA", "status": "WAITING", "current_task": "2차 반려 처리 완료", "active_tool": null },
    { "role": "Security-Scanner", "status": "WAITING", "current_task": null, "active_tool": null },
    { "role": "PR-Integrator", "status": "WAITING", "current_task": null, "active_tool": null }
  ]
}
```

---

## 5. REST API 및 SSE 스트리밍 명세

| 메서드 | 엔드포인트 | 설명 |
| :--- | :--- | :--- |
| `GET` | `/api/pipeline/config` | 현재 `pipeline.config.json` 설정 반환 |
| `PUT` | `/api/pipeline/config` | 수정된 파이프라인 JSON 유효성 검증 후 저장 |
| `POST` | `/api/runs` | 새 파이프라인 실행 시작 (`task_prompt`, `repo_path`, `use_mock`) |
| `GET` | `/api/runs` | 최근 실행(`RunState`) 목록 조회 |
| `GET` | `/api/runs/{run_id}` | 특정 실행의 현재 `RunState` 스냅샷 조회 |
| `GET` | `/api/runs/{run_id}/stream` | **SSE 스트림:** `state_updated`, `log_appended`, `run_finished` 이벤트 실시간 전송 |
| `GET` | `/api/runs/{run_id}/artifacts/{stage_id}` | 해당 단계의 모든 시도 회차(`attempt 1, 2, ...`) 산출물 메타데이터 및 본문 반환 |

---

## 6. Claude Code 단계별 구현 지시서 (Prompts)

프로젝트 루트에 본 `SPEC.md`를 배치한 뒤, Claude Code에 아래 프롬프트를 순서대로 입력하여 개발을 진행한다.

### Phase 1: 백엔드 코어 엔진 및 Mock 시나리오 테스트 구현
```text
SPEC.md를 읽고 backend/ 디렉터리 구조를 생성해줘.
1. models/pipeline.py와 models/state.py에 SPEC.md 4장의 Pydantic v2 모델을 정의해.
2. config_loader.py에 pipeline.config.json 로드/저장 및 4.2의 유효성 검증(중복 ID, 존재하지 않는 on_reject_target_stage_id, 역방향 order 검증)을 구현해.
3. storage/artifact_store.py에 회차별(attempt_1, attempt_2...) 산출물 저장 및 조회 기능을 구현해.
4. orchestrator/runner.py와 engine.py에 비동기 상태 머신을 구현해. MockRunner 모드에서는 기본 시나리오로 '개발검수(review)' 단계에서 2회 반려되어 '개발(dev)'로 루프백된 뒤 3차 시도에 통과하여 PR 요청까지 완주하는 현실적인 한국어 산출물(Markdown, Diff, JSON, Log)을 생성하도록 만들어줘.
5. pytest로 config_loader 검증 테스트와 engine의 루프백 완주 테스트가 모두 통과하도록 작성해.
```

### Phase 2: FastAPI REST API 및 SSE 스트리밍 서버 구현
```text
SPEC.md 5장의 API 명세를 바탕으로 backend/app/main.py와 api/ 라우터들을 구현해줘.
- POST /api/runs 호출 시 백그라운드 asyncio 태스크로 파이프라인 엔진을 실행하고 즉시 run_id를 반환해.
- GET /api/runs/{run_id}/stream 은 SSE(Server-Sent Events)로 RunState 변경 스냅샷과 실시간 로그 라인을 푸시해.
- GET /api/runs/{run_id}/artifacts/{stage_id} 는 해당 단계의 모든 시도 회차(v1, v2...) 산출물 본문과 해당 회차 직전의 반려 피드백 정보를 함께 반환해.
- 프론트엔드 개발 서버(localhost:5173)에서 호출할 수 있도록 CORS를 허용해.
```

### Phase 3: React Flow 실시간 대시보드 및 JSON 파이프라인 에디터 구현
```text
SPEC.md 1.2(FR-4)와 3.2(frontend/) 구조를 참고해 Vite + React + TypeScript + Tailwind CSS + @xyflow/react 프로젝트를 구현해줘.
1. 상단 헤더: 실행 작업 입력 폼(작업 설명, Mock 실행 토글, 실행 버튼), 활성 에이전트 수, 경과 시간, 총 루프백 횟수 표시.
2. PipelineGraph 컴포넌트: GET /api/pipeline/config 로 받아온 stages 배열을 기반으로 노드와 순방향 엣지, 그리고 on_reject_target_stage_id 기반의 루프백 역방향 엣지를 동적으로 렌더링해. 노드 상태(PENDING, RUNNING, REJECTED, COMPLETED)별 색상과 배지를 적용해.
3. LoopbackHistory & AgentPoolPanel: 좌측 하단에 회차별 루프백 이력 타임라인을, 중앙 하단에 에이전트 역할별 실시간 상태 카드를 배치해.
4. ArtifactInspector: 그래프의 단계 노드를 클릭하면 우측 하단 패널에 해당 단계의 산출물이 표시되고, [1차 (v1)], [2차 (v2)] 탭으로 회차별 산출물과 피드백 반영 내역을 전환해 볼 수 있게 구현해.
5. PipelineEditorModal: 상단 '파이프라인 설정(JSON)' 버튼을 누르면 pipeline.config.json을 편집하고 저장할 수 있는 모달을 띄우고, 저장 성공 시 그래프가 즉시 갱신되게 해줘.
```