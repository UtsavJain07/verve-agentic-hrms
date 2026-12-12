import { allocate } from "./allocate";

/*
 * A sankey diagram's geometry, worked out without the DOM so it can be tested.
 *
 * Nodes sit in columns, left to right; each flow runs from a node to one in a
 * later column, as wide as its amount. One scale serves every column, so
 * equal amounts are equally wide everywhere. Each column is centred in the
 * height. Flows leave a node in the order of their targets and arrive in the
 * order of their sources, so they never cross inside a node. Very small
 * amounts still get a sliver (`minThickness`), taken from their neighbours,
 * so nothing that exists disappears. Labels sit beside their node and are
 * pushed apart when nodes are too close for two lines of text; when a column
 * has more labels than the height holds, the drawing grows taller.
 */

export interface SankeyNodeInput {
  id: string;
  label: string;
  /** 0 for the first column. */
  column: number;
  /** What the node stands for, which the view turns into a colour. */
  role: string;
}

export interface SankeyLinkInput {
  source: string;
  target: string;
  /** The amount, for drawing. */
  value: number;
  /** The exact amount as text (a decimal string), carried through for the table. */
  amount?: string;
}

export interface SankeySize {
  width: number;
  /** The height the fullest column fills. */
  height: number;
  nodeWidth: number;
  /** The space between two nodes in a column. */
  nodeGap: number;
  /** The thinnest a node or flow is drawn. */
  minThickness: number;
  /** Room beside the first and the last column for their labels. */
  marginLeft: number;
  marginRight: number;
  /** The least distance between two label centres in a column. */
  labelSpacing: number;
}

export interface SankeyNode extends SankeyNodeInput {
  value: number;
  x: number;
  y: number;
  width: number;
  height: number;
  /** Where the label's centre sits; it differs from the node's centre when labels were pushed apart. */
  labelY: number;
  /** The label goes left of the node (first column) or right of it. */
  labelSide: "left" | "right";
}

export interface SankeyLink extends SankeyLinkInput {
  sourceRole: string;
  targetRole: string;
  sourceLabel: string;
  targetLabel: string;
  /** The flow's top and bottom where it leaves its source and where it reaches its target. */
  sourceTop: number;
  sourceBottom: number;
  targetTop: number;
  targetBottom: number;
  /** A closed SVG path: the band between the two ends, with curved edges. */
  path: string;
}

export interface SankeyLayout {
  width: number;
  height: number;
  nodes: SankeyNode[];
  links: SankeyLink[];
}

export const DEFAULT_SANKEY_SIZE: SankeySize = {
  width: 760,
  height: 300,
  nodeWidth: 12,
  nodeGap: 14,
  minThickness: 2,
  marginLeft: 132,
  marginRight: 196,
  labelSpacing: 36,
};

/** Label centres pushed apart to at least `spacing`, kept between `top` and `bottom` where they fit. */
export function spreadLabels(centres: readonly number[], spacing: number, top: number, bottom: number): number[] {
  const placed = [...centres];
  for (let index = 0; index < placed.length; index += 1) {
    const floor = index === 0 ? top : placed[index - 1]! + spacing;
    placed[index] = Math.max(placed[index]!, floor);
  }
  for (let index = placed.length - 1; index >= 0; index -= 1) {
    const ceiling = index === placed.length - 1 ? bottom : placed[index + 1]! - spacing;
    placed[index] = Math.min(placed[index]!, ceiling);
  }
  // When there is no room at all, the first label keeps its place below the top.
  return placed.map((centre) => Math.max(centre, top));
}

function band(x0: number, x1: number, sourceTop: number, sourceBottom: number, targetTop: number, targetBottom: number): string {
  const middle = (x0 + x1) / 2;
  const round = (value: number) => Math.round(value * 100) / 100;
  const [a, b, m, st, sb, tt, tb] = [x0, x1, middle, sourceTop, sourceBottom, targetTop, targetBottom].map(round);
  return `M${a},${st}C${m},${st} ${m},${tt} ${b},${tt}L${b},${tb}C${m},${tb} ${m},${sb} ${a},${sb}Z`;
}

/** Lays out `nodes` and `links` in `size`. Flows of zero, and nodes left with nothing, are dropped. */
export function layoutSankey(
  nodeInputs: readonly SankeyNodeInput[],
  linkInputs: readonly SankeyLinkInput[],
  size: SankeySize = DEFAULT_SANKEY_SIZE,
): SankeyLayout {
  const byId = new Map(nodeInputs.map((node) => [node.id, node]));
  const links = linkInputs.filter((link) => Number.isFinite(link.value) && link.value > 0 && byId.has(link.source) && byId.has(link.target));

  const totals = new Map<string, { into: number; out: number }>();
  for (const link of links) {
    const source = totals.get(link.source) ?? { into: 0, out: 0 };
    const target = totals.get(link.target) ?? { into: 0, out: 0 };
    totals.set(link.source, { ...source, out: source.out + link.value });
    totals.set(link.target, { ...target, into: target.into + link.value });
  }
  const valueOf = (id: string) => Math.max(totals.get(id)?.into ?? 0, totals.get(id)?.out ?? 0);
  const kept = nodeInputs.filter((node) => valueOf(node.id) > 0);
  if (kept.length === 0) {
    return { width: size.width, height: size.height, nodes: [], links: [] };
  }

  const columnIds = [...new Set(kept.map((node) => node.column))].sort((a, b) => a - b);
  const columns = columnIds.map((column) => kept.filter((node) => node.column === column));
  const scale = Math.max(
    0,
    Math.min(...columns.map((column) => (size.height - size.nodeGap * (column.length - 1)) / column.reduce((sum, node) => sum + valueOf(node.id), 0))),
  );
  const lastColumn = columnIds.length - 1;
  const span = size.width - size.marginLeft - size.marginRight - size.nodeWidth;

  const nodes: SankeyNode[] = [];
  columns.forEach((column, position) => {
    const heights = column.map((node) => Math.max(valueOf(node.id) * scale, size.minThickness));
    const extent = heights.reduce((sum, height) => sum + height, 0) + size.nodeGap * (column.length - 1);
    let y = Math.max(0, (size.height - extent) / 2);
    const x = size.marginLeft + (lastColumn === 0 ? 0 : (span * position) / lastColumn);
    const placed = column.map((node, index) => {
      const height = heights[index]!;
      const result = { ...node, value: valueOf(node.id), x, y, width: size.nodeWidth, height };
      y += height + size.nodeGap;
      return result;
    });
    // Labels need their spacing even where nodes are thin; the drawing grows taller when they do not fit.
    const labelYs = spreadLabels(
      placed.map((node) => node.y + node.height / 2),
      size.labelSpacing,
      size.labelSpacing / 2,
      Math.max(size.height, extent, size.labelSpacing * column.length) - size.labelSpacing / 2,
    );
    placed.forEach((node, index) => {
      nodes.push({ ...node, labelY: labelYs[index]!, labelSide: position === 0 && lastColumn > 0 ? "left" : "right" });
    });
  });

  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const order = (id: string) => {
    const node = nodeById.get(id)!;
    return node.column * 100_000 + node.y;
  };
  const ends = new Map<SankeyLinkInput, { sourceTop: number; sourceBottom: number; targetTop: number; targetBottom: number }>();
  for (const node of nodes) {
    // Flows leave in the order of their targets and arrive in the order of their sources.
    const outgoing = links.filter((link) => link.source === node.id).sort((a, b) => order(a.target) - order(b.target));
    const incoming = links.filter((link) => link.target === node.id).sort((a, b) => order(a.source) - order(b.source));
    const outWidths = allocate(outgoing.map((link) => link.value), node.height * (totals.get(node.id)!.out / node.value), size.minThickness);
    const inWidths = allocate(incoming.map((link) => link.value), node.height * (totals.get(node.id)!.into / node.value), size.minThickness);
    let top = node.y;
    outgoing.forEach((link, index) => {
      const current = ends.get(link) ?? { sourceTop: 0, sourceBottom: 0, targetTop: 0, targetBottom: 0 };
      ends.set(link, { ...current, sourceTop: top, sourceBottom: top + outWidths[index]! });
      top += outWidths[index]!;
    });
    top = node.y;
    incoming.forEach((link, index) => {
      const current = ends.get(link) ?? { sourceTop: 0, sourceBottom: 0, targetTop: 0, targetBottom: 0 };
      ends.set(link, { ...current, targetTop: top, targetBottom: top + inWidths[index]! });
      top += inWidths[index]!;
    });
  }

  const laidLinks = links.map((link) => {
    const source = nodeById.get(link.source)!;
    const target = nodeById.get(link.target)!;
    const end = ends.get(link)!;
    return {
      ...link,
      ...end,
      sourceRole: source.role,
      targetRole: target.role,
      sourceLabel: source.label,
      targetLabel: target.label,
      path: band(source.x + source.width, target.x, end.sourceTop, end.sourceBottom, end.targetTop, end.targetBottom),
    };
  });

  const bottom = Math.max(...nodes.map((node) => Math.max(node.y + node.height, node.labelY + size.labelSpacing / 2)));
  return { width: size.width, height: Math.max(size.height, Math.ceil(bottom)), nodes, links: laidLinks };
}
