import { useId } from "react";
import Link from "next/link";
import { ArrowUpRight, CirclePause } from "lucide-react";

import type { DegradedLink } from "@/lib/copilot/events";

/**
 * Said when Vera could not reach a model (its quota is spent, or the
 * provider is down): it answers from the policies' passages where it can,
 * and otherwise links to the pages where the same thing is done by hand.
 */
export function PausedCard({ links }: { links: readonly DegradedLink[] }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} data-testid="paused-card" className="flex flex-col gap-3 rounded-tile border border-grout-strong bg-surface-2 p-4">
      <h4 id={headingId} className="flex items-center gap-2 text-base font-medium text-fg">
        <CirclePause aria-hidden className="size-4 shrink-0 text-fg-muted" />
        AI paused
      </h4>
      <p className="text-md text-fg-muted">Vera cannot think right now, so nothing was proposed or changed. You can do this yourself on the page that covers it.</p>
      {links.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {links.map((link) => (
            <li key={link.href}>
              <Link
                href={link.href}
                className="inline-flex items-center gap-1 rounded-chip border border-grout-strong bg-surface-1 px-3 py-1.5 text-sm font-medium text-fg transition-colors duration-hover hover:border-terracotta/50"
              >
                {link.label}
                <ArrowUpRight aria-hidden className="size-3.5" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
