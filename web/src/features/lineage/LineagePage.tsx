import {
  Background,
  BackgroundVariant,
  type Edge,
  type FitViewOptions,
  Handle,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
  ReactFlowProvider,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import { Switch } from "radix-ui";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useLineageQuery } from "@/api/queries";
import type { LineageResponse } from "@/api/types";
import { Badge } from "@/components/Badge";
import { type Column, DataTable } from "@/components/DataTable";
import { FlowViewport } from "@/components/FlowViewport";
import { Panel } from "@/components/Panel";
import { ErrorState, QueryState } from "@/components/QueryState";
import { Select } from "@/components/Select";
import { cn } from "@/lib/utils";
import { useApp } from "@/state/appContext";
import { color } from "@/theme/tokens";
import { HEADER, layout, LAYERS, type LineageNode, NODE } from "./layout";

type State = "idle" | "selected" | "related" | "impacted" | "dimmed";

interface TableData extends Record<string, unknown> {
  node: LineageNode;
  state: State;
  onSelect: (id: string) => void;
}
type TableNode = Node<TableData, "table">;
type HeaderNode = Node<{ title: string }, "header">;

const layerTitle = (layer: string) => LAYERS.find((l) => l.layers.includes(layer))?.title ?? layer;

const STYLE: Record<State, string> = {
  idle: "border-line",
  selected: "border-accent ring-2 ring-accent/40 shadow-md",
  related: "border-accent/60",
  impacted: "border-warning bg-warning-tint ring-1 ring-warning/40",
  // Not by opacity: the node can still be chosen, so its text has to stay readable.
  dimmed: "border-dashed border-line-strong/50 bg-transparent text-ink-muted shadow-none",
};

const ACCENT: Record<string, string> = {
  dq_gate: "bg-quarantine",
  dq: "bg-quarantine",
  metric: "bg-accent",
};

function TableNodeView({ data }: NodeProps<TableNode>) {
  const { node, state, onSelect } = data;
  return (
    <button
      type="button"
      data-testid={`lineage-node-${node.id}`}
      data-state={state}
      aria-pressed={state === "selected"}
      onClick={() => {
        onSelect(node.id);
      }}
      className={cn(
        // React Flow switches pointer events off for nodes that cannot be dragged or selected.
        "nopan pointer-events-auto relative flex flex-col justify-center overflow-hidden",
        "rounded-lg border bg-surface pr-2 pl-4 text-left shadow-sm hover:border-line-strong",
        STYLE[state],
      )}
      style={{ width: NODE.width, height: NODE.height }}
    >
      <span
        aria-hidden
        className={cn(
          "absolute inset-y-0 left-0 w-1",
          ACCENT[node.layer] ?? "bg-line-strong",
          state === "dimmed" && "opacity-30",
        )}
      />
      <Handle id="in" type="target" position={Position.Left} className="opacity-0!" />
      {/* For edges inside a column and for lookups that run against the flow. */}
      <Handle id="side" type="target" position={Position.Right} className="opacity-0!" />
      <Handle id="back" type="source" position={Position.Left} className="opacity-0!" />
      <span className="truncate font-mono text-xs font-medium">{node.label}</span>
      <span className="truncate text-xs text-ink-muted">
        {node.columns.length > 0 ? `${node.columns.length} columns` : node.description}
      </span>
      <span className="sr-only">
        , {layerTitle(node.layer)}
        {state === "impacted" ? ", affected" : ""}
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

const nodeTypes = { table: TableNodeView, header: HeaderView };
const FIT: FitViewOptions = { padding: "16px", maxZoom: 1.1, minZoom: 0.3 };

interface GraphProps {
  data: LineageResponse;
  stateOf: (id: string) => State;
  lit: (source: string, target: string) => boolean;
  dimming: boolean;
  onSelect: (id: string) => void;
}

function Graph({ data, stateOf, lit, dimming, onSelect }: GraphProps) {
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
  const nodes: (TableNode | HeaderNode)[] = [
    ...placed.headers.map(({ title, x }): HeaderNode => ({
      id: `header:${title}`,
      type: "header",
      position: { x, y: HEADER - 26 },
      data: { title },
    })),
    ...placed.nodes.map(({ node, x, y }): TableNode => ({
      id: node.id,
      type: "table",
      position: { x, y },
      data: { node, state: stateOf(node.id), onSelect },
    })),
  ];
  const column = new Map(placed.nodes.map((p) => [p.node.id, p.x]));
  const edges: Edge[] = data.edges.map((e) => {
    const on = lit(e.source, e.target);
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
      style: {
        stroke: on ? color.accent : color.lineStrong,
        strokeWidth: on ? 2 : 1,
        strokeOpacity: on ? 0.9 : dimming ? 0.15 : 0.5,
      },
    };
  });

  return (
    <div
      ref={host}
      data-testid="lineage-graph"
      role="group"
      aria-label={`Lineage graph of ${data.nodes.length} tables and metrics`}
      className="relative overflow-hidden rounded-b-card"
      style={{ height: Math.min(Math.max(placed.size.height + 40, 420), 640) }}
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
          fitViewOptions={FIT}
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
          <FlowViewport {...canvas} fit={FIT} fitLabel="Fit the graph" />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
}

type SchemaColumn = LineageNode["columns"][number];

function Neighbours({
  title,
  links,
  onSelect,
}: {
  title: string;
  links: { id: string; label: string; note: string }[];
  onSelect: (id: string) => void;
}) {
  return (
    <section aria-label={title}>
      <h3 className="mb-1 text-xs font-semibold text-ink-muted">{title}</h3>
      {links.length === 0 ? (
        <p className="text-sm text-ink-muted">Nothing.</p>
      ) : (
        <ul className="space-y-1">
          {links.map((l) => (
            <li key={l.id} className="text-sm">
              <button
                type="button"
                className="rounded-xs font-mono text-xs font-medium text-accent hover:underline"
                onClick={() => {
                  onSelect(l.id);
                }}
              >
                {l.label}
              </button>
              <span className="block text-xs text-ink-muted">{l.note}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Inspector({
  data,
  node,
  onSelect,
}: {
  data: LineageResponse;
  node: LineageNode;
  onSelect: (id: string) => void;
}) {
  const label = (id: string) => data.nodes.find((n) => n.id === id)?.label ?? id;
  const links = (side: "source" | "target") => {
    const other = side === "source" ? "target" : "source";
    return data.edges
      .filter((e) => e[other] === node.id)
      .map((e) => ({ id: e[side], label: label(e[side]), note: e.note }));
  };
  const columns: Column<SchemaColumn>[] = [
    {
      id: "name",
      header: "Column",
      sort: (c) => c.name,
      render: (c) => (
        <span className="font-mono text-xs">
          {c.name}
          {node.key.includes(c.name) && (
            <Badge tone="accent" className="ml-2 font-sans">
              key
            </Badge>
          )}
        </span>
      ),
    },
    {
      id: "type",
      header: "Type",
      sort: (c) => c.type,
      render: (c) => <span className="font-mono text-xs whitespace-nowrap">{c.type}</span>,
    },
    {
      id: "nullable",
      header: "Empty allowed",
      sort: (c) => (c.nullable ? "yes" : "no"),
      render: (c) => (c.nullable ? "yes" : "no"),
    },
    {
      id: "description",
      header: "Meaning",
      value: (c) => c.description,
      render: (c) => c.description,
    },
  ];
  return (
    <Panel
      title={<span className="font-mono">{node.label}</span>}
      hint={`${layerTitle(node.layer)} · ${node.description}`}
    >
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0">
          {node.columns.length > 0 ? (
            <DataTable
              columns={columns}
              rows={node.columns}
              rowKey={(c) => c.name}
              caption={`Columns of ${node.label}`}
              exportName={`schema ${node.label}`}
              exportScope={{ stored: true, facts: [["Table", node.id]] }}
            />
          ) : (
            <p className="text-sm text-ink-muted">This node has no columns of its own.</p>
          )}
        </div>
        <div className="space-y-4">
          <Neighbours title="Reads from" links={links("source")} onSelect={onSelect} />
          <Neighbours title="Feeds" links={links("target")} onSelect={onSelect} />
          <p className="text-xs text-ink-muted">
            Dependencies are recorded between tables, not between single columns.
          </p>
        </div>
      </div>
    </Panel>
  );
}

function Lineage({ data }: { data: LineageResponse }) {
  const { url } = useApp();
  const named = url.get("node");
  const node = data.nodes.find((n) => n.id === named);
  const impactMode = url.get("impact") === "1";
  const related = useLineageQuery(url.profile, node?.id);
  const answer = node && related.data?.impact_of === node.id ? related.data : null;
  const switchId = useId();

  const select = (id: string) => {
    url.patch({ node: id === named ? undefined : id });
  };
  const impacted = new Set(answer?.impacted ?? []);
  const upstream = new Set(answer?.upstream ?? []);
  const stateOf = (id: string): State => {
    if (!node || !answer) return id === node?.id ? "selected" : "idle";
    if (id === node.id) return "selected";
    if (impacted.has(id)) return impactMode ? "impacted" : "related";
    return !impactMode && upstream.has(id) ? "related" : "dimmed";
  };
  /** An edge is lit when both of its ends belong to what is shown. */
  const lit = (source: string, target: string) =>
    Boolean(answer) && stateOf(source) !== "dimmed" && stateOf(target) !== "dimmed";
  const affected = data.nodes.filter((n) => impacted.has(n.id));

  return (
    <div className="space-y-4">
      <Panel
        title="Path of the data"
        hint="Choose a node to see what it is built from and what is built from it."
        bodyClassName="p-0"
        actions={
          <>
            <Select
              label="Node"
              value={node?.id ?? ""}
              options={[
                { value: "", label: "None selected" },
                ...data.nodes.map((n) => ({
                  value: n.id,
                  label: `${n.label} · ${layerTitle(n.layer)}`,
                })),
              ]}
              onChange={(id) => {
                url.patch({ node: id || undefined });
              }}
            />
            <span className="flex items-center gap-2 text-sm">
              <Switch.Root
                id={switchId}
                checked={impactMode}
                onCheckedChange={(on) => {
                  url.patch({ impact: on ? "1" : undefined });
                }}
                className="relative h-5 w-9 rounded-full border border-line-strong bg-sunken data-[state=checked]:border-accent data-[state=checked]:bg-accent"
              >
                <Switch.Thumb className="block size-3.5 translate-x-0.5 rounded-full bg-line-strong transition-transform data-[state=checked]:translate-x-4.5 data-[state=checked]:bg-white" />
              </Switch.Root>
              <label htmlFor={switchId}>Impact Mode</label>
            </span>
          </>
        }
      >
        <Graph
          data={data}
          stateOf={stateOf}
          lit={lit}
          dimming={Boolean(answer)}
          onSelect={select}
        />
      </Panel>
      {node && !answer && related.isError && (
        <ErrorState error={related.error} onRetry={() => void related.refetch()} />
      )}
      {impactMode && !(node && related.isError) && (
        <p role="status" className="rounded border border-line bg-surface px-4 py-3 text-sm">
          {!node
            ? "Impact Mode: choose a node to list everything that would be affected by a change of it."
            : !answer
              ? `Looking up what is built from ${node.label}…`
              : affected.length === 0
                ? `Nothing is built from ${node.label}.`
                : `A change of ${node.label} affects ${affected.length}: ${affected.map((n) => n.label).join(", ")}.`}
        </p>
      )}
      {node && <Inspector data={data} node={node} onSelect={select} />}
      <Panel
        title="Profile definition"
        hint="The YAML file that names this domain: dimensions, measures, rules and pages."
        actions={<Badge>Read-only</Badge>}
      >
        <pre
          tabIndex={0}
          aria-label="Profile definition, read-only"
          className="max-h-96 overflow-auto rounded border border-line bg-sunken p-3 font-mono text-xs leading-relaxed"
        >
          {data.profile_yaml}
        </pre>
      </Panel>
    </div>
  );
}

export function LineagePage() {
  const { url } = useApp();
  const query = useLineageQuery(url.profile);
  return (
    <QueryState query={query} height={560}>
      {(d) => <Lineage data={d} />}
    </QueryState>
  );
}
