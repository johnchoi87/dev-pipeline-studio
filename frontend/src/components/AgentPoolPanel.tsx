import { Bot, Wrench } from 'lucide-react';
import type { AgentState, PipelineConfig, RunState } from '../types/orchestrator';
import { sortedStages } from '../lib/validateConfig';
import { AgentStatusBadge, Panel, RunnerBadge } from './ui';

function previewAgents(config: PipelineConfig): AgentState[] {
  const out: AgentState[] = [];
  for (const s of sortedStages(config)) {
    if (!out.some((a) => a.role === s.agent_role))
      out.push({ role: s.agent_role, status: 'WAITING', current_task: null, active_tool: null, runner: s.runner ?? null });
  }
  return out;
}

export function AgentPoolPanel({ run, config }: { run: RunState | null; config: PipelineConfig }) {
  const agents = run?.agents ?? previewAgents(config);
  const working = agents.filter((a) => a.status === 'WORKING').length;
  return (
    <Panel title="에이전트 풀 · Agent Pool" right={<span className="text-xs text-slate-500">{working} / {agents.length} Working</span>}>
      <ul className="flex flex-col gap-2">
        {agents.map((a) => (
          <li
            key={a.role}
            className={`flex items-center justify-between gap-2 rounded-lg px-3 py-2.5 ${a.status === 'WORKING' ? 'border-2 border-amber-400 bg-amber-50/60' : 'border border-slate-200'}`}
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <Bot className={`size-5 shrink-0 ${a.status === 'WORKING' ? 'text-amber-600' : 'text-slate-400'}`} aria-hidden />
              <div className="flex min-w-0 flex-col gap-0.5">
                <span className="flex items-center gap-1.5 font-semibold">
                  {a.role}
                  {a.runner && <RunnerBadge runner={a.runner} />}
                </span>
                <span className="truncate text-xs text-slate-500">{a.current_task ?? '대기'}</span>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              {a.active_tool && (
                <span className="inline-flex items-center gap-1 rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[11px] text-slate-100">
                  <Wrench className="size-3" aria-hidden />
                  {a.active_tool}
                </span>
              )}
              <AgentStatusBadge status={a.status} />
            </div>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
