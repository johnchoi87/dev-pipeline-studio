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
  * 사용자 선택형 에이전트 실행기(Agent Runner): `mock` | `claude_code`(Claude Code CLI) | `codex`(OpenAI Codex CLI) — 실행 단위 및 단계 단위 선택 (FR-5)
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
  * `runner` (optional, string): 이 단계에 강제할 실행기 (`mock` | `claude_code` | `codex`). 생략 시 실행 요청의 `runner`를 따른다 (FR-5).
  * `model` (optional, string): Claude Code 모델 (`sonnet` / `opus` / `haiku` 별칭 또는 전체 모델 ID). 생략 시 `CLAUDE_MODEL` 환경변수, 그것도 없으면 Claude Code 기본 모델. Codex 실행기는 무시한다.
  * `effort` (optional, string): Claude Code 노력 수준 (`low` | `medium` | `high` | `xhigh` | `max`). 생략 시 모델 기본값.
  * `timeout_sec` (optional, int, default `900`): 단계 1회 실행 제한 시간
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

### FR-5. 사용자 선택형 에이전트 실행기 (Agent Runner)
* 엔진은 공통 인터페이스 `AgentRunner`만 호출하며, 구현체는 다음 세 가지다.
  | runner | 구현 | 실행 방식 |
  | :--- | :--- | :--- |
  | `mock` (기본값) | `MockRunner` | 사전 정의된 한국어 시나리오 산출물 생성 (review 2회 반려 → 3차 통과) |
  | `claude_code` | `ClaudeCodeRunner` | `claude -p` 헤드리스 실행, `--output-format stream-json` 스트림 파싱 |
  | `codex` | `CodexRunner` | `codex exec` 비대화형 실행, `--json` 이벤트 스트림 파싱, `--output-last-message` 로 최종 응답 수집 |
* **선택 우선순위:** `StageConfig.runner` (단계 지정) > `POST /api/runs`의 `runner` (실행 지정) > `mock`. 단, 실행 지정이 `mock`이면 모든 단계를 `mock`으로 실행한다 (FR-9).
  * 예: 개발(`dev`)은 `codex`, 개발검수(`review`)는 `claude_code`로 지정해 교차 검수 구성 가능.
  * **Codex 는 기본으로 꺼져 있다 (2026-12-14).** 서버를 환경변수 `DEVAGENT_ENABLE_CODEX=1` 로 실행할 때만 켜진다.
    꺼져 있으면 `GET /api/runners` 목록에서 빠지고, `runner: "codex"` 실행 요청은 400 으로 거부하며,
    파이프라인 설정의 단계에 `codex` 가 지정되어 있어도 Claude Code 로 실행한다(경고 로그 1줄). 기본 설정의 개발 단계는 `claude_code`.
    `CodexRunner` 구현과 설정 스키마의 `codex` 값은 그대로 두어, 환경변수만 켜면 다시 쓸 수 있다.
  * **가벼운 세션 (2026-12-16).** Claude Code 단계 세션은 `--strict-mcp-config --setting-sources project,local --disable-slash-commands` 로 띄워
    사용자 전역 설정(플러그인·hook·권한)·MCP 서버·스킬 목록을 불러오지 않는다. 대상 저장소의 프로젝트 설정과 CLAUDE.md 는 그대로 쓴다.
    로그인(키체인)을 건너뛰는 `--bare` 는 쓰지 않는다. 짧은 프롬프트 기준 턴당 컨텍스트가 약 21K → 14K 토큰으로 준다.
    `DEVAGENT_CLAUDE_LEAN=0` 이면 예전처럼 전체 환경을 불러온다. `WebSearch`·`WebFetch` 는 `allowed_tools` 에 넣지 않는 한 모든 단계에서 거부한다.
  * **단계별 모델 (2026-12-16).** 기본 설정은 요구사항 분석·설계 `sonnet`, 개발 `opus`. 요건 정리 대화는 파이프라인 첫 단계(요구사항 분석)의 모델·노력 수준을 따른다.
    실행 요청의 `stage_models`(예: `{"design": "haiku"}`)로 이번 실행에서만 단계 모델을 바꿀 수 있다. 설정 파일은 바뀌지 않고 실행 스냅샷에만 반영되며,
    없는 단계 ID 는 400. 새 개발 요청 창은 Claude Code 로 실행할 때 **설계 단계 모델**(설정값 / Haiku / Sonnet / Opus)을 고를 수 있다.
  * **사용량 기록 (2026-12-16).** 실행기는 세션이 끝날 때(실패 포함) 사용량 이벤트를 한 번 보낸다.
    Claude Code: result 이벤트의 `total_cost_usd`(추정 비용)·`usage`(입력·캐시 쓰기·캐시 읽기·출력 토큰)·`num_turns`·`modelUsage`. Codex: `turn.completed.usage`(비용 없음).
    회차별 사용량은 산출물 `meta.json` 의 `usage`, 단계 합계는 `stage_states.<id>.usage`, 실행 합계는 `RunState.usage`, 요건 정리 대화는 턴별 `meta.usage` 와 세션 `usage` 에 남는다.
    대시보드는 헤더(실행 합계), 단계 카드(단계 합계), 산출물 검사기(회차별 상세), 요건 정리 대화(턴·대화 합계)에 표시한다.
* **입력 계약:** 단계 프롬프트(`prompt_template` 렌더링 결과), 작업 요청, 직전 시도 산출물, 누적 반려 피드백 목록, `allowed_tools`, 작업 디렉터리(`repo_path`), 산출물 출력 경로.
* **출력 계약:** 산출물 본문(지정 경로에 기록된 파일 우선, 없으면 최종 응답 텍스트), 실행 로그 라인(실시간 `log_appended` 이벤트), 종료 코드, 활성 도구 정보(에이전트 카드 표시용).
* **권한 매핑:** `allowed_tools`를 각 CLI 권한 옵션으로 변환하는 매핑 테이블을 둔다.
  * 읽기 전용 단계(`repo_read`, `file_search` 등만 허용): Claude Code `--permission-mode plan` 또는 제한된 `--allowedTools`, Codex `--sandbox read-only`.
  * 쓰기 허용 단계(`file_write` 포함): Claude Code `--allowedTools` 에 편집 도구 포함, Codex `--sandbox workspace-write`.
  * 구체 플래그는 설치된 CLI 버전의 `--help`로 검증 후 확정한다.
* **인증:** 각 CLI의 기존 로그인 세션을 사용하며, 오케스트레이터는 API 키를 저장하지 않는다. 실행 시작 전 CLI 존재 여부를 점검하고, 없으면 `400` 응답과 안내 메시지를 반환한다.
* **안전장치:**
  * 실제 실행기(`claude_code`, `codex`)는 실행 시작 시 `repo_path`에 `branch_name` 브랜치를 생성·체크아웃한 뒤 작업한다. (다중 브랜치 병렬 `git worktree`는 Step 2)
  * 단계별 `timeout_sec` 초과 시 하위 프로세스를 종료하고 실행을 `FAILED`로 처리한다 (반려 `REJECTED`와 구분).
  * `llm_review` / `hybrid` 게이트의 LLM 판정도 선택된 실행기로 수행하며, 응답은 `{"verdict": "PASS"|"REJECTED", "reason": "..."}` JSON 스키마로 강제한다.

### FR-8. 단계 간 산출물 전달 (Step 1 구현 범위: 분석 → 설계)
* 각 단계 프롬프트에는 같은 실행의 **앞 단계 최신 산출물**이 `{{upstream_artifacts_section}}`으로 주입된다 (설계 ← PRD).
* 설계 단계(`prompts/02_design.md`)는 PRD의 모든 기능 요구사항(FR-n)을 "요구사항 추적표"에 연결해야 한다.
  산출물에 언급되지 않은 FR-n이 있으면 실행 로그에 경고를 남긴다 (반려 판정은 게이트의 몫).
* 프롬프트 파일이 아직 없는 단계에 도달하면 경고 로그와 함께 실행을 정상 종료한다. 현재는 개발 단계 직전에서 종료된다.

### FR-11. 설계서의 그림 (다이어그램 · 화면 시안)
* 설계 에이전트는 변경 범위를 보고 그림을 함께 그린다. 해당하지 않으면 "해당 없음 (이유)".
  * **백엔드 변경**(API, 서버 모듈, 데이터 모델, 처리 로직): `4.1 시스템 구성도`(Mermaid `flowchart`, 신규 `:::new` 초록 · 변경 `:::changed` 주황)와
    `6. 처리 흐름`의 `sequenceDiagram` 필수, 데이터 구조가 바뀌면 `5.`에 `classDiagram`/`erDiagram`.
  * **프론트엔드 화면 변경**: 바뀌는 화면마다 `4.2 화면 시안` — ```` ```mockup ```` 블록 안의 HTML(인라인 CSS, 1280px 기준, 한국어 예시 데이터,
    신규·변경 영역은 주황 점선 + "신규/변경" 라벨). 기존 화면 컴포넌트·스타일을 읽고 같은 모양으로 그린다.
* 산출물 검사기는 ```` ```mermaid ```` 를 다이어그램으로(mermaid, `securityLevel: strict`), ```` ```mockup ```` 을 화면으로 렌더링한다.
  화면 시안은 `sandbox`(스크립트 불가) iframe + CSP(`default-src 'none'`)로 표시해 스크립트·외부 리소스를 차단한다. 코드/HTML 보기, 실제 크기(1280px) 보기 제공.
* 오케스트레이터는 Markdown 산출물의 그림 수를 로그로 남기고, 알 수 없는 Mermaid 유형이나 시안의 `<script>`·이벤트 속성·외부 URL 을 경고한다 (반려는 게이트의 몫).
* 개발 단계는 다이어그램을 모듈 경계·호출 흐름의 기준으로, 화면 시안을 화면 구성·문구의 기준으로 삼되 시안 HTML 을 복사하지 않고 기존 컴포넌트로 구현한다.

### FR-9. 개발 단계 작업 공간 (git worktree)
* 파일을 수정하는 단계(`allowed_tools`에 `file_write`)는 사용자의 작업 트리를 직접 수정하지 않는다.
  첫 쓰기 단계 직전에 대상 저장소 HEAD 를 기준으로 `runs/<run_id>/workspace` 에 git worktree 를 만들고 `branch_name` 브랜치에서 작업한다.
  같은 이름의 브랜치가 있으면 `-2`, `-3` … 을 붙인다. RunState 에 `workspace_path`, `base_commit` 을 기록한다.
* 이 때문에 쓰기 단계가 포함된 파이프라인은 **커밋이 있는 git 저장소**만 실행 요청을 받는다 (아니면 400).
* 단계가 끝나면 오케스트레이터가 변경을 `[DevAgent] <단계> <회차>차 (<run_id>)` 로 커밋하고(`--no-verify`),
  **기준 커밋 대비 누적 diff** 를 산출물(`changes.diff`)로, 실행기의 최종 응답을 작업 보고(`ArtifactVersion.notes`)로 저장한다.
  변경이 하나도 없으면 실행 실패로 처리한다.
* 반려 후 재작업(2차 이상)은 직전 회차 커밋 위에서 이어서 작업한다.
* 작업 공간과 브랜치는 실행 후에도 남겨 사용자가 확인·병합·push 할 수 있게 한다 (push 는 PR 단계의 몫).
* 실행 요청의 runner 가 `mock` 이면 단계 지정 runner 보다 우선해 모든 단계를 Mock 으로 실행한다 (LLM 미사용 시험 실행).

### FR-7. 개발 요청 입력 (Web UI)
* 상단 **새 개발 요청** 버튼으로 요청 입력 창을 연다.
* 요청 본문은 여러 줄 텍스트로 직접 입력하거나, 텍스트 파일(.md, .txt, .json, .yaml 등, 최대 512KB)을 **파일 불러오기** 버튼 또는 드래그&드롭으로 불러온다.
  * 불러온 내용은 입력창에 채워지며 사용자가 자유롭게 수정할 수 있다. 직전 입력 내용은 "불러오기 취소"로 복원 가능하다.
  * 바이너리 파일(NUL 바이트 포함)·크기 초과 파일은 거부하고 사유를 표시한다.
* 대상 저장소 경로·실행기는 필수/선택 입력이며, 마지막 값은 브라우저에 기억한다. 브랜치 이름은 선택(비우면 자동 생성).
* 제출 시 `POST /api/runs`로 전송한다. 파일에서 불러온 경우 원본 파일명을 `task_source_filename`으로 함께 보낸다.
* 서버는 원본 요청을 `runs/<run_id>/request.json`에 보존한다.

### FR-10. 대화형 요건 정리 (Intake)
* 새 개발 요청 창의 **대화로 정리** 탭에서, 실행 전에 요건 정리 에이전트(`prompts/00_intake.md`)와 질의응답으로 요청을 다듬는다.
* 한 턴 = 사용자 메시지 1개 → 에이전트 응답 1개. 응답은 JSON(`message`, `questions[{text, options, recommended}]`(최대 3개),
  `draft`(정리된 요건 Markdown 전체), `open_items`, `repo_findings`, `ready`)이며, JSON 이 아니면 응답 전체를 메시지로 보이고 요건은 유지한다.
* **질문 횟수 제한은 없다.** 에이전트가 `ready` 로 알리거나, 사용자가 "이제 정리해 줘"(wrap-up: 질문 없이 완성, 미답 항목은 미정 사항)로 끝낸다.
* 첫 턴만 저장소 읽기 도구(`repo_read`, `file_search`)를 허용하고 확인한 사실을 `repo_findings` 로 남긴다.
  이후 턴은 저장소를 다시 읽지 않고, 프롬프트에는 정리된 요건 + 미정 사항 + 확인한 사실 + **최근 메시지 6개**만 넣어 대화가 길어져도 크기가 일정하다.
* 사용자는 정리된 요건을 직접 편집할 수 있고, 편집본은 다음 답변(또는 wrap-up)과 함께 전송되어 에이전트가 이어받는다.
* 응답 생성에 실패한 턴은 기록하지 않는다 (같은 답변으로 재시도 가능). 한 세션에 동시에 두 요청이 오면 409.
* 확정 시 `POST /api/runs` 에 `intake_id` 와 함께 `task_prompt` = 정리된 요건 + "## 미정 사항" 을 보낸다.
  서버는 질의응답 기록을 `runs/<run_id>/intake.md` 에 저장하고 요구사항 분석 프롬프트의 `{{intake_section}}` 에 넣는다.
  분석 에이전트는 대화에서 이미 답한 내용을 "확인 필요 사항"으로 다시 올리지 않는다. 사용한 세션은 `USED` 가 되어 더 대화할 수 없다.
* 세션은 `runs/_intake/<intake_id>.json` 에 저장된다. 실행기가 Mock 이면 고정된 질문 시나리오로 동작한다.

### FR-6. 구현 기본 결정 사항
* `branch_name`: 요청에 없으면 `task_prompt`로부터 `feature/<slug>`를 자동 생성한다 (선택 입력 허용).
* 설정 스냅샷: 실행 시작 시점의 `pipeline.config.json`을 `RunState.pipeline_snapshot`으로 복사해, 실행 중 설정 변경의 영향을 받지 않는다. 그래프는 실행 중엔 스냅샷 기준으로 렌더링한다.
* 서버 재시작: 메모리 이벤트 버스의 특성상 실행 중이던 run은 재시작 시 `FAILED`로 마킹하고, 조회는 SQLite 기준으로 제공한다.
* 한도 판정: 반려 시 카운터를 먼저 증가시킨 뒤 `reject_count > max_retries` 또는 `total_loopbacks > global_max_loopbacks`이면 `FAILED_MAX_RETRIES`로 종료한다.
* `command_check`는 `mock` 실행기에서는 시뮬레이션, 실제 실행기에서는 `repo_path`에서 타임아웃과 함께 실행한다.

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
│   │   │   ├── runner.py            # AgentRunner 인터페이스·StageContext·실행기 팩토리·설치 감지
│   │   │   ├── stage_executor.py    # 단일 단계 실행: 프롬프트 렌더 → 실행기 호출 → 산출물 검증·회차 저장
│   │   │   ├── prompting.py         # 프롬프트 템플릿 렌더링 ({{task_prompt}}, {{feedback_section}} 등)
│   │   │   ├── tool_policy.py       # allowed_tools → Claude --allowedTools / Codex --sandbox 매핑
│   │   │   ├── runners/
│   │   │   │   ├── _proc.py             # 하위 프로세스 스트리밍·타임아웃(프로세스 그룹 종료)
│   │   │   │   ├── mock_runner.py       # MockRunner (시나리오 재현)
│   │   │   │   ├── claude_code_runner.py# ClaudeCodeRunner (claude -p)
│   │   │   │   └── codex_runner.py      # CodexRunner (codex exec)
│   │   │   └── gates.py             # Gate 판정기 (auto_pass, command_check, llm_review, hybrid)
│   │   ├── storage/
│   │   │   ├── db.py                # SQLite 초기화 및 RunState 영속화
│   │   │   └── artifact_store.py    # 시도 회차별 산출물 파일 저장 및 조회
│   │   ├── cli.py                   # 개발용 CLI (runners / validate-config / run-stage)
│   │   └── api/
│   │       ├── routes_pipeline.py   # GET/PUT /api/pipeline/config
│   │       ├── routes_runs.py       # POST/GET /api/runs, SSE stream, artifacts 조회
│   │       └── routes_intake.py     # 대화형 요건 정리 /api/intake (FR-10)
│   ├── configs/
│   │   └── pipeline.config.json     # 기본 6단계 파이프라인 설정 파일
│   ├── prompts/                     # 단계별 기본 프롬프트 템플릿 (.md)
│   └── tests/
│       ├── test_config_loader.py    # JSON 유효성 및 잘못된 타깃 스테이지 검증 테스트
│       ├── test_analysis_stage.py   # 요구사항 분석 단계: 렌더링·회차 저장·피드백 주입
│       ├── test_cli_runners.py      # Claude Code / Codex 실행기 (가짜 CLI 로 명령·파싱·타임아웃 검증)
│       └── test_engine_loopback.py  # 6단계 정상 완주 및 2회 루프백 후 통과 시나리오 테스트
├── frontend/
│   ├── src/
│   │   ├── types/
│   │   │   └── orchestrator.ts      # 백엔드 스키마와 동기화된 TypeScript 인터페이스
│   │   ├── api/
│   │   │   ├── client.ts            # REST 클라이언트 (VITE_USE_MOCK=true 시 mock 데이터 사용)
│   │   │   ├── mockData.ts          # 기본 설정·Mock 시나리오 반려 사유·한국어 산출물 생성기
│   │   │   └── mockServer.ts        # 브라우저 내 Mock 서버 (엔진 시뮬레이션, SSE 구독 흉내)
│   │   ├── lib/
│   │   │   └── validateConfig.ts    # 4.2 유효성 검증 규칙 클라이언트 구현 (에디터 즉시 피드백)
│   │   ├── hooks/
│   │   │   └── useRunStream.ts      # SSE 실시간 이벤트 구독 및 상태 동기화 훅 (mock 모드: 시뮬레이션 재생)
│   │   ├── components/
│   │   │   ├── HeaderBar.tsx        # 상단 실행 요약 및 총 루프백 카운터
│   │   │   ├── PipelineGraph.tsx    # React Flow 기반 동적 노드 & 루프백 엣지 그래프
│   │   │   ├── LoopbackHistory.tsx  # 회차별 반려 사유 타임라인 패널
│   │   │   ├── AgentPoolPanel.tsx   # 에이전트 역할별 상태 및 활성 도구 카드
│   │   │   ├── ArtifactInspector.tsx# 노드 클릭 시 산출물 및 v1/v2 회차 전환 뷰어
│   │   │   ├── PipelineEditorModal.tsx # JSON 파이프라인 커스터마이징 에디터 (+ 실시간 그래프 미리보기)
│   │   │   ├── LogPanel.tsx         # log_appended 실시간 로그 콘솔
│   │   │   └── ui.tsx               # 상태 배지·패널 등 공통 UI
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
      "runner": "claude_code",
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
      "runner": "claude_code",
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

> `runner`는 선택 항목이다. 위 예시처럼 단계별로 지정하지 않으면 실행 요청의 `runner` 값을 따른다.

### 4.2 파이프라인 설정 유효성 검증 규칙 (`config_loader.py`)
`PUT /api/pipeline/config` 또는 파일 로드 시 다음 조건을 반드시 검증한다:
1. `stages` 배열은 최소 1개 이상의 단계를 포함해야 한다.
2. 모든 단계의 `id`는 고유해야 하며, `order`는 중복되지 않아야 한다.
3. `gate.type`이 `auto_pass`가 아닌 경우 `on_reject_target_stage_id`가 존재해야 하며, 해당 ID는 현재 `stages` 목록 내에 존재하는 단계여야 한다.
4. `on_reject_target_stage_id`의 `order`는 현재 단계의 `order`보다 작거나 같아야 한다(앞선 단계로의 역방향 루프백만 허용).
5. `runner`가 지정된 경우 `mock` | `claude_code` | `codex` 중 하나여야 한다.

### 4.3 실행 상태 모델 (`RunState`)

```json
{
  "run_id": "run_20261212_001",
  "pipeline_id": "default-sdlc-6stage",
  "task_prompt": "OAuth 리프레시 토큰 암호화 및 만료 예외 처리 추가",
  "repo_path": "/workspace/sample-repo",
  "branch_name": "feature/oauth-rotation",
  "runner": "mock",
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
    { "role": "Dev-Coder", "status": "WORKING", "current_task": "3차 보완 코딩 진행 중", "active_tool": "file_write", "runner": "codex" },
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
| `POST` | `/api/runs` | 새 파이프라인 실행 시작 (`task_prompt`(최대 100,000자, 여러 줄 가능), `repo_path`(서버 기준 절대 경로), `runner`: `mock`\|`claude_code`\|`codex`, 선택 `branch_name`, 선택 `task_source_filename`, 선택 `intake_id`: 대화형 요건 정리 세션(FR-10), 선택 `stage_models`: 이번 실행의 단계별 모델 `{단계ID: 모델}`). 성공 시 `201 {run_id}`, 입력 오류 시 `400 {detail}` |
| `POST` | `/api/intake` | 대화형 요건 정리 시작 (`request`, `repo_path`, `runner`). 첫 에이전트 응답까지 기다려 `201 IntakeSession` 반환. 실행기 실패 시 `502` |
| `GET` | `/api/intake/{intake_id}` | 요건 정리 세션 조회 |
| `POST` | `/api/intake/{intake_id}/messages` | 답변 전송 (`text`, 선택 `draft`: 사용자가 고친 요건) → 다음 응답이 반영된 세션. 사용한 세션 `400`, 응답 생성 중 `409` |
| `POST` | `/api/intake/{intake_id}/wrap-up` | "이제 정리해 줘": 질문 없이 요건 완성 (선택 `draft`) |
| `GET` | `/api/runners` | 사용 가능한 실행기 목록과 CLI 설치/버전 상태 반환 |
| `GET` | `/api/runs` | 최근 실행(`RunState`) 목록 조회 |
| `GET` | `/api/runs/{run_id}` | 특정 실행의 현재 `RunState` 스냅샷 조회 |
| `GET` | `/api/runs/{run_id}/stream` | **SSE 스트림:** `state_updated`, `log_appended`, `run_finished` 이벤트 실시간 전송 |
| `GET` | `/api/runs/{run_id}/artifacts/{stage_id}` | 해당 단계의 모든 시도 회차(`attempt 1, 2, ...`) 산출물 메타데이터 및 본문 반환 |

---

## 6. Claude Code 단계별 구현 지시서 (Prompts)

프로젝트 루트에 본 `SPEC.md`를 배치한 뒤, Claude Code에 아래 프롬프트를 순서대로 입력하여 개발을 진행한다.

> **진행 순서 변경 (2026-12-13):** 프론트엔드 스켈레톤(Phase 3 일부, mock 데이터 기반)을 먼저 구현해 화면을 확정한 뒤 백엔드(Phase 1~2)를 진행한다. 실행 폼의 "Mock 실행 토글"은 실행기 선택(`Mock` / `Claude Code` / `Codex`)으로 대체한다.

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