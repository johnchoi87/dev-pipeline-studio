// 백엔드 Pydantic 모델(SPEC.md 4장)과 1:1로 맞추는 타입 정의

export type RunnerType = 'mock' | 'claude_code' | 'codex';
export type GateType = 'auto_pass' | 'command_check' | 'llm_review' | 'hybrid';
export type ArtifactFormat = 'markdown' | 'diff' | 'json' | 'text';

export const RUNNER_TYPES: RunnerType[] = ['mock', 'claude_code', 'codex'];
export const GATE_TYPES: GateType[] = ['auto_pass', 'command_check', 'llm_review', 'hybrid'];
export const ARTIFACT_FORMATS: ArtifactFormat[] = ['markdown', 'diff', 'json', 'text'];

export const RUNNER_LABELS: Record<RunnerType, string> = {
  mock: 'Mock',
  claude_code: 'Claude Code',
  codex: 'Codex',
};

export interface GateConfig {
  type: GateType;
  deterministic_commands?: string[];
  on_reject_target_stage_id?: string;
  max_retries?: number;
}

export interface ArtifactSpec {
  filename: string;
  format: ArtifactFormat;
}

export interface StageConfig {
  id: string;
  order: number;
  name: string;
  agent_role: string;
  runner?: RunnerType;
  timeout_sec?: number;
  prompt_template: string;
  allowed_tools: string[];
  gate: GateConfig;
  artifact: ArtifactSpec;
}

export interface PipelineConfig {
  pipeline_id: string;
  name: string;
  global_max_loopbacks: number;
  stages: StageConfig[];
}

/** FAILED: 실행기 오류·타임아웃 등 실행 실패 (게이트 반려 REJECTED 와 구분) */
export type StageStatus = 'PENDING' | 'RUNNING' | 'REJECTED' | 'COMPLETED' | 'FAILED';
export type RunStatus = 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED' | 'FAILED_MAX_RETRIES';
export type AgentStatus = 'IDLE' | 'WORKING' | 'WAITING';

export interface StageExecutionState {
  status: StageStatus;
  attempts: number;
  reject_count: number;
}

export interface LoopbackEvent {
  loop_index: number;
  from_stage_id: string;
  from_stage_name: string;
  to_stage_id: string;
  to_stage_name: string;
  reason: string;
  timestamp: string;
}

export interface AgentState {
  role: string;
  status: AgentStatus;
  current_task: string | null;
  active_tool: string | null;
  runner: RunnerType | null;
}

export interface RunState {
  run_id: string;
  pipeline_id: string;
  task_prompt: string;
  repo_path: string;
  branch_name: string;
  runner: RunnerType;
  status: RunStatus;
  current_stage_id: string | null;
  total_loopbacks: number;
  started_at: string;
  updated_at: string;
  finished_at: string | null;
  pipeline_snapshot: PipelineConfig;
  stage_states: Record<string, StageExecutionState>;
  loopback_history: LoopbackEvent[];
  agents: AgentState[];
  /** 파일을 수정하는 단계용 작업 공간 (대상 저장소의 git worktree). 첫 쓰기 단계 직전에 생성 */
  workspace_path?: string | null;
  base_commit?: string | null;
}

export interface ArtifactVersion {
  stage_id: string;
  attempt: number;
  filename: string;
  format: ArtifactFormat;
  content: string;
  created_at: string;
  runner: RunnerType;
  /** 이 회차 실행 직전까지 누적되어 주입된 반려 피드백 */
  feedback_applied: LoopbackEvent[];
  /** 이 회차 산출물에 대한 게이트 판정 (auto_pass 단계는 null) */
  verdict: 'PASS' | 'REJECTED' | null;
  /** 산출물 외의 에이전트 보고 (개발 단계: 작업 보고 Markdown, 산출물은 diff) */
  notes?: string | null;
}

export interface StageArtifacts {
  run_id: string;
  stage_id: string;
  versions: ArtifactVersion[];
}

export interface LogLine {
  timestamp: string;
  stage_id: string | null;
  level: 'info' | 'warn' | 'error';
  message: string;
}

export interface RunnerInfo {
  id: RunnerType;
  label: string;
  available: boolean;
  version: string | null;
}

export interface StartRunRequest {
  task_prompt: string;
  repo_path: string;
  runner: RunnerType;
  branch_name?: string;
  /** 요청 본문을 파일에서 불러온 경우 원본 파일명 (추적용) */
  task_source_filename?: string;
}

export interface RunSummary {
  run_id: string;
  task_prompt: string;
  status: RunStatus;
  runner: RunnerType;
  started_at: string;
  total_loopbacks: number;
}

/** SSE 이벤트 (GET /api/runs/{run_id}/stream) */
export type StreamEvent =
  | { type: 'state_updated'; data: RunState }
  | { type: 'log_appended'; data: LogLine }
  | { type: 'run_finished'; data: RunState };

/** 실행기 선택 규칙 (백엔드 resolve_runner 와 동일): Mock 요청이면 모든 단계 mock, 아니면 단계 지정 > 요청 */
export function resolveRunner(stage: Pick<StageConfig, 'runner'>, requested: RunnerType): RunnerType {
  if (requested === 'mock') return 'mock';
  return stage.runner ?? requested;
}
