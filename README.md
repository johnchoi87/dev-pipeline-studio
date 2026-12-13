# DevAgent Orchestrator (dev-pipeline-studio)

JSON 설정으로 정의한 개발 파이프라인(요구사항 분석 → 설계 → 개발 → 개발검수 → 검증 → PR 요청)을
멀티 에이전트(Mock / Claude Code / Codex)로 실행하고, 진행 상황을 웹 대시보드로 관측하는 로컬 도구입니다.
상세 명세는 [SPEC.md](SPEC.md)를 참고하세요.

## 진행 현황 (Step 1)

| 영역 | 상태 |
| --- | --- |
| 프론트엔드 대시보드 (그래프·루프백 이력·에이전트 풀·산출물 검사기·JSON 에디터·개발 요청 입력) | 완료 (Mock 서버 / 실제 API 모드) |
| 백엔드 API (`/api/pipeline/config`, `/api/runs`, SSE, 산출물 조회, `/api/runners`) | 완료 |
| 실행기 (Mock / Claude Code / Codex) | 완료 |
| 요구사항 분석 에이전트 (`prompts/01_analysis.md`) | 완료 |
| 설계 에이전트 (`prompts/02_design.md`, PRD 입력 · 요구사항 누락 점검) | 완료 — 실행은 개발 단계 직전에서 종료 |
| 개발·검수·검증·PR 에이전트 | 예정 (프롬프트가 없는 단계에서 실행이 정상 종료됨) |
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
