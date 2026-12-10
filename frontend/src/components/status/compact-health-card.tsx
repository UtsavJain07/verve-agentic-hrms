import type { ReactNode } from "react";
import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import { Tile } from "@/components/verve/tile";
import { CHECK_STATUS_LABELS, COMPONENT_NAMES, describeOverall } from "@/lib/system/status";
import type { ComponentStatus, OverallState } from "@/lib/system/types";
import { cn } from "@/lib/utils";

import { CHECK_STATUS_DISPLAY, COMPONENT_ORDER, OVERALL_DISPLAY } from "./status-display";

interface CompactHealthCardProps {
  state: OverallState;
  /** Each part's status, or null before the first answer. */
  components: readonly ComponentStatus[] | null;
}

/**
 * The overview page's health tile, drawn from data it is given. Before the
 * first answer every row is already there with a placeholder for its status,
 * so the tile keeps its size and nothing below it moves when the answer lands.
 */
export function CompactHealthCard({ state, components }: CompactHealthCardProps) {
  const { title } = describeOverall(state, components ?? []);
  const display = OVERALL_DISPLAY[state];
  const Icon = display.icon;

  return (
    <Tile accent={display.accent} className="h-full" data-testid="compact-health" data-state={state}>
      <h2 className="eyebrow">System status</h2>
      {/* Two lines are kept for the headline, which wraps at some widths, so the tile never grows when it changes. */}
      <p aria-live="polite" className="mt-3 flex min-h-[2lh] items-start gap-2.5 font-display text-xl text-fg">
        <Icon aria-hidden className={cn("mt-1 size-5 shrink-0", display.iconClass)} strokeWidth={2} />
        {title}
      </p>

      <ul className="mt-5 flex flex-col divide-y divide-grout">
        {components
          ? components.map((component) => {
              const { icon: StatusIcon, iconClass } = CHECK_STATUS_DISPLAY[component.status];
              return (
                <Row key={component.id} name={component.name}>
                  <StatusIcon aria-hidden className={cn("size-4", iconClass)} strokeWidth={2} />
                  {CHECK_STATUS_LABELS[component.status]}
                </Row>
              );
            })
          : COMPONENT_ORDER.map((id) => (
              <Row key={id} name={COMPONENT_NAMES[id]}>
                <Skeleton className="h-4 w-24" />
              </Row>
            ))}
      </ul>

      <div className="mt-auto pt-5">
        <Link
          href="/status"
          className="group/link inline-flex items-center gap-1.5 rounded-tile text-md font-medium text-fg hover:text-terracotta"
        >
          Open the status page
          <ArrowRight
            aria-hidden
            className="size-4 transition-transform duration-hover ease-snappy group-hover/link:translate-x-0.5 motion-reduce:transition-none"
          />
        </Link>
      </div>
    </Tile>
  );
}

/** One part of the system: its name on the left, its status on the right. */
function Row({ name, children }: { name: string; children: ReactNode }) {
  return (
    <li className="flex items-center justify-between gap-4 py-2 text-md">
      <span className="text-fg-muted">{name}</span>
      <span className="flex min-h-5 items-center gap-1.5 text-fg">{children}</span>
    </li>
  );
}
