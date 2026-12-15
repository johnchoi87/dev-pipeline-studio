// 백엔드 Pydantic 모델(SPEC.md 4장)과 1:1로 맞추는 타입 정의

export type RunnerType = 'mock' | 'claude_code' | 'codex';
export type GateType = 'auto_pass' | 'command_check' | 'llm_review' | 'hybrid';
export type ArtifactFormat = 'markdown' | 'diff' | 'json' | 'text';

export const RUNNER_TYPES: RunnerType[] = ['mock', 'claude_code', 'codex'];
/** 기본으로 켜져 있는 실행기. Codex 는 서버를 DEVAGENT_ENABLE_CODEX=1 로 띄울 때만 목록(/api/runners)에 나온다. */
export const DEFAULT_ENABLED_RUNNERS: RunnerType[] = ['mock', 'claude_code'];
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
  /** Claude Code 모델 (sonnet / opus / haiku 또는 전체 ID). 생략 시 Claude Code 기본 모델 */
  model?: string | null;
  /** Claude Code 노력 수준 (--effort) */
  effort?: EffortLevel | null;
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
  /** 이 단계의 모든 회차(실패 포함) 사용량 합계 */
  usage?: UsageStats | null;
}

export type EffortLevel = 'low' | 'medium' | 'high' | 'xhigh' | 'max';
export const EFFORT_LEVELS: EffortLevel[] = ['low', 'medium', 'high', 'xhigh', 'max'];

/** 실행기가 보고한 사용량. 비용은 Claude Code 가 계산한 추정치(USD), Codex·Mock 은 0 */
export interface UsageStats {
  cost_usd: number;
  /** 캐시에 없던 입력 토큰 */
  input_tokens: number;
  cache_write_tokens: number;
  cache_read_tokens: number;
  output_tokens: number;
  num_turns: number;
  duration_ms: number;
  models: string[];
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
  intake_id?: string | null;
  /** 실행 전체(모든 단계·회차) 사용량 합계 */
  usage?: UsageStats | null;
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
  /** 이 회차의 사용량 */
  usage?: UsageStats | null;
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
  /** 대화형 요건 정리에서 확정한 요청이면 그 세션 ID (질의응답 기록이 분석 단계에 전달됨) */
  intake_id?: string;
  /** 이번 실행에서만 단계 모델을 바꾼다 (예: { design: 'haiku' }). 설정 파일은 그대로 */
  stage_models?: Record<string, string>;
}

/** 실행 요청 창에서 고를 수 있는 Claude Code 모델 (싼 순서) */
export const MODEL_CHOICES: { id: string; label: string; hint: string }[] = [
  { id: 'haiku', label: 'Haiku', hint: '가장 저렴 · 빠름' },
  { id: 'sonnet', label: 'Sonnet', hint: '균형' },
  { id: 'opus', label: 'Opus', hint: '가장 정확 · 비쌈' },
];

// ── 대화형 요건 정리 (backend app/models/intake.py) ──────────
export interface IntakeQuestion {
  text: string;
  options: string[];
  recommended: string | null;
}

export interface IntakeMessage {
  role: 'user' | 'assistant';
  text: string;
  questions: IntakeQuestion[];
  created_at: string;
  meta: {
    runner?: RunnerType;
    tools_used?: number;
    duration_ms?: number;
    parse_error?: boolean;
    mode?: string;
    draft_edited?: boolean;
    edited_draft?: string;
    usage?: UsageStats;
  };
}

export interface IntakeSession {
  intake_id: string;
  repo_path: string;
  runner: RunnerType;
  initial_request: string;
  status: 'ACTIVE' | 'USED';
  messages: IntakeMessage[];
  draft: string;
  open_items: string[];
  repo_findings: string[];
  ready: boolean;
  run_id: string | null;
  /** 대화 전체 사용량 합계 */
  usage?: UsageStats | null;
  created_at: string;
  updated_at: string;
}

export interface StartIntakeRequest {
  request: string;
  repo_path: string;
  runner: RunnerType;
}

/** 정리된 요건 + 미정 사항 = 실행에 넘길 개발 요청 (backend final_task_prompt 와 동일) */
export function intakeTaskPrompt(draft: string, openItems: string[], fallback = ''): string {
  let body = draft.trim() || fallback.trim();
  if (openItems.length) body += '\n\n## 미정 사항\n' + openItems.map((x) => `- ${x}`).join('\n');
  return body + '\n';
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
