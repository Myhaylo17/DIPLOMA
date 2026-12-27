import {
  Background,
  BackgroundVariant,
  BaseEdge,
  type Edge,
  type EdgeProps,
  type FitViewOptions,
  getBezierPath,
  Handle,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
  ReactFlowProvider,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import { Tooltip } from "radix-ui";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import type { DecompositionResponse, TreeValue } from "@/api/types";
import { ChartTooltip } from "@/components/chart/ChartTooltip";
import { FlowViewport } from "@/components/FlowViewport";
import { Num } from "@/components/Num";
import { useExplain } from "@/explain/context";
import { byUnit, EMPTY, percent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { isStructureFactor, metricDirection, useApp } from "@/state/appContext";
import { color } from "@/theme/tokens";
import { type HighlightStore, useHighlight } from "./highlight";
import { canvasHeight, factorOf, layoutTree, NODE, pathTo, treeSize } from "./treeLayout";
import type { Tone } from "@/components/chart/waterfall";

type State = "idle" | "highlighted" | "path" | "dimmed";

interface TreeNodeData extends Record<string, unknown> {
  value: TreeValue;
  unit: string;
  direction: "good-up" | "good-down" | "neutral";
  tone: Tone;
  leaf: boolean;
  parentLabel: string | null;
  rootLabel: string;
  /** Both keep their identity while the pointer moves, so no node object changes on hover. */
  highlight: HighlightStore;
  stateOf: (highlighted: string | null) => State;
}

type KpiNode = Node<TreeNodeData, "kpi">;

interface TreeEdgeData extends Record<string, unknown> {
  tone: Tone;
  width: number;
  highlight: HighlightStore;
  stateOf: (highlighted: string | null) => State;
}

type KpiEdge = Edge<TreeEdgeData, "kpi">;

const ACCENT: Record<Tone, string> = {
  positive: "bg-positive",
  negative: "bg-negative",
  neutral: "bg-line-strong",
};
const EDGE: Record<Tone, string> = {
  positive: color.positive,
  negative: color.negative,
  neutral: color.lineStrong,
};

function NodeTooltip({ data }: { data: TreeNodeData }) {
  const { value: v, unit, parentLabel, rootLabel } = data;
  const level = (value: number | undefined) => (value === undefined ? EMPTY : byUnit(value, unit));
  return (
    <ChartTooltip
      title={v.label}
      rows={[
        {
          // The figure of the card, exact: a cost that grows lowers the metric on top.
          label: v.parent === null ? "Change" : `Effect on ${rootLabel}`,
          value: byUnit(v.contribution.value, unit, { signed: true }),
        },
        ...(v.share_of_parent && parentLabel
          ? [
              {
                label: `Share of the ${parentLabel} change`,
                value: percent(v.share_of_parent.value),
              },
            ]
          : []),
        ...(v.base && v.comparison
          ? [
              { label: "P0", value: level(v.base.value) },
              { label: "P1", value: level(v.comparison.value) },
            ]
          : []),
      ]}
    />
  );
}

const KpiNodeView = memo(function KpiNodeView({ data }: NodeProps<KpiNode>) {
  const { value: v, unit, direction, tone, leaf, highlight, stateOf } = data;
  const state = useHighlight(highlight, stateOf);
  const explain = useExplain();
  const factor = factorOf(v);
  const enter = () => {
    highlight.set(factor);
  };
  const leave = () => {
    highlight.set(null);
  };
  return (
    <Tooltip.Root disableHoverableContent>
      <Tooltip.Trigger asChild>
        <div
          data-testid={`tree-node-${v.id}`}
          data-highlight={state}
          onMouseEnter={enter}
          onMouseLeave={leave}
          onFocus={enter}
          onBlur={leave}
          // For the pointer the whole card opens what its main number opens for the keyboard.
          onClick={() => {
            explain(v.contribution.explain_key);
          }}
          className={cn(
            // React Flow switches pointer events off for nodes that cannot be dragged or selected.
            "nopan pointer-events-auto relative cursor-pointer overflow-hidden",
            "flex flex-col justify-center rounded-lg border border-line bg-surface pr-3 pl-4 shadow-sm",
            // Paint only: a border, padding or scale that changes under the pointer moves the node.
            "transition-[box-shadow,background-color] duration-150 hover:shadow-md",
            state === "highlighted" && "shadow-md ring-2 ring-accent",
            state === "path" && "ring-1 ring-accent/60",
            state === "dimmed" && "bg-canvas shadow-none",
          )}
          style={{ width: NODE.width, height: leaf ? NODE.leafHeight : NODE.height }}
        >
          <span
            aria-hidden
            className={cn(
              "absolute inset-y-0 left-0 w-1 transition-opacity duration-150",
              ACCENT[tone],
              state === "dimmed" && "opacity-40",
            )}
          />
          {v.parent !== null && (
            <Handle type="target" position={Position.Left} className="opacity-0!" />
          )}
          <p className="flex items-baseline justify-between gap-2 text-xs">
            <span className={cn("truncate", leaf ? "text-ink-muted" : "font-semibold")}>
              {/* The sign the metric has in its parent: a subtracted cost shows a minus. */}
              {v.kind === "metric" && v.sign < 0 && "− "}
              {v.label}
            </span>
            {v.share_of_parent && (
              <Num
                num={v.share_of_parent}
                text={percent(v.share_of_parent.value, { digits: 0 })}
                className="shrink-0 text-ink-muted"
                label={`${v.label}, share of the change above`}
              />
            )}
          </p>
          <p className="font-display text-lg leading-tight font-semibold tabular-nums">
            <Num
              num={v.contribution}
              unit={unit}
              compact
              direction={direction}
              label={`${v.label}, contribution`}
            />
          </p>
          {!leaf && v.base && v.comparison && (
            <p className="mt-0.5 truncate text-xs text-ink-muted">
              <Num num={v.base} unit={unit} compact label={`${v.label}, P0`} />
              {" → "}
              <Num num={v.comparison} unit={unit} compact label={`${v.label}, P1`} />
            </p>
          )}
          {!leaf && <Handle type="source" position={Position.Right} className="opacity-0!" />}
        </div>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          side="top"
          sideOffset={8}
          collisionPadding={12}
          // Under the pointer it would take the hover away from the node and give it back at once.
          className="pass-through z-40"
        >
          <NodeTooltip data={data} />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
});

const KpiEdgeView = memo(function KpiEdgeView({
  sourceX,
  sourceY,
  sourcePosition,
  targetX,
  targetY,
  targetPosition,
  data,
}: EdgeProps<KpiEdge>) {
  if (!data) return null;
  const [path] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });
  return <EdgePath path={path} {...data} />;
});

const OPACITY: Record<State, number> = { idle: 0.45, highlighted: 0.9, path: 0.9, dimmed: 0.15 };

function EdgePath({ path, tone, width, highlight, stateOf }: TreeEdgeData & { path: string }) {
  const state = useHighlight(highlight, stateOf);
  const lit = state === "highlighted" || state === "path";
  return (
    <BaseEdge
      path={path}
      interactionWidth={0}
      style={{
        stroke: lit ? color.accent : EDGE[tone],
        strokeWidth: width,
        strokeOpacity: OPACITY[state],
        transition: "stroke 150ms, stroke-opacity 150ms",
      }}
    />
  );
}

const nodeTypes = { kpi: KpiNodeView };
const edgeTypes = { kpi: KpiEdgeView };

const FIT: FitViewOptions = { padding: "20px", maxZoom: 1.15, minZoom: 0.35 };
interface KpiTreeProps {
  data: DecompositionResponse;
  tone: (stepId: string, value: number) => Tone;
  highlight: HighlightStore;
}

/** The tree. A hover never passes through here: see `HighlightStore`. */
export const KpiTree = memo(function KpiTree({ data, tone, highlight }: KpiTreeProps) {
  const { meta } = useApp();
  const host = useRef<HTMLDivElement>(null);
  const [canvas, setCanvas] = useState({ width: 0, height: 0 });
  useEffect(() => {
    if (!host.current) return;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const { width, height } = entry.contentRect;
      setCanvas({ width: Math.round(width), height: Math.round(height) });
    });
    observer.observe(host.current);
    return () => {
      observer.disconnect();
    };
  }, []);

  const { nodes, edges, size } = useMemo(() => {
    const placed = layoutTree(data.tree);
    const labels = new Map(data.tree.map((n) => [n.id, n.label]));
    const factors = new Set(data.tree.map(factorOf).filter((f) => f !== null));
    const paths = new Map([...factors].map((f) => [f, pathTo(data.tree, f)]));
    const topDirection = metricDirection(meta, data.metric_id);
    const toneOf = (v: TreeValue) => tone(factorOf(v) ?? v.id, v.contribution.value);
    const stateOf =
      (v: TreeValue) =>
      (highlighted: string | null): State => {
        if (highlighted === null) return "idle";
        if (factorOf(v) === highlighted) return "highlighted";
        return paths.get(highlighted)?.has(v.id) ? "path" : "dimmed";
      };
    const largest = Math.max(
      ...data.tree.filter((n) => n.parent !== null).map((n) => Math.abs(n.contribution.value)),
      1e-9,
    );

    const nodes = placed.map(({ value, x, y, leaf }): KpiNode => {
      const factor = factorOf(value);
      return {
        id: value.id,
        type: "kpi",
        position: { x, y: y - (leaf ? NODE.leafHeight : NODE.height) / 2 },
        // The size is known: without it React Flow hides a new node until it has measured it.
        measured: { width: NODE.width, height: leaf ? NODE.leafHeight : NODE.height },
        data: {
          value,
          unit: data.unit,
          // Contributions are signed towards the top metric, so its direction judges them all.
          direction: factor && isStructureFactor(meta, factor) ? "neutral" : topDirection,
          tone: toneOf(value),
          leaf,
          parentLabel: value.parent ? (labels.get(value.parent) ?? null) : null,
          rootLabel: data.metric_label,
          highlight,
          stateOf: stateOf(value),
        },
      };
    });
    const edges = data.tree.flatMap((n): KpiEdge[] => {
      if (n.parent === null || !labels.has(n.parent)) return [];
      return [
        {
          id: `${n.parent}>${n.id}`,
          source: n.parent,
          target: n.id,
          type: "kpi",
          data: {
            tone: toneOf(n),
            // The width shows how much of the change flows through the branch.
            width: 1.5 + 4.5 * (Math.abs(n.contribution.value) / largest),
            highlight,
            stateOf: stateOf(n),
          },
        },
      ];
    });
    return { nodes, edges, size: treeSize(placed) };
  }, [data, highlight, meta, tone]);

  return (
    <div
      ref={host}
      // At least what the tree needs, and as tall as the panel beside it.
      style={{ minHeight: canvasHeight(size, canvas.width || size.width) }}
      data-testid="kpi-tree"
      role="group"
      aria-label={`KPI tree of ${data.metric_label}`}
      className="relative flex-1 overflow-hidden rounded-b-card"
    >
      <ReactFlowProvider>
        <ReactFlow
          // Another metric has another shape: remount to fit it again.
          key={data.metric_id}
          // The application has one theme; without this React Flow follows the dark theme of the OS.
          className="light absolute! inset-0"
          style={{ backgroundColor: color.treeCanvas }}
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          fitView
          fitViewOptions={FIT}
          minZoom={0.35}
          maxZoom={2}
          nodesDraggable={false}
          nodesConnectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          elementsSelectable={false}
          zoomOnScroll={false}
          zoomOnDoubleClick={false}
          preventScrolling={false}
        >
          <Background
            variant={BackgroundVariant.Dots}
            gap={18}
            size={1.25}
            color={color.treeDot}
            bgColor={color.treeCanvas}
          />
          <FlowViewport {...canvas} fit={FIT} fitLabel="Fit the tree" />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
});
