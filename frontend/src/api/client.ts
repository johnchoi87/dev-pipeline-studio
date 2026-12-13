import type {
  IntakeSession,
  PipelineConfig,
  RunState,
  RunSummary,
  RunnerInfo,
  StageArtifacts,
  StartIntakeRequest,
  StartRunRequest,
  StreamEvent,
} from '../types/orchestrator';
import { mockIntake } from './mockIntake';
import { mockServer } from './mockServer';

/** VITE_USE_MOCK=false 일 때만 실제 백엔드(/api → :8000)를 호출한다. */
export const isMockMode = (import.meta.env.VITE_USE_MOCK ?? 'true') !== 'false';

export interface OrchestratorApi {
  getConfig(): Promise<PipelineConfig>;
  putConfig(config: unknown): Promise<PipelineConfig>;
  listRunners(): Promise<RunnerInfo[]>;
  listRuns(): Promise<RunSummary[]>;
  getRun(runId: string): Promise<RunState>;
  startRun(req: StartRunRequest): Promise<{ run_id: string }>;
  getArtifacts(runId: string, stageId: string): Promise<StageArtifacts>;
  /** 대화형 요건 정리: 각 호출은 에이전트 응답이 나올 때까지 기다린다 (실제 실행기는 수십 초 걸릴 수 있음). */
  startIntake(req: StartIntakeRequest): Promise<IntakeSession>;
  replyIntake(intakeId: string, text: string, draft?: string): Promise<IntakeSession>;
  wrapUpIntake(intakeId: string, draft?: string): Promise<IntakeSession>;
  /** SSE 구독. 반환값은 구독 해제 함수. */
  subscribe(runId: string, listener: (ev: StreamEvent) => void, onConnection?: (ok: boolean) => void): () => void;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      const d = body.detail;
      if (typeof d === 'string') detail = d;
      else if (Array.isArray(d))
        // 400: 문자열 배열(설정 검증) / 422: FastAPI 검증 오류 객체 배열
        detail = d.map((e) => (typeof e === 'string' ? e : `${(e.loc ?? []).slice(1).join('.')}: ${e.msg}`)).join('\n');
      else detail = JSON.stringify(d ?? body);
    } catch {
      /* 본문 없음 */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

const httpApi: OrchestratorApi = {
  getConfig: () => request('/pipeline/config'),
  putConfig: (config) => request('/pipeline/config', { method: 'PUT', body: JSON.stringify(config) }),
  listRunners: () => request('/runners'),
  listRuns: () => request('/runs'),
  getRun: (runId) => request(`/runs/${encodeURIComponent(runId)}`),
  startRun: (req) => request('/runs', { method: 'POST', body: JSON.stringify(req) }),
  getArtifacts: (runId, stageId) =>
    request(`/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(stageId)}`),
  startIntake: (req) => request('/intake', { method: 'POST', body: JSON.stringify(req) }),
  replyIntake: (id, text, draft) =>
    request(`/intake/${encodeURIComponent(id)}/messages`, { method: 'POST', body: JSON.stringify({ text, draft }) }),
  wrapUpIntake: (id, draft) =>
    request(`/intake/${encodeURIComponent(id)}/wrap-up`, { method: 'POST', body: JSON.stringify({ draft }) }),
  subscribe(runId, listener, onConnection) {
    const es = new EventSource(`/api/runs/${encodeURIComponent(runId)}/stream`);
    const handle = (type: StreamEvent['type']) => (e: MessageEvent) => {
      listener({ type, data: JSON.parse(e.data) } as StreamEvent);
      if (type === 'run_finished') es.close();
    };
    es.addEventListener('state_updated', handle('state_updated'));
    es.addEventListener('log_appended', handle('log_appended'));
    es.addEventListener('run_finished', handle('run_finished'));
    es.onopen = () => onConnection?.(true);
    es.onerror = () => onConnection?.(false);
    return () => es.close();
  },
};

const mockApi: OrchestratorApi = {
  getConfig: () => mockServer.getConfig(),
  putConfig: (c) => mockServer.putConfig(c),
  listRunners: () => mockServer.listRunners(),
  listRuns: () => mockServer.listRuns(),
  getRun: (id) => mockServer.getRun(id),
  startRun: (req) => mockServer.startRun(req),
  getArtifacts: (id, stage) => mockServer.getArtifacts(id, stage),
  startIntake: (req) => mockIntake.start(req),
  replyIntake: (id, text, draft) => mockIntake.reply(id, text, draft),
  wrapUpIntake: (id, draft) => mockIntake.wrapUp(id, draft),
  subscribe(runId, listener, onConnection) {
    onConnection?.(true);
    return mockServer.subscribe(runId, listener);
  },
};

export const api: OrchestratorApi = isMockMode ? mockApi : httpApi;
