import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, X } from 'lucide-react';
import { api } from '../api/client';
import { DEFAULT_PIPELINE_CONFIG } from '../api/mockData';
import { validatePipelineConfig } from '../lib/validateConfig';
import type { PipelineConfig } from '../types/orchestrator';
import { PipelineGraph } from './PipelineGraph';

interface Props {
  open: boolean;
  config: PipelineConfig | null;
  onClose: () => void;
  onSaved: (config: PipelineConfig) => void;
}

export function PipelineEditorModal({ open, config, onClose, onSaved }: Props) {
  const [text, setText] = useState('');
  const [saving, setSaving] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  useEffect(() => {
    if (open && config) {
      setText(JSON.stringify(config, null, 2));
      setServerError(null);
    }
  }, [open, config]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const parsed = useMemo(() => {
    try {
      return { result: validatePipelineConfig(JSON.parse(text)), syntaxError: null as string | null };
    } catch (e) {
      return { result: null, syntaxError: e instanceof Error ? e.message : String(e) };
    }
  }, [text]);

  if (!open) return null;

  const valid = parsed.result?.ok ? parsed.result.config : null;
  const errors = parsed.syntaxError ? [`JSON 문법 오류: ${parsed.syntaxError}`] : parsed.result && !parsed.result.ok ? parsed.result.errors : [];

  async function save() {
    if (!valid) return;
    setSaving(true);
    setServerError(null);
    try {
      const saved = await api.putConfig(valid);
      onSaved(saved);
      onClose();
    } catch (e) {
      setServerError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" aria-labelledby="editor-title" className="flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
          <div>
            <h2 id="editor-title" className="text-base font-bold">파이프라인 설정 (pipeline.config.json)</h2>
            <p className="text-xs text-slate-500">단계 추가·수정·삭제·순서 변경 후 저장하면 다음 실행부터 적용됩니다. 실행 중인 run 은 시작 시점 스냅샷을 사용합니다.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="닫기" className="rounded-lg p-2 hover:bg-slate-100">
            <X className="size-5" />
          </button>
        </div>

        <div className="grid min-h-0 flex-1 grid-cols-1 gap-0 overflow-auto lg:grid-cols-2">
          <div className="flex min-h-[420px] flex-col border-slate-200 lg:border-r">
            <label htmlFor="config-json" className="sr-only">파이프라인 JSON</label>
            <textarea
              id="config-json"
              value={text}
              onChange={(e) => setText(e.target.value)}
              spellCheck={false}
              className="min-h-[420px] flex-1 resize-none bg-[#111418] p-4 font-mono text-xs leading-5 text-slate-100 outline-none"
            />
          </div>
          <div className="flex min-w-0 flex-col gap-3 p-4">
            <h3 className="text-sm font-semibold">그래프 미리보기</h3>
            <div className="rounded-lg border border-slate-200">
              {valid ? (
                <PipelineGraph config={valid} run={null} height={260} />
              ) : (
                <div className="flex h-[260px] items-center justify-center text-sm text-slate-400">유효한 설정일 때 미리보기가 표시됩니다.</div>
              )}
            </div>
            {errors.length > 0 || serverError ? (
              <div className="flex flex-col gap-1 rounded-lg border border-red-200 bg-red-50 p-3 text-[13px] text-red-800">
                <span className="inline-flex items-center gap-1.5 font-semibold">
                  <AlertTriangle className="size-4" aria-hidden /> 유효성 검증 실패
                </span>
                <ul className="list-disc pl-5">
                  {[...errors, ...(serverError ? serverError.split('\n') : [])].map((e, i) => (
                    <li key={i}>{e}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <div className="inline-flex items-center gap-1.5 rounded-lg border border-green-200 bg-green-50 p-3 text-[13px] text-green-800">
                <CheckCircle2 className="size-4" aria-hidden /> 유효한 설정입니다 · 단계 {valid?.stages.length}개
              </div>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-5 py-3">
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => valid && setText(JSON.stringify(valid, null, 2))}
              disabled={!valid}
              className="h-9 rounded-lg border border-slate-200 px-3 text-sm hover:bg-slate-50 disabled:opacity-50"
            >
              포맷 정리
            </button>
            <button
              type="button"
              onClick={() => setText(JSON.stringify(DEFAULT_PIPELINE_CONFIG, null, 2))}
              className="h-9 rounded-lg border border-slate-200 px-3 text-sm hover:bg-slate-50"
            >
              기본 6단계로 되돌리기
            </button>
          </div>
          <div className="flex gap-2">
            <button type="button" onClick={onClose} className="h-9 rounded-lg border border-slate-200 px-4 text-sm hover:bg-slate-50">
              취소
            </button>
            <button
              type="button"
              onClick={save}
              disabled={!valid || saving}
              className="h-9 rounded-lg bg-slate-900 px-4 text-sm font-semibold text-white hover:bg-slate-700 disabled:opacity-50"
            >
              {saving ? '저장 중…' : '저장'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
