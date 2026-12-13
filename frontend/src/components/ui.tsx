import type { ReactNode } from 'react';
import type { AgentStatus, RunStatus, RunnerType, StageStatus } from '../types/orchestrator';
import { RUNNER_LABELS } from '../types/orchestrator';

export const STAGE_STYLE: Record<StageStatus, { label: string; card: string; badge: string }> = {
  PENDING: { label: '○ PENDING', card: 'border-slate-300 bg-slate-50', badge: 'text-slate-500' },
  RUNNING: {
    label: '● RUNNING',
    card: 'border-amber-500 border-2 bg-amber-50 ring-4 ring-amber-200/70',
    badge: 'text-amber-800',
  },
  REJECTED: { label: '✕ REJECTED', card: 'border-red-500 border-2 bg-red-50', badge: 'text-red-700' },
  COMPLETED: { label: '✓ COMPLETED', card: 'border-green-500 bg-green-50', badge: 'text-green-700' },
  FAILED: { label: '⚠ FAILED', card: 'border-red-700 border-2 border-dashed bg-red-50', badge: 'text-red-800' },
};

const RUN_STYLE: Record<RunStatus, string> = {
  PENDING: 'bg-slate-100 text-slate-600',
  RUNNING: 'bg-amber-100 text-amber-800',
  COMPLETED: 'bg-green-100 text-green-800',
  FAILED: 'bg-red-100 text-red-700',
  FAILED_MAX_RETRIES: 'bg-red-100 text-red-700',
};

export function RunStatusBadge({ status }: { status: RunStatus }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-bold ${RUN_STYLE[status]}`}>
      {status === 'RUNNING' && <span className="size-1.5 animate-pulse rounded-full bg-amber-600" />}
      {status}
    </span>
  );
}

const AGENT_STYLE: Record<AgentStatus, string> = {
  IDLE: 'bg-slate-100 text-slate-600',
  WORKING: 'bg-amber-100 text-amber-800',
  WAITING: 'bg-blue-50 text-blue-700',
};

export function AgentStatusBadge({ status }: { status: AgentStatus }) {
  return <span className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${AGENT_STYLE[status]}`}>{status}</span>;
}

const RUNNER_STYLE: Record<RunnerType, string> = {
  mock: 'bg-slate-100 text-slate-700 border-slate-200',
  claude_code: 'bg-orange-50 text-orange-800 border-orange-200',
  codex: 'bg-indigo-50 text-indigo-800 border-indigo-200',
};

export function RunnerBadge({ runner }: { runner: RunnerType }) {
  return (
    <span className={`shrink-0 whitespace-nowrap rounded border px-1.5 py-px text-[10px] font-semibold ${RUNNER_STYLE[runner]}`}>
      {RUNNER_LABELS[runner]}
    </span>
  );
}

export function Panel({ title, right, children, className = '' }: { title: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`flex min-w-0 flex-col gap-3 rounded-xl border border-slate-200 bg-white p-4 ${className}`}>
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold">{title}</h2>
        {right}
      </div>
      {children}
    </section>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">{children}</div>;
}

export const fmtTime = (iso: string) =>
  new Date(iso).toLocaleTimeString('ko-KR', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });

export function fmtDuration(ms: number) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const mm = String(m).padStart(2, '0');
  const ss = String(sec).padStart(2, '0');
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
