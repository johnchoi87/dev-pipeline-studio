# DevAgent Orchestrator (dev-pipeline-studio)

JSON 설정으로 정의한 개발 파이프라인(요구사항 분석 → 설계 → 개발 → 개발검수 → 검증 → PR 요청)을
멀티 에이전트(Mock / Claude Code / Codex)로 실행하고, 진행 상황을 웹 대시보드로 관측하는 로컬 도구입니다.
상세 명세는 [SPEC.md](SPEC.md)를 참고하세요.

## 화면

> 아래 화면은 백엔드 없이 동작하는 **브라우저 내 Mock 서버** 모드(`npm run dev`)에서 캡처했습니다.
> Mock 시나리오는 개발검수 단계가 두 번 반려한 뒤 통과하도록 고정되어 있습니다.
> 실제 백엔드에서는 게이트 판정(반려·루프백)이 아직 구현되지 않았습니다 (진행 현황 참고).

**실행 대시보드** — 파이프라인 그래프, 루프백 이력, 에이전트 풀을 실시간(SSE)으로 보여 줍니다.
개발검수가 반려하면 빨간 점선이 되돌아갈 단계(개발)를 가리키고, 반려 사유가 루프백 이력에 쌓입니다.

![실행 대시보드: 개발검수 반려 후 루프백](docs/images/dashboard-running.jpg)

**새 개발 요청** — 요청 내용을 직접 입력하거나 텍스트 파일(.md, .txt 등)을 불러와 고친 뒤 실행합니다.

![새 개발 요청 입력 창](docs/images/run-request.jpg)

**산출물 검사기** — 단계 노드를 누르면 회차별(v1, v2, v3) 산출물을 비교할 수 있습니다.
개발 단계는 반영한 반려 피드백, 에이전트 작업 보고, 실제 변경(diff)을 함께 보여 줍니다.

![산출물 검사기: 개발 단계 3차 작업 보고와 diff](docs/images/artifact-inspector.jpg)

**파이프라인 설정** — 단계를 JSON으로 추가·수정하고, 검증 결과와 그래프 미리보기를 바로 확인합니다.

![파이프라인 설정 편집기](docs/images/pipeline-editor.jpg)

## 진행 현황 (Step 1)

| 영역 | 상태 |
| --- | --- |
| 프론트엔드 대시보드 (그래프·루프백 이력·에이전트 풀·산출물 검사기·JSON 에디터·개발 요청 입력) | 완료 (Mock 서버 / 실제 API 모드) |
| 백엔드 API (`/api/pipeline/config`, `/api/runs`, SSE, 산출물 조회, `/api/runners`) | 완료 |
| 실행기 (Mock / Claude Code / Codex) — Codex 는 기본 꺼짐, `DEVAGENT_ENABLE_CODEX=1` 로 켬 | 완료 |
| 사용량 기록(단계·회차·실행·요건 정리) · 가벼운 Claude Code 세션 · 단계별 모델(`model`/`effort`) | 완료 |
| 실행 요청에서 설계 단계 모델 선택 (설정값 / Haiku / Sonnet / Opus, 이번 실행에만 적용) | 완료 |
| 대화형 요건 정리 (`prompts/00_intake.md`, 질문 ⇄ 답변으로 요청을 다듬은 뒤 실행 · 질의응답 기록을 분석 단계에 전달) | 완료 |
| 요구사항 분석 에이전트 (`prompts/01_analysis.md`) | 완료 |
| 설계 에이전트 (`prompts/02_design.md`, PRD 입력 · 요구사항 누락 점검 · 백엔드 변경은 Mermaid 구성도·시퀀스 다이어그램, 화면 변경은 HTML 화면 시안) | 완료 |
| 개발 에이전트 (`prompts/03_dev.md`, 실행별 git worktree·전용 브랜치에서 코드 수정, diff·작업 보고 저장) | 완료 — 실행은 개발검수 직전에서 종료 |
| 검수·검증·PR 에이전트 | 예정 (프롬프트가 없는 단계에서 실행이 정상 종료됨) |
| 게이트 판정(command_check / llm_review / hybrid) 및 루프백 | 예정 |

## 실행 방법

### 백엔드
```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload --port 8000
```

### 프론트엔드
```bash
cd frontend
npm install
VITE_USE_MOCK=false npm run dev   # 실제 백엔드(:8000) 사용
npm run dev                       # 백엔드 없이 브라우저 내 Mock 서버로 동작
```
브라우저에서 http://localhost:5173 → **새 개발 요청**에서 요청을 입력하거나 파일을 불러와 실행합니다.
**대화로 정리** 탭을 고르면 에이전트가 저장소를 살펴보고 질문하며 요건을 정리합니다. 질문 횟수 제한은 없고,
에이전트가 더 물을 것이 없다고 알리거나 **이제 정리해 줘**를 누르면 마무리됩니다. **요건 확정하고 실행**을 누르면
정리된 요건(미정 사항 포함)이 개발 요청이 되고, 질의응답 기록은 요구사항 분석 단계에 함께 전달됩니다.
첫 응답은 저장소를 읽느라 시간이 걸리고(Claude Code 기준 20초 안팎), 이후 응답은 저장소를 다시 읽지 않습니다.

- 대상 저장소는 커밋이 하나 이상 있는 **git 저장소**여야 합니다 (개발 단계가 git worktree 에서 작업).
- 개발 단계의 변경은 `runs/<run_id>/workspace` (대상 저장소의 worktree, 전용 브랜치)에 커밋되고, 원래 작업 트리는 바뀌지 않습니다.
  확인 후 `git -C <repo> log <branch>` 로 보거나 병합하고, 정리할 때는 `git -C <repo> worktree remove <workspace>` 를 사용합니다.
- 실행기를 **Mock** 으로 고르면 단계 설정과 관계없이 모든 단계가 Mock 으로 실행됩니다 (LLM 미사용 시험 실행).

### 단일 단계 CLI (백엔드 없이)
```bash
cd backend
.venv/bin/python -m app.cli runners                 # 실행기 설치 여부
.venv/bin/python -m app.cli run-stage analysis \
  --task "작업 요청" --repo /path/to/repo --runner claude_code --run-id my_run --show
.venv/bin/python -m app.cli run-stage design \
  --task "작업 요청" --repo /path/to/repo --runner claude_code --run-id my_run --show   # 같은 run 의 PRD 를 입력으로 사용
```

## 테스트·검사
```bash
cd backend && .venv/bin/python -m pytest && .venv/bin/ruff check app tests
cd frontend && npm run build
```

## 디렉터리
```
backend/   FastAPI 서버, 오케스트레이션 엔진, 실행기, 프롬프트 템플릿, 테스트
frontend/  React + Vite + Tailwind + React Flow 대시보드
runs/      실행 데이터·산출물 (git 제외)
SPEC.md    요구사항·기술 설계 명세
```
