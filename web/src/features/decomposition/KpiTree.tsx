import {
  type Edge,
  Handle,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
  ReactFlowProvider,
  type SmoothStepPathOptions,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import { Tooltip } from "radix-ui";
import { useMemo } from "react";
import type { DecompositionResponse, TreeValue } from "@/api/types";
import { ChartTooltip } from "@/components/chart/ChartTooltip";
import { Num } from "@/components/Num";
import { byUnit, EMPTY, percent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { isStructureFactor, metricDirection, useApp } from "@/state/appContext";
import { color } from "@/theme/tokens";
import { factorOf, layoutTree, NODE, treeHeight } from "./treeLayout";
import { isExact, residualText } from "./waterfall";

interface TreeNodeData extends Record<string, unknown> {
  value: TreeValue;
  unit: string;
  direction: "good-up" | "good-down" | "neutral";
  leaf: boolean;
  parentLabel: string | null;
  state: "idle" | "highlighted" | "dimmed";
  trust: string;
  onHover: (factor: string | null) => void;
}

type KpiNode = Node<TreeNodeData, "kpi">;
type SmoothStepEdge = Edge & { pathOptions: SmoothStepPathOptions };

function NodeTooltip({ data }: { data: TreeNodeData }) {
  const { value: v, unit, parentLabel } = data;
  const levels =
    v.base && v.comparison
      ? `${byUnit(v.base.value, unit, { compact: true })} → ${byUnit(v.comparison.value, unit, { compact: true })}`
      : EMPTY;
  return (
    <ChartTooltip
      title={v.label}
      rows={[
        { label: "P0 → P1", value: levels },
        {
          label: v.kind === "metric" ? "Change" : "Effect",
          value: byUnit(v.change.value, unit, { signed: true }),
        },
        ...(v.share_of_parent && parentLabel
          ? [{ label: `Share of ${parentLabel} change`, value: percent(v.share_of_parent.value) }]
          : []),
      ]}
      source={v.formula}
      trust={
        v.kind === "factor" ? `${data.trust}; the API gives levels for metrics only` : data.trust
      }
    />
  );
}

function KpiNodeView({ data }: NodeProps<KpiNode>) {
  const { value: v, unit, direction, leaf, state, onHover } = data;
  const factor = factorOf(v);
  const enter = () => {
    onHover(factor);
  };
  const leave = () => {
    onHover(null);
  };
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <div
          data-testid={`tree-node-${v.id}`}
          data-highlight={state}
          onMouseEnter={enter}
          onMouseLeave={leave}
          onFocus={enter}
          onBlur={leave}
          className={cn(
            // React Flow switches pointer events off for nodes that cannot be dragged or selected.
            "nopan pointer-events-auto cursor-default",
            "flex flex-col justify-center rounded border bg-surface px-3 transition-opacity",
            v.kind === "metric" ? "border-line-strong" : "border-line",
            state === "highlighted" && "border-accent bg-accent-tint ring-1 ring-accent",
            state === "dimmed" && "opacity-40",
          )}
          style={{ width: NODE.width, height: leaf ? NODE.leafHeight : NODE.height }}
        >
          {v.parent !== null && (
            <Handle type="target" position={Position.Left} className="opacity-0!" />
          )}
          <p className={cn("truncate text-xs", v.kind === "metric" && "font-semibold")}>
            {/* The sign the metric has in its parent: a subtracted cost shows a minus. */}
            {v.kind === "metric" && v.sign < 0 && "− "}
            {v.label}
          </p>
          <p className="font-display text-base leading-snug font-semibold">
            <Num
              num={v.contribution}
              unit={unit}
              compact
              direction={direction}
              label={`${v.label}, contribution`}
            />
          </p>
          {!leaf && (
            <p className="truncate text-xs text-ink-muted">
              {v.comparison
                ? `${byUnit(v.comparison.value, unit, { compact: true })} in P1`
                : EMPTY}
            </p>
          )}
          {!leaf && <Handle type="source" position={Position.Right} className="opacity-0!" />}
        </div>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content side="top" sideOffset={6} className="z-40">
          <NodeTooltip data={data} />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

const nodeTypes = { kpi: KpiNodeView };

interface KpiTreeProps {
  data: DecompositionResponse;
  highlighted: string | null;
  onHover: (factor: string | null) => void;
}

export function KpiTree({ data, highlighted, onHover }: KpiTreeProps) {
  const { meta } = useApp();
  const { nodes, edges, height } = useMemo(() => {
    const placed = layoutTree(data.tree);
    const labels = new Map(data.tree.map((n) => [n.id, n.label]));
    const trust = isExact(data)
      ? `children add up exactly, residual ${residualText(data)}`
      : `residual ${residualText(data)}`;
    const topDirection = metricDirection(meta, data.metric_id);
    const isLit = (v: TreeValue) => highlighted !== null && factorOf(v) === highlighted;

    const nodes = placed.map(({ value, x, y, leaf }): KpiNode => {
      const factor = factorOf(value);
      return {
        id: value.id,
        type: "kpi",
        position: { x, y: y - (leaf ? NODE.leafHeight : NODE.height) / 2 },
        data: {
          value,
          unit: data.unit,
          // Contributions are signed towards the top metric, so its direction judges them all.
          direction: factor && isStructureFactor(meta, factor) ? "neutral" : topDirection,
          leaf,
          parentLabel: value.parent ? (labels.get(value.parent) ?? null) : null,
          state: highlighted === null ? "idle" : isLit(value) ? "highlighted" : "dimmed",
          trust,
          onHover,
        },
      };
    });
    const edges = data.tree.flatMap((n): SmoothStepEdge[] =>
      n.parent === null || !labels.has(n.parent)
        ? []
        : [
            {
              id: `${n.parent}>${n.id}`,
              source: n.parent,
              target: n.id,
              type: "smoothstep",
              pathOptions: { offset: 8, borderRadius: 4 },
              style: {
                stroke: isLit(n) ? color.accent : color.lineStrong,
                strokeWidth: isLit(n) ? 2 : 1,
              },
            },
          ],
    );
    return { nodes, edges, height: treeHeight(placed) + 16 };
  }, [data, highlighted, meta, onHover]);

  return (
    <Tooltip.Provider delayDuration={150}>
      <ReactFlowProvider>
        <div
          style={{ height: Math.min(Math.max(height, 280), 640) }}
          data-testid="kpi-tree"
          role="group"
          aria-label={`KPI tree of ${data.metric_label}`}
        >
          <ReactFlow
            // Another metric has another shape: remount to fit it again.
            key={data.metric_id}
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={{ padding: 0.01, maxZoom: 1.2 }}
            minZoom={0.4}
            maxZoom={1.5}
            nodesDraggable={false}
            nodesConnectable={false}
            nodesFocusable={false}
            edgesFocusable={false}
            elementsSelectable={false}
            zoomOnScroll={false}
            zoomOnDoubleClick={false}
            preventScrolling={false}
          />
        </div>
      </ReactFlowProvider>
    </Tooltip.Provider>
  );
}
