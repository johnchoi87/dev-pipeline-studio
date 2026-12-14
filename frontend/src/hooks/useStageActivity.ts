import { useEffect, useMemo, useState } from 'react';
import type { LogLine, RunState } from '../types/orchestrator';

/** 응답을 생성하는 동안에는 에이전트가 로그를 내지 않는다. 이만큼 조용하면 "응답 작성 중"으로 본다. */
export const QUIET_MS = 15_000;
/** 이보다 오래 조용하면 멈춘 것일 수 있다고 알린다. */
export const STALL_MS = 10 * 60_000;

export interface StageActivity {
  stageId: string;
  /** 이 단계의 마지막 로그 이후 경과 시간 */
  quietMs: number;
  phase: 'working' | 'writing' | 'stalled';
}

/** 실행 중인 단계가 지금 무엇을 하는지(마지막 로그 이후 얼마나 지났는지) 1초마다 계산한다. */
export function useStageActivity(run: RunState | null, logs: LogLine[]): StageActivity | null {
  const stageId = run?.status === 'RUNNING' ? run.current_stage_id : null;
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!stageId) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [stageId]);

  const lastAt = useMemo(() => {
    if (!stageId) return null;
    for (let i = logs.length - 1; i >= 0; i--) if (logs[i].stage_id === stageId) return Date.parse(logs[i].timestamp);
    return run ? Date.parse(run.updated_at) : null;
  }, [stageId, logs, run]);

  if (!stageId || lastAt == null) return null;
  const quietMs = Math.max(0, now - lastAt);
  return { stageId, quietMs, phase: quietMs >= STALL_MS ? 'stalled' : quietMs >= QUIET_MS ? 'writing' : 'working' };
}

export function fmtQuiet(ms: number) {
  const s = Math.floor(ms / 1000);
  return s < 60 ? `${s}초` : `${Math.floor(s / 60)}분 ${String(s % 60).padStart(2, '0')}초`;
}
