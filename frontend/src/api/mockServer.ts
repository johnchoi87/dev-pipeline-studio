/**
 * 브라우저 내 Mock 서버.
 * 백엔드 없이 화면을 확인하기 위해 SPEC.md 의 엔진 동작(순차 실행, 게이트 판정, 루프백, 회차별 산출물)을
 * 단순화해 재현한다. 실제 백엔드가 붙으면 client.ts 가 HTTP 구현으로 전환된다.
 */
import { validatePipelineConfig, sortedStages } from '../lib/validateConfig';
import {
  RUNNER_LABELS,
  resolveRunner,
  type AgentState,
  type ArtifactVersion,
  type LogLine,
  type LoopbackEvent,
  type PipelineConfig,
  type RunState,
  type RunSummary,
  type RunnerInfo,
  type RunnerType,
  type StageArtifacts,
  type StartRunRequest,
  type StreamEvent,
} from '../types/orchestrator';
import { mockIntake } from './mockIntake';
import { addUsage, usageShort } from '../lib/usage';
import { buildArtifactContent, DEFAULT_PIPELINE_CONFIG, MOCK_REJECTION_REASONS } from './mockData';

const CONFIG_KEY = 'dps.mock.pipelineConfig';
const STEP_MS = 1100;

type Listener = (ev: StreamEvent) => void;

const clone = <T,>(v: T): T => structuredClone(v);
const pad = (n: number) => String(n).padStart(2, '0');
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

function loadConfig(): PipelineConfig {
  try {
    const raw = localStorage.getItem(CONFIG_KEY);
    if (raw) {
      const res = validatePipelineConfig(JSON.parse(raw));
      if (res.ok) return res.config;
    }
  } catch {
    /* 저장값 손상 시 기본값 사용 */
  }
  return clone(DEFAULT_PIPELINE_CONFIG);
}

let config = loadConfig();
const runs = new Map<string, RunState>();
const artifactStore = new Map<string, Record<string, ArtifactVersion[]>>();
const logStore = new Map<string, LogLine[]>();
const listeners = new Map<string, Set<Listener>>();
let seq = 0;

function emit(runId: string, ev: StreamEvent) {
  listeners.get(runId)?.forEach((l) => l(clone(ev)));
}

function makeBranchName(task: string) {
  const words = task.toLowerCase().match(/[a-z0-9]+/g) ?? [];
  const slug = words.slice(0, 4).join('-');
  return `feature/${slug || `task-${seq}`}`;
}

/** 파일을 수정하는 단계의 작업 보고 (실제 백엔드에서는 실행기의 최종 응답) */
function devReport(attempt: number, fb: LoopbackEvent[]): string {
  const applied = fb.length
    ? `\n## 6. 반려 피드백 반영 내역\n${fb.map((f) => `- Loop #${f.loop_index} (${f.from_stage_name}): ${f.reason} → 수정 완료`).join('\n')}\n`
    : '';
  return `# 개발 작업 보고

## 1. 구현 요약
설계서의 구현 작업을 순서대로 반영했다 (${attempt}차, Mock).

## 2. 변경 파일
| 파일 | 구분 | 내용 |
| --- | --- | --- |
| auth/token_store.py | 수정 | 리프레시 토큰 암호화 저장 |
| tests/test_token_store.py | 신규 | 만료·암호화 테스트 |

## 3. 작업 체크리스트
- [x] T-1. 토큰 암호화 (관련: FR-1)
- [x] T-2. 만료 예외 처리 (관련: FR-2)

## 4. 테스트
- (Mock) 실행하지 않음 — 검증 단계에서 실행
${applied}`;
}

function buildAgents(snapshot: PipelineConfig, runner: RunnerType): AgentState[] {
  const roles: AgentState[] = [];
  for (const st of sortedStages(snapshot)) {
    if (roles.some((a) => a.role === st.agent_role)) continue;
    roles.push({ role: st.agent_role, status: 'WAITING', current_task: null, active_tool: null, runner: resolveRunner(st, runner) });
  }
  return roles;
}

function createRun(req: StartRunRequest, startedAt: Date): RunState {
  seq += 1;
  const d = startedAt;
  const runId = `run_${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}_${String(seq).padStart(3, '0')}`;
  const snapshot = clone(config);
  // 실행 요청의 단계별 모델 지정은 이번 실행의 스냅샷에만 반영한다 (백엔드와 같음)
  for (const st of snapshot.stages) if (req.stage_models?.[st.id]) st.model = req.stage_models[st.id];
  const run: RunState = {
    run_id: runId,
    pipeline_id: snapshot.pipeline_id,
    task_prompt: req.task_prompt.trim(),
    repo_path: req.repo_path.trim(),
    branch_name: req.branch_name?.trim() || makeBranchName(req.task_prompt),
    runner: req.runner,
    status: 'PENDING',
    current_stage_id: null,
    total_loopbacks: 0,
    started_at: d.toISOString(),
    updated_at: d.toISOString(),
    finished_at: null,
    pipeline_snapshot: snapshot,
    stage_states: Object.fromEntries(
      snapshot.stages.map((s) => [s.id, { status: 'PENDING', attempts: 0, reject_count: 0 }]),
    ),
    loopback_history: [],
    agents: buildAgents(snapshot, req.runner),
  };
  runs.set(runId, run);
  artifactStore.set(runId, {});
  logStore.set(runId, []);
  return run;
}

/**
 * 엔진 시뮬레이션. virtual=true 이면 대기 없이 가상 시계로 즉시 완주한다(초기 시드용).
 */
async function simulate(run: RunState, virtual: boolean) {
  let vclock = new Date(run.started_at).getTime();
  const now = () => (virtual ? new Date(vclock) : new Date()).toISOString();
  const wait = async (ms: number) => {
    if (virtual) vclock += ms * 12;
    else await sleep(ms);
  };
  const runId = run.run_id;
  const snapshot = run.pipeline_snapshot;
  const stages = sortedStages(snapshot);
  const feedback: Record<string, LoopbackEvent[]> = {};

  const publish = () => {
    run.updated_at = now();
    emit(runId, { type: 'state_updated', data: run });
  };
  const log = (stage_id: string | null, message: string, level: LogLine['level'] = 'info') => {
    const line: LogLine = { timestamp: now(), stage_id, level, message };
    logStore.get(runId)!.push(line);
    emit(runId, { type: 'log_appended', data: line });
  };
  const setAgent = (role: string, patch: Partial<AgentState>) => {
    const a = run.agents.find((x) => x.role === role);
    if (a) Object.assign(a, patch);
  };
  const finish = () => {
    run.current_stage_id = null;
    run.finished_at = now();
    for (const a of run.agents) {
      if (a.status === 'WORKING') a.status = 'IDLE';
      a.active_tool = null;
    }
    publish();
    emit(runId, { type: 'run_finished', data: run });
  };

  run.status = 'RUNNING';
  log(null, `파이프라인 실행 시작 · ${snapshot.name} · 브랜치 ${run.branch_name}`);
  publish();

  let idx = 0;
  while (idx < stages.length) {
    const st = stages[idx];
    const ss = run.stage_states[st.id];
    const runner = resolveRunner(st, run.runner);
    ss.status = 'RUNNING';
    ss.attempts += 1;
    const attempt = ss.attempts;
    const fb = feedback[st.id] ?? [];
    run.current_stage_id = st.id;
    setAgent(st.agent_role, {
      status: 'WORKING',
      current_task: attempt > 1 ? `${attempt}차 보완 작업 진행 중 · ${st.name}` : `${st.name} 진행 중`,
      active_tool: st.allowed_tools[0] ?? null,
      runner,
    });
    log(st.id, `[${st.name}] ${attempt}차 시도 시작 · runner=${RUNNER_LABELS[runner]} (시뮬레이션)`);
    if (fb.length) log(st.id, `[${st.name}] 직전 산출물 + 누적 반려 피드백 ${fb.length}건 컨텍스트 주입`);
    publish();

    for (const tool of st.allowed_tools.slice(0, 3)) {
      await wait(STEP_MS / 2);
      setAgent(st.agent_role, { active_tool: tool });
      log(st.id, `[${st.name}] tool: ${tool}`);
      publish();
    }
    await wait(STEP_MS / 2);

    const canReject = st.gate.type !== 'auto_pass' && !!st.gate.on_reject_target_stage_id;
    const rejectReason = canReject ? (MOCK_REJECTION_REASONS[st.id]?.[ss.reject_count] ?? null) : null;
    const verdict = rejectReason ? 'REJECTED' : 'PASS';

    const version: ArtifactVersion = {
      stage_id: st.id,
      attempt,
      filename: st.artifact.filename,
      format: st.artifact.format,
      content: buildArtifactContent(st, { task: run.task_prompt, attempt, verdict, reason: rejectReason, feedback: fb }),
      created_at: now(),
      runner,
      feedback_applied: clone(fb),
      verdict: st.gate.type === 'auto_pass' ? null : verdict,
      notes: st.allowed_tools.includes('file_write') ? devReport(attempt, fb) : null,
    };
    // 화면 확인용 가상 사용량 (백엔드 MockRunner 와 같은 방식: 비용 0, 한국어 2자 ≈ 1토큰)
    version.usage = {
      cost_usd: 0,
      input_tokens: 1500 + st.allowed_tools.length * 4000,
      cache_write_tokens: 0,
      cache_read_tokens: 0,
      output_tokens: Math.round(version.content.length / 2),
      num_turns: st.allowed_tools.length + 1,
      duration_ms: 0,
      models: ['mock'],
    };
    ss.usage = addUsage(ss.usage, version.usage);
    run.usage = addUsage(run.usage, version.usage);
    log(st.id, `[${st.name}] 사용량(가상): ${usageShort(version.usage)}`);
    const store = artifactStore.get(runId)!;
    (store[st.id] ??= []).push(version);
    log(st.id, `[${st.name}] 산출물 저장: artifacts/${st.id}/attempt_${attempt}/${st.artifact.filename}`);

    if (st.gate.type !== 'auto_pass') {
      const cmds = st.gate.deterministic_commands?.length ? ` · ${st.gate.deterministic_commands.join(', ')}` : '';
      log(st.id, `[${st.name}] 게이트 판정(${st.gate.type})${cmds} → ${verdict}`, verdict === 'PASS' ? 'info' : 'warn');
    }

    if (verdict === 'PASS') {
      ss.status = 'COMPLETED';
      setAgent(st.agent_role, { status: 'IDLE', current_task: `${st.name} 완료`, active_tool: null });
      publish();
      idx += 1;
      await wait(STEP_MS / 3);
      continue;
    }

    // 반려 처리 (SPEC FR-2)
    const target = stages.find((s) => s.id === st.gate.on_reject_target_stage_id)!;
    ss.reject_count += 1;
    run.total_loopbacks += 1;
    const ev: LoopbackEvent = {
      loop_index: run.loopback_history.length + 1,
      from_stage_id: st.id,
      from_stage_name: st.name,
      to_stage_id: target.id,
      to_stage_name: target.name,
      reason: rejectReason!,
      timestamp: now(),
    };
    run.loopback_history.push(ev);
    ss.status = 'REJECTED';
    setAgent(st.agent_role, { status: 'WAITING', current_task: `${ss.reject_count}차 반려 처리 완료`, active_tool: null });
    log(st.id, `Loop #${ev.loop_index}: ${st.name} → ${target.name} · ${ev.reason}`, 'warn');

    if (ss.reject_count > (st.gate.max_retries ?? 2) || run.total_loopbacks > snapshot.global_max_loopbacks) {
      run.status = 'FAILED_MAX_RETRIES';
      log(st.id, '재시도 한도 초과 → FAILED_MAX_RETRIES 로 안전 중단', 'error');
      finish();
      return;
    }

    feedback[target.id] = [...(feedback[target.id] ?? []), ev];
    const tIdx = stages.indexOf(target);
    for (let i = tIdx + 1; i < idx; i++) run.stage_states[stages[i].id].status = 'PENDING';
    idx = tIdx;
    publish();
    await wait(STEP_MS / 2);
  }

  run.status = 'COMPLETED';
  log(null, `파이프라인 완료 · 총 루프백 ${run.total_loopbacks}회`);
  finish();
}

// 초기 시드: 완료된 데모 실행 1건 (SPEC 4.3 시나리오)
const seedReady: Promise<void> = (async () => {
  const run = createRun(
    {
      task_prompt: 'OAuth 리프레시 토큰 암호화 및 만료 예외 처리 추가',
      repo_path: '/workspace/sample-repo',
      runner: 'mock',
      branch_name: 'feature/oauth-rotation',
    },
    new Date(Date.now() - 15 * 60 * 1000),
  );
  await simulate(run, true);
})();

function summarize(r: RunState): RunSummary {
  return {
    run_id: r.run_id,
    task_prompt: r.task_prompt,
    status: r.status,
    runner: r.runner,
    started_at: r.started_at,
    total_loopbacks: r.total_loopbacks,
  };
}

export const mockServer = {
  async getConfig(): Promise<PipelineConfig> {
    await seedReady;
    return clone(config);
  },
  async putConfig(next: unknown): Promise<PipelineConfig> {
    const res = validatePipelineConfig(next);
    if (!res.ok) throw new Error(res.errors.join('\n'));
    config = clone(res.config);
    localStorage.setItem(CONFIG_KEY, JSON.stringify(config));
    return clone(config);
  },
  async resetConfig(): Promise<PipelineConfig> {
    localStorage.removeItem(CONFIG_KEY);
    config = clone(DEFAULT_PIPELINE_CONFIG);
    return clone(config);
  },
  async listRunners(): Promise<RunnerInfo[]> {
    return [
      { id: 'mock', label: 'Mock', available: true, version: '내장 시나리오' },
      { id: 'claude_code', label: 'Claude Code', available: true, version: '시뮬레이션' },
      // Codex 는 기본으로 꺼 둔다 (실서버: DEVAGENT_ENABLE_CODEX=1)
    ];
  },
  async listRuns(): Promise<RunSummary[]> {
    await seedReady;
    return [...runs.values()].map(summarize).sort((a, b) => b.started_at.localeCompare(a.started_at));
  },
  async getRun(runId: string): Promise<RunState> {
    await seedReady;
    const r = runs.get(runId);
    if (!r) throw new Error(`run ${runId} 을(를) 찾을 수 없습니다.`);
    return clone(r);
  },
  async startRun(req: StartRunRequest): Promise<{ run_id: string }> {
    await seedReady;
    if (!req.task_prompt.trim()) throw new Error('개발 요청 내용이 비어 있습니다.');
    if (!req.repo_path.trim().startsWith('/')) throw new Error(`repo_path 는 절대 경로여야 합니다: ${req.repo_path}`);
    if (req.intake_id) mockIntake.assertUsable(req.intake_id);
    const run = createRun(req, new Date());
    if (req.intake_id) {
      mockIntake.markUsed(req.intake_id, run.run_id);
      run.intake_id = req.intake_id;
    }
    void simulate(run, false);
    return { run_id: run.run_id };
  },
  async getArtifacts(runId: string, stageId: string): Promise<StageArtifacts> {
    await seedReady;
    return { run_id: runId, stage_id: stageId, versions: clone(artifactStore.get(runId)?.[stageId] ?? []) };
  },
  /** SSE 구독 흉내: 연결 시 현재 스냅샷과 기존 로그를 먼저 재생한다. */
  subscribe(runId: string, listener: Listener): () => void {
    let active = true;
    seedReady.then(() => {
      if (!active) return;
      const r = runs.get(runId);
      if (!r) return;
      for (const line of logStore.get(runId) ?? []) listener({ type: 'log_appended', data: clone(line) });
      listener({ type: 'state_updated', data: clone(r) });
      if (!listeners.has(runId)) listeners.set(runId, new Set());
      listeners.get(runId)!.add(listener);
    });
    return () => {
      active = false;
      listeners.get(runId)?.delete(listener);
    };
  },
};
