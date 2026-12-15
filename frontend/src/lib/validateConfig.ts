import {
  ARTIFACT_FORMATS,
  GATE_TYPES,
  EFFORT_LEVELS,
  RUNNER_TYPES,
  type PipelineConfig,
} from '../types/orchestrator';

export type ValidationResult =
  | { ok: true; config: PipelineConfig }
  | { ok: false; errors: string[] };

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const isStr = (v: unknown): v is string => typeof v === 'string' && v.trim().length > 0;
const isInt = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v);

/**
 * SPEC.md 4.2 유효성 검증 규칙의 클라이언트 측 구현.
 * 백엔드 config_loader.py 가 최종 판정하며, 이 함수는 에디터의 즉시 피드백용이다.
 */
export function validatePipelineConfig(raw: unknown): ValidationResult {
  const errors: string[] = [];
  if (!isObj(raw)) return { ok: false, errors: ['최상위 값은 JSON 객체여야 합니다.'] };

  if (!isStr(raw.pipeline_id)) errors.push('pipeline_id 는 비어 있지 않은 문자열이어야 합니다.');
  if (!isStr(raw.name)) errors.push('name 은 비어 있지 않은 문자열이어야 합니다.');
  if (!isInt(raw.global_max_loopbacks) || raw.global_max_loopbacks < 0)
    errors.push('global_max_loopbacks 는 0 이상의 정수여야 합니다.');

  if (!Array.isArray(raw.stages) || raw.stages.length === 0) {
    errors.push('[규칙 1] stages 배열은 최소 1개 이상의 단계를 포함해야 합니다.');
    return { ok: false, errors };
  }

  const ids = new Map<string, number>();
  const orders = new Set<number>();

  raw.stages.forEach((s, i) => {
    const at = `stages[${i}]`;
    if (!isObj(s)) {
      errors.push(`${at}: 단계는 객체여야 합니다.`);
      return;
    }
    const label = isStr(s.id) ? `${at}(${s.id})` : at;
    if (!isStr(s.id)) errors.push(`${at}: id 가 필요합니다.`);
    else if (ids.has(s.id)) errors.push(`[규칙 2] 단계 id '${s.id}' 가 중복되었습니다.`);
    if (!isInt(s.order) || s.order < 1) errors.push(`${label}: order 는 1 이상의 정수여야 합니다.`);
    else if (orders.has(s.order)) errors.push(`[규칙 2] order ${s.order} 가 중복되었습니다.`);
    if (isStr(s.id) && isInt(s.order)) ids.set(s.id, s.order);
    if (isInt(s.order)) orders.add(s.order);

    if (!isStr(s.name)) errors.push(`${label}: name 이 필요합니다.`);
    if (!isStr(s.agent_role)) errors.push(`${label}: agent_role 이 필요합니다.`);
    if (!isStr(s.prompt_template)) errors.push(`${label}: prompt_template 이 필요합니다.`);
    if (!Array.isArray(s.allowed_tools) || !s.allowed_tools.every((t) => typeof t === 'string'))
      errors.push(`${label}: allowed_tools 는 문자열 배열이어야 합니다.`);
    if (s.runner !== undefined && !RUNNER_TYPES.includes(s.runner as never))
      errors.push(`[규칙 5] ${label}: runner 는 ${RUNNER_TYPES.join(' | ')} 중 하나여야 합니다.`);
    if (s.model !== undefined && s.model !== null && (typeof s.model !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._\-[\]]{0,63}$/.test(s.model)))
      errors.push(`${label}: model 은 모델 별칭(sonnet / opus / haiku)이나 모델 ID 여야 합니다.`);
    if (s.effort !== undefined && s.effort !== null && !EFFORT_LEVELS.includes(s.effort as never))
      errors.push(`${label}: effort 는 ${EFFORT_LEVELS.join(' | ')} 중 하나여야 합니다.`);
    if (s.timeout_sec !== undefined && (!isInt(s.timeout_sec) || s.timeout_sec <= 0))
      errors.push(`${label}: timeout_sec 는 양의 정수여야 합니다.`);

    if (!isObj(s.artifact)) errors.push(`${label}: artifact 객체가 필요합니다.`);
    else {
      if (!isStr(s.artifact.filename)) errors.push(`${label}: artifact.filename 이 필요합니다.`);
      if (!ARTIFACT_FORMATS.includes(s.artifact.format as never))
        errors.push(`${label}: artifact.format 은 ${ARTIFACT_FORMATS.join(' | ')} 중 하나여야 합니다.`);
    }

    if (!isObj(s.gate)) errors.push(`${label}: gate 객체가 필요합니다.`);
    else {
      if (!GATE_TYPES.includes(s.gate.type as never))
        errors.push(`${label}: gate.type 은 ${GATE_TYPES.join(' | ')} 중 하나여야 합니다.`);
      if (s.gate.max_retries !== undefined && (!isInt(s.gate.max_retries) || s.gate.max_retries < 0))
        errors.push(`${label}: gate.max_retries 는 0 이상의 정수여야 합니다.`);
      if (
        s.gate.deterministic_commands !== undefined &&
        (!Array.isArray(s.gate.deterministic_commands) ||
          !s.gate.deterministic_commands.every((c) => typeof c === 'string'))
      )
        errors.push(`${label}: gate.deterministic_commands 는 문자열 배열이어야 합니다.`);
    }
  });

  // 규칙 3, 4: 루프백 대상 검증 (모든 id 수집 후)
  raw.stages.forEach((s, i) => {
    if (!isObj(s) || !isObj(s.gate) || s.gate.type === 'auto_pass') return;
    const label = isStr(s.id) ? `stages[${i}](${s.id})` : `stages[${i}]`;
    const target = s.gate.on_reject_target_stage_id;
    if (!isStr(target)) {
      errors.push(`[규칙 3] ${label}: gate.type 이 auto_pass 가 아니면 on_reject_target_stage_id 가 필요합니다.`);
      return;
    }
    const targetOrder = ids.get(target);
    if (targetOrder === undefined) {
      errors.push(`[규칙 3] ${label}: on_reject_target_stage_id '${target}' 단계가 존재하지 않습니다.`);
      return;
    }
    if (isInt(s.order) && targetOrder > s.order)
      errors.push(`[규칙 4] ${label}: 루프백 대상 '${target}'(order ${targetOrder})는 현재 단계(order ${s.order})보다 앞서거나 같아야 합니다.`);
  });

  if (errors.length) return { ok: false, errors };
  return { ok: true, config: raw as unknown as PipelineConfig };
}

export function sortedStages(config: PipelineConfig) {
  return [...config.stages].sort((a, b) => a.order - b.order);
}
