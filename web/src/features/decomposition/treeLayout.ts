import type { TreeValue } from "@/api/types";

/** A leaf is lower than a metric node, so that a tree of a composite metric stays readable. */
export const NODE = { width: 160, height: 74, leafHeight: 48, gapX: 27, gapY: 8 } as const;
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

/** Height of the drawing; a metric node next to a single leaf is taller than the leaf. */
export function treeHeight(placed: PlacedNode[]): number {
  return Math.max(placed.filter((p) => p.leaf).length * PITCH, NODE.height);
}

/** Factor id of a tree node (`<metric>.<factor>`), `null` for a metric node. */
export function factorOf(node: TreeValue): string | null {
  return node.kind === "factor" ? (node.id.split(".").at(-1) ?? null) : null;
}
