import { useEffect, useRef, useState } from 'react';
import { Bot, Check, CircleCheck, Loader2, Pencil, Send, Sparkles } from 'lucide-react';
import type { IntakeMessage, IntakeQuestion, IntakeSession } from '../types/orchestrator';
import { RUNNER_LABELS } from '../types/orchestrator';
import { usageDetail, usageShort } from '../lib/usage';
import { MarkdownView } from './MarkdownView';

interface Props {
  session: IntakeSession;
  /** 화면에서 보여 주는(사용자가 고쳤을 수 있는) 정리된 요건 */
  draft: string;
  draftEdited: boolean;
  onDraftChange: (text: string) => void;
  busy: { kind: 'reply' | 'wrap_up'; since: number } | null;
  error: string | null;
  onReply: (text: string) => void;
  onWrapUp: () => void;
}

/** 선택한 답과 직접 입력을 한 메시지로 합친다: "질문 → 선택지" 한 줄씩 + 자유 입력 */
export function composeReply(questions: IntakeQuestion[], picks: Record<number, string>, free: string): string {
  const lines = questions.flatMap((q, i) => (picks[i] ? [`${q.text} → ${picks[i]}`] : []));
  if (free.trim()) lines.push(free.trim());
  return lines.join('\n');
}

function Elapsed({ since }: { since: number }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  return <>{Math.floor((Date.now() - since) / 1000)}초</>;
}

function UserBubble({ m }: { m: IntakeMessage }) {
  return (
    <div className="flex flex-col items-end gap-1">
      <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-[#111418] px-3.5 py-2.5 text-[14px] leading-6 text-slate-50">{m.text}</div>
      {m.meta.draft_edited && <span className="text-[11px] text-slate-500">정리된 요건을 직접 고쳐서 함께 보냄</span>}
    </div>
  );
}

function AssistantBubble({
  m,
  active,
  picks,
  onPick,
}: {
  m: IntakeMessage;
  active: boolean;
  picks: Record<number, string>;
  onPick: (qi: number, option: string) => void;
}) {
  const info = [
    m.meta.runner ? RUNNER_LABELS[m.meta.runner] : null,
    m.meta.tools_used ? `도구 ${m.meta.tools_used}회 사용` : null,
    m.meta.duration_ms ? `${Math.max(1, Math.round(m.meta.duration_ms / 1000))}초` : null,
    m.meta.usage ? usageShort(m.meta.usage) : null,
  ].filter(Boolean);
  return (
    <div className="flex items-start gap-2.5">
      <span className="mt-5 inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-indigo-50 text-indigo-700">
        <Bot className="size-4" aria-hidden />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="text-xs text-slate-500">요건 정리 에이전트{info.length ? ` · ${info.join(' · ')}` : ''}</span>
        <div className={`flex flex-col gap-3 rounded-2xl rounded-tl-md bg-slate-50 px-3.5 py-3 text-[14px] leading-6 ${active && m.questions.length ? 'ring-2 ring-amber-400' : ''}`}>
          <p className="whitespace-pre-wrap">{m.text}</p>
          {m.meta.parse_error && <p className="text-xs text-amber-800">응답 형식이 달라 정리된 요건은 갱신되지 않았습니다. 같은 답을 다시 보내거나 이어서 대화하세요.</p>}
          {m.questions.map((q, qi) => (
            <fieldset key={qi} className="flex flex-col gap-1.5">
              <legend className="mb-1.5 text-[13px] font-bold">
                {qi + 1}. {q.text}
              </legend>
              {q.options.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {q.options.map((opt) => {
                    const picked = picks[qi] === opt;
                    return (
                      <button
                        key={opt}
                        type="button"
                        disabled={!active}
                        aria-pressed={picked}
                        onClick={() => onPick(qi, opt)}
                        className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-[13px] ${
                          picked
                            ? 'border-[#111418] bg-[#111418] font-semibold text-white'
                            : active
                              ? 'border-slate-300 bg-white hover:border-slate-500'
                              : 'border-slate-200 text-slate-400'
                        }`}
                      >
                        {picked && <Check className="size-3.5" aria-hidden />}
                        {opt}
                        {q.recommended === opt && <span className={picked ? 'text-slate-300' : 'text-slate-500'}>(권장)</span>}
                      </button>
                    );
                  })}
                </div>
              )}
            </fieldset>
          ))}
        </div>
      </div>
    </div>
  );
}

export function IntakeChat({ session, draft, draftEdited, onDraftChange, busy, error, onReply, onWrapUp }: Props) {
  const [picks, setPicks] = useState<Record<number, string>>({});
  const [free, setFree] = useState('');
  const [editing, setEditing] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const lastAssistant = [...session.messages].reverse().find((m) => m.role === 'assistant');
  const questions = lastAssistant?.questions ?? [];
  const active = session.status === 'ACTIVE' && !busy;
  const reply = composeReply(questions, picks, free);

  // 새 응답이 오면 선택을 비우고 맨 아래로 스크롤
  useEffect(() => {
    setPicks({});
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: 'smooth' });
  }, [session.messages.length, busy]);

  function send() {
    if (!active || !reply) return;
    onReply(reply);
    setFree('');
  }

  return (
    <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
      <section aria-label="대화" className="flex min-h-0 flex-col border-slate-200 lg:border-r">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs text-slate-500">
          <span>
            대상 저장소 <b className="font-mono font-medium text-slate-800">{session.repo_path}</b>
          </span>
          <span>
            실행기 <b className="text-slate-800">{RUNNER_LABELS[session.runner]}</b> (읽기 전용)
          </span>
          {session.usage && (
            <span title={usageDetail(session.usage)}>
              대화 사용량 <b className="text-slate-800">{usageShort(session.usage)}</b>
            </span>
          )}
          <span className="ml-auto font-semibold text-slate-600">질문 {session.messages.filter((m) => m.role === 'assistant' && m.questions.length).length}회째 · 횟수 제한 없음</span>
        </div>

        <div ref={scroller} className="flex min-h-[260px] flex-1 flex-col gap-4 overflow-y-auto px-4 py-4">
          {session.messages.map((m, i) =>
            m.role === 'user' ? (
              <UserBubble key={i} m={m} />
            ) : (
              <AssistantBubble
                key={i}
                m={m}
                active={active && m === lastAssistant}
                picks={m === lastAssistant ? picks : {}}
                onPick={(qi, opt) => setPicks((p) => ({ ...p, [qi]: p[qi] === opt ? '' : opt }))}
              />
            ),
          )}
          {busy && (
            <div className="flex items-center gap-2 text-[13px] text-slate-600" role="status">
              <Loader2 className="size-4 animate-spin" aria-hidden />
              {busy.kind === 'wrap_up' ? '요건을 마무리하는 중…' : '답변을 반영하는 중…'} <Elapsed since={busy.since} />
            </div>
          )}
          {session.ready && !busy && (
            <div className="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-[13px] text-emerald-900">
              <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>에이전트가 더 물을 것이 없다고 판단했습니다. 오른쪽 요건을 확인하고 아래에서 확정하세요. 더 말하고 싶은 것이 있으면 이어서 보내도 됩니다.</span>
            </div>
          )}
          {error && (
            <div role="alert" className="whitespace-pre-line rounded-lg border border-red-200 bg-red-50 p-3 text-[13px] text-red-800">
              {error}
              <span className="mt-1 block text-xs text-red-700">답변은 기록되지 않았습니다. 다시 보내면 같은 내용으로 재시도합니다.</span>
            </div>
          )}
        </div>

        <div className="flex flex-col gap-2 border-t border-slate-200 px-4 py-3">
          <div className="flex items-end gap-2">
            <label htmlFor="intake-reply" className="sr-only">
              답변
            </label>
            <textarea
              id="intake-reply"
              value={free}
              onChange={(e) => setFree(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  send();
                }
              }}
              disabled={session.status !== 'ACTIVE'}
              rows={2}
              placeholder={questions.length ? '선택지 대신 직접 답하거나, 덧붙일 말을 쓰세요. 모르면 "미정"이라고 해도 됩니다.' : '더 전하고 싶은 요건이 있으면 쓰세요.'}
              className="block min-w-0 flex-1 resize-none rounded-xl border border-slate-300 px-3 py-2 text-[14px] leading-6 outline-none focus:border-slate-900"
            />
            <button
              type="button"
              onClick={send}
              disabled={!active || !reply}
              className="inline-flex h-11 items-center gap-1.5 rounded-xl bg-[#111418] px-4 text-sm font-bold text-white disabled:opacity-40"
            >
              <Send className="size-4" aria-hidden /> 보내기
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
            <span>{reply ? `보낼 내용: ${reply.split('\n').length}줄` : '선택지를 누르거나 직접 입력하세요'} · ⌘/Ctrl + Enter 보내기</span>
            <span className="ml-auto">더 물을 게 없으면 에이전트가 알려 줍니다. 그 전에 끝내려면</span>
            <button
              type="button"
              onClick={onWrapUp}
              disabled={!active || session.ready}
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-300 px-3 text-[13px] font-semibold text-slate-800 hover:bg-slate-50 disabled:opacity-40"
            >
              <Sparkles className="size-3.5" aria-hidden /> 이제 정리해 줘
            </button>
          </div>
        </div>
      </section>

      <aside aria-label="정리된 요건" className="flex min-h-0 flex-col bg-slate-50/60">
        <div className="flex items-center gap-2 border-b border-slate-200 px-4 py-2">
          <h3 className="flex-1 text-sm font-bold">정리된 요건</h3>
          {draftEdited && <span className="text-xs font-semibold text-amber-700">직접 수정함 · 다음 답변과 함께 전달</span>}
          <button
            type="button"
            onClick={() => setEditing((v) => !v)}
            disabled={session.status !== 'ACTIVE'}
            aria-pressed={editing}
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 text-xs hover:bg-slate-50"
          >
            <Pencil className="size-3.5" aria-hidden /> {editing ? '미리보기' : '직접 편집'}
          </button>
        </div>
        <div className="flex min-h-[200px] flex-1 flex-col gap-3 overflow-y-auto px-4 py-3">
          {editing ? (
            <textarea
              aria-label="정리된 요건 편집"
              value={draft}
              onChange={(e) => onDraftChange(e.target.value)}
              className="min-h-[320px] flex-1 resize-none rounded-lg border border-slate-300 bg-white p-3 font-mono text-[13px] leading-5 outline-none focus:border-slate-900"
            />
          ) : draft.trim() ? (
            <div className="md-body text-[13px]">
              <MarkdownView>{draft}</MarkdownView>
            </div>
          ) : (
            <p className="text-sm text-slate-500">아직 정리된 내용이 없습니다.</p>
          )}
          {session.open_items.length > 0 && (
            <div className="rounded-lg border border-dashed border-amber-400 bg-amber-50 px-3 py-2.5 text-[13px]">
              <b className="text-amber-900">미정 사항 {session.open_items.length}</b>
              <ul className="mt-1 list-disc pl-5 text-slate-800">
                {session.open_items.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
              <p className="mt-1.5 text-xs text-slate-600">미정인 채로 확정하면 요구사항 분석 에이전트가 PRD 의 "확인 필요 사항"으로 넘깁니다.</p>
            </div>
          )}
          {session.repo_findings.length > 0 && (
            <details className="text-xs text-slate-600">
              <summary className="cursor-pointer">저장소에서 확인한 사실 {session.repo_findings.length}건</summary>
              <ul className="mt-1 list-disc pl-5">
                {session.repo_findings.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </details>
          )}
          <p className="text-xs text-slate-500">질의응답 기록 {session.messages.length}건은 실행 시 요구사항 분석 단계에 함께 전달됩니다.</p>
        </div>
      </aside>
    </div>
  );
}
