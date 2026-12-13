import { ArrowRight } from 'lucide-react';
import type { RunState } from '../types/orchestrator';
import { EmptyState, Panel, fmtTime } from './ui';

export function LoopbackHistory({ run }: { run: RunState | null }) {
  const history = run?.loopback_history ?? [];
  const max = run?.pipeline_snapshot.global_max_loopbacks;
  return (
    <Panel
      title="루프백 이력 · Retry History"
      right={run && <span className="text-xs text-slate-500">전체 {run.total_loopbacks} / {max}</span>}
    >
      {history.length === 0 ? (
        <EmptyState>{run ? '아직 반려된 단계가 없습니다.' : '실행을 선택하면 루프백 이력이 표시됩니다.'}</EmptyState>
      ) : (
        <ol className="flex max-h-80 flex-col gap-2.5 overflow-y-auto">
          {history.map((l) => {
            const stage = run!.pipeline_snapshot.stages.find((s) => s.id === l.from_stage_id);
            const rejects = run!.stage_states[l.from_stage_id]?.reject_count ?? 0;
            return (
              <li key={l.loop_index} className="flex flex-col gap-1.5 rounded-lg border border-red-200 bg-red-50/50 p-3">
                <div className="flex items-center justify-between">
                  <b className="text-red-700">Loop #{l.loop_index}</b>
                  <span className="font-mono text-xs text-slate-500">{fmtTime(l.timestamp)}</span>
                </div>
                <span className="inline-flex items-center gap-1.5 text-[13px] font-medium">
                  {l.from_stage_name} <ArrowRight className="size-3.5 text-red-500" aria-hidden /> {l.to_stage_name}
                </span>
                <p className="text-[13px] text-slate-700">
                  <span className="text-slate-500">반려 사유 · </span>
                  {l.reason}
                </p>
                <p className="text-xs text-slate-500">
                  반영 목표: {l.to_stage_name} 재작업 시 위 지적사항 해소 · {stage?.name} 한도 {Math.min(rejects, stage?.gate.max_retries ?? 2)}/{stage?.gate.max_retries ?? 2}
                </p>
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
}
