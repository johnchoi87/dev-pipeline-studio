import type { UsageStats } from '../types/orchestrator';

export const totalInput = (u: UsageStats) => u.input_tokens + u.cache_write_tokens + u.cache_read_tokens;

export function fmtTokens(n: number) {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}K`;
  return String(n);
}

export function fmtCost(u: UsageStats) {
  return u.cost_usd > 0 ? `$${u.cost_usd < 0.01 ? u.cost_usd.toFixed(3) : u.cost_usd.toFixed(2)}` : '';
}

/** 짧은 표시: "$0.42 · 335K 토큰" (비용이 없으면 토큰만) */
export function usageShort(u: UsageStats) {
  const tokens = `${fmtTokens(totalInput(u) + u.output_tokens)} 토큰`;
  const cost = fmtCost(u);
  return cost ? `${cost} · ${tokens}` : tokens;
}

/** 자세한 표시 (툴팁·검사기): 입력(캐시 읽기) · 출력 · 턴 · 모델 */
export function usageDetail(u: UsageStats) {
  return [
    fmtCost(u) && `비용 ${fmtCost(u)} (추정)`,
    `입력 ${fmtTokens(totalInput(u))} (캐시 읽기 ${fmtTokens(u.cache_read_tokens)} · 새로 ${fmtTokens(u.input_tokens + u.cache_write_tokens)})`,
    `출력 ${fmtTokens(u.output_tokens)}`,
    `${u.num_turns}턴`,
    u.models.length ? u.models.join(', ') : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

export function addUsage(base: UsageStats | null | undefined, extra: UsageStats): UsageStats {
  if (!base) return { ...extra, models: [...extra.models] };
  return {
    cost_usd: base.cost_usd + extra.cost_usd,
    input_tokens: base.input_tokens + extra.input_tokens,
    cache_write_tokens: base.cache_write_tokens + extra.cache_write_tokens,
    cache_read_tokens: base.cache_read_tokens + extra.cache_read_tokens,
    output_tokens: base.output_tokens + extra.output_tokens,
    num_turns: base.num_turns + extra.num_turns,
    duration_ms: base.duration_ms + extra.duration_ms,
    models: [...base.models, ...extra.models.filter((m) => !base.models.includes(m))],
  };
}
