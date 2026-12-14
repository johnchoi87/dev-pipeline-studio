import { useEffect, useRef } from 'react';
import { Terminal } from 'lucide-react';
import type { LogLine } from '../types/orchestrator';
import { Panel, fmtTime } from './ui';
import { fmtQuiet, type StageActivity } from '../hooks/useStageActivity';

const LEVEL: Record<LogLine['level'], string> = {
  info: 'text-slate-300',
  warn: 'text-amber-300',
  error: 'text-red-400',
};

export function LogPanel({
  logs,
  connected,
  activity = null,
  stageName,
}: {
  logs: LogLine[];
  connected: boolean;
  activity?: StageActivity | null;
  stageName?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [logs.length]);

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-1.5">
          <Terminal className="size-4" aria-hidden /> 실행 로그 (log_appended)
        </span>
      }
      right={
        <span className={`text-xs ${connected ? 'text-green-700' : 'text-slate-400'}`}>{connected ? '● 스트림 연결됨' : '○ 연결 안 됨'}</span>
      }
    >
      <div ref={ref} className="h-44 overflow-y-auto rounded-lg bg-[#0f1216] p-3 font-mono text-xs leading-5">
        {logs.length === 0 ? (
          <span className="text-slate-500">로그가 없습니다.</span>
        ) : (
          logs.map((l, i) => (
            <div key={i} className={LEVEL[l.level]}>
              <span className="text-slate-500">{fmtTime(l.timestamp)}</span> {l.message}
            </div>
          ))
        )}
      </div>
      {activity && activity.phase !== 'working' && (
        <p
          role="status"
          className={`mt-2 flex items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium ${activity.phase === 'stalled' ? 'bg-red-50 text-red-800' : 'bg-amber-50 text-amber-900'}`}
        >
          <span className="size-2 shrink-0 animate-pulse rounded-full bg-current" aria-hidden />
          {activity.phase === 'writing'
            ? `[${stageName ?? activity.stageId}] 응답 작성 중 — 마지막 로그 이후 ${fmtQuiet(activity.quietMs)}. 문서를 쓰는 동안에는 로그가 나오지 않습니다.`
            : `[${stageName ?? activity.stageId}] ${fmtQuiet(activity.quietMs)}째 응답이 없습니다. 에이전트가 멈췄을 수 있습니다.`}
        </p>
      )}
    </Panel>
  );
}
