import type { TreeValue } from "@/api/types";

/** A leaf is lower than a metric node, so that the tree of a composite metric stays readable. */
export const NODE = { width: 192, height: 88, leafHeight: 60, gapX: 64, gapY: 12 } as const;
const PITCH = NODE.leafHeight + NODE.gapY;

export interface PlacedNode {
  value: TreeValue;
  x: number;
  /** Vertical centre. */
  y: number;
  leaf: boolean;
}

/** Tidy left-to-right layout: leaves are stacked in order, a parent is centred on its children. */
export function layoutTree(nodes: TreeValue[]): PlacedNode[] {
  const ids = new Set(nodes.map((n) => n.id));
  const children = new Map<string, TreeValue[]>();
  const roots: TreeValue[] = [];
  for (const node of nodes) {
    if (node.parent !== null && ids.has(node.parent)) {
      children.set(node.parent, [...(children.get(node.parent) ?? []), node]);
    } else roots.push(node);
  }
  const placed: PlacedNode[] = [];
  let nextLeaf = 0;
  const place = (node: TreeValue, depth: number): number => {
    const ys = (children.get(node.id) ?? []).map((child) => place(child, depth + 1));
    const leaf = ys.length === 0;
    const y = leaf ? (nextLeaf + 0.5) * PITCH : ((ys[0] ?? 0) + (ys.at(-1) ?? 0)) / 2;
    if (leaf) nextLeaf += 1;
    placed.push({ value: node, x: depth * (NODE.width + NODE.gapX), y, leaf });
    return y;
  };
  for (const root of roots) place(root, 0);
  return placed;
}

export interface Size {
  width: number;
  height: number;
}

/** Size of the drawing; a metric node next to a single leaf is taller than the leaf. */
export function treeSize(placed: PlacedNode[]): Size {
  return {
    width: Math.max(0, ...placed.map((p) => p.x)) + NODE.width,
    height: Math.max(placed.filter((p) => p.leaf).length * PITCH - NODE.gapY, NODE.height),
  };
}

const MARGIN = 24;

/** Height of the canvas at which the tree fills the given width without being cut or shrunk more. */
export function canvasHeight(tree: Size, width: number): number {
  const scale = Math.min(1, (width - 2 * MARGIN) / tree.width);
  return Math.round(Math.min(Math.max(tree.height * scale + 2 * MARGIN, 300), 860));
}

/** Factor id of a tree node (`<metric>.<factor>`), `null` for a metric node. */
export function factorOf(node: TreeValue): string | null {
  return node.kind === "factor" ? (node.id.split(".").at(-1) ?? null) : null;
}

/** Ids on the way from the root to every node of the picked factor, both ends included. */
export function pathTo(nodes: TreeValue[], factor: string | null): Set<string> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const path = new Set<string>();
  if (factor === null) return path;
  for (const node of nodes) {
    if (factorOf(node) !== factor) continue;
    for (let at: TreeValue | undefined = node; at; at = byId.get(at.parent ?? "")) path.add(at.id);
  }
  return path;
}
