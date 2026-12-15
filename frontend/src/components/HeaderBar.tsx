import { useEffect, useState } from 'react';
import { Braces, GitBranch, Plus, RotateCcw, Workflow } from 'lucide-react';
import type { PipelineConfig, RunState, RunSummary } from '../types/orchestrator';
import { RUNNER_LABELS } from '../types/orchestrator';
import { usageDetail, usageShort } from '../lib/usage';
import { RunStatusBadge, fmtDuration } from './ui';

interface Props {
  runs: RunSummary[];
  selectedRunId: string | null;
  onSelectRun: (runId: string | null) => void;
  run: RunState | null;
  config: PipelineConfig | null;
  mockMode: boolean;
  onOpenRequest: () => void;
  onOpenEditor: () => void;
}

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

export function HeaderBar({ runs, selectedRunId, onSelectRun, run, config, mockMode, onOpenRequest, onOpenEditor }: Props) {
  const running = run?.status === 'RUNNING';
  const now = useNow(running);

  const working = run?.agents.filter((a) => a.status === 'WORKING').length ?? 0;
  const total = run?.agents.length ?? 0;
  const elapsed = run
    ? fmtDuration((run.finished_at ? new Date(run.finished_at).getTime() : running ? now : new Date(run.updated_at).getTime()) - new Date(run.started_at).getTime())
    : '--:--';
  const maxLoops = run?.pipeline_snapshot.global_max_loopbacks ?? config?.global_max_loopbacks ?? 0;

  return (
    <header>
      <div className="flex flex-wrap items-center gap-4 bg-[#111418] px-6 py-3 text-slate-100">
        <div className="flex items-center gap-2.5 text-base font-bold">
          <Workflow className="size-5 text-amber-400" aria-hidden />
          DevAgent Orchestrator
          {mockMode && (
            <span className="rounded bg-slate-700 px-1.5 py-0.5 text-[10px] font-semibold text-slate-300" title="백엔드 없이 브라우저 내 Mock 서버로 동작 중">
              MOCK SERVER
            </span>
          )}
        </div>

        <div className="flex-1" />
        <button
          type="button"
          onClick={onOpenRequest}
          className="inline-flex h-10 items-center gap-1.5 rounded-lg bg-amber-400 px-4 text-sm font-bold text-[#111418] hover:bg-amber-300"
        >
          <Plus className="size-4" aria-hidden />
          새 개발 요청
        </button>

        <button
          type="button"
          onClick={onOpenEditor}
          className="inline-flex h-10 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-[13px] hover:bg-slate-800"
        >
          <Braces className="size-4" aria-hidden />
          파이프라인 설정(JSON)
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-x-7 gap-y-3 border-b border-slate-200 bg-white px-6 py-3">
        <div className="flex flex-col gap-0.5">
          <label htmlFor="run-select" className="text-xs text-slate-500">run_id</label>
          <select
            id="run-select"
            value={selectedRunId ?? ''}
            onChange={(e) => onSelectRun(e.target.value || null)}
            className="max-w-56 rounded border border-slate-200 bg-white py-0.5 font-mono text-sm font-medium"
          >
            <option value="">현재 설정 미리보기</option>
            {runs.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.run_id} · {r.status}
              </option>
            ))}
          </select>
        </div>
        <div className="flex min-w-0 flex-[1_1_260px] flex-col gap-0.5">
          <span className="text-xs text-slate-500">작업</span>
          <span className="truncate font-semibold" title={run?.task_prompt}>{run ? taskTitle(run.task_prompt) : `${config?.name ?? '-'} (실행 전)`}</span>
        </div>
        {run && <RunStatusBadge status={run.status} />}
        {run && <Stat label="실행기" value={RUNNER_LABELS[run.runner]} />}
        <Stat label="활성 에이전트" value={`${working} / ${total} Working`} />
        <Stat label="경과 시간" value={elapsed} mono />
        {run?.usage && <Stat label="사용량" value={usageShort(run.usage)} title={usageDetail(run.usage)} />}
        <div className="flex flex-col gap-0.5">
          <span className="text-xs text-slate-500">총 루프백</span>
          <span className={`inline-flex items-center gap-1 font-bold ${run?.total_loopbacks ? 'text-red-700' : ''}`}>
            <RotateCcw className="size-3.5" aria-hidden />
            {run?.total_loopbacks ?? 0} / {maxLoops}
          </span>
        </div>
        <div className="flex flex-col gap-0.5">
          <span className="text-xs text-slate-500">브랜치</span>
          <span
            className="inline-flex items-center gap-1 font-mono text-[13px]"
            title={run?.workspace_path ? `작업 공간: ${run.workspace_path}\n기준 커밋: ${run.base_commit ?? '-'}` : undefined}
          >
            <GitBranch className="size-3.5" aria-hidden />
            {run?.branch_name ?? '-'}
            {run?.base_commit && <span className="text-slate-500">← {run.base_commit.slice(0, 7)}</span>}
          </span>
        </div>
      </div>
    </header>
  );
}

/** 여러 줄 요청의 첫 줄을 제목으로 사용 (Markdown 제목 기호 제거) */
function taskTitle(task: string) {
  const first = task.split('\n').find((l) => l.trim()) ?? '';
  return first.replace(/^#+\s*/, '').trim();
}

function Stat({ label, value, mono, title }: { label: string; value: string; mono?: boolean; title?: string }) {
  return (
    <div className="flex flex-col gap-0.5" title={title}>
      <span className="text-xs text-slate-500">{label}</span>
      <span className={`font-bold ${mono ? 'font-mono' : ''}`}>{value}</span>
    </div>
  );
}
