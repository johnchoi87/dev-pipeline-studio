import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, isMockMode } from './api/client';
import { useRunStream } from './hooks/useRunStream';
import { useStageActivity } from './hooks/useStageActivity';
import type { PipelineConfig, RunSummary, RunnerInfo, StartRunRequest } from './types/orchestrator';
import { HeaderBar } from './components/HeaderBar';
import { PipelineGraph } from './components/PipelineGraph';
import { LoopbackHistory } from './components/LoopbackHistory';
import { AgentPoolPanel } from './components/AgentPoolPanel';
import { ArtifactInspector } from './components/ArtifactInspector';
import { PipelineEditorModal } from './components/PipelineEditorModal';
import { RunRequestModal } from './components/RunRequestModal';
import { LogPanel } from './components/LogPanel';
import { Panel } from './components/ui';

export default function App() {
  const [config, setConfig] = useState<PipelineConfig | null>(null);
  const [runners, setRunners] = useState<RunnerInfo[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedStageId, setSelectedStageId] = useState<string | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [requestOpen, setRequestOpen] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const { run, logs, connected } = useRunStream(selectedRunId);
  const activity = useStageActivity(run, logs);

  const refreshRuns = useCallback(() => api.listRuns().then(setRuns).catch(() => undefined), []);

  useEffect(() => {
    Promise.all([api.getConfig(), api.listRunners(), api.listRuns()])
      .then(([c, r, list]) => {
        setConfig(c);
        setRunners(r);
        setRuns(list);
        setSelectedRunId((cur) => cur ?? list[0]?.run_id ?? null);
      })
      .catch((e) => setLoadError(e instanceof Error ? e.message : String(e)));
  }, []);

  // 실행 상태가 바뀌면 목록의 상태 표시도 갱신
  const runStatus = run?.status;
  useEffect(() => {
    if (runStatus) refreshRuns();
  }, [runStatus, refreshRuns]);

  // 실행 중에는 현재 단계를 자동으로 따라가되, 사용자가 다른 노드를 고르면 유지
  const [followCurrent, setFollowCurrent] = useState(true);
  useEffect(() => {
    if (followCurrent && run?.current_stage_id) setSelectedStageId(run.current_stage_id);
  }, [followCurrent, run?.current_stage_id]);

  const graphConfig = run?.pipeline_snapshot ?? config;
  const selectedStage = useMemo(
    () => graphConfig?.stages.find((s) => s.id === selectedStageId) ?? null,
    [graphConfig, selectedStageId],
  );

  async function startRun(req: StartRunRequest) {
    const { run_id } = await api.startRun(req);
    await refreshRuns();
    setFollowCurrent(true);
    setSelectedRunId(run_id);
  }

  if (loadError)
    return (
      <div className="p-10 text-center text-red-700">
        초기 데이터를 불러오지 못했습니다: {loadError}
        <p className="mt-2 text-sm text-slate-500">백엔드(:8000)가 실행 중인지 확인하거나 VITE_USE_MOCK=true 로 실행하세요.</p>
      </div>
    );

  return (
    <div className="min-h-screen">
      <HeaderBar
        runs={runs}
        selectedRunId={selectedRunId}
        onSelectRun={(id) => {
          setSelectedRunId(id);
          setFollowCurrent(false);
        }}
        run={run}
        config={config}
        mockMode={isMockMode}
        onOpenRequest={() => setRequestOpen(true)}
        onOpenEditor={() => setEditorOpen(true)}
      />

      <main className="mx-auto flex max-w-[1600px] flex-col gap-5 px-6 py-5">
        <Panel
          title={
            <>
              파이프라인 그래프{' '}
              <span className="text-[13px] font-normal text-slate-500">
                · {graphConfig?.pipeline_id ?? '-'} {run ? '(실행 스냅샷)' : '(현재 설정 미리보기)'}
              </span>
            </>
          }
          right={
            <div className="flex flex-wrap gap-3.5 text-xs text-slate-500">
              <span>○ PENDING</span>
              <span className="text-amber-700">● RUNNING</span>
              <span className="text-red-700">✕ REJECTED</span>
              <span className="text-green-700">✓ COMPLETED</span>
              <span>노드 클릭 → 산출물 보기</span>
            </div>
          }
        >
          {graphConfig ? (
            <PipelineGraph
              config={graphConfig}
              run={run}
              selectedStageId={selectedStageId}
              onSelectStage={(id) => {
                setSelectedStageId(id);
                setFollowCurrent(false);
              }}
              height={290}
              activity={activity}
            />
          ) : (
            <div className="h-[290px] animate-pulse rounded-lg bg-slate-100" />
          )}
        </Panel>

        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2 2xl:grid-cols-[1fr_1fr_1.4fr]">
          <LoopbackHistory run={run} />
          {graphConfig && <AgentPoolPanel run={run} config={graphConfig} />}
          <div className="lg:col-span-2 2xl:col-span-1">
            <ArtifactInspector run={run} stage={selectedStage} />
          </div>
        </div>

        <LogPanel
          logs={logs}
          connected={connected}
          activity={activity}
          stageName={graphConfig?.stages.find((s) => s.id === activity?.stageId)?.name}
        />
      </main>

      <RunRequestModal open={requestOpen} runners={runners} config={config} onClose={() => setRequestOpen(false)} onSubmit={startRun} />

      <PipelineEditorModal
        open={editorOpen}
        config={config}
        onClose={() => setEditorOpen(false)}
        onSaved={(c) => {
          setConfig(c);
          setSelectedRunId(null); // 저장 직후 새 설정 그래프를 바로 보여준다
          setSelectedStageId(null);
        }}
      />
    </div>
  );
}
