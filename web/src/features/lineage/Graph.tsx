import {
  Background,
  BackgroundVariant,
  type Edge,
  type FitViewOptions,
  Handle,
  MarkerType,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import type { LineageResponse } from "@/api/types";
import { FlowViewport } from "@/components/FlowViewport";
import { cn } from "@/lib/utils";
import { color } from "@/theme/tokens";
import { type Badge, type Status, STATUS_WORDS } from "./blast";
import {
  canvasHeight,
  HEADER,
  LANE_PAD,
  layout,
  LAYERS,
  LEGIBLE,
  type LineageNode,
  neighbour,
  NODE,
} from "./layout";

/** `idle` to `dimmed` come from a chosen node, the four statuses from the selected rules. */
export type State = "idle" | "selected" | "related" | "impacted" | "dimmed" | Status;

/** What the graph draws for one node. */
export interface NodeView {
  state: State;
  /** The node the inspector shows; with a rule selection the state belongs to the rules. */
  chosen: boolean;
  badge: Badge | null;
}

export type EdgeKind = "plain" | "lit" | "blast";

interface TableData extends Record<string, unknown> {
  node: LineageNode;
  view: NodeView;
  /** The one node that Tab reaches; the arrow keys move on from it. */
  reachable: boolean;
  onSelect: (id: string) => void;
  onMove: (id: string, key: string) => boolean;
}
type TableNode = Node<TableData, "table">;
type HeaderNode = Node<{ title: string }, "header">;
type LaneNode = Node<{ title: string; height: number }, "lane">;

export const layerTitle = (layer: string) =>
  LAYERS.find((l) => l.layers.includes(layer))?.title ?? layer;

const STYLE: Record<State, string> = {
  idle: "border-line",
  selected: "border-accent ring-2 ring-accent/40 shadow-md",
  related: "border-accent/60",
  impacted: "border-warning bg-warning-tint ring-1 ring-warning/40",
  // Not by opacity: the node can still be chosen, so its text has to stay readable.
  dimmed: "border-dashed border-line-strong/50 bg-transparent text-ink-muted shadow-none",
  // Gate: solid and violet; known size: solid and amber; size not known: dashed, so that the
  // difference does not rest on colour.
  origin: "border-2 border-quarantine bg-quarantine-tint",
  quantified: "border-2 border-warning bg-warning-tint",
  reached: "border-2 border-dashed border-warning bg-surface",
  unaffected: "border-dashed border-line-strong/50 bg-transparent text-ink-muted shadow-none",
};

const ACCENT: Record<string, string> = {
  dq_gate: "bg-quarantine",
  dq: "bg-quarantine",
  metric: "bg-accent",
};

/** Lets a long name break after an underscore: `bronze_cost_rule_` / `snapshots`. */
function Name({ text }: { text: string }) {
  return text.split(/(?<=_)/u).map((part, i) => (
    <Fragment key={i}>
      {i > 0 && <wbr />}
      {part}
    </Fragment>
  ));
}

/** Moves the canvas when a node gets the focus outside of what is shown. */
function useReveal() {
  const flow = useReactFlow();
  return (node: HTMLElement) => {
    const canvas = node.closest(".react-flow")?.getBoundingClientRect();
    if (!canvas || canvas.width === 0) return;
    const box = node.getBoundingClientRect();
    const shift = (from: number, to: number, start: number, end: number) =>
      from < start ? start - from + 12 : to > end ? end - to - 12 : 0;
    const dx = shift(box.left, box.right, canvas.left, canvas.right);
    const dy = shift(box.top, box.bottom, canvas.top, canvas.bottom);
    if (dx === 0 && dy === 0) return;
    const { x, y, zoom } = flow.getViewport();
    void flow.setViewport({ x: x + dx, y: y + dy, zoom });
  };
}

function TableNodeView({ data }: NodeProps<TableNode>) {
  const reveal = useReveal();
  const { node, view, reachable, onSelect, onMove } = data;
  const { state, chosen, badge } = view;
  const faded = state === "dimmed" || state === "unaffected";
  return (
    <button
      type="button"
      data-testid={`lineage-node-${node.id}`}
      data-state={state}
      data-node={node.id}
      aria-pressed={chosen}
      tabIndex={reachable ? 0 : -1}
      onClick={() => {
        onSelect(node.id);
      }}
      onFocus={(event) => {
        reveal(event.currentTarget);
      }}
      onKeyDown={(event) => {
        if (onMove(node.id, event.key)) event.preventDefault();
      }}
      className={cn(
        // React Flow switches pointer events off for nodes that cannot be dragged or selected.
        "nopan pointer-events-auto relative flex flex-col justify-center overflow-hidden",
        "rounded-lg border bg-surface pr-1.5 pl-3 text-left shadow-sm hover:border-line-strong",
        STYLE[state],
        chosen && state !== "selected" && "shadow-md ring-2 ring-accent",
      )}
      style={{ width: NODE.width, height: NODE.height }}
    >
      <span
        aria-hidden
        className={cn(
          "absolute inset-y-0 left-0 w-1",
          ACCENT[node.layer] ?? "bg-line-strong",
          faded && "opacity-30",
        )}
      />
      <Handle id="in" type="target" position={Position.Left} className="opacity-0!" />
      {/* For edges inside a column and for lookups that run against the flow. */}
      <Handle id="side" type="target" position={Position.Right} className="opacity-0!" />
      <Handle id="back" type="source" position={Position.Left} className="opacity-0!" />
      <span
        className="line-clamp-2 font-mono text-xs leading-[1.15] font-medium"
        title={node.label}
      >
        <Name text={node.label} />
      </span>
      {badge ? (
        <span
          data-testid={`lineage-badge-${node.id}`}
          className={cn(
            "text-xs leading-[1.2] font-semibold tabular-nums",
            state === "reached" && "font-medium italic",
            state === "origin" ? "text-quarantine" : "text-warning",
          )}
        >
          <span className="block truncate">{badge.text}</span>
          {badge.note !== null && <span className="block truncate font-medium">{badge.note}</span>}
        </span>
      ) : (
        <span className="truncate text-xs text-ink-muted">
          {node.columns.length > 0 ? `${node.columns.length} columns` : node.description}
        </span>
      )}
      <span className="sr-only">
        , {layerTitle(node.layer)}
        {state === "impacted" ? ", affected" : ""}
        {state in STATUS_WORDS ? `, ${STATUS_WORDS[state as Status].toLowerCase()}` : ""}
      </span>
      <Handle id="out" type="source" position={Position.Right} className="opacity-0!" />
    </button>
  );
}

function HeaderView({ data }: NodeProps<HeaderNode>) {
  return (
    <p className="text-xs font-semibold text-ink-muted" style={{ width: NODE.width }}>
      {data.title}
    </p>
  );
}

const LANE: Record<string, string> = {
  "DQ Gate": "border-quarantine/15 bg-quarantine-tint/70",
  Metrics: "border-accent/15 bg-accent-tint/70",
};

/** The band behind a column: one layer of the pipeline. */
function LaneView({ data }: NodeProps<LaneNode>) {
  return (
    <div
      aria-hidden
      data-lane={data.title}
      className={cn("rounded-card border", LANE[data.title] ?? "border-line bg-sunken/70")}
      style={{ width: NODE.width + 2 * LANE_PAD, height: data.height }}
    />
  );
}

const nodeTypes = { table: TableNodeView, header: HeaderView, lane: LaneView };
/** Given to React Flow up front: an unmeasured node is hidden for a frame after every update. */
const MEASURED = { ...NODE };
const FIT: FitViewOptions = { padding: "16px", maxZoom: 1.1, minZoom: 0.3 };

interface GraphProps {
  data: LineageResponse;
  viewOf: (id: string) => NodeView;
  edgeOf: (source: string, target: string) => EdgeKind;
  dimming: boolean;
  /** Nodes to fit into view (with their column titles); all of them when empty. */
  focus: readonly string[];
  onSelect: (id: string) => void;
}

export function Graph({ data, viewOf, edgeOf, dimming, focus, onSelect }: GraphProps) {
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

  const placed = useMemo(() => layout(data.nodes, data.edges), [data]);
  const [current, setCurrent] = useState<string | null>(null);
  const known = placed.nodes.some((p) => p.node.id === current);
  const reachable = known ? current : (placed.nodes[0]?.node.id ?? null);
  const move = (id: string, key: string): boolean => {
    const next = neighbour(placed.nodes, id, key);
    if (next === null) return false;
    setCurrent(next);
    host.current
      ?.querySelector<HTMLElement>(`[data-node="${CSS.escape(next)}"]`)
      ?.focus({ preventScroll: true });
    return true;
  };
  const select = (id: string) => {
    setCurrent(id);
    onSelect(id);
  };
  const focusKey = focus.join("|");
  const fit = useMemo<FitViewOptions>(() => {
    if (focusKey === "") return FIT;
    const ids = new Set(focusKey.split("|"));
    const columns = new Set(placed.nodes.filter((p) => ids.has(p.node.id)).map((p) => p.x));
    const titles = placed.headers.filter((h) => columns.has(h.x)).map((h) => `header:${h.title}`);
    return { ...FIT, nodes: [...ids, ...titles].map((id) => ({ id })) };
  }, [focusKey, placed]);
  const lane = { width: NODE.width + 2 * LANE_PAD, height: placed.size.height };
  const nodes: (TableNode | HeaderNode | LaneNode)[] = [
    ...placed.headers.map(({ title, x }): LaneNode => ({
      id: `lane:${title}`,
      type: "lane",
      position: { x: x - LANE_PAD, y: 0 },
      zIndex: -1,
      measured: lane,
      data: { title, height: lane.height },
    })),
    ...placed.headers.map(({ title, x }): HeaderNode => ({
      id: `header:${title}`,
      type: "header",
      position: { x, y: HEADER - 26 },
      measured: { width: NODE.width, height: 18 },
      data: { title },
    })),
    ...placed.nodes.map(({ node, x, y }): TableNode => ({
      id: node.id,
      type: "table",
      position: { x, y },
      measured: MEASURED,
      data: {
        node,
        view: viewOf(node.id),
        reachable: node.id === reachable,
        onSelect: select,
        onMove: move,
      },
    })),
  ];
  const column = new Map(placed.nodes.map((p) => [p.node.id, p.x]));
  const edges: Edge[] = data.edges.map((e) => {
    const kind = edgeOf(e.source, e.target);
    const on = kind !== "plain";
    const blast = kind === "blast";
    const from = column.get(e.source) ?? 0;
    const to = column.get(e.target) ?? 0;
    return {
      // Forward edges run left to right; inside a column an edge bows out to the right; a lookup
      // against the flow leaves on the left. None of them crosses its own boxes.
      sourceHandle: from > to ? "back" : "out",
      targetHandle: from < to ? "in" : "side",
      id: `${e.source}>${e.target}`,
      source: e.source,
      target: e.target,
      type: "default",
      zIndex: on ? 1 : 0,
      ...(blast && {
        className: "blast-edge",
        // Dash and arrow head carry the meaning besides the colour.
        markerEnd: { type: MarkerType.ArrowClosed, color: color.warning, width: 16, height: 16 },
      }),
      style: {
        stroke: blast ? color.warning : on ? color.accent : color.lineStrong,
        strokeWidth: blast ? 3 : on ? 2 : 1,
        ...(blast && { strokeDasharray: "8 4" }),
        strokeOpacity: on ? 0.9 : dimming ? 0.15 : 0.5,
      },
    };
  });

  return (
    <div
      ref={host}
      data-testid="lineage-graph"
      role="group"
      aria-label={`Lineage graph of ${data.nodes.length} tables and metrics. Arrow keys move between them.`}
      className="relative overflow-hidden rounded-b-card"
      style={{ height: canvasHeight(placed.size, canvas.width || placed.size.width) }}
    >
      <ReactFlowProvider>
        <ReactFlow
          key={data.profile}
          // One theme only: without this React Flow follows the dark theme of the OS.
          className="light absolute! inset-0"
          style={{ backgroundColor: color.treeCanvas }}
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          fitView
          fitViewOptions={fit}
          minZoom={0.3}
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
          <FlowViewport {...canvas} fit={fit} legible={LEGIBLE} fitLabel="Fit the graph" />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
}
