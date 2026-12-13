import { useEffect, useRef } from 'react';
import { Terminal } from 'lucide-react';
import type { LogLine } from '../types/orchestrator';
import { Panel, fmtTime } from './ui';

const LEVEL: Record<LogLine['level'], string> = {
  info: 'text-slate-300',
  warn: 'text-amber-300',
  error: 'text-red-400',
};

export function LogPanel({ logs, connected }: { logs: LogLine[]; connected: boolean }) {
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
    </Panel>
  );
}
