"use client";

import { formatRupees } from "@/lib/payroll/money";
import { runFlows } from "@/lib/payroll/pay-flows";
import { roleColor, type PayRole } from "@/lib/payroll/roles";
import { DEFAULT_SANKEY_SIZE, layoutSankey, type SankeyLink, type SankeyNode } from "@/lib/payroll/sankey";
import type { ComponentTotalView, RunTotals } from "@/lib/payroll/views";
import { cn } from "@/lib/utils";

import palette from "./pay-palette.module.css";
import { useFirstView } from "./use-first-view";

interface PaySankeyProps {
  totals: RunTotals;
  components: readonly ComponentTotalView[];
  /** "October 2026", for the table's caption. */
  period: string;
  className?: string;
}

/** Flows of each column start after the previous column's, so the picture fills from left to right. */
const STAGGER_PER_COLUMN = 8;

/** A flow takes its destination's colour; flows into gross pay stay neutral. */
function linkRole(link: SankeyLink): PayRole {
  return (link.targetRole === "neutral" ? link.sourceRole : link.targetRole) as PayRole;
}

/**
 * Where the run's money went: the month's cost to company, through gross pay
 * and the employer's contributions, into net pay and each deduction. Flows
 * draw in from left to right the first time the chart comes into view (with
 * reduced motion they are simply there). The drawing is hidden from screen
 * readers, which get the same flows as a table.
 */
export function PaySankey({ totals, components, period, className }: PaySankeyProps) {
  const [ref, seen] = useFirstView<HTMLDivElement>();
  const flows = runFlows(totals, components);
  const layout = layoutSankey(flows.nodes, flows.links, DEFAULT_SANKEY_SIZE);

  if (layout.links.length === 0) {
    return <p className="text-md text-fg-muted">Nothing to show yet. Once the run is computed, this shows where its money goes.</p>;
  }

  return (
    <figure className={cn(palette.palette, "flex flex-col gap-3", className)} data-testid="pay-sankey">
      <div ref={ref} className="-mx-1 overflow-x-auto px-1">
        <svg
          aria-hidden
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          className="w-full min-w-[40rem] overflow-visible"
          data-seen={seen}
        >
          <g>
            {layout.links.map((link, index) => (
              <path
                key={`${link.source}-${link.target}`}
                d={link.path}
                fill={roleColor(linkRole(link))}
                data-flow={`${link.source}:${link.target}`}
                className={cn(
                  "opacity-45 transition-opacity duration-hover [transform-box:fill-box] hover:opacity-80",
                  seen ? "grow-bar" : "scale-x-0 motion-reduce:scale-x-100",
                )}
                style={{ "--stagger": columnOf(layout.nodes, link.source) * STAGGER_PER_COLUMN + index }}
              >
                <title>{`${link.sourceLabel} to ${link.targetLabel}: ${formatRupees(link.amount ?? link.value)}`}</title>
              </path>
            ))}
          </g>
          <g>
            {layout.nodes.map((node) => (
              <rect key={node.id} x={node.x} y={node.y} width={node.width} height={node.height} rx={2} fill={roleColor(node.role as PayRole)} />
            ))}
          </g>
          <g>
            {layout.nodes.map((node) => (
              <NodeLabel key={node.id} node={node} />
            ))}
          </g>
        </svg>
      </div>
      <FlowsTable links={layout.links} period={period} />
    </figure>
  );
}

function columnOf(nodes: readonly SankeyNode[], id: string): number {
  return nodes.find((node) => node.id === id)?.column ?? 0;
}

/** The node's name and amount beside it, with a short leader line when the label had to move. */
function NodeLabel({ node }: { node: SankeyNode }) {
  const left = node.labelSide === "left";
  const edge = left ? node.x : node.x + node.width;
  const textX = left ? edge - 10 : edge + 10;
  const centre = node.y + node.height / 2;
  const moved = Math.abs(node.labelY - centre) > 2;
  const halo = "[paint-order:stroke] stroke-surface-1 [stroke-linejoin:round] [stroke-width:4px]";
  return (
    <g>
      {moved && <path d={`M${edge},${centre} L${left ? textX + 4 : textX - 4},${node.labelY}`} className="fill-none stroke-grout-strong" strokeWidth={1} />}
      <text x={textX} y={node.labelY - 3} textAnchor={left ? "end" : "start"} className={cn("fill-fg text-[13px] font-medium", halo)}>
        {node.label}
      </text>
      <text x={textX} y={node.labelY + 13} textAnchor={left ? "end" : "start"} className={cn("fill-fg-muted text-[12px] tabular-nums", halo)}>
        {formatRupees(node.value, { compact: true })}
      </text>
    </g>
  );
}

/** The same flows for screen readers, to the paisa. */
function FlowsTable({ links, period }: { links: readonly SankeyLink[]; period: string }) {
  return (
    <table className="sr-only">
      <caption>Where the money went in {period}</caption>
      <thead>
        <tr>
          <th scope="col">From</th>
          <th scope="col">To</th>
          <th scope="col">Amount</th>
        </tr>
      </thead>
      <tbody>
        {links.map((link) => (
          <tr key={`${link.source}-${link.target}`}>
            <td>{link.sourceLabel}</td>
            <td>{link.targetLabel}</td>
            <td>{formatRupees(link.amount ?? link.value, { paise: true })}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
