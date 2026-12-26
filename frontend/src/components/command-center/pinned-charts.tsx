import { Suspense } from "react";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";

import { ResultChart } from "@/components/analytics/result-chart";
import { Tile } from "@/components/verve/tile";
import { ANALYTICS_PERMISSION, PIN_LIMIT, askHref, pinHref } from "@/lib/analytics/answers";
import { load, type PageApi } from "@/lib/server/page-api";
import { can, type Viewer } from "@/lib/session/viewer";

const LINK_CLASS =
  "inline-flex w-fit items-center gap-1 text-sm text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline";

/**
 * The viewer's pinned charts, each run again for them now. A pin whose SQL
 * their role may no longer run keeps its tile and says it is no longer
 * available. Server SVG only: the Command Center ships no code for them.
 */
export async function PinnedTiles({ api }: { api: PageApi }) {
  const result = await load(api.GET("/analytics/pins"));

  return (
    <section aria-labelledby="pinned-heading" data-testid="pinned-charts" className="enter-tile flex flex-col gap-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="pinned-heading" className="text-xl text-fg">
          Pinned charts
        </h2>
        {result.ok && result.data.length > 0 && (
          <p className="text-sm text-fg-muted">
            {result.data.length} of {PIN_LIMIT}
          </p>
        )}
      </div>
      {!result.ok ? (
        <p className="text-md text-fg-muted">Your pinned charts could not be loaded just now. Reload the page to try again.</p>
      ) : result.data.length === 0 ? (
        <Tile variant="outline" tilt={false}>
          <p className="text-md text-fg-muted">
            Nothing pinned yet. Ask a question in Analytics and pin the answer to keep it here.{" "}
            <Link href={askHref()} className="text-fg underline underline-offset-4">
              Ask your data
            </Link>
          </p>
        </Tile>
      ) : (
        <ul className="grid gap-grout md:grid-cols-2">
          {result.data.map((pin) => (
            <li key={pin.id} data-testid="pinned-chart" data-pin={pin.id} className="min-w-0">
              <Tile tilt={false} className="h-full">
                <div className="flex h-full flex-col justify-between gap-3">
                  <ResultChart id={`pinned-${pin.id}`} title={pin.title} chart={pin.chart} result={pin.result} problem={pin.problem} headingLevel={3} />
                  {/* Named in full on the link itself: the flex layout would put a space before the colon. */}
                  <Link href={pinHref(pin.id)} aria-label={`Open in Analytics: ${pin.title}`} className={LINK_CLASS}>
                    Open in Analytics
                    <ArrowUpRight aria-hidden className="size-3.5" />
                  </Link>
                </div>
              </Tile>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/**
 * The Command Center's pinned charts, for viewers who may use Analytics. They
 * stream in after the rest of the page, at its foot, so their queries hold
 * nothing else up and nothing moves when they arrive.
 */
export function PinnedCharts({ viewer, api }: { viewer: Viewer; api: PageApi }) {
  if (!can(viewer, ANALYTICS_PERMISSION)) {
    return null;
  }
  return (
    <Suspense fallback={null}>
      <PinnedTiles api={api} />
    </Suspense>
  );
}
