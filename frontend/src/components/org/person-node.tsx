"use client";

import type { CSSProperties } from "react";
import Link from "next/link";
import { Handle, Position, type Node, type NodeHandle, type NodeProps } from "@xyflow/react";
import { ChevronDown, ChevronRight, LoaderCircle, Plus } from "lucide-react";

import { TileAvatar } from "@/components/verve/tile-avatar";
import type { EmployeeCard } from "@/lib/api/types";
import { NODE_HEIGHT, NODE_WIDTH, STACK_INDENT } from "@/lib/org/layout";
import { hueColor } from "@/lib/people/department-hue";
import { cn } from "@/lib/utils";

import styles from "./org-chart.module.css";

export interface PersonNodeData extends Record<string, unknown> {
  person: EmployeeCard;
  depth: number;
  reports: number;
  collapsed: boolean;
  hasMore: boolean;
  loadingMore: boolean;
  highlighted: boolean;
  onToggle: (id: string) => void;
  onLoadMore: (id: string) => void;
}

export type PersonNode = Node<PersonNodeData, "person">;

/* Connection points stay invisible: the chart is read-only, nobody drags lines between cards. */
const HIDDEN_HANDLE = "!pointer-events-none !opacity-0";

/*
 * Where the lines attach, in card coordinates. Every card has the same fixed
 * size, so React Flow is told these up front and never has to measure a card
 * before it can draw the lines.
 */
export const CARD_HANDLES: NodeHandle[] = [
  { id: "top", type: "target", position: Position.Top, x: NODE_WIDTH / 2 - 0.5, y: 0, width: 1, height: 1 },
  { id: "left", type: "target", position: Position.Left, x: 0, y: NODE_HEIGHT / 2 - 0.5, width: 1, height: 1 },
  { id: "row", type: "source", position: Position.Bottom, x: NODE_WIDTH / 2 - 0.5, y: NODE_HEIGHT - 1, width: 1, height: 1 },
  { id: "stack", type: "source", position: Position.Bottom, x: STACK_INDENT / 2 - 0.5, y: NODE_HEIGHT - 1, width: 1, height: 1 },
];

/** One person on the org chart: who they are, their department, and a button to open or close their team. */
export function PersonNodeCard({ data }: NodeProps<PersonNode>) {
  const { person, depth, reports, collapsed, hasMore, loadingMore, highlighted, onToggle, onLoadMore } = data;
  const style: CSSProperties = {
    width: NODE_WIDTH,
    height: NODE_HEIGHT,
    borderLeftColor: hueColor(person.department.hue),
    "--depth": Math.min(depth, 8),
  };

  return (
    <div
      style={style}
      className={cn(
        styles.card,
        "flex flex-col justify-between rounded-tile border border-l-4 border-grout-strong bg-surface-2 px-3 py-2.5 shadow-glaze",
        highlighted && styles.highlight,
      )}
    >
      <Handle type="target" id="top" position={Position.Top} isConnectable={false} className={HIDDEN_HANDLE} />
      <Handle type="target" id="left" position={Position.Left} isConnectable={false} className={HIDDEN_HANDLE} />

      <div className="flex min-w-0 items-center gap-2.5">
        <TileAvatar name={person.name} color={person.tile_color} size="sm" />
        <div className="flex min-w-0 flex-col">
          {/* The padding and matching negative margin make the name a 24px-tall target at full zoom (WCAG 2.5.8) without moving the text. */}
          <Link
            href={`/app/people/${person.id}`}
            className="-my-0.5 truncate py-0.5 text-md leading-5 font-medium text-fg hover:underline"
          >
            {person.name}
          </Link>
          <span className="truncate text-xs text-fg-muted">{person.title}</span>
        </div>
      </div>

      <div className="flex items-center justify-between gap-2 text-xs text-fg-muted">
        <span className="truncate">{person.department.name}</span>
        {reports > 0 && (
          <button
            type="button"
            onClick={() => onToggle(person.id)}
            aria-expanded={!collapsed}
            aria-label={`${collapsed ? "Show" : "Hide"} the ${reports} people who report to ${person.name}`}
            className="flex h-6 shrink-0 cursor-pointer items-center gap-1 rounded-[6px] border border-grout-strong bg-surface-1 px-1.5 text-fg-muted transition-colors duration-hover hover:text-fg"
          >
            {collapsed ? <ChevronRight aria-hidden className="size-3.5" /> : <ChevronDown aria-hidden className="size-3.5" />}
            {reports}
          </button>
        )}
        {reports === 0 && hasMore && (
          <button
            type="button"
            onClick={() => onLoadMore(person.id)}
            disabled={loadingMore}
            aria-label={`Load the people who report to ${person.name}`}
            className="flex h-6 shrink-0 cursor-pointer items-center gap-1 rounded-[6px] border border-dashed border-grout-strong px-1.5 hover:text-fg"
          >
            {loadingMore ? <LoaderCircle aria-hidden className="size-3.5 animate-spin" /> : <Plus aria-hidden className="size-3.5" />}
            Team
          </button>
        )}
      </div>

      <Handle type="source" id="row" position={Position.Bottom} isConnectable={false} className={HIDDEN_HANDLE} />
      {/* Stacks hang off the card's lower left, so their line runs down beside the stacked cards. */}
      <Handle
        type="source"
        id="stack"
        position={Position.Bottom}
        isConnectable={false}
        className={HIDDEN_HANDLE}
        style={{ left: STACK_INDENT / 2 }}
      />
    </div>
  );
}
