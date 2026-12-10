import type { EmployeeCard, OrgNode } from "@/lib/api/types";

/*
 * Where each card of the org chart goes, as plain arithmetic, so it can be
 * tested without a browser. Levels sit in rows with each manager centred over
 * their reports. A team whose members manage no one is stacked in a column
 * under its manager instead of spread across a row, which keeps a company of
 * a few hundred people a few screens wide instead of dozens.
 */

export const NODE_WIDTH = 248;
export const NODE_HEIGHT = 84;
/** Space between neighbouring branches. */
const COLUMN_GAP = 28;
/** Space between a manager and the row of their reports. */
const ROW_GAP = 64;
/** Space between a manager and the first card of a stack below them. */
const STACK_TOP_GAP = 24;
/** Space between stacked cards. */
const STACK_GAP = 12;
/** Stacked cards sit this far right of their manager, so the connector can run down their left side. */
export const STACK_INDENT = 32;

/** How the line from someone's manager reaches their card. */
export type Arrival = "top" | "left";

export interface PlacedPerson {
  person: EmployeeCard;
  /** Top-left corner of the card. */
  x: number;
  y: number;
  /** 0 for the person at the top. */
  depth: number;
  managerId: string | null;
  /** "top" in a row of reports, "left" in a stack; null for the person at the top. */
  arrival: Arrival | null;
  /** Direct reports in the loaded tree, shown or not. */
  reports: number;
  /** Their reports are hidden. */
  collapsed: boolean;
  /** The API left out reports below its depth limit; they can be loaded. */
  hasMore: boolean;
}

export interface OrgLayout {
  people: PlacedPerson[];
  width: number;
  height: number;
}

interface Extent {
  width: number;
  height: number;
}

function shownChildren(node: OrgNode, collapsed: ReadonlySet<string>): OrgNode[] {
  return collapsed.has(node.employee.id) ? [] : node.children;
}

/** A manager whose shown reports have no shown reports of their own gets a stack. */
function stacks(node: OrgNode, collapsed: ReadonlySet<string>): boolean {
  const children = shownChildren(node, collapsed);
  return children.length > 0 && children.every((child) => shownChildren(child, collapsed).length === 0);
}

/**
 * Lays out the tree under `root`. People in `collapsed` keep their card but
 * hide everyone below them.
 */
export function layoutOrg(root: OrgNode, collapsed: ReadonlySet<string> = new Set()): OrgLayout {
  const extents = new Map<string, Extent>();

  // First pass, bottom-up: how much room each branch needs.
  function measure(node: OrgNode): Extent {
    const children = shownChildren(node, collapsed);
    let extent: Extent;
    if (children.length === 0) {
      extent = { width: NODE_WIDTH, height: NODE_HEIGHT };
    } else if (stacks(node, collapsed)) {
      children.forEach(measure);
      extent = {
        width: STACK_INDENT + NODE_WIDTH,
        height: NODE_HEIGHT + STACK_TOP_GAP + children.length * NODE_HEIGHT + (children.length - 1) * STACK_GAP,
      };
    } else {
      const parts = children.map(measure);
      const rowWidth = parts.reduce((sum, part) => sum + part.width, 0) + (parts.length - 1) * COLUMN_GAP;
      extent = {
        width: Math.max(NODE_WIDTH, rowWidth),
        height: NODE_HEIGHT + ROW_GAP + Math.max(...parts.map((part) => part.height)),
      };
    }
    extents.set(node.employee.id, extent);
    return extent;
  }

  const people: PlacedPerson[] = [];

  // Second pass, top-down: put each card in the room its branch was given.
  // Cards are listed managers first, so the chart draws them above their reports' lines.
  function place(node: OrgNode, left: number, top: number, depth: number, managerId: string | null, arrival: Arrival | null): PlacedPerson {
    const id = node.employee.id;
    const card: PlacedPerson = {
      person: node.employee,
      x: left,
      y: top,
      depth,
      managerId,
      arrival,
      reports: node.children.length,
      collapsed: collapsed.has(id),
      hasMore: node.has_more,
    };
    people.push(card);

    const children = shownChildren(node, collapsed);
    if (children.length === 0) {
      return card;
    }
    if (stacks(node, collapsed)) {
      children.forEach((child, index) => {
        const y = top + NODE_HEIGHT + STACK_TOP_GAP + index * (NODE_HEIGHT + STACK_GAP);
        place(child, left + STACK_INDENT, y, depth + 1, id, "left");
      });
      return card;
    }

    const branchWidth = (child: OrgNode) => extents.get(child.employee.id)?.width ?? NODE_WIDTH;
    const rowWidth = children.reduce((sum, child) => sum + branchWidth(child), 0) + (children.length - 1) * COLUMN_GAP;
    const ownWidth = extents.get(id)?.width ?? rowWidth;
    let childLeft = left + (ownWidth - rowWidth) / 2;
    const reports = children.map((child) => {
      const report = place(child, childLeft, top + NODE_HEIGHT + ROW_GAP, depth + 1, id, "top");
      childLeft += branchWidth(child) + COLUMN_GAP;
      return report;
    });
    // Centred over the first and last report, which reads better than centring over the whole branch.
    const first = reports[0];
    const last = reports.at(-1);
    if (first && last) {
      card.x = (first.x + last.x) / 2;
    }
    return card;
  }

  const total = measure(root);
  place(root, 0, 0, 0, null, null);
  return { people, width: total.width, height: total.height };
}
