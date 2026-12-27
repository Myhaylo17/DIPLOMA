/** Columns of the lineage graph, left to right; no React here. */
import type { LineageResponse } from "@/api/types";

export type LineageNode = LineageResponse["nodes"][number];
export type LineageEdge = LineageResponse["edges"][number];

/**
 * Six columns have to fit a window of 1440 px at full size: a wider node would be shrunk until its
 * text cannot be read. A long table name breaks after an underscore instead. The height holds a
 * name of two lines and a badge of two lines.
 */
export const NODE = { width: 156, height: 64 } as const;
const GAP = { x: 28, y: 14 } as const;
export const HEADER = 36;
/** How far a lane reaches past the nodes of its column. */
export const LANE_PAD = 9;

/** Titles of the pipeline's layers; results of the quality gate share the column of silver. */
export const LAYERS: { title: string; layers: string[] }[] = [
  { title: "Raw", layers: ["raw"] },
  { title: "Bronze", layers: ["bronze"] },
  { title: "DQ Gate", layers: ["dq_gate"] },
  { title: "Silver · DQ results", layers: ["silver", "dq"] },
  { title: "Gold", layers: ["gold"] },
  { title: "Metrics", layers: ["metric"] },
];

export interface Placed {
  node: LineageNode;
  x: number;
  y: number;
}

export interface Layout {
  nodes: Placed[];
  headers: { title: string; x: number }[];
  size: { width: number; height: number };
}

const MARGIN = 16;
/** Below this the 12 px of a node's name are too small to read: the graph is moved, not shrunk. */
export const LEGIBLE = 0.85;

/** Height of the canvas at which the graph fills the given width. */
export function canvasHeight(size: Layout["size"], width: number): number {
  const scale = (width - 2 * MARGIN) / size.width;
  const zoom = Math.min(1.1, Math.max(LEGIBLE, scale));
  return Math.round(Math.min(Math.max(size.height * zoom + 2 * MARGIN, 420), 860));
}

/**
 * One column per layer, except that a quality result stands no further left than what it reads: an
 * alert computed from a gold table stands with gold. Inside a column nodes are ordered by where their inputs sit, which keeps
 * most edges short; nodes of the quality results stay below the tables.
 */
export function layout(nodes: LineageNode[], edges: LineageEdge[]): Layout {
  const rank = new Map<string, number>();
  const column = new Map(
    nodes.map((n) => [n.id, LAYERS.findIndex((l) => l.layers.includes(n.layer))]),
  );
  for (const n of nodes.filter((n) => n.layer === "dq")) {
    const inputs = edges.flatMap((e) => (e.target === n.id ? (column.get(e.source) ?? []) : []));
    column.set(n.id, Math.max(column.get(n.id) ?? 0, ...inputs));
  }
  const columns = LAYERS.map(({ title, layers }, i) => ({
    title,
    nodes: nodes.filter((n) => column.get(n.id) === i),
    layers,
  })).filter((c) => c.nodes.length > 0);
  const placed: Placed[] = [];
  const tallest = Math.max(...columns.map((c) => c.nodes.length), 1);
  columns.forEach((column, i) => {
    const weight = (n: LineageNode) => {
      const inputs = edges.flatMap((e) => (e.target === n.id ? (rank.get(e.source) ?? []) : []));
      const mean = inputs.reduce((a, b) => a + b, 0) / inputs.length;
      return inputs.length > 0 ? mean : Number.MAX_SAFE_INTEGER;
    };
    const order = new Map(column.nodes.map((n) => [n.id, weight(n)]));
    const sorted = [...column.nodes].sort(
      (a, b) =>
        column.layers.indexOf(a.layer) - column.layers.indexOf(b.layer) ||
        (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0),
    );
    const offset = (tallest - sorted.length) / 2;
    sorted.forEach((node, j) => {
      rank.set(node.id, offset + j);
      placed.push({
        node,
        x: i * (NODE.width + GAP.x),
        y: HEADER + (offset + j) * (NODE.height + GAP.y),
      });
    });
  });
  return {
    nodes: placed,
    headers: columns.map((c, i) => ({ title: c.title, x: i * (NODE.width + GAP.x) })),
    size: {
      width: columns.length * (NODE.width + GAP.x) - GAP.x + 2 * LANE_PAD,
      height: HEADER + tallest * (NODE.height + GAP.y),
    },
  };
}

/**
 * The node an arrow key leads to: up and down inside a column, left and right to the nearest node
 * of the next column, Home and End to the first and the last. `null` when there is none.
 */
export function neighbour(nodes: readonly Placed[], id: string, key: string): string | null {
  const from = nodes.find((p) => p.node.id === id);
  if (!from) return null;
  if (key === "Home") return nodes[0]?.node.id ?? null;
  if (key === "End") return nodes.at(-1)?.node.id ?? null;
  const vertical = key === "ArrowUp" || key === "ArrowDown";
  if (!vertical && key !== "ArrowLeft" && key !== "ArrowRight") return null;
  const sign = key === "ArrowDown" || key === "ArrowRight" ? 1 : -1;
  const axis = vertical ? "y" : "x";
  const ahead = nodes.filter(
    (p) => sign * (p[axis] - from[axis]) > 0 && (!vertical || p.x === from.x),
  );
  // The nearest column or row first, then the node that stands closest in height.
  const [first] = ahead.sort(
    (a, b) =>
      Math.abs(a[axis] - from[axis]) - Math.abs(b[axis] - from[axis]) ||
      Math.abs(a.y - from.y) - Math.abs(b.y - from.y),
  );
  return first?.node.id ?? null;
}
