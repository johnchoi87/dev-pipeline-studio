import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { LogLine, RunState } from '../types/orchestrator';

const MAX_LOGS = 500;

/** GET /api/runs/{run_id}/stream 구독 → RunState·로그 실시간 동기화 */
export function useRunStream(runId: string | null) {
  const [run, setRun] = useState<RunState | null>(null);
  const [logs, setLogs] = useState<LogLine[]>([]);
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    setRun(null);
    setLogs([]);
    setConnected(false);
    if (!runId) return;

    let cancelled = false;
    // 스트림이 첫 스냅샷을 보내기 전까지 REST 스냅샷으로 화면을 채운다.
    api
      .getRun(runId)
      .then((s) => !cancelled && setRun((prev) => prev ?? s))
      .catch(() => undefined);

    const unsubscribe = api.subscribe(
      runId,
      (ev) => {
        if (cancelled) return;
        if (ev.type === 'log_appended') setLogs((prev) => [...prev, ev.data].slice(-MAX_LOGS));
        else setRun(ev.data);
      },
      (ok) => !cancelled && setConnected(ok),
    );
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [runId]);

  return { run, logs, connected };
}
