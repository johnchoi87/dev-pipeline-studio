import { useEffect, useState } from 'react';
import { FileText } from 'lucide-react';
import { api } from '../api/client';
import type { ArtifactFormat, ArtifactVersion, RunState, StageConfig } from '../types/orchestrator';
import { EmptyState, Panel, RunnerBadge, fmtTime } from './ui';
import { usageDetail } from '../lib/usage';
import { MarkdownView } from './MarkdownView';

interface Props {
  run: RunState | null;
  stage: StageConfig | null;
}

export function ArtifactInspector({ run, stage }: Props) {
  const [versions, setVersions] = useState<ArtifactVersion[]>([]);
  const [active, setActive] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const runId = run?.run_id ?? null;
  const stageId = stage?.id ?? null;
  const attempts = stageId ? (run?.stage_states[stageId]?.attempts ?? 0) : 0;
  const stageStatus = stageId ? run?.stage_states[stageId]?.status : undefined;

  // 단계가 바뀌면 탭 선택 초기화
  useEffect(() => setActive(null), [runId, stageId]);

  useEffect(() => {
    if (!runId || !stageId) {
      setVersions([]);
      return;
    }
    let cancelled = false;
    api
      .getArtifacts(runId, stageId)
      .then((res) => {
        if (cancelled) return;
        setVersions(res.versions);
        setError(null);
      })
      .catch((e) => !cancelled && setError(String(e)));
    return () => {
      cancelled = true;
    };
  }, [runId, stageId, attempts, stageStatus]);

  const current = versions.find((v) => v.attempt === active) ?? versions.at(-1) ?? null;

  return (
    <Panel
      title={stage ? `산출물 검사기 · ${stage.name}` : '산출물 검사기'}
      right={stage && <span className="font-mono text-xs text-slate-500">{stage.artifact.filename}</span>}
    >
      {!stage ? (
        <EmptyState>그래프에서 단계 노드를 클릭하면 산출물이 표시됩니다.</EmptyState>
      ) : !run ? (
        <EmptyState>실행을 선택하면 회차별 산출물을 볼 수 있습니다.</EmptyState>
      ) : error ? (
        <EmptyState>{error}</EmptyState>
      ) : versions.length === 0 ? (
        <EmptyState>아직 생성된 산출물이 없습니다.</EmptyState>
      ) : (
        <>
          <div role="tablist" aria-label="시도 회차" className="flex flex-wrap gap-1.5">
            {versions.map((v) => {
              const selected = v.attempt === current?.attempt;
              return (
                <button
                  key={v.attempt}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setActive(v.attempt)}
                  className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-[13px] ${selected ? 'border-slate-900 bg-slate-900 font-semibold text-white' : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'}`}
                >
                  {v.attempt}차 (v{v.attempt})
                  {v.verdict === 'REJECTED' && <span className={selected ? 'text-red-300' : 'text-red-600'}>✕</span>}
                  {v.verdict === 'PASS' && <span className={selected ? 'text-green-300' : 'text-green-600'}>✓</span>}
                </button>
              );
            })}
          </div>

          {current && (
            <>
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <FileText className="size-3.5" aria-hidden />
                <span className="font-mono">attempt_{current.attempt}/{current.filename}</span>
                <RunnerBadge runner={current.runner} />
                <span>{fmtTime(current.created_at)}</span>
                {current.usage && (
                  <span className="rounded-md bg-slate-100 px-1.5 py-0.5 font-medium text-slate-700" title="이 회차 사용량">
                    {usageDetail(current.usage)}
                  </span>
                )}
                {current.verdict && (
                  <span className={`font-bold ${current.verdict === 'PASS' ? 'text-green-700' : 'text-red-700'}`}>판정 {current.verdict}</span>
                )}
              </div>
              <FeedbackSummary version={current} run={run} />
              {current.notes && (
                <details open className="rounded-lg border border-slate-200">
                  <summary className="cursor-pointer px-3 py-2 text-xs font-bold text-slate-900">에이전트 작업 보고</summary>
                  <div className="md-body max-h-[320px] overflow-auto border-t border-slate-200 p-4">
                    <MarkdownView>{current.notes}</MarkdownView>
                  </div>
                </details>
              )}
              <ArtifactBody format={current.format} content={current.content} />
            </>
          )}
        </>
      )}
    </Panel>
  );
}

/**
 * 회차별 피드백 요약.
 * - 루프백 대상 단계(예: 개발): 이 회차에 주입된 반려 피드백
 * - 반려를 낸 단계(예: 개발검수): 이 회차 이전에 이 단계가 낸 반려 → 이번 회차에서 재검증한 항목
 */
function FeedbackSummary({ version, run }: { version: ArtifactVersion; run: RunState }) {
  const ownPrior = run.loopback_history.filter(
    (l) => l.from_stage_id === version.stage_id && l.timestamp < version.created_at,
  );
  const injected = version.feedback_applied;
  return (
    <div className="flex flex-col gap-1.5 rounded-lg bg-slate-50 px-3 py-2.5 text-[13px] text-slate-700">
      <b className="text-xs text-slate-900">이전 회차 반려 피드백 반영</b>
      {injected.length === 0 && ownPrior.length === 0 && (
        <span className="text-slate-500">반영할 피드백 없음 (최초 시도 또는 반려 이력 없음)</span>
      )}
      {injected.length > 0 && (
        <ul className="list-disc pl-4">
          {injected.map((f) => (
            <li key={f.loop_index}>
              <span className="text-slate-500">주입됨 · </span>Loop #{f.loop_index} ({f.from_stage_name}): {f.reason}
            </li>
          ))}
        </ul>
      )}
      {ownPrior.length > 0 && (
        <ul className="list-disc pl-4">
          {ownPrior.map((f) => (
            <li key={f.loop_index}>
              <span className="text-slate-500">재검증 · </span>Loop #{f.loop_index} 지적사항: {f.reason}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ArtifactBody({ format, content }: { format: ArtifactFormat; content: string }) {
  const box = 'max-h-[420px] overflow-auto rounded-lg';
  if (format === 'markdown')
    return (
      <div className="md-body max-h-[75vh] overflow-auto rounded-lg border border-slate-200 p-4">
        <MarkdownView>{content}</MarkdownView>
      </div>
    );
  if (format === 'diff')
    return (
      <pre className={`${box} bg-[#0f1216] py-3 font-mono text-xs leading-5`}>
        {content.split('\n').map((line, i) => {
          const cls = line.startsWith('+') && !line.startsWith('+++')
            ? 'bg-green-950/60 text-green-300'
            : line.startsWith('-') && !line.startsWith('---')
              ? 'bg-red-950/60 text-red-300'
              : line.startsWith('@@')
                ? 'text-sky-300'
                : line.startsWith('diff ') || line.startsWith('+++') || line.startsWith('---')
                  ? 'font-semibold text-slate-200'
                  : 'text-slate-400';
          return (
            <div key={i} className={`px-3 ${cls}`}>
              {line || ' '}
            </div>
          );
        })}
      </pre>
    );
  if (format === 'json') {
    let pretty = content;
    try {
      pretty = JSON.stringify(JSON.parse(content), null, 2);
    } catch {
      /* 원문 표시 */
    }
    return (
      <pre className={`${box} bg-[#111418] p-3 font-mono text-xs leading-5 text-slate-200`}>
        {pretty.split('\n').map((line, i) => (
          <div key={i}>
            {line.split(/("(?:[^"\\]|\\.)*"\s*:|"(?:[^"\\]|\\.)*")/g).map((part, j) =>
              !part.startsWith('"') ? (
                <span key={j}>{part}</span>
              ) : (
                <span key={j} className={part.trimEnd().endsWith(':') ? 'text-sky-300' : 'text-amber-200'}>
                  {part}
                </span>
              ),
            )}
          </div>
        ))}
      </pre>
    );
  }
  return <pre className={`${box} bg-[#111418] p-3 font-mono text-xs leading-5 whitespace-pre text-slate-200`}>{content}</pre>;
}
