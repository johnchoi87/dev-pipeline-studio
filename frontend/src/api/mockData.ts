import type { LoopbackEvent, PipelineConfig, StageConfig } from '../types/orchestrator';

/** SPEC.md 4.1 기본 6단계 파이프라인 (backend/configs/pipeline.config.json 과 동일) */
export const DEFAULT_PIPELINE_CONFIG: PipelineConfig = {
  pipeline_id: 'default-sdlc-6stage',
  name: 'Standard 6-Stage Dev Pipeline',
  global_max_loopbacks: 3,
  stages: [
    {
      id: 'analysis',
      order: 1,
      name: '요구사항 분석',
      agent_role: 'PM-Architect',
      model: 'sonnet',
      prompt_template: 'prompts/01_analysis.md',
      allowed_tools: ['repo_read', 'file_search'],
      gate: { type: 'auto_pass' },
      artifact: { filename: 'PRD_spec.md', format: 'markdown' },
    },
    {
      id: 'design',
      order: 2,
      name: '설계',
      agent_role: 'PM-Architect',
      model: 'sonnet',
      prompt_template: 'prompts/02_design.md',
      allowed_tools: ['repo_read', 'file_search'],
      gate: { type: 'auto_pass' },
      artifact: { filename: 'architecture_design.md', format: 'markdown' },
    },
    {
      id: 'dev',
      order: 3,
      name: '개발',
      agent_role: 'Dev-Coder',
      model: 'opus',
      runner: 'claude_code',
      prompt_template: 'prompts/03_dev.md',
      allowed_tools: ['repo_read', 'file_write', 'git_diff'],
      gate: { type: 'auto_pass' },
      artifact: { filename: 'changes.diff', format: 'diff' },
    },
    {
      id: 'review',
      order: 4,
      name: '개발검수',
      agent_role: 'Reviewer-QA',
      runner: 'claude_code',
      prompt_template: 'prompts/04_review.md',
      allowed_tools: ['repo_read', 'git_diff', 'semgrep_scan'],
      gate: {
        type: 'hybrid',
        deterministic_commands: ['semgrep --config auto --json'],
        on_reject_target_stage_id: 'dev',
        max_retries: 2,
      },
      artifact: { filename: 'review_report.json', format: 'json' },
    },
    {
      id: 'verify',
      order: 5,
      name: '검증',
      agent_role: 'Security-Scanner',
      prompt_template: 'prompts/05_verify.md',
      allowed_tools: ['shell_test_runner'],
      gate: {
        type: 'command_check',
        deterministic_commands: ['pytest -v'],
        on_reject_target_stage_id: 'dev',
        max_retries: 2,
      },
      artifact: { filename: 'test_verification.log', format: 'text' },
    },
    {
      id: 'pr',
      order: 6,
      name: 'PR 요청',
      agent_role: 'PR-Integrator',
      prompt_template: 'prompts/06_pr.md',
      allowed_tools: ['git_status', 'git_diff'],
      gate: { type: 'auto_pass' },
      artifact: { filename: 'PR_draft.md', format: 'markdown' },
    },
  ],
};

/** Mock 시나리오: 단계 id 별로 n번째 반려 시 사용할 사유 (개수만큼 반려 후 통과) */
export const MOCK_REJECTION_REASONS: Record<string, string[]> = {
  review: [
    '예외 처리 누락 및 토큰 만료 엣지 케이스 4개 테스트 실패',
    '보안 취약점 지적: 리프레시 토큰 평문 저장 및 암호화 누락',
  ],
};

interface ContentCtx {
  task: string;
  attempt: number;
  verdict: 'PASS' | 'REJECTED';
  reason: string | null;
  feedback: LoopbackEvent[];
}

const DEV_DIFFS = [
  `diff --git a/auth/token_store.py b/auth/token_store.py
--- a/auth/token_store.py
+++ b/auth/token_store.py
@@ -12,9 +12,16 @@ class TokenStore:
     def save_refresh_token(self, user_id: str, token: str) -> None:
-        self.db.execute("UPDATE users SET refresh=? WHERE id=?", (token, user_id))
+        expires_at = datetime.utcnow() + timedelta(days=14)
+        self.db.execute(
+            "UPDATE users SET refresh=?, refresh_expires_at=? WHERE id=?",
+            (token, expires_at, user_id),
+        )

     def rotate(self, user_id: str, old_token: str) -> str:
-        return self._issue(user_id)
+        new_token = self._issue(user_id)
+        self.save_refresh_token(user_id, new_token)
+        return new_token`,
  `diff --git a/auth/token_store.py b/auth/token_store.py
--- a/auth/token_store.py
+++ b/auth/token_store.py
@@ -20,6 +20,18 @@ class TokenStore:
     def rotate(self, user_id: str, old_token: str) -> str:
+        record = self._load(user_id)
+        if record is None:
+            raise TokenNotFoundError(user_id)
+        if record.refresh_expires_at < datetime.utcnow():
+            raise TokenExpiredError(user_id)
+        if not hmac.compare_digest(record.refresh, old_token):
+            raise TokenMismatchError(user_id)
         new_token = self._issue(user_id)
         self.save_refresh_token(user_id, new_token)
         return new_token
diff --git a/tests/test_token_store.py b/tests/test_token_store.py
+++ b/tests/test_token_store.py
@@ -0,0 +1,4 @@
+def test_rotate_expired_token_raises(store): ...
+def test_rotate_unknown_user_raises(store): ...
+def test_rotate_mismatch_raises(store): ...
+def test_rotate_success_issues_new_token(store): ...`,
  `diff --git a/auth/token_store.py b/auth/token_store.py
--- a/auth/token_store.py
+++ b/auth/token_store.py
@@ -1,4 +1,5 @@
+from auth.crypto import encrypt_token, decrypt_token
 import hmac
@@ -12,7 +13,7 @@ class TokenStore:
     def save_refresh_token(self, user_id: str, token: str) -> None:
         expires_at = datetime.utcnow() + timedelta(days=14)
         self.db.execute(
             "UPDATE users SET refresh=?, refresh_expires_at=? WHERE id=?",
-            (token, expires_at, user_id),
+            (encrypt_token(token), expires_at, user_id),
         )
@@ -26,7 +27,7 @@ class TokenStore:
-        if not hmac.compare_digest(record.refresh, old_token):
+        if not hmac.compare_digest(decrypt_token(record.refresh), old_token):
             raise TokenMismatchError(user_id)
diff --git a/auth/crypto.py b/auth/crypto.py
+++ b/auth/crypto.py
@@ -0,0 +1,9 @@
+from cryptography.fernet import Fernet
+from app.settings import TOKEN_ENC_KEY
+
+_fernet = Fernet(TOKEN_ENC_KEY)
+
+def encrypt_token(raw: str) -> str:
+    return _fernet.encrypt(raw.encode()).decode()
+
+def decrypt_token(enc: str) -> str:
+    return _fernet.decrypt(enc.encode()).decode()`,
];

function feedbackSection(feedback: LoopbackEvent[]) {
  if (!feedback.length) return '';
  return `\n## 반영한 반려 피드백\n${feedback.map((f) => `- Loop #${f.loop_index}: ${f.reason}`).join('\n')}\n`;
}

/** 단계·회차별 현실적인 한국어 Mock 산출물 생성 */
export function buildArtifactContent(stage: StageConfig, ctx: ContentCtx): string {
  const { task, attempt, verdict, reason, feedback } = ctx;
  switch (stage.id) {
    case 'analysis':
      return `# 요구사항 정의서 (PRD)

**작업:** ${task}

## 배경
현재 리프레시 토큰이 DB에 평문으로 저장되며, 만료 처리 로직이 없어 탈취 시 무기한 재사용될 위험이 있다.

## 기능 요구사항
1. 리프레시 토큰은 저장 시 대칭키로 암호화한다.
2. 토큰 회전(rotate) 시 만료 여부를 검사하고, 만료 시 \`TokenExpiredError\`를 발생시킨다.
3. 존재하지 않는 사용자/불일치 토큰은 각각 명시적 예외로 구분한다.

## 수용 기준
- [ ] 만료·미존재·불일치·정상 회전 4개 시나리오 테스트 통과
- [ ] semgrep 보안 스캔 HIGH 이슈 0건
`;
    case 'design':
      return `# 아키텍처 설계

| 구성요소 | 변경 내용 |
| --- | --- |
| \`auth/token_store.py\` | 만료 시각 컬럼 저장, 회전 시 검증 로직 추가 |
| \`auth/crypto.py\` (신규) | Fernet 기반 \`encrypt_token\` / \`decrypt_token\` |
| \`app/settings.py\` | \`TOKEN_ENC_KEY\` 환경변수 로드 |
| \`web/src/SessionExpired.tsx\` (신규) | 토큰 만료 시 재로그인 안내 |

### 4.1 시스템 구성도
초록색은 신규, 주황색은 변경 요소입니다.

\`\`\`mermaid
flowchart LR
  web["웹 클라이언트"]:::changed --> api["인증 API /auth/refresh"]:::changed
  api --> store["TokenStore"]:::changed
  store --> crypto["crypto.py 암·복호화"]:::new
  store --> db[("users 테이블")]
  settings["settings.py TOKEN_ENC_KEY"]:::changed --> crypto
  classDef new fill:#E7F6EC,stroke:#1F7A3D,stroke-width:2px
  classDef changed fill:#FFF4E0,stroke:#B45309,stroke-width:2px
\`\`\`

### 4.2 화면 시안
리프레시 토큰이 만료되면 보이는 재로그인 안내입니다 (관련: 요구사항 2).

\`\`\`mockup
<!-- 화면: 세션 만료 안내 -->
<style>
  body { margin: 0; font-family: sans-serif; background: #4A4F57; height: 420px; display: flex; align-items: center; justify-content: center; }
  .box { background: #fff; border-radius: 14px; padding: 24px 28px; width: 420px; position: relative; outline: 2px dashed #F59E0B; outline-offset: 6px; }
  .tag { position: absolute; top: -14px; right: 0; background: #F59E0B; font-size: 11px; font-weight: 700; padding: 1px 6px; border-radius: 4px; }
  h1 { font-size: 18px; margin: 0 0 8px; } p { color: #5F6772; font-size: 14px; line-height: 1.6; margin: 0 0 18px; }
  .btn { display: inline-block; background: #111418; color: #fff; padding: 10px 16px; border-radius: 8px; font-weight: 700; font-size: 14px; }
</style>
<div class="box"><span class="tag">신규</span>
  <h1>로그인이 만료되었습니다</h1>
  <p>보안을 위해 14일이 지난 로그인 정보는 다시 확인합니다. 작성 중인 내용은 저장되어 있습니다.</p>
  <span class="btn">다시 로그인</span>
</div>
\`\`\`

## 예외 계층
\`\`\`mermaid
classDiagram
  TokenError <|-- TokenNotFoundError
  TokenError <|-- TokenExpiredError
  TokenError <|-- TokenMismatchError
\`\`\`

## 처리 흐름
\`\`\`mermaid
sequenceDiagram
  participant C as 웹 클라이언트
  participant A as 인증 API
  participant S as TokenStore
  C->>A: POST /auth/refresh
  A->>S: rotate(user_id, token)
  S->>S: 복호화 후 만료 검사
  alt 만료됨
    S-->>A: TokenExpiredError
    A-->>C: 401 (재로그인 안내)
  else 정상
    S-->>A: 새 토큰 (암호화 저장)
    A-->>C: 200
  end
\`\`\`

## 마이그레이션
- \`users.refresh_expires_at TIMESTAMP NULL\` 컬럼 추가
`;
    case 'dev':
      return DEV_DIFFS[Math.min(attempt, DEV_DIFFS.length) - 1];
    case 'review':
      return JSON.stringify(
        {
          verdict,
          attempt,
          gate: 'hybrid',
          semgrep_exit_code: verdict === 'REJECTED' && attempt === 2 ? 1 : 0,
          summary: reason ?? '지적 사항이 모두 반영되었습니다. 통과.',
          findings:
            verdict === 'PASS'
              ? []
              : attempt === 1
                ? [
                    { severity: 'MEDIUM', file: 'auth/token_store.py:20', message: '만료 토큰 회전 시 예외 미처리' },
                    { severity: 'MEDIUM', file: 'tests/', message: '만료/미존재/불일치 엣지 케이스 테스트 부재' },
                  ]
                : [
                    { severity: 'HIGH', rule: 'plaintext-secret-storage', file: 'auth/token_store.py:15', message: '리프레시 토큰 평문 저장' },
                  ],
          feedback_checked: feedback.map((f) => ({ loop: f.loop_index, resolved: true })),
        },
        null,
        2,
      );
    case 'verify':
      return `$ pytest -v
============================= test session starts ==============================
collected 7 items

tests/test_token_store.py::test_rotate_expired_token_raises PASSED       [ 14%]
tests/test_token_store.py::test_rotate_unknown_user_raises PASSED        [ 28%]
tests/test_token_store.py::test_rotate_mismatch_raises PASSED            [ 42%]
tests/test_token_store.py::test_rotate_success_issues_new_token PASSED   [ 57%]
tests/test_crypto.py::test_encrypt_roundtrip PASSED                      [ 71%]
tests/test_crypto.py::test_ciphertext_differs_from_plain PASSED          [ 85%]
tests/test_migration.py::test_refresh_expires_at_column PASSED           [100%]

============================== 7 passed in 1.84s ===============================
`;
    case 'pr':
      return `# PR: 리프레시 토큰 암호화 및 만료 예외 처리

## 변경 요약
- 리프레시 토큰을 Fernet으로 암호화하여 저장
- 토큰 회전 시 만료/미존재/불일치 예외 처리 추가
- 관련 테스트 7건 추가

## 검수 이력
- 개발검수 2회 반려 후 3차 통과 (예외 처리 누락 → 평문 저장)
- \`pytest -v\` 7 passed, semgrep HIGH 0건

## 체크리스트
- [x] 마이그레이션 스크립트 포함
- [x] \`TOKEN_ENC_KEY\` 배포 환경변수 등록 필요
`;
    default:
      return defaultContent(stage, ctx);
  }
}

function defaultContent(stage: StageConfig, ctx: ContentCtx): string {
  const fb = ctx.feedback.map((f) => `Loop #${f.loop_index}: ${f.reason}`);
  switch (stage.artifact.format) {
    case 'json':
      return JSON.stringify(
        { stage: stage.id, attempt: ctx.attempt, verdict: ctx.verdict, reason: ctx.reason, feedback_applied: fb },
        null,
        2,
      );
    case 'diff':
      return `diff --git a/${stage.id}.txt b/${stage.id}.txt\n--- a/${stage.id}.txt\n+++ b/${stage.id}.txt\n@@ -0,0 +1 @@\n+${stage.name} ${ctx.attempt}차 변경`;
    case 'text':
      return `[${stage.name}] ${ctx.attempt}차 실행 로그\n작업: ${ctx.task}\n판정: ${ctx.verdict}\n${fb.join('\n')}`;
    default:
      return `# ${stage.name} (${ctx.attempt}차)\n\n작업: ${ctx.task}\n${feedbackSection(ctx.feedback)}`;
  }
}
