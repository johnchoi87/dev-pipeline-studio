/**
 * 브라우저 내 Mock 요건 정리 세션 (backend app/orchestrator/intake.py 의 mock_turn 과 같은 시나리오).
 * 실행기와 상관없이 고정된 질문 두 묶음을 묻고, 세 번째 응답에서 ready 를 알린다.
 */
import type { IntakeMessage, IntakeQuestion, IntakeSession, StartIntakeRequest } from '../types/orchestrator';

const TURN_MS = 900;
const sessions = new Map<string, IntakeSession>();
let seq = 0;

const clone = <T,>(v: T): T => structuredClone(v);
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
const now = () => new Date().toISOString();

const SCRIPT: { message: string; questions: IntakeQuestion[] }[] = [
  {
    message: '(Mock) 저장소를 실제로 읽지는 않았습니다. 요청 내용을 기준으로 먼저 두 가지를 확인할게요.',
    questions: [
      { text: '이번 변경의 범위는?', options: ['기존 기능 수정', '새 기능 추가', '둘 다'], recommended: null },
      { text: '완료를 어떻게 확인할까요?', options: ['자동 테스트 추가', '수동 확인 절차', '둘 다'], recommended: '자동 테스트 추가' },
    ],
  },
  {
    message: '답변을 요건에 반영했습니다. 호환성과 제약도 정해 주세요.',
    questions: [
      { text: '기존 동작과의 호환성은?', options: ['기존 동작 유지 (하위 호환)', '바뀌어도 됨'], recommended: '기존 동작 유지 (하위 호환)' },
      { text: '특히 신경 쓸 제약이 있나요?', options: ['성능', '보안', '특별히 없음'], recommended: null },
    ],
  },
];

const turns = (s: IntakeSession) => s.messages.filter((m) => m.role === 'assistant').length;

function mockDraft(s: IntakeSession): string {
  // 사용자가 직접 고친 요건이 있으면 그것을 이어받고, 함께 보낸 답변과 그 뒤 답변만 덧붙인다
  const editedAt = s.messages.map((m) => typeof m.meta.edited_draft === 'string').lastIndexOf(true);
  if (editedAt >= 0) {
    const later = s.messages
      .slice(editedAt)
      .filter((m) => m.role === 'user' && m.meta.mode !== 'wrap_up')
      .flatMap((m) => m.text.split('\n').filter((l) => l.trim()).map((l) => `- ${l.trim()}`));
    const base = s.messages[editedAt].meta.edited_draft as string;
    return later.length ? `${base.trimEnd()}\n\n## 추가로 확인된 사항\n${later.join('\n')}\n` : base;
  }
  const title = s.initial_request.trim().split('\n')[0].replace(/^#+\s*/, '').trim().slice(0, 80) || '개발 요청';
  const answers = s.messages.slice(1).filter((m) => m.role === 'user' && m.meta.mode !== 'wrap_up').flatMap((m) => m.text.split('\n').filter((l) => l.trim()).map((l) => `- ${l.trim()}`));
  return (
    `# ${title}\n\n## 목적\n${s.initial_request.trim()}\n\n` +
    `## 범위\n- 포함: 위 요청에 명시된 기능\n- 제외: 요청과 무관한 리팩터링\n\n` +
    `## 확인된 사항\n${answers.join('\n') || '- (아직 없음)'}\n\n## 수용 기준\n- 확인된 사항이 모두 반영된다\n- 기존 테스트가 모두 통과한다\n`
  );
}

function assistantTurn(s: IntakeSession, mode: 'first' | 'reply' | 'wrap_up') {
  const idx = turns(s);
  const msg = (text: string, questions: IntakeQuestion[]): IntakeMessage => ({
    role: 'assistant',
    text,
    questions,
    created_at: now(),
    meta: { runner: s.runner, tools_used: idx === 0 ? 2 : 0, duration_ms: TURN_MS, parse_error: false },
  });
  if (mode === 'wrap_up' || idx >= SCRIPT.length) {
    const last = [...s.messages].reverse().find((m) => m.role === 'assistant');
    s.open_items = mode === 'wrap_up' && last ? last.questions.map((q) => q.text) : [];
    s.messages.push(
      msg(mode === 'wrap_up' ? '대화를 마무리하고 요건을 정리했습니다.' : '더 확인할 내용이 없습니다. 오른쪽 요건을 확인하고 확정하세요.', []),
    );
    s.draft = mockDraft(s);
    s.ready = true;
    return;
  }
  const step = SCRIPT[idx];
  s.messages.push(msg(step.message, clone(step.questions)));
  s.draft = mockDraft(s);
  s.open_items = step.questions.map((q) => q.text);
  if (idx === 0) s.repo_findings = ['(Mock) 저장소를 읽지 않음'];
  s.ready = false;
}

function get(id: string): IntakeSession {
  const s = sessions.get(id);
  if (!s) throw new Error(`요건 정리 세션 '${id}' 을(를) 찾을 수 없습니다.`);
  return s;
}

async function proceed(id: string, text: string, mode: 'reply' | 'wrap_up', draft?: string): Promise<IntakeSession> {
  const s = get(id);
  if (s.status !== 'ACTIVE') throw new Error('이미 실행에 사용한 요건 정리 세션입니다. 새로 시작하세요.');
  const edited = draft !== undefined && draft.trim() && draft.trim() !== s.draft.trim();
  if (edited) s.draft = draft.trim();
  s.messages.push({ role: 'user', text, questions: [], created_at: now(), meta: { mode, ...(edited ? { draft_edited: true, edited_draft: s.draft } : {}) } });
  await sleep(TURN_MS);
  assistantTurn(s, mode);
  s.updated_at = now();
  return clone(s);
}

export const mockIntake = {
  async start(req: StartIntakeRequest): Promise<IntakeSession> {
    if (!req.request.trim()) throw new Error('요청 내용이 비어 있습니다.');
    if (!req.repo_path.trim().startsWith('/')) throw new Error(`repo_path 는 절대 경로여야 합니다: ${req.repo_path}`);
    seq += 1;
    const s: IntakeSession = {
      intake_id: `intake_mock_${String(seq).padStart(3, '0')}`,
      repo_path: req.repo_path.trim(),
      runner: req.runner,
      initial_request: req.request.trim(),
      status: 'ACTIVE',
      messages: [{ role: 'user', text: req.request.trim(), questions: [], created_at: now(), meta: {} }],
      draft: '',
      open_items: [],
      repo_findings: [],
      ready: false,
      run_id: null,
      created_at: now(),
      updated_at: now(),
    };
    await sleep(TURN_MS * 1.5);
    assistantTurn(s, 'first');
    sessions.set(s.intake_id, s);
    return clone(s);
  },
  reply: (id: string, text: string, draft?: string) => proceed(id, text.trim(), 'reply', draft),
  wrapUp: (id: string, draft?: string) => proceed(id, '이제 정리해 줘', 'wrap_up', draft),
  /** startRun 이 intake_id 를 받으면 호출: 세션을 사용 완료로 표시 */
  markUsed(id: string, runId: string) {
    const s = get(id);
    if (s.status !== 'ACTIVE') throw new Error('이미 실행에 사용한 요건 정리 세션입니다.');
    s.status = 'USED';
    s.run_id = runId;
  },
  assertUsable(id: string) {
    if (get(id).status !== 'ACTIVE') throw new Error('이미 실행에 사용한 요건 정리 세션입니다.');
  },
};
