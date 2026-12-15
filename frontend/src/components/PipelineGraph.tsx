import { useMemo } from 'react';
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type BuiltInEdge,
  type Node,
  type NodeProps,
} from '@xyflow/react';
import type { PipelineConfig, RunState, RunnerType, StageConfig, StageExecutionState } from '../types/orchestrator';
import { resolveRunner } from '../types/orchestrator';
import { sortedStages } from '../lib/validateConfig';
import { RunnerBadge, STAGE_STYLE } from './ui';
import { usageDetail, usageShort } from '../lib/usage';
import { fmtQuiet, type StageActivity } from '../hooks/useStageActivity';

type StageNodeData = {
  stage: StageConfig;
  state: StageExecutionState;
  runner: RunnerType | null;
  selected: boolean;
  activity: StageActivity | null;
};
type StageNode = Node<StageNodeData, 'stage'>;

const NODE_W = 204;
const NODE_H = 104;
const GAP_X = 56;

function StageNodeView({ data }: NodeProps<StageNode>) {
  const { stage, state, runner, selected, activity } = data;
  const style = STAGE_STYLE[state.status];
  return (
    <div
      className={`flex flex-col gap-1 rounded-xl border px-3 py-2.5 text-left shadow-sm transition ${style.card} ${selected ? 'outline-2 outline-offset-2 outline-slate-900' : ''}`}
      style={{ width: NODE_W, height: NODE_H }}
    >
      <Handle type="target" position={Position.Left} id="in" className="!bg-slate-400" />
      <Handle type="source" position={Position.Right} id="out" className="!bg-slate-400" />
      <Handle type="source" position={Position.Bottom} id="loop-out" style={{ left: '66%' }} className="!bg-red-400" />
      <Handle type="target" position={Position.Bottom} id="loop-in" style={{ left: '34%' }} className="!bg-red-400" />
      <div className="flex items-center justify-between gap-1">
        <span className={`whitespace-nowrap text-[11px] font-bold ${style.badge}`}>
          {style.label}
          {state.status === 'RUNNING' && state.attempts > 1 ? ` · ${state.attempts}차` : ''}
        </span>
        {runner && <RunnerBadge runner={runner} />}
      </div>
      <span className="truncate text-sm font-bold text-slate-900">
        {stage.order}. {stage.name}
      </span>
      <span className="truncate text-xs text-slate-500" title={stage.model ? `모델 ${stage.model}${stage.effort ? ` · effort ${stage.effort}` : ''}` : undefined}>
        {stage.agent_role}
        {stage.model && runner !== 'mock' && runner !== 'codex' && <span className="font-mono text-[11px] text-slate-400"> · {stage.model}</span>}
      </span>
      {activity ? (
        <span
          className={`flex items-center gap-1 truncate text-[11px] font-semibold ${activity.phase === 'stalled' ? 'text-red-700' : 'text-amber-800'}`}
          title="마지막 로그 이후 경과 시간"
        >
          <span className="inline-flex gap-0.5" aria-hidden>
            {[0, 1, 2].map((i) => (
              <span key={i} className="size-1 animate-bounce rounded-full bg-current" style={{ animationDelay: `${i * 150}ms` }} />
            ))}
          </span>
          {activity.phase === 'working' ? '작업 중' : activity.phase === 'writing' ? '응답 작성 중' : '응답 없음'} · {fmtQuiet(activity.quietMs)}
        </span>
      ) : (
        <span className="truncate text-[11px] text-slate-500">
          {state.attempts > 0 ? `v${state.attempts}` : 'v-'} · {state.usage ? <span title={usageDetail(state.usage)}>{usageShort(state.usage)}</span> : `gate: ${stage.gate.type}`}
        </span>
      )}
    </div>
  );
}

const nodeTypes = { stage: StageNodeView };

interface Props {
  config: PipelineConfig;
  run: RunState | null;
  selectedStageId?: string | null;
  onSelectStage?: (stageId: string) => void;
  height?: number;
  /** 실행 단위 기본 runner (미리보기에서 단계 runner 미지정 시 표시용) */
  defaultRunner?: RunnerType | null;
  /** 실행 중인 단계의 활동 (마지막 로그 이후 경과 시간) */
  activity?: StageActivity | null;
}

const EMPTY_STATE: StageExecutionState = { status: 'PENDING', attempts: 0, reject_count: 0 };

export function PipelineGraph({ config, run, selectedStageId = null, onSelectStage, height = 300, defaultRunner = null, activity = null }: Props) {
  const { nodes, edges } = useMemo(() => {
    const stages = sortedStages(config);
    const nodes: StageNode[] = stages.map((stage, i) => ({
      id: stage.id,
      type: 'stage',
      position: { x: i * (NODE_W + GAP_X), y: 0 },
      draggable: false,
      data: {
        stage,
        state: run?.stage_states[stage.id] ?? EMPTY_STATE,
        runner: run ? resolveRunner(stage, run.runner) : (stage.runner ?? defaultRunner),
        selected: stage.id === selectedStageId,
        activity: activity?.stageId === stage.id ? activity : null,
      },
    }));

    const edges: BuiltInEdge[] = [];
    stages.slice(1).forEach((stage, i) => {
      const prev = stages[i];
      const done = run?.stage_states[prev.id]?.status === 'COMPLETED';
      edges.push({
        id: `fwd-${prev.id}-${stage.id}`,
        source: prev.id,
        sourceHandle: 'out',
        target: stage.id,
        targetHandle: 'in',
        type: 'straight',
        style: { stroke: done ? '#16a34a' : '#9aa1ab', strokeWidth: 2 },
        markerEnd: { type: MarkerType.ArrowClosed, color: done ? '#16a34a' : '#9aa1ab' },
      });
    });

    const lastLoop = run?.loopback_history.at(-1);
    let loopIdx = 0;
    for (const stage of stages) {
      const target = stage.gate.on_reject_target_stage_id;
      if (stage.gate.type === 'auto_pass' || !target) continue;
      const count = run?.loopback_history.filter((l) => l.from_stage_id === stage.id).length ?? 0;
      const active = run?.status === 'RUNNING' && lastLoop?.from_stage_id === stage.id;
      const color = count > 0 ? '#dc2626' : '#b5bac2';
      edges.push({
        id: `loop-${stage.id}-${target}`,
        source: stage.id,
        sourceHandle: 'loop-out',
        target,
        targetHandle: 'loop-in',
        type: 'smoothstep',
        pathOptions: { offset: 28 + loopIdx * 26, borderRadius: 14 },
        animated: active,
        label: `↺ 반려 ${count}회 / 최대 ${stage.gate.max_retries ?? 2}`,
        labelStyle: { fill: count > 0 ? '#b42318' : '#5f6772', fontWeight: 700, fontSize: 11 },
        labelBgStyle: { fill: '#ffffff' },
        labelBgPadding: [6, 3],
        style: { stroke: color, strokeWidth: count > 0 ? 2.5 : 1.75, strokeDasharray: '6 5' },
        markerEnd: { type: MarkerType.ArrowClosed, color },
      });
      loopIdx += 1;
    }
    return { nodes, edges };
  }, [config, run, selectedStageId, defaultRunner, activity]);

  return (
    <div style={{ height }} className="w-full">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        forceColorMode="light"
        fitViewOptions={{ padding: 0.12 }}
        nodesConnectable={false}
        nodesDraggable={false}
        elementsSelectable={false}
        onNodeClick={(_, node) => onSelectStage?.(node.id)}
        proOptions={{ hideAttribution: true }}
        minZoom={0.3}
      >
        <Background gap={20} color="#e5e7eb" />
        <Controls showInteractive={false} position="bottom-right" />
      </ReactFlow>
    </div>
  );
}
