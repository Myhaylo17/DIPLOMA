import {
  Background,
  BackgroundVariant,
  type Edge,
  type FitViewOptions,
  Handle,
  type Node,
  type NodeProps,
  Panel as FlowPanel,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import { Maximize, Minus, Plus } from "lucide-react";
import { Tooltip } from "radix-ui";
import { useEffect, useMemo, useRef, useState } from "react";
import type { DecompositionResponse, TreeValue } from "@/api/types";
import { ChartTooltip } from "@/components/chart/ChartTooltip";
import { Num } from "@/components/Num";
import { byUnit, EMPTY, percent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { isStructureFactor, metricDirection, useApp } from "@/state/appContext";
import { color } from "@/theme/tokens";
import { canvasHeight, factorOf, layoutTree, NODE, pathTo, treeSize } from "./treeLayout";
import type { Tone } from "./waterfall";

type State = "idle" | "highlighted" | "path" | "dimmed";

interface TreeNodeData extends Record<string, unknown> {
  value: TreeValue;
  unit: string;
  direction: "good-up" | "good-down" | "neutral";
  tone: Tone;
  leaf: boolean;
  parentLabel: string | null;
  rootLabel: string;
  state: State;
  onHover: (factor: string | null) => void;
}

type KpiNode = Node<TreeNodeData, "kpi">;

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

function KpiNodeView({ data }: NodeProps<KpiNode>) {
  const { value: v, unit, direction, tone, leaf, state, onHover } = data;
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
            "nopan pointer-events-auto relative cursor-default overflow-hidden",
            "flex flex-col justify-center rounded-lg border border-line bg-surface pr-3 pl-4 shadow-sm",
            "transition-[box-shadow,border-color,opacity] duration-150 hover:border-line-strong hover:shadow-md",
            state === "highlighted" && "border-accent shadow-md ring-2 ring-accent/35",
            state === "path" && "border-accent/60",
            state === "dimmed" && "opacity-45",
          )}
          style={{ width: NODE.width, height: leaf ? NODE.leafHeight : NODE.height }}
        >
          <span aria-hidden className={cn("absolute inset-y-0 left-0 w-1", ACCENT[tone])} />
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
        <Tooltip.Content side="top" sideOffset={8} collisionPadding={12} className="z-40">
          <NodeTooltip data={data} />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

const nodeTypes = { kpi: KpiNodeView };

const FIT: FitViewOptions = { padding: "20px", maxZoom: 1.15, minZoom: 0.35 };
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Zoom buttons, and a new fit whenever the canvas gets another size. */
function Viewport({ width, height }: { width: number; height: number }) {
  const flow = useReactFlow();
  const duration = reducedMotion() ? 0 : 200;
  useEffect(() => {
    // After React Flow has measured the new size itself.
    const frame = requestAnimationFrame(() => {
      void flow.fitView(FIT);
    });
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [flow, width, height]);

  const buttons = [
    { label: "Zoom out", icon: Minus, act: () => flow.zoomOut({ duration }) },
    { label: "Zoom in", icon: Plus, act: () => flow.zoomIn({ duration }) },
    { label: "Fit the tree", icon: Maximize, act: () => flow.fitView({ ...FIT, duration }) },
  ];
  return (
    <FlowPanel position="bottom-left" className="m-3!">
      <div
        role="group"
        aria-label="Zoom"
        data-print="hide"
        className="flex overflow-hidden rounded-md border border-line bg-surface shadow-sm"
      >
        {buttons.map(({ label, icon: Icon, act }) => (
          <button
            key={label}
            type="button"
            aria-label={label}
            className="flex size-7 items-center justify-center border-r border-line text-ink-muted last:border-r-0 hover:bg-accent-tint hover:text-ink focus-visible:-outline-offset-2"
            onClick={() => void act()}
          >
            <Icon aria-hidden className="size-3.5" />
          </button>
        ))}
      </div>
    </FlowPanel>
  );
}

interface KpiTreeProps {
  data: DecompositionResponse;
  tone: (stepId: string, value: number) => Tone;
  highlighted: string | null;
  onHover: (factor: string | null) => void;
}

export function KpiTree({ data, tone, highlighted, onHover }: KpiTreeProps) {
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
    const path = pathTo(data.tree, highlighted);
    const topDirection = metricDirection(meta, data.metric_id);
    const toneOf = (v: TreeValue) => tone(factorOf(v) ?? v.id, v.contribution.value);
    const stateOf = (v: TreeValue): State => {
      if (highlighted === null) return "idle";
      if (factorOf(v) === highlighted) return "highlighted";
      return path.has(v.id) ? "path" : "dimmed";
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
        data: {
          value,
          unit: data.unit,
          // Contributions are signed towards the top metric, so its direction judges them all.
          direction: factor && isStructureFactor(meta, factor) ? "neutral" : topDirection,
          tone: toneOf(value),
          leaf,
          parentLabel: value.parent ? (labels.get(value.parent) ?? null) : null,
          rootLabel: data.metric_label,
          state: stateOf(value),
          onHover,
        },
      };
    });
    const edges = data.tree.flatMap((n): Edge[] => {
      if (n.parent === null || !labels.has(n.parent)) return [];
      const lit = path.has(n.id);
      return [
        {
          id: `${n.parent}>${n.id}`,
          source: n.parent,
          target: n.id,
          type: "default", // a smooth Bézier curve
          zIndex: lit ? 1 : 0,
          style: {
            stroke: lit ? color.accent : EDGE[toneOf(n)],
            // The width shows how much of the change flows through the branch.
            strokeWidth: 1.5 + 4.5 * (Math.abs(n.contribution.value) / largest),
            strokeOpacity: highlighted === null ? 0.45 : lit ? 0.9 : 0.15,
            transition: "stroke 150ms, stroke-opacity 150ms",
          },
        },
      ];
    });
    return { nodes, edges, size: treeSize(placed) };
  }, [data, highlighted, meta, onHover, tone]);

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
          <Viewport {...canvas} />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
}
