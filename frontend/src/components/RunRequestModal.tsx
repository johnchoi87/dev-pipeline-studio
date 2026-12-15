import { useEffect, useRef, useState, type DragEvent, type FormEvent } from 'react';
import { FileText, FileUp, Loader2, MessagesSquare, Play, RotateCcw, Undo2, X } from 'lucide-react';
import { api } from '../api/client';
import type { IntakeSession, PipelineConfig, RunnerInfo, RunnerType, StartRunRequest } from '../types/orchestrator';
import { DEFAULT_ENABLED_RUNNERS, MODEL_CHOICES, RUNNER_LABELS, intakeTaskPrompt } from '../types/orchestrator';
import { IntakeChat } from './IntakeChat';

const MAX_FILE_BYTES = 512 * 1024;
const MAX_CHARS = 100_000; // backend MAX_TASK_PROMPT_CHARS 와 동일
const ACCEPT = '.md,.markdown,.txt,.text,.json,.yaml,.yml,.csv,.log,text/*';
const PREFS_KEY = 'dps.runRequest.prefs';

interface Props {
  open: boolean;
  runners: RunnerInfo[];
  /** 단계별 기본 모델 표시용 (설정의 model 값) */
  config?: PipelineConfig | null;
  onClose: () => void;
  onSubmit: (req: StartRunRequest) => Promise<void>;
}

interface Prefs {
  repo_path: string;
  runner: RunnerType;
  /** 설계 단계 모델 ('' = 설정값 사용) */
  design_model?: string;
}

function loadPrefs(): Prefs {
  try {
    const p = JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}');
    return {
      repo_path: typeof p.repo_path === 'string' ? p.repo_path : '',
      runner: typeof p.runner === 'string' ? p.runner : 'mock',
      design_model: MODEL_CHOICES.some((m) => m.id === p.design_model) ? p.design_model : '',
    };
  } catch {
    return { repo_path: '', runner: 'mock' };
  }
}

/** 텍스트 파일만 허용: 크기 제한 + NUL 바이트(바이너리) 검사 */
async function readTextFile(file: File): Promise<string> {
  if (file.size > MAX_FILE_BYTES) throw new Error(`파일이 너무 큽니다 (${Math.ceil(file.size / 1024)}KB > ${MAX_FILE_BYTES / 1024}KB).`);
  const text = await file.text();
  if (text.includes('\u0000')) throw new Error('텍스트 파일이 아닌 것 같습니다 (바이너리 내용 포함).');
  return text.replace(/^﻿/, '').replace(/\r\n?/g, '\n');
}

export function RunRequestModal({ open, runners, config = null, onClose, onSubmit }: Props) {
  const [task, setTask] = useState('');
  const [repo, setRepo] = useState('');
  const [runner, setRunner] = useState<RunnerType>('mock');
  const [designModel, setDesignModel] = useState('');
  const [branch, setBranch] = useState('');
  const [source, setSource] = useState<{ name: string; chars: number } | null>(null);
  const [undoText, setUndoText] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  // 대화형 요건 정리 — 창을 닫아도 상태를 유지해 다시 열면 이어서 대화할 수 있다
  const [mode, setMode] = useState<'direct' | 'chat'>('direct');
  const [session, setSession] = useState<IntakeSession | null>(null);
  const [draft, setDraft] = useState('');
  const [draftEdited, setDraftEdited] = useState(false);
  const [busy, setBusy] = useState<{ kind: 'start' | 'reply' | 'wrap_up'; since: number } | null>(null);
  const [chatError, setChatError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const prefs = loadPrefs();
    setRepo((r) => r || prefs.repo_path);
    // 저장된 실행기가 지금은 꺼져 있으면(예: Codex) Mock 으로 되돌린다
    const ids: string[] = runners.length ? runners.map((r) => r.id) : DEFAULT_ENABLED_RUNNERS;
    setRunner(ids.includes(prefs.runner) ? prefs.runner : 'mock');
    setDesignModel(prefs.design_model ?? '');
    setSubmitError(null);
    setFileError(null);
    setTimeout(() => textarea.current?.focus(), 0);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && !submitting && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose, submitting]);

  if (!open) return null;

  async function loadFile(file: File | undefined) {
    if (!file) return;
    setFileError(null);
    try {
      const text = await readTextFile(file);
      setUndoText(task); // 불러오기 직전 내용을 되돌리기용으로 보관
      setTask(text);
      setSource({ name: file.name, chars: text.length });
      textarea.current?.focus();
    } catch (e) {
      setFileError(e instanceof Error ? e.message : String(e));
    } finally {
      if (fileInput.current) fileInput.current.value = '';
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    void loadFile(e.dataTransfer.files?.[0]);
  }

  function undoLoad() {
    if (undoText === null) return;
    setTask(undoText);
    setUndoText(null);
    setSource(null);
  }

  const runnerOptions: RunnerInfo[] = runners.length
    ? runners
    : DEFAULT_ENABLED_RUNNERS.map((id) => ({ id, label: RUNNER_LABELS[id], available: true, version: null }));
  const selectedRunner = runnerOptions.find((r) => r.id === runner);
  // 설계 단계 모델: Claude Code 로 실행할 때만 의미가 있다 (Mock 은 모델을 쓰지 않음)
  const designStage = config?.stages.find((s) => s.id === 'design');
  const effectiveRunner = mode === 'chat' && session ? session.runner : runner;
  const designRunner = designStage?.runner ?? effectiveRunner;
  const showDesignModel = !!designStage && effectiveRunner !== 'mock' && designRunner === 'claude_code';
  const stageModels = showDesignModel && designModel ? { stage_models: { design: designModel } } : {};
  const tooLong = task.length > MAX_CHARS;
  const inChat = mode === 'chat' && session !== null;
  const canStart = task.trim().length > 0 && repo.trim().length > 0 && !tooLong && !submitting && !busy && selectedRunner?.available !== false;
  const canSubmit = inChat ? session.status === 'ACTIVE' && !busy && !submitting && draft.trim().length > 0 : canStart;

  function savePrefs() {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ repo_path: repo.trim(), runner, design_model: designModel } satisfies Prefs));
  }

  function applySession(s: IntakeSession) {
    setSession(s);
    setDraft(s.draft);
    setDraftEdited(false);
  }

  function resetChat() {
    setSession(null);
    setDraft('');
    setDraftEdited(false);
    setChatError(null);
  }

  async function chatCall(kind: 'start' | 'reply' | 'wrap_up', call: () => Promise<IntakeSession>) {
    setBusy({ kind, since: Date.now() });
    setChatError(null);
    try {
      applySession(await call());
    } catch (err) {
      setChatError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  function startChat() {
    if (!canStart) return;
    savePrefs();
    void chatCall('start', () => api.startIntake({ request: task, repo_path: repo.trim(), runner }));
  }

  async function submit(e?: FormEvent) {
    e?.preventDefault();
    if (mode === 'chat' && !session) return startChat();
    if (!canSubmit) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      if (inChat) {
        await onSubmit({
          task_prompt: intakeTaskPrompt(draft, session.open_items, session.initial_request),
          repo_path: session.repo_path,
          runner: session.runner,
          intake_id: session.intake_id,
          ...(branch.trim() ? { branch_name: branch.trim() } : {}),
          ...stageModels,
        });
        savePrefs();
        resetChat();
      } else {
        await onSubmit({
          task_prompt: task,
          repo_path: repo.trim(),
          runner,
          ...(branch.trim() ? { branch_name: branch.trim() } : {}),
          ...(source ? { task_source_filename: source.name } : {}),
          ...stageModels,
        });
        savePrefs();
      }
      setTask('');
      setBranch('');
      setSource(null);
      setUndoText(null);
      onClose();
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onMouseDown={(e) => e.target === e.currentTarget && !submitting && onClose()}>
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="run-request-title"
        onSubmit={submit}
        className={`flex max-h-[92vh] w-full flex-col overflow-hidden rounded-2xl bg-white shadow-2xl ${inChat ? 'h-[92vh] max-w-6xl' : 'max-w-4xl'}`}
      >
        <div className="flex flex-col gap-2 border-b border-slate-200 px-5 pt-3">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 id="run-request-title" className="text-base font-bold">새 개발 요청</h2>
              <p className="text-xs text-slate-500">
                {mode === 'direct'
                  ? '요청 내용을 직접 입력하거나 파일(.md, .txt 등)을 불러와 수정한 뒤 실행하세요. 요구사항 분석 에이전트가 이 내용을 입력으로 받습니다.'
                  : '에이전트가 저장소를 살펴보고 질문합니다. 답하다 보면 오른쪽에 요건이 정리되고, 확정하면 그 내용으로 파이프라인을 실행합니다.'}
              </p>
            </div>
            <button type="button" onClick={onClose} disabled={submitting} aria-label="닫기" className="rounded-lg p-2 hover:bg-slate-100">
              <X className="size-5" />
            </button>
          </div>
          <div role="tablist" aria-label="요청 방식" className="flex gap-1">
            {(
              [
                ['direct', '직접 입력'],
                ['chat', '대화로 정리'],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={mode === id}
                onClick={() => setMode(id)}
                className={`-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm ${
                  mode === id ? 'border-amber-400 font-bold text-slate-900' : 'border-transparent text-slate-500 hover:text-slate-800'
                }`}
              >
                {id === 'chat' && <MessagesSquare className="size-4" aria-hidden />}
                {label}
                {id === 'chat' && session && <span className="rounded bg-amber-100 px-1.5 text-[11px] font-bold text-amber-800">진행 중</span>}
              </button>
            ))}
          </div>
        </div>

        {inChat ? (
          <IntakeChat
            session={session}
            draft={draft}
            draftEdited={draftEdited}
            onDraftChange={(text) => {
              setDraft(text);
              setDraftEdited(text.trim() !== session.draft.trim());
            }}
            busy={busy && busy.kind !== 'start' ? { kind: busy.kind, since: busy.since } : null}
            error={chatError}
            onReply={(text) => void chatCall('reply', () => api.replyIntake(session.intake_id, text, draftEdited ? draft : undefined))}
            onWrapUp={() => void chatCall('wrap_up', () => api.wrapUpIntake(session.intake_id, draftEdited ? draft : undefined))}
          />
        ) : (

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-5">
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor="task-text" className="text-sm font-semibold">
                {mode === 'chat' ? '처음 요청' : '개발 요청'} <span className="text-red-600">*</span>
                {mode === 'chat' && <span className="ml-1 font-normal text-slate-500">(짧게 써도 됩니다. 에이전트가 질문하며 구체화합니다)</span>}
              </label>
              <div className="flex flex-wrap items-center gap-2">
                {source && (
                  <span className="inline-flex items-center gap-1 rounded-md bg-blue-50 px-2 py-1 text-xs text-blue-800">
                    <FileText className="size-3.5" aria-hidden />
                    {source.name} 불러옴 ({source.chars.toLocaleString()}자)
                  </span>
                )}
                {undoText !== null && (
                  <button type="button" onClick={undoLoad} className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 px-2.5 text-xs hover:bg-slate-50">
                    <Undo2 className="size-3.5" aria-hidden /> 불러오기 취소
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => fileInput.current?.click()}
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-300 px-3 text-xs font-medium hover:bg-slate-50"
                >
                  <FileUp className="size-3.5" aria-hidden /> 파일 불러오기
                </button>
                <input ref={fileInput} type="file" accept={ACCEPT} className="hidden" onChange={(e) => void loadFile(e.target.files?.[0])} />
              </div>
            </div>

            <div
              className={`relative rounded-lg border ${dragging ? 'border-2 border-dashed border-blue-500 bg-blue-50/40' : tooLong ? 'border-red-400' : 'border-slate-300'}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
            >
              <textarea
                id="task-text"
                ref={textarea}
                value={task}
                onChange={(e) => setTask(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void submit();
                }}
                rows={mode === 'chat' ? 8 : 14}
                placeholder={'무엇을 개발할지 설명하세요. 파일을 여기로 끌어다 놓아도 됩니다.\n\n예)\n대시보드의 실행 이력에 검색과 상태 필터를 추가한다.\n- task_prompt 키워드와 run_id 로 검색\n- RUNNING / COMPLETED / FAILED 필터'}
                className="block w-full resize-y rounded-lg bg-transparent p-3 font-mono text-[13px] leading-5 outline-none"
              />
              {dragging && (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-lg text-sm font-semibold text-blue-700">
                  놓으면 파일 내용을 불러옵니다
                </div>
              )}
            </div>
            <div className="flex flex-wrap justify-between gap-2 text-xs">
              <span className={fileError ? 'text-red-700' : 'text-slate-500'}>
                {fileError ??
                  `파일을 불러오면 현재 입력 내용을 대체합니다 (불러오기 취소로 복원 가능). ⌘/Ctrl + Enter 로 ${mode === 'chat' ? '대화 시작' : '실행'}`}
              </span>
              <span className={tooLong ? 'font-semibold text-red-700' : 'text-slate-500'}>
                {task.length.toLocaleString()} / {MAX_CHARS.toLocaleString()}자
              </span>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-[2fr_1fr]">
            <div className="flex flex-col gap-1.5">
              <label htmlFor="repo-path" className="text-sm font-semibold">
                대상 저장소 경로 (repo_path) <span className="text-red-600">*</span>
              </label>
              <input
                id="repo-path"
                value={repo}
                onChange={(e) => setRepo(e.target.value)}
                placeholder="/Users/me/workspace/my-repo (서버 기준 절대 경로)"
                className="h-10 rounded-lg border border-slate-300 px-3 font-mono text-[13px] outline-none focus:border-slate-900"
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <label htmlFor="runner-select" className="text-sm font-semibold">실행기</label>
              <select
                id="runner-select"
                value={runner}
                onChange={(e) => setRunner(e.target.value as RunnerType)}
                className="h-10 rounded-lg border border-slate-300 bg-white px-2 text-sm outline-none focus:border-slate-900"
              >
                {runnerOptions.map((r) => (
                  <option key={r.id} value={r.id} disabled={!r.available}>
                    {r.label}
                    {r.version ? ` · ${r.version}` : ''}
                    {!r.available ? ' (미설치)' : ''}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {showDesignModel && (
            <fieldset className="flex flex-col gap-1.5">
              <legend className="mb-1.5 text-sm font-semibold">
                설계 단계 모델 <span className="font-normal text-slate-500">(이번 실행에만 적용)</span>
              </legend>
              <div className="flex flex-wrap gap-2">
                {[{ id: '', label: `설정값${designStage?.model ? ` (${designStage.model})` : ''}`, hint: '파이프라인 설정 그대로' }, ...MODEL_CHOICES].map((m) => (
                  <label
                    key={m.id || 'default'}
                    className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm ${designModel === m.id ? 'border-slate-900 bg-slate-900 text-white' : 'border-slate-300 bg-white hover:bg-slate-50'}`}
                  >
                    <input type="radio" name="design-model" value={m.id} checked={designModel === m.id} onChange={() => setDesignModel(m.id)} className="sr-only" />
                    <span className="font-semibold">{m.label}</span>
                    <span className={`text-xs ${designModel === m.id ? 'text-slate-300' : 'text-slate-500'}`}>{m.hint}</span>
                  </label>
                ))}
              </div>
              {designModel === 'haiku' && (
                <p className="text-xs text-slate-500">Haiku 는 비용이 가장 적지만, 큰 변경에서는 다이어그램·화면 시안의 정확도가 떨어질 수 있습니다.</p>
              )}
            </fieldset>
          )}
          {mode === 'direct' && (
          <div className="flex flex-col gap-1.5">
            <label htmlFor="branch-name" className="text-sm font-semibold">
              브랜치 이름 <span className="font-normal text-slate-500">(선택 · 비우면 요청 내용으로 자동 생성)</span>
            </label>
            <input
              id="branch-name"
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
              placeholder="feature/..."
              className="h-10 rounded-lg border border-slate-300 px-3 font-mono text-[13px] outline-none focus:border-slate-900"
            />
          </div>
          )}
          {mode === 'chat' && (
            <p className="text-xs text-slate-500">
              요건 정리 에이전트는 선택한 실행기로 저장소를 읽기만 합니다. 첫 응답은 저장소를 살펴보느라 오래 걸릴 수 있고, 이후 응답은 저장소를 다시 읽지 않아 빠릅니다.
            </p>
          )}
          {mode === 'chat' && busy?.kind === 'start' && (
            <div role="status" className="flex items-center gap-2 rounded-lg bg-slate-50 px-3 py-2.5 text-[13px] text-slate-700">
              <Loader2 className="size-4 animate-spin" aria-hidden /> 에이전트가 요청을 읽고 저장소를 살펴보는 중입니다…
            </div>
          )}
          {mode === 'chat' && chatError && (
            <div role="alert" className="whitespace-pre-line rounded-lg border border-red-200 bg-red-50 p-3 text-[13px] text-red-800">
              {chatError}
            </div>
          )}
          <p className="text-xs text-slate-500">Mock 을 고르면 모든 단계를 Mock 으로 시험 실행합니다. 그 외에는 단계에 지정된 실행기가 우선합니다 (예: 개발검수 = Claude Code).</p>

          {submitError && !inChat && (
            <div role="alert" className="whitespace-pre-line rounded-lg border border-red-200 bg-red-50 p-3 text-[13px] text-red-800">
              {submitError}
            </div>
          )}
        </div>
        )}

        {inChat && submitError && (
          <div role="alert" className="whitespace-pre-line border-t border-red-200 bg-red-50 px-5 py-2 text-[13px] text-red-800">
            {submitError}
          </div>
        )}
        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-200 px-5 py-3">
          {inChat && (
            <>
              <label htmlFor="intake-branch" className="text-sm text-slate-600">
                브랜치
              </label>
              <input
                id="intake-branch"
                value={branch}
                onChange={(e) => setBranch(e.target.value)}
                placeholder="비우면 자동 생성"
                className="h-9 w-56 rounded-lg border border-slate-300 px-2.5 font-mono text-[13px] outline-none focus:border-slate-900"
              />
              <span className="min-w-[200px] flex-1 text-xs text-slate-500">확정하면 정리된 요건(미정 사항 포함)이 개발 요청이 되고 요구사항 분석부터 시작합니다.</span>
              <button
                type="button"
                onClick={resetChat}
                disabled={!!busy || submitting}
                className="inline-flex h-9 items-center gap-1 rounded-lg border border-slate-200 px-3 text-sm hover:bg-slate-50 disabled:opacity-50"
              >
                <RotateCcw className="size-3.5" aria-hidden /> 처음부터 다시
              </button>
            </>
          )}
          <button type="button" onClick={onClose} disabled={submitting} className="h-9 rounded-lg border border-slate-200 px-4 text-sm hover:bg-slate-50">
            취소
          </button>
          <button
            type="submit"
            disabled={mode === 'chat' && !session ? !canStart : !canSubmit}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-amber-400 px-4 text-sm font-bold text-[#111418] hover:bg-amber-300 disabled:opacity-50"
          >
            {mode === 'chat' && !session ? <MessagesSquare className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
            {submitting ? '요청 중…' : mode === 'direct' ? '개발 요청 실행' : !session ? (busy ? '응답 기다리는 중…' : '대화 시작') : '요건 확정하고 실행'}
          </button>
        </div>
      </form>
    </div>
  );
}
